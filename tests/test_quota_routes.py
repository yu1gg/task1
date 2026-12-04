from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import Interview, InterviewTurn, ResumeExportItem, ResumeExportTask, StudentProfile
from app.services import quota
from app.services.explanation_cache import ExplanationCache
from app.services.llm import get_llm_client
from app.services.resume_exports import PACKAGE_FAILED
from tests.test_interview_routes import setup_job
from tests.test_resume_export_routes import create_export, setup_export
from tests.test_teacher import FakeLLM, seed_job_students
from tests.helpers import make_teacher


def test_job_skill_quota_reserved_before_provider(client, monkeypatch):
    _, job = setup_job(client)
    monkeypatch.setattr(settings, 'quota_job_skills_daily', 1)
    fake = FakeLLM([{'summary': '简介', 'responsibilities': [], 'skills': []}] * 2)
    monkeypatch.setitem(app.dependency_overrides, get_llm_client, lambda: fake)
    url = f'/jobs/{job}/extract-skills'
    assert client.post(url, follow_redirects=False).status_code == 303
    blocked = client.post(url, follow_redirects=False)
    assert blocked.status_code == 429
    assert '北京时间' in blocked.text
    assert int(blocked.headers['Retry-After']) > 0
    assert len(fake.prompts) == 1


def test_explanation_hit_keeps_quota_and_changed_skills_miss(client, monkeypatch):
    make_teacher(client)
    job, students = seed_job_students()
    monkeypatch.setattr(settings, 'quota_explanation_daily', 1)
    fake = FakeLLM([{'reasons': ['一', '二'], 'suggestions': ['一', '二', '三']}] * 3)
    monkeypatch.setitem(app.dependency_overrides, get_llm_client, lambda: fake)
    url = f'/teacher/jobs/{job}/students/{students[0]}/explanation'
    first = client.post(url)
    assert first.status_code == 200
    assert first.headers['X-RateLimit-Remaining'] == '0'
    cached = client.post(url)
    assert cached.status_code == 200
    assert cached.headers['X-RateLimit-Remaining'] == '0'
    with SessionLocal() as db:
        db.get(StudentProfile, students[0]).skills_json = [{'name': 'Python', 'level': 1}]
        db.commit()
    assert client.post(url).status_code == 429
    assert len(fake.prompts) == 1


def test_export_active_cap_under_concurrent_requests_preserves_idempotence(client, monkeypatch):
    job, student = setup_export(client)
    monkeypatch.setattr(settings, 'quota_export_active', 1)
    keys = [uuid4().hex for _ in range(3)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda key: create_export(client, job, student, key), keys))
    assert sorted(result.status_code for result in results) == [303, 429, 429]
    winner = next(index for index, result in enumerate(results) if result.status_code == 303)
    assert create_export(client, job, student, keys[winner]).headers['location'] == results[winner].headers['location']


def test_resume_quota_resets_at_beijing_midnight(client, monkeypatch):
    _, job = setup_job(client)
    monkeypatch.setattr(settings, 'quota_resume_daily', 1)
    monkeypatch.setattr(quota, 'utc_now', lambda: datetime(2026, 11, 28, 15, 59, 59))
    fake = FakeLLM([{'summary': True, 'education': [], 'skills': [], 'projects': [],
                     'internships': [], 'awards': []}] * 2)
    monkeypatch.setitem(app.dependency_overrides, get_llm_client, lambda: fake)
    data = {'job_id': job}
    assert client.post('/resumes/generate', data=data, follow_redirects=False).status_code == 303
    blocked = client.post('/resumes/generate', data=data)
    assert blocked.status_code == 429
    assert blocked.headers['Retry-After'] == '1'
    assert len(fake.prompts) == 1
    monkeypatch.setattr(quota, 'utc_now', lambda: datetime(2026, 11, 28, 16))
    assert client.post('/resumes/generate', data=data, follow_redirects=False).status_code == 303


def test_export_retry_charges_only_retried_items(client, monkeypatch):
    job, student = setup_export(client)
    monkeypatch.setattr(settings, 'quota_export_items_daily', 1)
    first = create_export(client, job, student)
    task_url = first.headers['location']
    with SessionLocal() as db:
        db.scalar(select(ResumeExportTask)).status = 'failed'
        db.scalar(select(ResumeExportItem)).status = 'failed'
        db.commit()
    assert client.post(task_url + '/retry').status_code == 429
    assert create_export(client, job, student, uuid4().hex).status_code == 429
    assert create_export(client, job, student).headers['location'] == task_url
    with SessionLocal() as db:
        db.scalar(select(ResumeExportTask)).error_message = PACKAGE_FAILED
        db.scalar(select(ResumeExportItem)).status = 'completed'
        db.commit()
    assert client.post(task_url + '/retry').status_code == 202


def test_export_create_and_retry_share_rolling_minute(client, monkeypatch):
    job, student = setup_export(client)
    monkeypatch.setattr(settings, 'quota_export_burst', 1)
    now = quota.utc_now()
    monkeypatch.setattr(quota, 'utc_now', lambda: now)
    first = create_export(client, job, student)
    task_url = first.headers['location']
    with SessionLocal() as db:
        db.scalar(select(ResumeExportTask)).status = 'failed'
        db.scalar(select(ResumeExportItem)).status = 'failed'
        db.commit()
    blocked = client.post(task_url + '/retry')
    assert blocked.status_code == 429
    assert blocked.headers['Retry-After'] == '60'
    now += timedelta(minutes=1)
    assert client.post(task_url + '/retry').status_code == 202


def test_interview_limit_and_retry_burst_include_replacement_upload(client, monkeypatch):
    from app.routers import interview

    _, job = setup_job(client)
    monkeypatch.setattr(interview, 'readiness', lambda: {'llm': True, 'speech': True, 'media': True})
    monkeypatch.setattr(interview, 'worker_ready', lambda request: True)
    monkeypatch.setattr(settings, 'quota_interview_daily', 1)
    monkeypatch.setattr(settings, 'quota_interview_retry_burst', 1)
    created = client.post('/interviews', data={'job_id': job}, follow_redirects=False)
    assert created.status_code == 303
    assert client.post('/interviews', data={'job_id': job}).status_code == 429
    interview_url = created.headers['location']
    with SessionLocal() as db:
        item = db.scalar(select(Interview))
        item.status = 'setup_failed'
        turn = InterviewTurn(interview_id=item.id, seq=1, question='介绍项目', status='failed')
        db.add(turn)
        db.flush()
        turn_url = f'{interview_url}/turns/{turn.id}'
        db.commit()
    assert client.post(interview_url + '/retry').status_code == 202
    with SessionLocal() as db:
        db.scalar(select(Interview)).status = 'in_progress'
        db.commit()
    blocked = client.post(turn_url + '/answer', files={'file': ('new.wav', b'audio', 'audio/wav')})
    assert blocked.status_code == 429
    assert '语音面试重试' in blocked.json()['detail']


def test_interview_retry_has_separate_beijing_day_limit(client, monkeypatch):
    from app.routers import interview

    _, job = setup_job(client)
    monkeypatch.setattr(interview, 'readiness', lambda: {'llm': True, 'speech': True, 'media': True})
    monkeypatch.setattr(interview, 'worker_ready', lambda request: True)
    monkeypatch.setattr(settings, 'quota_interview_retry_daily', 1)
    now = datetime(2026, 11, 28, 15)
    monkeypatch.setattr(quota, 'utc_now', lambda: now)
    created = client.post('/interviews', data={'job_id': job}, follow_redirects=False)
    retry_url = created.headers['location'] + '/retry'
    with SessionLocal() as db:
        db.scalar(select(Interview)).status = 'setup_failed'
        db.commit()
    assert client.post(retry_url).status_code == 202
    with SessionLocal() as db:
        db.scalar(select(Interview)).status = 'report_failed'
        db.commit()
    now += timedelta(minutes=1)
    blocked = client.post(retry_url)
    assert blocked.status_code == 429
    assert '北京时间' in blocked.json()['detail']
    now = datetime(2026, 11, 28, 16)
    assert client.post(retry_url).status_code == 202


def test_explanation_cache_expiration_and_capacity(monkeypatch):
    from app.services import explanation_cache

    cache = ExplanationCache(capacity=1, ttl=3600)
    now = 1000
    monkeypatch.setattr(explanation_cache, 'monotonic', lambda: now)
    assert cache.get_or_create('first', lambda: 1) == 1
    assert cache.get_or_create('first', lambda: 2) == 1
    assert cache.get_or_create('second', lambda: 3) == 3
    assert cache.get_or_create('first', lambda: 4) == 4
    now += 3600
    assert cache.get_or_create('first', lambda: 5) == 5


def test_duplicate_explanation_miss_does_not_wait_for_provider():
    cache = ExplanationCache()
    started = Event()
    release = Event()

    def generate():
        started.set()
        assert release.wait(timeout=5)
        return 'first result'

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(cache.get_or_create, 'same key', generate)
        try:
            assert started.wait(timeout=2)
            duplicate = pool.submit(cache.get_or_create, 'same key', lambda: 'second result')
            with pytest.raises(HTTPException) as pending:
                duplicate.result(timeout=2)
            assert pending.value.status_code == 409
            assert cache.get_or_create('another key', lambda: 'independent result') == 'independent result'
        finally:
            release.set()
        assert first.result(timeout=2) == 'first result'
    assert cache.get_or_create('same key', lambda: 'unused') == 'first result'
