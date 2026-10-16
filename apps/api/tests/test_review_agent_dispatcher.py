from pathlib import Path
from types import SimpleNamespace

import pytest

from app.integrations import hermes_agent
from app.services.review_agent_dispatcher import AgentTaskRequest, HermesDispatcher, LocalSkillWorkerDispatcher


def test_local_skill_lane_launches_claim_worker_without_model_shell_rewrite(monkeypatch, tmp_path):
    captured = {}

    class FakeProcess:
        pid = 321

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return FakeProcess()

    monkeypatch.setattr("app.services.review_agent_dispatcher.subprocess.Popen", fake_popen)
    request = AgentTaskRequest(
        job_id="job-1", dispatch_generation="generation-1",
        dispatch_python=Path("D:/项目/api/.venv/Scripts/python.exe"),
        worker_script=Path("D:/项目/api/scripts/process_review_job.py"),
        api_root=Path("D:/项目/api"), skill_root=tmp_path / "skill",
        workspace_root=tmp_path / "workspace", log_path=tmp_path / "agent-dispatch.log",
    )

    handle = LocalSkillWorkerDispatcher(SimpleNamespace()).dispatch(request)

    assert handle.execution_id == "321"
    assert handle.executor == "local_skill_worker"
    assert captured["command"] == [
        "D:\\项目\\api\\.venv\\Scripts\\python.exe",
        "D:\\项目\\api\\scripts\\process_review_job.py",
        "job-1", "--dispatch-generation", "generation-1",
    ]
    assert captured["kwargs"]["stdin"] is not None


def test_hermes_lane_delegates_skill_launch_to_gateway(monkeypatch, tmp_path):
    captured = {}
    api_root = tmp_path / "api"
    python = api_root / "python.exe"
    worker = api_root / "scripts" / "process_review_job.py"
    skill = tmp_path / "skill"
    worker.parent.mkdir(parents=True)
    skill.mkdir()
    python.write_bytes(b"")
    worker.write_text("# launcher\n", encoding="utf-8")
    (skill / "SKILL.md").write_text("# skill\n", encoding="utf-8")

    def fake_claim(context):
        captured["context"] = context
        return {"action": "skill_started", "execution_id": "654", "reason": "accepted"}

    monkeypatch.setattr(
        "app.services.review_agent_dispatcher.request_review_execution_claim", fake_claim,
    )

    request = AgentTaskRequest(
        job_id="job-hermes", dispatch_generation="generation-2",
        dispatch_python=python,
        worker_script=worker,
        api_root=api_root, skill_root=skill,
        workspace_root=tmp_path / "workspace", log_path=tmp_path / "agent-dispatch.log",
    )

    handle = HermesDispatcher().dispatch(request)

    assert handle.wait() == 0
    assert captured["context"]["contract"] == "review-intelligence-hermes-execution-v2"
    assert captured["context"]["job_id"] == "job-hermes"
    assert captured["context"]["execution_mode"] == "hermes_runs_skill_launcher"
    assert captured["context"]["data_policy"] == "no_review_text_sent_to_hermes"
    assert captured["context"]["local_paths_verified"] is True
    assert captured["context"]["argv"][-4:] == [
        "--executor", "hermes", "--job-log", str(tmp_path / "job-worker.log"),
    ]
    assert "execution_id=654" in request.log_path.read_text(encoding="utf-8")


def test_hermes_lane_stops_without_running_skill(monkeypatch, tmp_path):
    worker = tmp_path / "worker.py"
    python = tmp_path / "python.exe"
    skill = tmp_path / "skill"
    skill.mkdir()
    worker.write_text("# launcher\n", encoding="utf-8")
    python.write_bytes(b"")
    (skill / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    monkeypatch.setattr(
        "app.services.review_agent_dispatcher.request_review_execution_claim",
        lambda _context: {"action": "stop", "reason": "not ready"},
    )
    request = AgentTaskRequest(
        job_id="job-stop", dispatch_generation="generation-3",
        dispatch_python=python, worker_script=worker,
        api_root=tmp_path, skill_root=skill,
        workspace_root=tmp_path / "workspace", log_path=tmp_path / "agent-dispatch.log",
    )

    handle = HermesDispatcher().dispatch(request)

    assert handle.wait() == 1
    assert handle.error and "Hermes 拒绝接管" in handle.error
    assert "Hermes dispatch failed" in request.log_path.read_text(encoding="utf-8")


def test_hermes_lane_rejects_missing_local_path_before_gateway_call(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(
        "app.services.review_agent_dispatcher.request_review_execution_claim",
        lambda _context: called.append(True),
    )
    request = AgentTaskRequest(
        job_id="job-missing", dispatch_generation="generation-4",
        dispatch_python=tmp_path / "python.exe",
        worker_script=tmp_path / "missing.py",
        api_root=tmp_path, skill_root=tmp_path / "skill",
        workspace_root=tmp_path, log_path=tmp_path / "agent-dispatch.log",
    )
    with pytest.raises(RuntimeError, match="本机接管路径不可用"):
        HermesDispatcher().dispatch(request)
    assert not called


def test_hermes_claim_prompt_uses_verified_windows_paths_without_file_search(monkeypatch):
    captured = {}

    def fake_completion(messages, extra=None, **kwargs):
        captured["messages"] = messages
        return {"choices": [{"message": {"content": '{"action":"stop","reason":"no executor"}'}}]}

    monkeypatch.setattr(hermes_agent, "_call_chat_completion", fake_completion)
    decision = hermes_agent.request_review_execution_claim({
        "job_id": "job-1", "local_paths_verified": True,
        "argv": [r"D:\\api\\python.exe", r"D:\\api\\process_review_job.py"],
    })

    assert decision["action"] == "stop"
    prompt = captured["messages"][0]["content"]
    assert "不要再用search_files" in prompt
    assert "不要把Windows盘符路径改写成/d/" in prompt
