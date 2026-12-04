import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Company, Job
from tests.helpers import make_student, make_teacher


@pytest.mark.parametrize("job_id", ["0", "-1", "9223372036854775808", "9" * 100])
def test_out_of_range_job_id_returns_422(client, job_id):
    assert client.get(f"/jobs/{job_id}").status_code == 422
    make_teacher(client)
    assert client.get(f"/teacher/jobs/{job_id}/matches").status_code == 422


@pytest.mark.parametrize("headcount", ["0", "-1", "10001", "9223372036854775808", "不是数字"])
def test_invalid_headcount_does_not_create_or_update_job(client, headcount):
    make_student(client)
    assert client.post(
        "/jobs/new", data={"company_name": "未保存公司", "title": "未保存岗位", "headcount": headcount},
    ).status_code == 422
    created = client.post(
        "/jobs/new", data={"company_name": "岗位公司", "title": "岗位标题", "headcount": "10000"},
        follow_redirects=False,
    )
    assert created.status_code == 303
    url = created.headers["location"] + "/edit"
    assert client.post(url, data={
        "company_name": "未保存公司", "title": "未保存标题", "headcount": headcount,
    }).status_code == 422
    with SessionLocal() as db:
        job = db.scalar(select(Job))
        assert (job.title, job.headcount) == ("岗位标题", 10000)
        assert db.scalar(select(Company.id).where(Company.name == "未保存公司")) is None


@pytest.mark.parametrize("page", ["0", "10001", "9223372036854775808", "9" * 100])
def test_out_of_range_usage_page_returns_422(client, page):
    make_teacher(client)
    assert client.get("/teacher/usage", params={"page": page}).status_code == 422


def test_usage_page_at_maximum_is_valid(client):
    make_teacher(client)
    assert client.get("/teacher/usage", params={"page": 10000}).status_code == 200


def test_large_identifiers_in_related_workflows_return_422(client):
    too_big = 2**63
    make_student(client)
    for url in (f"/resumes/{too_big}/edit", f"/interviews/{too_big}/status"):
        assert client.get(url).status_code == 422
    for url in ("/resumes/generate", "/interviews"):
        assert client.post(url, data={"job_id": too_big}).status_code == 422
    make_teacher(client)
    assert client.get(f"/teacher/resume-exports/{too_big}/status").status_code == 422
    assert client.post(f"/teacher/jobs/1/students/{too_big}/explanation").status_code == 422
    assert client.post("/teacher/jobs/1/resume-exports", data={
        "student_ids": [too_big], "request_key": "a" * 32,
    }).status_code == 422
