from contextlib import asynccontextmanager
import asyncio
from pathlib import Path

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.db import init_db
from app.models import EXPORT_QUEUE_INDEXES
from app.request_body_limit import MIB, RequestBodyLimitMiddleware
from app.routers import auth, dashboard, health, home, jobs, profile, resume, interview, teacher, resume_export
from app.services.interview_worker import InterviewWorker
from app.services.resume_export_worker import ResumeExportWorker


def check_legacy_schema(inspector):
    tables = set(inspector.get_table_names())

    def missing_columns(table, required):
        return table in tables and not required.issubset(
            {column["name"] for column in inspector.get_columns(table)}
        )

    if (missing_columns("interviews", {"context_json"})
            or missing_columns("interview_turns", {"answer_audio_path"})):
        raise RuntimeError("请先停服务并执行 python -m scripts.migrate_p3，再启动单进程服务。")
    if missing_columns("student_profiles", {"phone", "email", "share_contacts", "contact_revision"}):
        raise RuntimeError("请先停服务并执行 python -m scripts.migrate_p4，再启动单进程服务。")

    existing_export_indexes = [index for index in EXPORT_QUEUE_INDEXES if index.table.name in tables]
    export_tables = {index.table.name for index in existing_export_indexes}
    indexes = {entry["name"] for table in export_tables for entry in inspector.get_indexes(table)}
    if (missing_columns("resume_export_tasks", {"cleanup_after"})
            or (export_tables and "resume_export_lease" not in tables)
            or any(index.name not in indexes for index in existing_export_indexes)):
        raise RuntimeError("请先停服务并执行 python -m scripts.migrate_p5，再启动单进程服务。")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from sqlalchemy import inspect
    from app.db import engine

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # Check existing tables before creating anything in a legacy database.
    check_legacy_schema(inspect(engine))
    init_db()
    worker = InterviewWorker() if settings.interview_worker_enabled else None
    export_worker = ResumeExportWorker() if settings.resume_export_worker_enabled else None
    app.state.interview_worker = worker
    app.state.resume_export_worker = export_worker
    started = []
    try:
        for consumer in (worker, export_worker):
            if consumer:
                consumer.start()
                started.append(consumer)
        yield
    finally:
        await asyncio.gather(*(asyncio.to_thread(consumer.stop) for consumer in started))


def create_app() -> FastAPI:
    secret = settings.session_secret
    if secret is None or secret.strip() in {
        "dev-only-change-me", "change-me-to-a-long-random-string"
    } or len(secret.strip()) < 32:
        raise RuntimeError("SESSION_SECRET 必须设置为至少 32 字符的随机值，不能使用示例值。")
    production = settings.app_env.strip().lower() == "production"
    app = FastAPI(
        title=settings.app_name,
        lifespan=lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        same_site="lax",
        https_only=settings.session_cookie_secure,
        max_age=7 * 24 * 3600,
    )
    app.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
        name="static",
    )
    app.include_router(health.router)
    app.include_router(home.router)
    app.include_router(auth.router)
    app.include_router(dashboard.router)
    app.include_router(jobs.router)
    app.include_router(profile.router)
    app.include_router(resume.router)
    app.include_router(interview.router)
    app.include_router(teacher.router)
    app.include_router(resume_export.router)
    upload_route = next(
        route for route in app.routes
        if isinstance(route, APIRoute) and route.endpoint is interview.upload_answer
    )
    app.add_middleware(
        RequestBodyLimitMiddleware,
        upload_route=upload_route,
        upload_limit=interview.MAX_UPLOAD + MIB,
    )
    return app


app = create_app()
