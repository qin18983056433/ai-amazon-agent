import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError

import pytest


API_ROOT = Path(__file__).resolve().parents[1]


def load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def test_hermes_launcher_registers_before_opening_gate(monkeypatch, tmp_path, capsys):
    module = load_script("process_review_job_test", API_ROOT / "scripts" / "process_review_job.py")
    responses = iter([
        FakeResponse({"status": "running", "stage": "agent_claimed", "metrics": {}}),
        FakeResponse({"status": "running", "stage": "agent_claimed", "metrics": {"worker_execution_pid": 4321}}),
    ])
    captured = {}

    class FakeProcess:
        pid = 4321

        def terminate(self):
            captured["terminated"] = True

        def wait(self, timeout=None):
            captured["wait_timeout"] = timeout

    monkeypatch.setattr(module, "urlopen", lambda *_args, **_kwargs: next(responses))
    monkeypatch.setattr(module.subprocess, "Popen", lambda command, **kwargs: captured.update(command=command, kwargs=kwargs) or FakeProcess())
    monkeypatch.setattr(sys, "argv", [
        "process_review_job.py", "job-1", "--dispatch-generation", "g-1",
        "--executor", "hermes", "--job-log", str(tmp_path / "job-worker.log"),
    ])

    assert module.main() == 0

    gate_path = tmp_path / ".hermes-start-g-1.gate"
    assert gate_path.read_text(encoding="utf-8") == "start"
    assert captured["command"][3:5] == ["--start-gate", str(gate_path)]
    assert captured["command"][-6:] == [
        "--executor", "hermes", "--dispatch-generation", "g-1",
        "--job-log", str(tmp_path / "job-worker.log"),
    ]
    assert json.loads(capsys.readouterr().out)["worker_pid"] == 4321


def test_hermes_launcher_terminates_worker_when_registration_fails(monkeypatch, tmp_path):
    module = load_script("process_review_job_failure_test", API_ROOT / "scripts" / "process_review_job.py")
    calls = {"count": 0}

    def fake_urlopen(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return FakeResponse({"status": "running", "stage": "agent_claimed", "metrics": {}})
        raise URLError("registration unavailable")

    process = SimpleNamespace(pid=4321, terminate=lambda: calls.update(terminated=True), wait=lambda timeout=None: calls.update(waited=timeout))
    monkeypatch.setattr(module, "urlopen", fake_urlopen)
    monkeypatch.setattr(module.subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(sys, "argv", [
        "process_review_job.py", "job-1", "--dispatch-generation", "g-1",
        "--executor", "hermes", "--job-log", str(tmp_path / "job-worker.log"),
    ])

    with pytest.raises(URLError):
        module.main()

    assert calls["terminated"] is True
    assert calls["waited"] == 10
    assert not (tmp_path / ".hermes-start-g-1.gate").exists()


def test_worker_waits_for_gate_and_removes_it(monkeypatch, tmp_path):
    module = load_script("run_review_job_worker_test", API_ROOT / "scripts" / "run_review_job_worker.py")
    gate_path = tmp_path / "start.gate"
    gate_path.write_text("start", encoding="utf-8")
    called = []
    monkeypatch.setattr(module, "run_claimed_job", lambda job_id: called.append(job_id))
    monkeypatch.setattr(sys, "argv", ["run_review_job_worker.py", "job-1", "--start-gate", str(gate_path)])

    assert module.main() == 0
    assert called == ["job-1"]
    assert not gate_path.exists()
