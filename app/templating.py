from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.db import SessionLocal
from app.models import User

templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent / "templates")
)

ROLE_LABELS = {"student": "学生", "teacher": "教师", "alumni": "校友"}


def flash(request: Request, message: str, category: str = "info") -> None:
    request.session.setdefault("_flashes", []).append(
        {"message": message, "category": category}
    )


def render(
    request: Request,
    template_name: str,
    context: dict | None = None,
    status_code: int = 200,
):
    user = None
    session = request.session
    has_session_data = bool(session)
    user_id = session.get("user_id")
    if user_id:
        with SessionLocal() as db:
            user = db.get(User, user_id)

    ctx = {
        "user": user,
        "role_label": ROLE_LABELS.get(user.role, user.role) if user else "",
        "flashes": session.pop("_flashes", []),
    }
    if context:
        ctx.update(context)
    response = templates.TemplateResponse(
        request, template_name, ctx, status_code=status_code
    )
    vary_fields = {
        field.strip().lower()
        for value in response.headers.getlist("vary")
        for field in value.split(",")
    }
    if "*" not in vary_fields and "cookie" not in vary_fields:
        response.headers.append("Vary", "Cookie")
    if has_session_data:
        response.headers["Cache-Control"] = "no-store"
    return response
