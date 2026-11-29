from secrets import compare_digest
from urllib.request import getproxies, proxy_bypass

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db

router = APIRouter()


@router.get("/healthz")
def healthz(request: Request, response: Response, db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    result = {"status": "ok", "db": "ok", "interview_worker": "disabled"}
    if settings.interview_worker_enabled:
        worker = getattr(request.app.state, "interview_worker", None)
        if worker is not None and worker.is_running():
            result["interview_worker"] = "running"
        else:
            response.status_code = 503
            result.update(status="degraded", interview_worker="unavailable")
    return result


@router.get("/healthz/local-ai")
def local_ai_health(
    request: Request,
    db: Session = Depends(get_db),
    token: str | None = Header(default=None, alias="X-Local-AI-Health-Token"),
):
    expected = settings.local_ai_health_token
    if not expected or not expected.strip() or not token or not compare_digest(expected.encode(), token.encode()):
        raise HTTPException(status_code=404)
    worker = getattr(request.app.state, "interview_worker", None)
    proxies = getproxies()
    if (
        ((proxies.get("http") or proxies.get("all")) and not proxy_bypass("127.0.0.1"))
        or settings.deepseek_base_url != "http://127.0.0.1:11434/v1"
        or settings.speech_base_url != "http://127.0.0.1:8766/v1"
        or not settings.deepseek_api_key
        or not settings.siliconflow_api_key
        or worker is None
        or not worker.is_running()
        or getattr(request.app.state, "resume_export_worker", None) is None
    ):
        raise HTTPException(status_code=503, detail="Local AI configuration or workers are not ready")
    db.execute(text("SELECT 1"))
    return {
        "status": "ok", "service": "task1-local-ai",
        "llm_model": settings.llm_model, "asr_model": settings.asr_model,
        "tts_model": settings.tts_model, "tts_voice": settings.tts_voice,
        "llm_structured_output": settings.llm_structured_output,
    }
