from datetime import date
import re
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.auth import require_student
from app.db import get_db
from app.models import Job, JobSkill, StudentProfile, User
from app.services.document_text import UNSAFE_TEXT_MESSAGE, clean_document_text, contains_unsafe_text
from app.services.profile_text import (
    format_awards,
    format_blocks,
    format_education,
    parse_awards,
    parse_blocks,
    parse_education,
    parse_skills,
    parse_skill_rows,
    skill_form_rows,
)
from app.services.usage import log_event
from app.templating import render

router = APIRouter()
MAX_SKILL_ROWS = 30
MAX_JOB_ID = 2**63 - 1
CONTACT_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def profile_context(db, profile):
    return {
        "profile": profile,
        "education_text": format_education(profile.education_json),
        "projects_text": format_blocks(profile.projects_json, ["name", "role", "period"]),
        "internships_text": format_blocks(profile.internships_json, ["company", "role", "period"]),
        "awards_text": format_awards(profile.awards_json),
        "skill_rows": profile.skills_json or [],
        "max_skill_rows": MAX_SKILL_ROWS,
        "skill_suggestions": db.scalars(
            select(JobSkill.name).join(Job).where(Job.status == "open")
            .distinct().order_by(JobSkill.name).limit(200)
        ).all(),
        "jobs": db.scalars(select(Job).options(selectinload(Job.company)).where(Job.status == "open").order_by(Job.created_at.desc())).all(),
    }


@router.get("/profile")
def profile_page(
    request: Request,
    user: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    profile = db.get(StudentProfile, user.id)
    if profile is None:
        profile = StudentProfile(user_id=user.id)
        db.add(profile)
        db.commit()
        db.refresh(profile)

    context = profile_context(db, profile)
    context["profile_saved"] = request.session.pop("profile_saved", False)
    return render(request, "profile/edit.html", context)


@router.post("/profile")
def save_profile(
    request: Request,
    summary: str = Form(""),
    education_text: str = Form(""),
    projects_text: str = Form(""),
    internships_text: str = Form(""),
    awards_text: str = Form(""),
    skills_text: str = Form(""),
    skills_form: str = Form(""),
    skill_names: list[str] = Form([], alias="skill_name[]"),
    skill_levels: list[str] = Form([], alias="skill_level[]"),
    skill_evidence: list[str] = Form([], alias="skill_evidence[]"),
    availability_from: str = Form(""),
    availability_note: str = Form(""),
    target_job_id: str = Form(""),
    phone: str = Form(""),
    email: str = Form(""),
    share_contacts: bool = Form(False),
    contact_revision: str = Form(""),
    user: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    phone_value, email_value = phone, email
    phone, email = phone.strip(), email.strip()
    availability_from = availability_from.strip()
    target_job_id = target_job_id.strip()
    errors: dict[str, str] = {}

    text_fields = {
        "summary": summary, "education_text": education_text, "projects_text": projects_text,
        "internships_text": internships_text, "awards_text": awards_text,
        "availability_note": availability_note,
    }
    for field, value in text_fields.items():
        if contains_unsafe_text(value):
            errors[field] = UNSAFE_TEXT_MESSAGE
            text_fields[field] = clean_document_text(value)

    structured_skills = bool(skills_form or skill_names or skill_levels or skill_evidence)
    if structured_skills:
        lengths = {len(skill_names), len(skill_levels), len(skill_evidence)}
        row_count = max(lengths)
        draft_limit = row_count
        if row_count > MAX_SKILL_ROWS:
            errors["skills"] = f"最多保存 {MAX_SKILL_ROWS} 项技能，请删除多余的行。"
            # Leave all rows rendered by the editor, including larger legacy profiles,
            # while bounding drafts from requests that inject extra rows.
            saved_profile = db.get(StudentProfile, user.id)
            saved_count = len(saved_profile.skills_json or []) if saved_profile else 0
            draft_limit = max(MAX_SKILL_ROWS + 1, saved_count)
            if row_count > draft_limit:
                errors["skills"] += f"本次提交超过可编辑行数，页面显示前 {draft_limit} 行。"
        elif len(lengths) != 1:
            errors["skills"] = "技能字段不完整，请检查后再保存。"
        skill_rows = skill_form_rows(
            skill_names[:draft_limit], skill_levels[:draft_limit], skill_evidence[:draft_limit],
        )
        if "skills" not in errors and any(
            not row["name"].strip() and row["evidence"].strip() for row in skill_rows
        ):
            errors["skills"] = "填写证据后，请补充对应的技能名称。"
    else:
        skill_rows = parse_skills(skills_text[:4000])
        if len(skill_rows) > MAX_SKILL_ROWS:
            errors["skills"] = f"最多保存 {MAX_SKILL_ROWS} 项技能，请删除多余的行。"

    skill_input = [skill_names, skill_evidence] if structured_skills else skills_text
    if contains_unsafe_text(skill_input):
        errors.setdefault("skills", UNSAFE_TEXT_MESSAGE)
        skill_rows = [
            dict(row, name=clean_document_text(row["name"]), evidence=clean_document_text(row["evidence"]))
            for row in skill_rows
        ]

    def render_draft(field_errors: dict[str, str], status_code: int = 422):
        draft = SimpleNamespace(
            summary=text_fields["summary"], phone=clean_document_text(phone_value), email=clean_document_text(email_value),
            share_contacts=share_contacts, contact_revision=contact_revision,
            availability_from=availability_from, availability_note=text_fields["availability_note"],
            target_job_id=selected_job_id, education_json=[], projects_json=[],
            internships_json=[], awards_json=[], skills_json=skill_rows,
        )
        context = profile_context(db, draft)
        context.update(
            errors=field_errors, invalid_target_job_id=target_job_id if "target_job_id" in field_errors else "",
            education_text=text_fields["education_text"], projects_text=text_fields["projects_text"],
            internships_text=text_fields["internships_text"], awards_text=text_fields["awards_text"],
        )
        return render(request, "profile/edit.html", context, status_code=status_code)

    if len(phone) > 40 or CONTACT_CONTROL.search(phone_value) or contains_unsafe_text(phone_value):
        errors["phone"] = "电话最多 40 个字符，且不能包含控制字符。"
    elif phone and (not re.fullmatch(r"\+?[0-9 ()-]+", phone) or not re.search(r"[0-9]", phone)):
        errors["phone"] = "请输入含数字的电话号码，可使用区号、空格、括号和短横线。"

    if len(email) > 120 or CONTACT_CONTROL.search(email_value) or contains_unsafe_text(email_value):
        errors["email"] = "邮箱最多 120 个字符，且不能包含控制字符。"
    elif email and not re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", email):
        errors["email"] = "邮箱格式不正确，请检查 @ 和域名。"

    if availability_from:
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", availability_from):
                raise ValueError
            date.fromisoformat(availability_from)
        except ValueError:
            errors["availability_from"] = "请输入有效的可到岗日期（YYYY-MM-DD）。"

    selected_job_id = None
    if target_job_id:
        if re.fullmatch(r"[0-9]{1,19}", target_job_id) and 0 < int(target_job_id) <= MAX_JOB_ID:
            selected_job_id = db.scalar(
                select(Job.id).where(Job.id == int(target_job_id), Job.status == "open")
            )
        if selected_job_id is None:
            errors["target_job_id"] = "请选择仍在招聘的岗位，或选择暂不选择。"

    expected_revision = None
    if contact_revision:
        if re.fullmatch(r"[0-9]{1,19}", contact_revision) and int(contact_revision) <= MAX_JOB_ID:
            expected_revision = int(contact_revision)
        else:
            errors["share_contacts"] = "联系方式授权版本无效，请重新打开资料页核对。"

    if errors:
        return render_draft(errors)
    profile = db.get(StudentProfile, user.id)
    if profile is None:
        profile = StudentProfile(user_id=user.id)
        db.add(profile)
        db.flush()

    contact_changed = (profile.phone, profile.email, profile.share_contacts) != (phone, email, share_contacts)
    if expected_revision is None and contact_changed:
        return render_draft({"share_contacts": "修改联系方式或授权前，请重新打开资料页获取最新版本。"}, 409)
    if expected_revision is None:
        expected_revision = profile.contact_revision
    if expected_revision != profile.contact_revision:
        return render_draft({"share_contacts": "联系方式或授权已在其他页面修改，请重新打开资料页核对后再保存。"}, 409)
    permission_changed = profile.share_contacts != share_contacts
    # Even unchanged contact fields participate in CAS so stale saves cannot undo a revoke.
    changed = db.execute(update(StudentProfile).where(StudentProfile.user_id == user.id, StudentProfile.contact_revision == expected_revision)
                         .values(phone=phone, email=email, share_contacts=share_contacts,
                                 contact_revision=StudentProfile.contact_revision + int(contact_changed)),
                         execution_options={"synchronize_session": False})
    if changed.rowcount != 1:
        db.rollback()
        return render_draft({"share_contacts": "联系方式或授权刚刚发生变化，请重新打开资料页核对后再保存。"}, 409)
    if permission_changed:
        log_event(db, "contact_permission_change", user_id=user.id, request=request, payload={"allowed": share_contacts})

    profile.summary = summary.strip()[:500]
    profile.education_json = parse_education(education_text[:4000])
    profile.projects_json = parse_blocks(
        projects_text[:8000], ["name", "role", "period"]
    )
    profile.internships_json = parse_blocks(
        internships_text[:8000], ["company", "role", "period"]
    )
    profile.awards_json = parse_awards(awards_text[:4000])
    profile.skills_json = parse_skill_rows(skill_rows)
    profile.availability_from = availability_from.strip()[:20] or None
    profile.availability_note = availability_note.strip()[:200] or None

    profile.target_job_id = selected_job_id

    log_event(
        db,
        "profile_save",
        user_id=user.id,
        request=request,
        payload={"skill_count": len(profile.skills_json)},
    )
    db.commit()
    request.session["profile_saved"] = True
    return RedirectResponse("/profile", status_code=303)
