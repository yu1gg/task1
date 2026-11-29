"""Student-owned, asynchronous audio interview endpoints."""
from hmac import compare_digest
from pathlib import Path
from secrets import token_urlsafe
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.auth import require_student
from app.config import settings
from app.db import get_db
from app.http_params import DatabaseId, SQLITE_INT_MAX
from app.models import Interview, InterviewTurn, Job, Resume, StudentProfile, UsageEvent, User
from app.services import quota
from app.services.audio import AUDIO_UPLOAD_EXTENSIONS, AudioError, check_tools, media_root, resolve_media
from app.services.interview_retention import (
    InterviewBusyError, InterviewRetention, allocate_interview_id, media_reader, unlink_media, visible_interview,
)
from app.services.usage import log_event
from app.templating import flash, render

router = APIRouter()
MAX_UPLOAD = 20 * 1024 * 1024
MAX_RETRIES = 3
RETRY_TARGETS = {"setup_failed": "preparing", "report_failed": "report_pending"}
REPLACEMENT_STATES = ("failed", "invalid_audio")
RETRY_EXHAUSTED = f"已达到 {MAX_RETRIES} 次重试上限。"


def readiness():
    return {"llm": all(value.strip() for value in (settings.deepseek_api_key, settings.deepseek_base_url, settings.llm_model)),
            "speech": all(value.strip() for value in (settings.siliconflow_api_key, settings.speech_base_url,
                                                      settings.asr_model, settings.tts_model, settings.tts_voice)),
            "media": check_tools()}


def worker_ready(request):
    worker = getattr(request.app.state, "interview_worker", None)
    return settings.interview_worker_enabled and worker is not None and worker.is_running()


def retries_available(db, interview_id, turn_id=None, target=None):
    event_type = UsageEvent.event_type
    payload = UsageEvent.payload_json
    events = select(func.count()).select_from(UsageEvent).where(payload["interview_id"].as_integer() == interview_id)
    if turn_id is None:
        attempts = db.scalar(events.where(event_type == "interview_retry", payload["status"].as_string() == target))
    else:
        retries, uploads, replacements = db.execute(select(
            func.count().filter(event_type == "interview_answer_retry"),
            func.count().filter(event_type == "interview_answer_submit"),
            func.count().filter(event_type == "interview_answer_submit", payload["replacement"].as_boolean()),
        ).where(
            event_type.in_(("interview_answer_retry", "interview_answer_submit")),
            payload["interview_id"].as_integer() == interview_id, payload["turn_id"].as_integer() == turn_id,
        )).one()
        # Earlier versions recorded all uploads with the same event type.
        attempts = retries + max(uploads - 1, replacements)
    return attempts < MAX_RETRIES


def reserve_retry(db, item, turn_id=None, target=None):
    if not retries_available(db, item.id, turn_id=turn_id, target=target):
        raise HTTPException(409, RETRY_EXHAUSTED)
    quota.reserve_interview_retry(db, item.student_id)


def owned(db, iid, user):
    item = db.scalar(select(Interview).where(Interview.id == iid, Interview.student_id == user.id, visible_interview()))
    if item is None:
        raise HTTPException(404, "面试不存在")
    return item


def owned_turn(db, iid, tid, user):
    item = owned(db, iid, user)
    turn = db.scalar(select(InterviewTurn).where(InterviewTurn.id == tid, InterviewTurn.interview_id == iid))
    if turn is None:
        raise HTTPException(404, "题目不存在")
    return item, turn


def current_turn(db, item, turn):
    last = db.scalar(select(func.max(InterviewTurn.seq)).where(InterviewTurn.interview_id == item.id))
    if item.status != "in_progress" or turn.seq != last:
        raise HTTPException(409, "此题不再接受回答")


def list_page(request, db, user, selected_job=None, error=None, status_code=200):
    interviews = db.scalars(select(Interview).where(
        Interview.student_id == user.id, visible_interview(),
    ).order_by(Interview.started_at.desc())).all()
    delete_token = request.session.get("interview_delete_token")
    if interviews and not delete_token:
        delete_token = token_urlsafe(32)
        request.session["interview_delete_token"] = delete_token
    return render(request, "interviews/list.html", {
        "interviews": interviews, "delete_token": delete_token,
        "retention_days": settings.interview_retention_days,
        "jobs": db.scalars(select(Job).where(Job.status == "open").options(selectinload(Job.company)).order_by(Job.created_at.desc())).all(),
        "resumes": db.scalars(select(Resume).where(Resume.student_id == user.id).order_by(Resume.updated_at.desc())).all(),
        "selected_job": selected_job, "error": error, "readiness": {**readiness(), "worker": worker_ready(request)},
        "question_count": settings.interview_question_count,
        "quota_remaining": quota.remaining(db, user.id, quota.INTERVIEW),
    }, status_code=status_code)


@router.get("/interviews")
def interview_list(request: Request, job_id: int | None = Query(None, ge=1, le=SQLITE_INT_MAX), user: User = Depends(require_student), db: Session = Depends(get_db)):
    profile = db.get(StudentProfile, user.id)
    return list_page(request, db, user, job_id or (profile.target_job_id if profile else None))


@router.post("/interviews")
def create_interview(request: Request, job_id: int = Form(..., ge=1, le=SQLITE_INT_MAX), round: str = Form("tech"), resume_id: str = Form(""),
                     user: User = Depends(require_student), db: Session = Depends(get_db)):
    if round not in ("tech", "hr"):
        raise HTTPException(422, "轮次必须为技术面或HR面")
    job = db.scalar(select(Job).where(Job.id == job_id, Job.status == "open").options(selectinload(Job.skills)))
    if job is None:
        raise HTTPException(404, "岗位不存在或已关闭")
    resume = None
    if resume_id:
        if not re.fullmatch(r"[0-9]{1,19}", resume_id) or not 1 <= int(resume_id) <= SQLITE_INT_MAX:
            raise HTTPException(422, "简历编号无效")
        resume = db.scalar(select(Resume).where(Resume.id == int(resume_id), Resume.student_id == user.id))
        if resume is None:
            raise HTTPException(404, "简历不存在")
    profile = db.get(StudentProfile, user.id)
    if profile is None:
        return list_page(request, db, user, job.id, "请先完善个人资料。", 422)
    if not all(readiness().values()):
        return list_page(request, db, user, job.id, "语音面试配置未齐全，请配置 DeepSeek、SiliconFlow 及 ffmpeg/ffprobe 后重试。", 503)
    if not worker_ready(request):
        message = "语音面试后台暂未运行，请稍后重试。" if settings.interview_worker_enabled else "语音面试后台已停用，请联系管理员。"
        return list_page(request, db, user, job.id, message, 503)
    # Keep only interview-relevant fields; contact details are not needed by the AI.
    profile_data = {"summary": profile.summary, "education": profile.education_json, "skills": profile.skills_json,
                    "projects": profile.projects_json, "internships": profile.internships_json, "awards": profile.awards_json}
    resume_data = {key: value for key, value in resume.content_json.items() if key not in ("phone", "email", "name")} if resume else None
    context = {
        "job": {"title": job.title, "description": job.description[:4000], "requirements": job.requirements[:4000],
                "skills": [{"name": s.name, "importance": s.importance, "required_level": s.required_level} for s in job.skills]},
        "profile": profile_data, "resume": resume_data, "resume_id": resume.id if resume else None,
        "resume_version": resume.version if resume else None, "question_count": settings.interview_question_count,
    }
    quota.begin_admission(db)
    try:
        quota.reserve(db, user.id, quota.INTERVIEW)
    except HTTPException as exc:
        db.rollback()
        response = list_page(request, db, user, job_id, exc.detail, exc.status_code)
        response.headers.update(exc.headers)
        return response
    item = Interview(id=allocate_interview_id(db), student_id=user.id, job_id=job.id,
                     round=round, status="preparing", context_json=context)
    db.add(item); db.flush()
    log_event(db, "interview_start", user_id=user.id, request=request, payload={"interview_id": item.id, "job_id": job.id, "round": round})
    db.commit()
    return RedirectResponse(f"/interviews/{item.id}", status_code=303)


@router.post("/interviews/{interview_id}/delete")
def delete_interview(request: Request, interview_id: DatabaseId, delete_token: str = Form(""),
                     user: User = Depends(require_student), db: Session = Depends(get_db)):
    expected = request.session.get("interview_delete_token")
    if not expected or not compare_digest(delete_token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(403, "删除请求已失效，请刷新面试列表后重试。")
    try:
        InterviewRetention().delete_owned(interview_id, user.id)
    except LookupError:
        raise HTTPException(404, "面试不存在") from None
    except InterviewBusyError:
        return list_page(request, db, user, error="这场面试正在处理，请稍后再删除。", status_code=409)
    flash(request, "已删除面试记录。", "success")
    return RedirectResponse("/interviews", status_code=303)


@router.get("/interviews/{interview_id}")
def interview_room(request: Request, interview_id: DatabaseId, user: User = Depends(require_student), db: Session = Depends(get_db)):
    return render(request, "interviews/room.html", {
        "interview": owned(db, interview_id, user), "audio_upload_extensions": AUDIO_UPLOAD_EXTENSIONS,
    })


@router.get("/interviews/{interview_id}/status")
def interview_status(interview_id: DatabaseId, user: User = Depends(require_student), db: Session = Depends(get_db)):
    item = owned(db, interview_id, user)
    turns = db.scalars(select(InterviewTurn).where(InterviewTurn.interview_id == item.id).order_by(InterviewTurn.seq)).all()
    data = []
    for turn in turns:
        base = f"/interviews/{item.id}/turns/{turn.id}"
        failed = turn.status in REPLACEMENT_STATES
        available = not failed or retries_available(db, item.id, turn_id=turn.id)
        active = item.status == "in_progress" and turn is turns[-1]
        data.append({"id": turn.id, "seq": turn.seq, "question": turn.question, "status": turn.status,
                     "transcript": turn.answer_transcript or "", "feedback": turn.ai_feedback or "", "scores": turn.score_json,
                     "can_retry": active and turn.status == "failed" and available and bool(turn.answer_audio_path),
                     "can_upload": active and (turn.status == "waiting" or (failed and available)),
                     "error": turn.error_message if available else RETRY_EXHAUSTED,
                     "question_audio_url": base + "/question-audio" if turn.question_audio_path else None,
                     "answer_audio_url": base + "/answer-audio" if turn.answer_audio_path else None})
    target = RETRY_TARGETS.get(item.status)
    can_retry = target is not None and retries_available(db, item.id, target=target)
    return JSONResponse({"id": item.id, "status": item.status, "round": item.round,
                         "question_count": item.context_json.get("question_count", settings.interview_question_count), "turns": data,
                         "can_retry": can_retry,
                         "error": RETRY_EXHAUSTED if target and not can_retry else (item.report_json or {}).get("error"),
                         "report_url": f"/interviews/{item.id}/report" if item.status == "completed" else None},
                        headers={"Cache-Control": "no-store"})


@router.post("/interviews/{interview_id}/turns/{turn_id}/answer")
async def upload_answer(request: Request, interview_id: DatabaseId, turn_id: DatabaseId, file: UploadFile = File(...),
                        user: User = Depends(require_student), db: Session = Depends(get_db)):
    item, turn = owned_turn(db, interview_id, turn_id, user)
    current_turn(db, item, turn)
    allowed_states = ("waiting", *REPLACEMENT_STATES)
    if turn.status not in allowed_states:
        raise HTTPException(409, "回答已提交或正在处理，请勿重复提交")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in AUDIO_UPLOAD_EXTENSIONS:
        await file.close()
        raise HTTPException(415, f"不支持的音频格式，请上传 {', '.join(AUDIO_UPLOAD_EXTENSIONS)} 文件")
    name = uuid4().hex + suffix
    destination = media_root() / name
    temp = destination.with_suffix(destination.suffix + ".part")
    old_path = None
    accepted = False
    try:
        size = 0
        with temp.open("xb") as handle:
            while chunk := await file.read(64 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "音频大小不能超过20MB")
                handle.write(chunk)
        if size == 0:
            raise HTTPException(422, "录音为空，请重新录制或选择文件")
        quota.begin_admission(db)
        # The previous answer may have failed while this upload was streaming.
        db.expire_all()
        item, turn = owned_turn(db, interview_id, turn_id, user)
        current_turn(db, item, turn)
        if turn.status not in allowed_states:
            raise HTTPException(409, "回答已由另一页面提交")
        replacement = turn.status in REPLACEMENT_STATES
        if replacement:
            reserve_retry(db, item, turn_id=turn.id)
        old_path = turn.answer_audio_path
        temp.replace(destination)
        result = db.execute(update(InterviewTurn).where(InterviewTurn.id == turn.id, InterviewTurn.status.in_(allowed_states))
                            .values(answer_audio_path=name, status="queued", answer_transcript=None, ai_feedback=None, score_json=None, error_message=None),
                            execution_options={"synchronize_session": False})
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "回答已由另一页面提交")
        log_event(db, "interview_answer_submit", user_id=user.id, request=request,
                  payload={"interview_id": item.id, "turn_id": turn.id, "replacement": replacement})
        db.commit(); accepted = True
    finally:
        if not accepted:
            db.rollback()
        await file.close()
        temp.unlink(missing_ok=True)
        if not accepted:
            destination.unlink(missing_ok=True)
    if old_path and old_path != name:
        # A playback already in progress can finish before orphan cleanup removes the previous upload.
        unlink_media(old_path)
    return JSONResponse({"turn_id": turn.id, "status": "queued"}, status_code=202)


@router.post("/interviews/{interview_id}/turns/{turn_id}/retry")
def retry_turn(request: Request, interview_id: DatabaseId, turn_id: DatabaseId, user: User = Depends(require_student), db: Session = Depends(get_db)):
    quota.begin_admission(db)
    item, turn = owned_turn(db, interview_id, turn_id, user)
    current_turn(db, item, turn)
    if turn.status == "invalid_audio":
        raise HTTPException(409, "此录音无法继续处理，请重新上传。")
    if turn.status != "failed":
        raise HTTPException(409, "此题不处于失败状态")
    try:
        if not turn.answer_audio_path or not resolve_media(turn.answer_audio_path).is_file():
            raise ValueError("missing")
    except (AudioError, ValueError):
        raise HTTPException(409, "回答文件缺失，请重新上传")
    reserve_retry(db, item, turn_id=turn.id)
    result = db.execute(update(InterviewTurn).where(InterviewTurn.id == turn.id, InterviewTurn.status == "failed")
                        .values(status="queued", error_message=None), execution_options={"synchronize_session": False})
    if result.rowcount != 1:
        raise HTTPException(409, "此题不处于失败状态")
    log_event(db, "interview_answer_retry", user_id=user.id, request=request, payload={"interview_id": item.id, "turn_id": turn.id})
    db.commit()
    return JSONResponse({"turn_id": turn.id, "status": "queued"}, status_code=202)


@router.post("/interviews/{interview_id}/retry")
def retry_interview(request: Request, interview_id: DatabaseId, user: User = Depends(require_student), db: Session = Depends(get_db)):
    quota.begin_admission(db)
    item = owned(db, interview_id, user)
    target = RETRY_TARGETS.get(item.status)
    if target is None:
        raise HTTPException(409, "面试不处于可重试状态")
    reserve_retry(db, item, target=target)
    result = db.execute(update(Interview).where(Interview.id == item.id, Interview.status == item.status)
                        .values(status=target, report_json=None), execution_options={"synchronize_session": False})
    if result.rowcount != 1:
        raise HTTPException(409, "重试已由另一页面提交")
    log_event(db, "interview_retry", user_id=user.id, request=request, payload={"interview_id": item.id, "status": target})
    db.commit()
    return JSONResponse({"status": target}, status_code=202)


class PrivateAudioResponse(FileResponse):
    async def __call__(self, scope, receive, send):
        with media_reader(Path(self.path)) as available:
            if not available:
                missing = JSONResponse({"detail": "音频不存在"}, status_code=404,
                                       headers={"Cache-Control": "no-store"})
                await missing(scope, receive, send)
                return
            await super().__call__(scope, receive, send)


def audio_response(db, iid, tid, user, field):
    _, turn = owned_turn(db, iid, tid, user)
    relative = getattr(turn, field)
    try:
        path = resolve_media(relative) if relative else None
        if path is None or not path.is_file():
            raise ValueError("missing")
    except (AudioError, ValueError):
        raise HTTPException(404, "音频不存在")
    return PrivateAudioResponse(path, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/interviews/{interview_id}/turns/{turn_id}/question-audio")
def question_audio(interview_id: DatabaseId, turn_id: DatabaseId, user: User = Depends(require_student), db: Session = Depends(get_db)):
    return audio_response(db, interview_id, turn_id, user, "question_audio_path")


@router.get("/interviews/{interview_id}/turns/{turn_id}/answer-audio")
def answer_audio(interview_id: DatabaseId, turn_id: DatabaseId, user: User = Depends(require_student), db: Session = Depends(get_db)):
    return audio_response(db, interview_id, turn_id, user, "answer_audio_path")


@router.get("/interviews/{interview_id}/report")
def interview_report(request: Request, interview_id: DatabaseId, user: User = Depends(require_student), db: Session = Depends(get_db)):
    item = owned(db, interview_id, user)
    if item.status != "completed" or not item.report_json:
        raise HTTPException(409, "面试尚未完成，报告暂不可用")
    turns = db.scalars(select(InterviewTurn).where(InterviewTurn.interview_id == item.id).order_by(InterviewTurn.seq)).all()
    return render(request, "interviews/report.html", {"interview": item, "turns": turns, "report": item.report_json})
