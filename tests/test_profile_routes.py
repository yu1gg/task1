import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Company, Job, StudentProfile, User
from tests.helpers import make_student, make_teacher

PROFILE_DATA = {
    "summary": "热爱 AI 工程",
    "education_text": "某某大学 | 人工智能 | 本科 | 2023-2027",
    "projects_text": "智能简历系统 | 后端 | 2026.03-2026.05\n负责 FastAPI 与 LLM 集成",
    "internships_text": "",
    "awards_text": "校级奖学金",
    "skills_text": "Python | 5 | 课程项目\nSQL | 3 | 课程设计",
    "availability_from": "2026-12-01",
    "availability_note": "每周可实习 4 天",
    "target_job_id": "",
}


def test_student_can_save_profile(client):
    make_student(client)

    response = client.post("/profile", data=PROFILE_DATA, follow_redirects=False)
    assert response.status_code == 303

    response = client.get("/profile")
    assert response.status_code == 200
    assert "热爱 AI 工程" in response.text
    assert 'name="skill_name[]" value="Python"' in response.text
    assert 'name="skill_evidence[]" value="课程项目"' in response.text
    assert 'value="5" selected' in response.text


def test_profile_is_persisted(client):
    make_student(client)
    client.post("/profile", data=PROFILE_DATA, follow_redirects=False)

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "stu1"))
        profile = db.get(StudentProfile, user.id)
        assert profile.summary == "热爱 AI 工程"
        assert profile.skills_json[0]["name"] == "Python"
        assert profile.education_json[0]["school"] == "某某大学"
        assert profile.availability_from == "2026-12-01"


def test_profile_saves_target_job(client):
    make_student(client)

    with SessionLocal() as db:
        student = db.scalar(select(User).where(User.username == "stu1"))
        company = Company(name="目标公司", created_by=student.id)
        db.add(company)
        db.flush()
        job = Job(
            company_id=company.id,
            title="目标岗位",
            created_by=student.id,
        )
        db.add(job)
        db.commit()
        job_id = job.id

    response = client.post(
        "/profile",
        data={**PROFILE_DATA, "target_job_id": str(job_id)},
        follow_redirects=False,
    )
    assert response.status_code == 303

    with SessionLocal() as db:
        student = db.scalar(select(User).where(User.username == "stu1"))
        profile = db.get(StudentProfile, student.id)
        assert profile.target_job_id == job_id


def test_teacher_cannot_access_student_profile(client):
    make_teacher(client)
    response = client.get("/profile")
    assert response.status_code == 403


@pytest.mark.parametrize("invalid_id", ["abc", "9" * 20, "²", "999999"])
def test_invalid_target_job_values_have_field_error(client, invalid_id):
    make_student(client)

    response = client.post("/profile", data={**PROFILE_DATA, "target_job_id": invalid_id})

    assert response.status_code == 422
    assert 'id="target_job_id-error"' in response.text
    assert invalid_id in response.text
    with SessionLocal() as db:
        profile = db.scalar(select(StudentProfile))
        assert profile.target_job_id is None
        assert profile.summary == ""


def test_closed_target_job_is_not_saved(client):
    make_student(client)

    with SessionLocal() as db:
        student = db.scalar(select(User).where(User.username == "stu1"))
        company = Company(name="关闭公司", created_by=student.id)
        db.add(company)
        db.flush()
        job = Job(
            company_id=company.id,
            title="关闭岗位",
            created_by=student.id,
            status="closed",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    response = client.post(
        "/profile",
        data={**PROFILE_DATA, "target_job_id": str(job_id)},
        follow_redirects=False,
    )
    assert response.status_code == 422
    assert 'id="target_job_id-error"' in response.text

    with SessionLocal() as db:
        student = db.scalar(select(User).where(User.username == "stu1"))
        assert db.get(StudentProfile, student.id).target_job_id is None


def test_empty_profile_save_and_availability_clear(client):
    make_student(client)
    client.post("/profile", data=PROFILE_DATA, follow_redirects=False)

    response = client.post("/profile", data={}, follow_redirects=False)
    assert response.status_code == 303

    with SessionLocal() as db:
        student = db.scalar(select(User).where(User.username == "stu1"))
        profile = db.get(StudentProfile, student.id)
        assert profile.summary == ""
        assert profile.skills_json == []
        assert profile.availability_from is None


def test_skill_rows_round_trip_and_can_all_be_removed(client):
    make_student(client)
    response = client.post("/profile", data={
        "skills_form": "1",
        "skills_text": "旧字段 | 5 | 无需使用",
        "skill_name[]": [" Python  ", "", "SQL"],
        "skill_level[]": ["5", "2", "7"],
        "skill_evidence[]": ["课程 | 项目", "", " 数据分析 "],
    }, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        assert db.scalar(select(StudentProfile)).skills_json == [
            {"name": "Python", "level": 5, "evidence": "课程 | 项目"},
            {"name": "SQL", "level": 3, "evidence": "数据分析"},
        ]
    assert 'name="skill_name[]" value="SQL"' in client.get("/profile").text

    response = client.post("/profile", data={"skills_form": "1"}, follow_redirects=False)
    assert response.status_code == 303
    with SessionLocal() as db:
        assert db.scalar(select(StudentProfile)).skills_json == []


@pytest.mark.parametrize("count", [30, 31])
def test_skill_row_limit(client, count):
    make_student(client)
    response = client.post("/profile", data={
        "skills_form": "1",
        "skill_name[]": [f"技能 {i}" for i in range(count)],
        "skill_level[]": ["3"] * count,
        "skill_evidence[]": [""] * count,
    }, follow_redirects=False)
    assert response.status_code == (303 if count == 30 else 422)
    with SessionLocal() as db:
        assert len(db.scalar(select(StudentProfile)).skills_json) == (30 if count == 30 else 0)
    if count == 31:
        assert 'id="skills-error"' in response.text


def test_success_toast_is_shown_on_redirect_once(client):
    make_student(client)
    response = client.post("/profile", data={"summary": "保存后的值"}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/profile"
    page = client.get("/profile")
    assert "资料已保存" in page.text
    assert "data-profile-saved" in page.text
    assert "保存后的值" in page.text
    assert "资料已保存" not in client.get("/profile").text


def test_skill_limit_error_keeps_all_legacy_rows_available_to_edit(client):
    make_student(client)
    names = [f"旧技能 {i}" for i in range(32)]
    with SessionLocal() as db:
        db.scalar(select(StudentProfile)).skills_json = [
            {"name": name, "level": 3, "evidence": ""} for name in names
        ]
        db.commit()
    assert f'value="{names[-1]}"' in client.get("/profile").text

    response = client.post("/profile", data={
        "skills_form": "1",
        "skill_name[]": names[:-1] + ["保留最后一行的编辑内容"],
        "skill_level[]": ["3"] * 32,
        "skill_evidence[]": [""] * 32,
    })

    assert response.status_code == 422
    assert 'value="保留最后一行的编辑内容"' in response.text


def test_skill_with_evidence_requires_name_and_preserves_draft(client):
    make_student(client)
    summary = "保留长草稿" * 105
    response = client.post("/profile", data={
        "summary": summary,
        "skills_form": "1",
        "skill_name[]": [""],
        "skill_level[]": ["3"],
        "skill_evidence[]": ["证据不能丢失"],
    })

    assert response.status_code == 422
    assert 'id="skills-error"' in response.text
    assert 'value="证据不能丢失"' in response.text
    assert summary in response.text
    with SessionLocal() as db:
        assert db.scalar(select(StudentProfile)).summary == ""


def test_profile_rejects_document_controls_and_preserves_clean_draft(client):
    make_student(client)
    response = client.post("/profile", data={
        "summary": "第一行\n第\x0b二行",
        "projects_text": "课程项目 | 开发 | 2026\n第一行\t正常格式\n第\x85二行",
    })
    assert response.status_code == 422
    assert 'id="summary-error"' in response.text
    assert 'id="projects_text-error"' in response.text
    assert "第一行\n第二行" in response.text
    assert "第一行\t正常格式\n第二行" in response.text
    with SessionLocal() as db:
        assert db.scalar(select(StudentProfile)).summary == ""

    saved = client.post("/profile", data={"summary": "第一行\n第二行"}, follow_redirects=False)
    assert saved.status_code == 303
