import logging
from json import JSONDecodeError
from typing import Annotated
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session, selectinload

from app.auth import get_current_user, require_user
from app.db import get_db
from app.http_params import DatabaseId, SQLITE_INT_MAX
from app.models import Company, Job, JobSkill, StudentProfile, User
from app.services import quota
from app.services.job_skills import extract_job_skills
from app.services.matching import compute_match
from app.services.llm import LLMClient, LLMError, get_llm_client
from app.services.usage import log_event
from app.templating import flash, render

router = APIRouter(prefix="/jobs")
logger = logging.getLogger(__name__)


def get_job_or_404(db: Session, job_id: int) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="岗位不存在")
    return job


def can_edit_job(user: User, job: Job) -> bool:
    return user.role == "teacher" or job.created_by == user.id


def require_editor(user: User, job: Job) -> None:
    if not can_edit_job(user, job):
        raise HTTPException(status_code=403, detail="无权编辑该岗位")


def can_edit_company(user: User, company: Company) -> bool:
    return user.role == "teacher" or company.created_by == user.id


@router.get("")
def list_jobs(
    request: Request,
    user: User | None = Depends(get_current_user),
    db: Session = Depends(get_db),
    q: Annotated[str, Query(max_length=120)] = "",
    location: Annotated[str, Query(max_length=80)] = "",
    job_id: Annotated[int | None, Query(ge=1, le=SQLITE_INT_MAX)] = None,
):
    q = q.strip()
    locations = db.scalars(
        select(Job.location)
        .where(Job.status == "open", Job.location.is_not(None), Job.location != "")
        .distinct()
        .order_by(Job.location)
    ).all()
    query = (
        select(Job)
        .options(selectinload(Job.company))
        .where(Job.status == "open")
        .order_by(Job.created_at.desc(), Job.id.desc())
    )
    if q:
        query = query.join(Job.company).where(
            or_(Job.title.contains(q, autoescape=True), Company.name.contains(q, autoescape=True))
        )
    if location:
        query = query.where(Job.location == location)
    jobs = db.scalars(query).all()
    selected_job = next((job for job in jobs if job.id == job_id), jobs[0] if jobs else None)
    filters = {"q": q, "location": location}
    context = {
        "jobs": jobs,
        "locations": locations,
        **filters,
        "filter_query": urlencode({key: value for key, value in filters.items() if value}),
        "selected_job": selected_job,
    }
    if selected_job is not None:
        context.update(job_detail_context(db, user, selected_job))
    return render(request, "jobs/list.html", context)


@router.get("/new")
def new_job_page(
    request: Request,
    user: User = Depends(require_user),
):
    return render(request, "jobs/form.html", {"job": None})


@router.post("/new")
def create_job(
    request: Request,
    company_name: str = Form(...),
    industry: str = Form(""),
    size: str = Form(""),
    location: str = Form(""),
    title: str = Form(...),
    description: str = Form(""),
    requirements: str = Form(""),
    salary_range: str = Form(""),
    headcount: int = Form(1, ge=1, le=10000),
    deadline: str = Form(""),
    expected_start_date: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    company_name = company_name.strip()
    title = title.strip()
    company_name = company_name[:120]
    title = title[:120]
    industry = industry.strip()[:80]
    size = size.strip()[:40]
    location = location.strip()[:80]
    description = description.strip()[:20000]
    requirements = requirements.strip()[:20000]
    salary_range = salary_range.strip()[:60]
    deadline = deadline.strip()[:20]
    expected_start_date = expected_start_date.strip()[:20]
    if not company_name or not title:
        flash(request, "企业和岗位名称不能为空", "danger")
        return RedirectResponse("/jobs/new", status_code=303)

    company = db.scalar(select(Company).where(Company.name == company_name))
    if company is None:
        company = Company(
            name=company_name,
            industry=industry or None,
            size=size or None,
            location=location or None,
            created_by=user.id,
        )
        db.add(company)
        db.flush()

    job = Job(
        company_id=company.id,
        title=title,
        description=description,
        requirements=requirements,
        location=location or company.location,
        salary_range=salary_range or None,
        headcount=headcount,
        deadline=deadline or None,
        expected_start_date=expected_start_date or None,
        created_by=user.id,
    )
    db.add(job)
    db.flush()

    log_event(
        db,
        "job_create",
        user_id=user.id,
        request=request,
        payload={"job_id": job.id},
    )
    db.commit()

    flash(request, "岗位已发布", "success")
    return RedirectResponse(f"/jobs/{job.id}", status_code=303)


@router.get("/{job_id}")
def job_detail(
    job_id: DatabaseId,
    request: Request,
    user: User | None = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return detail_page(job_id, request, db, user)


def detail_page(job_id, request, db, user, error=None):
    job = get_job_or_404(db, job_id)
    response = render(
        request,
        "jobs/detail.html",
        {**job_detail_context(db, user, job), "quota_error": error.detail if error else None},
        status_code=error.status_code if error else 200,
    )
    if error:
        response.headers.update(error.headers)
    return response


def job_detail_context(db: Session, user: User | None, job: Job) -> dict:
    can_edit = bool(user and can_edit_job(user, job))

    match = None
    if user is not None and user.role == "student":
        profile = db.get(StudentProfile, user.id)
        if profile is not None:
            match = compute_match(profile.skills_json or [], job.skills)

    return {
        "job": job,
        "can_edit": can_edit,
        "match": match,
        "quota_remaining": quota.remaining(db, user.id, quota.JOB_SKILLS) if can_edit else None,
    }


@router.get("/{job_id}/edit")
def edit_job_page(
    job_id: DatabaseId,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    job = get_job_or_404(db, job_id)
    require_editor(user, job)
    return render(request, "jobs/form.html", {"job": job})


@router.post("/{job_id}/edit")
def update_job(
    job_id: DatabaseId,
    request: Request,
    company_name: str = Form(...),
    industry: str = Form(""),
    size: str = Form(""),
    location: str = Form(""),
    title: str = Form(...),
    description: str = Form(""),
    requirements: str = Form(""),
    salary_range: str = Form(""),
    headcount: int = Form(1, ge=1, le=10000),
    deadline: str = Form(""),
    expected_start_date: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    job = get_job_or_404(db, job_id)
    require_editor(user, job)

    company_name = company_name.strip()[:120]
    title = title.strip()[:120]
    industry = industry.strip()[:80]
    size = size.strip()[:40]
    location = location.strip()[:80]
    description = description.strip()[:20000]
    requirements = requirements.strip()[:20000]
    salary_range = salary_range.strip()[:60]
    deadline = deadline.strip()[:20]
    expected_start_date = expected_start_date.strip()[:20]
    if not company_name or not title:
        flash(request, "企业和岗位名称不能为空", "danger")
        return RedirectResponse(f"/jobs/{job.id}/edit", status_code=303)

    company = db.scalar(select(Company).where(Company.name == company_name))
    if company is None:
        company = Company(
            name=company_name,
            industry=industry or None,
            size=size or None,
            location=location or None,
            created_by=user.id,
        )
        db.add(company)
        db.flush()
    else:
        if can_edit_company(user, company):
            company.industry = industry or company.industry
            company.size = size or company.size
            company.location = location or company.location
        elif industry or size or location:
            flash(request, "企业信息由创建者维护，本次仅更新岗位", "warning")

    job.company_id = company.id
    job.title = title
    job.description = description
    job.requirements = requirements
    job.location = location or company.location
    job.salary_range = salary_range or None
    job.headcount = headcount
    job.deadline = deadline or None
    job.expected_start_date = expected_start_date or None

    log_event(
        db,
        "job_update",
        user_id=user.id,
        request=request,
        payload={"job_id": job.id},
    )
    db.commit()

    flash(request, "岗位已更新", "success")
    return RedirectResponse(f"/jobs/{job.id}", status_code=303)


def _form_value(form, key: str, index: int, default: str = "") -> str:
    values = form.getlist(key)
    if index < len(values):
        return str(values[index])
    return default


@router.post("/{job_id}/extract-skills")
def extract_skills(
    job_id: DatabaseId,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
    llm: LLMClient = Depends(get_llm_client),
):
    job = get_job_or_404(db, job_id)
    require_editor(user, job)

    provider_configured = bool(getattr(llm, "api_key", True))
    if provider_configured:
        try:
            quota.reserve_provider_call(db, user.id, quota.JOB_SKILLS)
        except HTTPException as exc:
            db.rollback()
            return detail_page(job_id, request, db, user, error=exc)
    try:
        result = extract_job_skills(job, llm)
    except LLMError as exc:
        reference = uuid4().hex
        cause = exc.__cause__
        provider_status = None
        if not provider_configured:
            category = "missing_configuration"
        elif isinstance(cause, httpx.HTTPStatusError):
            category = "provider_http"
            status_code = cause.response.status_code
            if type(status_code) is int and 100 <= status_code <= 599:
                provider_status = status_code
        elif isinstance(cause, httpx.TransportError):
            category = "provider_connection"
        elif isinstance(cause, (JSONDecodeError, ValidationError)):
            category = "invalid_response"
        else:
            category = "llm_error"
        logger.warning(
            "Job skill extraction failed reference=%s category=%s provider_status=%s",
            reference, category, provider_status,
        )
        flash(request, f"暂时无法提取技能，请稍后重试。参考编号：{reference}", "danger")
        return RedirectResponse(f"/jobs/{job.id}", status_code=303)

    if not result.skills:
        flash(request, "未提取到技能，已保留原有技能", "warning")
        return RedirectResponse(f"/jobs/{job.id}/skills", status_code=303)

    db.execute(delete(JobSkill).where(JobSkill.job_id == job.id))
    for index, skill in enumerate(result.skills):
        db.add(
            JobSkill(
                job_id=job.id,
                name=skill.name,
                category=skill.category,
                importance=skill.importance,
                required_level=skill.required_level,
                sort_order=index,
            )
        )

    log_event(
        db,
        "job_skill_extract",
        user_id=user.id,
        request=request,
        payload={"job_id": job.id, "skill_count": len(result.skills)},
    )
    db.commit()
    flash(request, f"已提取 {len(result.skills)} 项技能，请检查后保存", "success")
    return RedirectResponse(f"/jobs/{job.id}/skills", status_code=303)


@router.get("/{job_id}/skills")
def edit_skills_page(
    job_id: DatabaseId,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    job = get_job_or_404(db, job_id)
    require_editor(user, job)
    return render(request, "jobs/skills.html", {"job": job})


@router.post("/{job_id}/skills")
async def update_skills(
    job_id: DatabaseId,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    job = get_job_or_404(db, job_id)
    require_editor(user, job)

    form = await request.form()
    names = form.getlist("skill_name")[:30]

    db.execute(delete(JobSkill).where(JobSkill.job_id == job.id))

    created = 0
    for index, raw_name in enumerate(names):
        name = str(raw_name).strip()
        if not name:
            continue
        raw_level = _form_value(form, "skill_level", index, "3")
        try:
            level = max(1, min(5, int(raw_level)))
        except ValueError:
            level = 3
        importance = _form_value(form, "skill_importance", index, "nice")
        if importance not in {"must", "nice"}:
            importance = "nice"
        category = _form_value(
            form, "skill_category", index, "通用"
        ).strip() or "通用"
        db.add(
            JobSkill(
                job_id=job.id,
                name=name,
                category=category,
                importance=importance,
                required_level=level,
                sort_order=index,
            )
        )
        created += 1

    log_event(
        db,
        "job_skills_update",
        user_id=user.id,
        request=request,
        payload={"job_id": job.id, "skill_count": created},
    )
    db.commit()
    flash(request, f"已保存 {created} 项技能", "success")
    return RedirectResponse(f"/jobs/{job.id}", status_code=303)
