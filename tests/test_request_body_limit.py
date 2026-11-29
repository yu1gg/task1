import asyncio

import pytest
from starlette.requests import Request

from app import request_body_limit
from app.auth import require_student
from app.main import app

MIB = 1024 * 1024
ANSWER_PATH = "/interviews/1/turns/1/answer"


def send_request(path, headers, incoming):
    responses = []
    messages = iter(incoming)

    async def receive():
        return next(messages)

    async def send(message):
        responses.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "scheme": "http",
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    return responses


@pytest.fixture
def prevent_parsing_and_auth(monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail("request reached form parsing or authentication")

    monkeypatch.setattr(Request, "_get_form", unexpected)
    monkeypatch.setitem(app.dependency_overrides, require_student, unexpected)


@pytest.fixture
def tracked_buffers(monkeypatch):
    open_buffer = request_body_limit.SpooledTemporaryFile
    buffers = []

    def track_buffer(*args, **kwargs):
        buffer = open_buffer(*args, **kwargs)
        buffers.append(buffer)
        return buffer

    monkeypatch.setattr(request_body_limit, "SpooledTemporaryFile", track_buffer)
    return buffers


@pytest.mark.parametrize(
    ("path", "size"),
    [("/login", MIB + 1), (ANSWER_PATH, 21 * MIB + 1)],
)
def test_declared_oversize_skips_body_read_and_downstream(prevent_parsing_and_auth, path, size):
    responses = send_request(path, [(b"content-length", str(size).encode())], [])
    assert responses[0]["status"] == 413
    assert b'"detail":' in responses[1]["body"]


@pytest.mark.parametrize("length_header", [[], [(b"content-length", b"20")]])
def test_actual_oversize_skips_form_parse(prevent_parsing_and_auth, tracked_buffers, length_header):
    headers = [(b"content-type", b"application/x-www-form-urlencoded"), *length_header]
    responses = send_request("/login", headers, [
        {"type": "http.request", "body": b"a" * MIB, "more_body": True},
        {"type": "http.request", "body": b"b", "more_body": True},
    ])
    assert responses[0]["status"] == 413
    assert len(tracked_buffers) == 1 and tracked_buffers[0].closed


def test_disconnect_before_complete_body_skips_downstream(prevent_parsing_and_auth, tracked_buffers):
    responses = send_request(ANSWER_PATH, [
        (b"content-type", b"multipart/form-data; boundary=test"),
    ], [
        {"type": "http.request", "body": b"a" * MIB, "more_body": True},
        {"type": "http.disconnect"},
    ])
    assert responses == []
    assert len(tracked_buffers) == 1 and tracked_buffers[0].closed


def test_form_at_body_limit_can_register(client):
    fields = b"username=at_limit&password=pass123&real_name=Student&padding="
    response = client.post(
        "/register",
        headers={"content-type": "application/x-www-form-urlencoded"},
        content=fields + b"x" * (MIB - len(fields)),
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard"


def test_answer_with_trailing_slash_keeps_upload_limit_before_redirect(client):
    response = client.post(
        ANSWER_PATH + "/",
        files={"file": ("answer.wav", b"x" * (MIB + 1), "audio/wav")},
        follow_redirects=False,
    )
    assert response.status_code == 307
    assert response.headers["location"].endswith(ANSWER_PATH)
