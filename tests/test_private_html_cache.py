import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Interview, Resume, User
from app.templating import templates
from tests.helpers import login, make_student, make_teacher


def vary_fields(response):
    return {field.strip().lower() for field in response.headers.get("vary", "").split(",")}


@pytest.fixture
def student_pages(client):
    assert make_student(client).status_code == 303
    with SessionLocal() as db:
        student_id = db.scalar(select(User.id).where(User.username == "stu1"))
        resume = Resume(student_id=student_id, title="岗位简历", content_json={"name": "张同学"})
        interview = Interview(
            student_id=student_id,
            status="completed",
            report_json={"total_score": 85, "scores": {}, "strengths": ["表达清晰"]},
        )
        db.add_all([resume, interview])
        db.commit()
        return {
            "profile": ("/profile", "张三"),
            "resume edit": (f"/resumes/{resume.id}/edit", "岗位简历"),
            "resume print": (f"/resumes/{resume.id}/print", "张同学"),
            "interview report": (f"/interviews/{interview.id}/report", "表达清晰"),
        }


@pytest.mark.parametrize("page", ["profile", "resume edit", "resume print", "interview report"])
def test_student_private_html_is_not_stored(client, student_pages, page):
    path, private_text = student_pages[page]
    response = client.get(path)
    assert response.status_code == 200
    assert private_text in response.text
    assert response.headers.get("cache-control") == "no-store"
    assert "cookie" in vary_fields(response)


def test_teacher_usage_html_is_not_stored(client):
    assert make_teacher(client).status_code == 303
    response = client.get("/teacher/usage")
    assert response.status_code == 200
    assert "李老师" in response.text
    assert response.headers.get("cache-control") == "no-store"
    assert "cookie" in vary_fields(response)


def test_public_home_varies_by_cookie_for_anonymous_and_signed_in_users(client):
    anonymous = client.get("/")
    assert anonymous.status_code == 200
    assert "cache-control" not in anonymous.headers
    assert "cookie" in vary_fields(anonymous)

    assert make_student(client).status_code == 303
    signed_in = client.get("/")
    assert signed_in.status_code == 200
    assert "张三" in signed_in.text
    assert signed_in.headers.get("cache-control") == "no-store"
    assert "cookie" in vary_fields(signed_in)


def test_anonymous_flash_html_is_not_stored(client):
    assert login(client).status_code == 303
    response = client.get("/login")
    assert response.status_code == 200
    assert "用户名或密码错误" in response.text
    assert response.headers.get("cache-control") == "no-store"
    assert "cookie" in vary_fields(response)

    after_flash = client.get("/login")
    assert "用户名或密码错误" not in after_flash.text
    assert "cache-control" not in after_flash.headers


def test_template_cache_policy_preserves_existing_vary_fields(client, monkeypatch):
    template_response = templates.TemplateResponse

    def template_response_with_vary(*args, **kwargs):
        response = template_response(*args, **kwargs)
        response.headers.append("Vary", "Accept-Encoding")
        response.headers.append("Vary", "Accept-Language")
        return response

    monkeypatch.setattr(templates, "TemplateResponse", template_response_with_vary)
    response = client.get("/")
    assert vary_fields(response) == {"accept-encoding", "accept-language", "cookie"}
