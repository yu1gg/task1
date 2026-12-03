import pytest


def local_values():
    return {
        "DEEPSEEK_BASE_URL": "http://127.0.0.1:11434/v1",
        "SPEECH_BASE_URL": "http://127.0.0.1:8766/v1",
        "DEEPSEEK_API_KEY": "local-fixture",
        "SILICONFLOW_API_KEY": "local-fixture",
        "LLM_MODEL": "local-model:test",
        "ASR_MODEL": "whisper-small",
        "TTS_MODEL": "windows-sapi",
        "TTS_VOICE": "Microsoft Huihui Desktop",
    }


def test_child_configuration_discards_inherited_model_overrides():
    from scripts.start_local_ai import child_environment

    values = local_values()
    inherited = {"deepseek_base_url": "https://external.invalid/v1",
                 "SPEECH_BASE_URL": "https://external.invalid/v1",
                 "LLM_MODEL": "alternate:cloud", "HTTP_PROXY": "http://proxy.invalid",
                 "NO_PROXY": "example.test", "INTERVIEW_WORKER_ENABLED": "false"}
    environment = child_environment(values, inherited)

    assert {key: environment[key] for key in values} == values
    assert "deepseek_base_url" not in environment
    assert "HTTP_PROXY" not in environment
    assert set(environment["NO_PROXY"].split(",")) == {"localhost", "127.0.0.1", "example.test"}
    assert environment["OLLAMA_NO_CLOUD"] == "1"
    assert environment["INTERVIEW_WORKER_ENABLED"] == "true"


def test_external_endpoint_is_rejected():
    import pytest
    from scripts.start_local_ai import child_environment

    with pytest.raises(ValueError, match="SPEECH_BASE_URL"):
        child_environment(dict(local_values(), SPEECH_BASE_URL="https://external.invalid/v1"), {})


def test_website_identity_and_models_must_match():
    from scripts.start_local_ai import child_environment, configured_services

    environment = child_environment(dict(local_values(), LLM_STRUCTURED_OUTPUT="true"), {})
    website = configured_services(environment, "ollama.exe")[-1]
    assert not website.matches({"status": "ok", "db": "ok"})
    compatible = {
        "status": "ok", "service": "task1-local-ai",
        "llm_model": "local-model:test", "asr_model": "whisper-small",
        "tts_model": "windows-sapi", "tts_voice": "Microsoft Huihui Desktop",
        "llm_structured_output": True,
    }
    assert website.matches(compatible)
    assert not website.matches(dict(compatible, llm_structured_output=False))


def test_launcher_uses_configured_or_fresh_health_token():
    from scripts.start_local_ai import child_environment

    first = child_environment(local_values(), {})["LOCAL_AI_HEALTH_TOKEN"]
    second = child_environment(local_values(), {})["LOCAL_AI_HEALTH_TOKEN"]
    assert len(first) >= 32
    assert first != second
    configured = child_environment(dict(local_values(), LOCAL_AI_HEALTH_TOKEN="fixture"), {})
    assert configured["LOCAL_AI_HEALTH_TOKEN"] == "fixture"


def test_website_probe_sends_token_to_website_only():
    import httpx
    from scripts.start_local_ai import child_environment, configured_services

    env = child_environment(dict(local_values(), LOCAL_AI_HEALTH_TOKEN="fixture"), {})
    requests = []

    def handle(request):
        requests.append((request.url.port, request.headers.get("X-Local-AI-Health-Token")))
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        for service in configured_services(env, "ollama.exe"):
            service.ready(client)

    assert requests == [(11434, None), (8766, None), (8000, "fixture")]


def test_website_port_changes_probe_and_child_command_only_for_website():
    from scripts.start_local_ai import child_environment, configured_services

    env = child_environment(local_values(), {})
    ollama, speech, website = configured_services(env, "ollama.exe", website_port=8011)

    assert (ollama.port, speech.port, website.port) == (11434, 8766, 8011)
    assert website.command[-4:] == ["--serve", "website", "--port", "8011"]
    assert speech.command[-2:] == ["--serve", "speech"]


def test_only_website_process_receives_health_token(monkeypatch):
    from unittest.mock import MagicMock
    from scripts import start_local_ai

    env = start_local_ai.child_environment(local_values(), {})
    unused_port = MagicMock()
    unused_port.__enter__.return_value.connect_ex.return_value = 1
    monkeypatch.setattr(start_local_ai.socket, "socket", lambda: unused_port)
    launch = MagicMock()
    monkeypatch.setattr(start_local_ai.subprocess, "Popen", launch)
    for service in start_local_ai.configured_services(env, "ollama.exe"):
        monkeypatch.setattr(service, "ready", lambda client: True)
        service.launch(None, env)

    ollama_env, speech_env, website_env = [call.kwargs["env"] for call in launch.call_args_list]
    assert "LOCAL_AI_HEALTH_TOKEN" not in ollama_env
    assert "LOCAL_AI_HEALTH_TOKEN" not in speech_env
    assert website_env["LOCAL_AI_HEALTH_TOKEN"] == env["LOCAL_AI_HEALTH_TOKEN"]


def test_monitor_recovers_only_owned_processes_and_stops_after_limit(monkeypatch):
    from types import SimpleNamespace
    from scripts.start_local_ai import HEALTH_FAILURE_LIMIT, RESTART_LIMIT, Service

    service = Service("Speech", 8766, "/healthz", lambda result: True, ["speech"])
    calls = []
    monkeypatch.setattr(service, "ready", lambda client: False)
    monkeypatch.setattr(service, "stop", lambda: calls.append("stop"))
    monkeypatch.setattr(service, "launch", lambda client, env: calls.append("launch"))
    for _ in range(HEALTH_FAILURE_LIMIT + 1):
        service.monitor(None, {})
    assert calls == []

    service.process = SimpleNamespace()
    for _ in range(HEALTH_FAILURE_LIMIT * (RESTART_LIMIT + 2)):
        service.monitor(None, {})
    assert calls == ["stop", "launch"] * RESTART_LIMIT


@pytest.mark.parametrize("models_only, names", [
    (False, ["model", "speech", "website"]),
    (True, ["model", "speech"]),
])
def test_launcher_drains_owned_services_in_reverse_order(monkeypatch, capsys, models_only, names):
    from types import SimpleNamespace
    from scripts import start_local_ai

    events = []
    def fake_service(name):
        service = SimpleNamespace(name=name, port=0, process=None, failures=0, ready=lambda client: False)
        def launch(client, environment):
            service.process = object()
            events.append("start " + name)
        service.launch = launch
        service.monitor = lambda client, environment: None
        service.stop = lambda: events.append("stop " + name)
        return service

    def fake_services(env, executable, website_port, *, models_only=False):
        names = ["model", "speech"] if models_only else ["model", "speech", "website"]
        return [fake_service(name) for name in names]

    monkeypatch.setattr(start_local_ai, "configured_services", fake_services)
    monkeypatch.setattr(start_local_ai, "dotenv_values", lambda *args, **kwargs: local_values())
    monkeypatch.setattr(start_local_ai.shutil, "which", lambda name: "ollama")
    def interrupt(seconds):
        raise KeyboardInterrupt
    monkeypatch.setattr(start_local_ai.time, "sleep", interrupt)

    start_local_ai.start_services(models_only=models_only)

    assert events == [f"start {name}" for name in names] + [f"stop {name}" for name in reversed(names)]
    assert ("http://localhost:8000/" in capsys.readouterr().out) is not models_only


def test_models_only_configuration_needs_no_website_health_token():
    from scripts.start_local_ai import child_environment, configured_services

    environment = child_environment(local_values(), {"LOCAL_AI_HEALTH_TOKEN": "unused token"}, models_only=True)
    services = configured_services(environment, "ollama.exe", models_only=True)

    assert [service.port for service in services] == [11434, 8766]
    assert "LOCAL_AI_HEALTH_TOKEN" not in environment


def test_models_only_exits_after_owned_service_exhausts_restarts(monkeypatch):
    from unittest.mock import Mock
    from scripts import start_local_ai

    service = start_local_ai.Service("Local speech", 8766, "/healthz", bool, ["speech"])
    monkeypatch.setattr(service, "ready", lambda client: True)
    monkeypatch.setattr(service, "stop", Mock())

    def fail_health(client, environment):
        service.process = object()
        service.failures = start_local_ai.HEALTH_FAILURE_LIMIT
        service.restarts = start_local_ai.RESTART_LIMIT

    monkeypatch.setattr(service, "monitor", fail_health)
    monkeypatch.setattr(start_local_ai, "configured_services", lambda *args, **kwargs: [service])
    monkeypatch.setattr(start_local_ai, "dotenv_values", lambda *args, **kwargs: local_values())
    monkeypatch.setattr(start_local_ai.shutil, "which", lambda name: "ollama")
    monkeypatch.setattr(start_local_ai.time, "sleep", Mock(side_effect=AssertionError("kept running")))

    with pytest.raises(RuntimeError, match="Local speech"):
        start_local_ai.start_services(models_only=True)
    service.stop.assert_called_once()


def test_launcher_monitors_when_all_services_are_adopted(monkeypatch):
    from types import SimpleNamespace
    from scripts import start_local_ai

    monitors = []
    service = SimpleNamespace(
        name="adopted", port=1, process=None,
        ready=lambda client: True,
        monitor=lambda client, env: monitors.append("poll"),
        stop=lambda: None,
    )
    monkeypatch.setattr(start_local_ai, "configured_services", lambda *args, **kwargs: [service])
    monkeypatch.setattr(start_local_ai, "dotenv_values", lambda *args, **kwargs: local_values())
    monkeypatch.setattr(start_local_ai.shutil, "which", lambda name: "ollama")
    def interrupt(seconds):
        raise KeyboardInterrupt
    monkeypatch.setattr(start_local_ai.time, "sleep", interrupt)

    start_local_ai.start_services()

    assert monitors == ["poll"]


def test_launcher_rejects_unusable_header_token_without_disclosing_it():
    import pytest
    from scripts.start_local_ai import child_environment

    token = "私人 token"
    with pytest.raises(ValueError, match="LOCAL_AI_HEALTH_TOKEN") as error:
        child_environment(dict(local_values(), LOCAL_AI_HEALTH_TOKEN=token), {})
    assert token not in str(error.value)
