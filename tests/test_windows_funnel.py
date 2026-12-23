import json
from pathlib import Path
import shutil
import subprocess

import pytest

from scripts import public_health


DOMAIN = "demo.example.ts.net"


def fake_curl(monkeypatch, replies):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        code, data = reply
        return subprocess.CompletedProcess(command, 0, f"{json.dumps(data)}\n{code}", "")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def dns(*addresses):
    return 200, {"Status": 0, "Answer": [
        {"name": DOMAIN + ".", "type": 1, "data": address} for address in addresses
    ]}


def test_public_check_skips_internal_answers_and_retries_a_second_relay(monkeypatch):
    calls = fake_curl(monkeypatch, iter([
        dns("100.96.1.2", "127.0.0.1", "192.168.1.2"),
        dns("8.8.8.8", "1.1.1.1"),
        subprocess.TimeoutExpired("curl", 10),
        (200, {"status": "ok", "db": "ok"}),
    ]))
    assert public_health.probe(DOMAIN, "curl.exe") == "1.1.1.1"
    assert len(calls) == 4
    assert calls[0][-1].split("/")[2] != calls[1][-1].split("/")[2]
    for call in calls:
        assert call[call.index("--noproxy") + 1] == "*"
        assert "--insecure" not in call and "-k" not in call
    for call, address in zip(calls[2:], ["8.8.8.8", "1.1.1.1"]):
        assert call[call.index("--resolve") + 1] == f"{DOMAIN}:443:{address}"
        assert call[-1] == f"https://{DOMAIN}/healthz"


@pytest.mark.parametrize("response", [
    (302, {"status": "ok", "db": "ok"}),
    (200, {"status": "ok", "db": "error"}),
    (200, "login page"),
])
def test_bad_health_never_reports_ready(monkeypatch, response):
    fake_curl(monkeypatch, iter([dns("8.8.8.8"), response, dns("8.8.8.8")]))
    with pytest.raises(RuntimeError):
        public_health.probe(DOMAIN, "curl.exe")


def test_no_public_address_never_falls_back_to_magic_dns(monkeypatch):
    calls = fake_curl(monkeypatch, iter([dns("100.64.0.1"), dns("10.1.2.3")]))
    with pytest.raises(RuntimeError, match="DNS"):
        public_health.probe(DOMAIN, "curl.exe")
    assert len(calls) == 2


@pytest.mark.skipif(not shutil.which("powershell.exe"), reason="Windows PowerShell required")
def test_reconnect_and_route_ownership():
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(Path(__file__).with_name("windows_funnel_cases.ps1"))],
        capture_output=True, timeout=25,
    )
    assert result.returncode == 0, result.stdout + result.stderr
