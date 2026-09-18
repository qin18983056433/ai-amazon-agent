import io
import json
from types import SimpleNamespace
from urllib.error import HTTPError

from app.integrations import hermes_agent


def test_review_execution_claim_accepts_only_started_skill_action(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": '{"action":"skill_started","execution_id":"321","reason":"accepted"}'}}]
    })

    decision = hermes_agent.request_review_execution_claim({"job_id": "job-1"})

    assert decision == {"action": "skill_started", "execution_id": "321", "reason": "accepted"}


def test_review_execution_claim_rejects_missing_execution_id(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": '{"action":"skill_started","reason":"accepted"}'}}]
    })

    try:
        hermes_agent.request_review_execution_claim({"job_id": "job-1"})
    except RuntimeError as exc:
        assert "execution_id" in str(exc)
    else:
        raise AssertionError("started action without execution id must be rejected")


def test_review_execution_claim_rejects_unknown_action(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": '{"action":"edit_source","reason":"try repair"}'}}]
    })

    try:
        hermes_agent.request_review_execution_claim({"job_id": "job-1"})
    except RuntimeError as exc:
        assert "非白名单" in str(exc)
    else:
        raise AssertionError("unknown Hermes action must be rejected")


def test_review_rescue_accepts_only_structured_whitelist_action(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": '{"action":"retry_same_model","reason":"timeout","batch_size":8,"concurrency":1}'}}]
    })

    decision = hermes_agent.request_review_rescue({"stage": "model", "issues": ["task_failed"]})

    assert decision == {
        "action": "retry_same_model", "reason": "timeout", "batch_size": 8, "concurrency": 1,
        "failure_class": "", "suspected_component": "", "patch_summary": "",
        "reproduction_hint": "", "verification_plan": "",
    }


def test_review_rescue_keeps_bounded_non_executable_diagnostics(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": (
            '{"action":"stop","reason":"code defect","batch_size":null,"concurrency":null,'
            '"failure_class":"schema_mismatch","suspected_component":"structured_json",'
            '"patch_summary":"accept a verified alias","reproduction_hint":"use cached artifact",'
            '"verification_plan":"add regression test"}'
        )}}]
    })

    decision = hermes_agent.request_review_rescue({"stage": "aggregation"})

    assert decision["action"] == "stop"
    assert decision["failure_class"] == "schema_mismatch"
    assert decision["patch_summary"] == "accept a verified alias"


def test_stage_supervision_accepts_bounded_runtime_adjustment(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": '{"action":"adjust_runtime","reason":"high load","batch_size":20,"concurrency":2}'}}]
    })

    decision = hermes_agent.request_review_stage_supervision({"stage": "model_analysis"})

    assert decision == {
        "action": "adjust_runtime", "reason": "high load", "batch_size": 20, "concurrency": 2,
    }


def test_stage_supervision_rejects_model_switch_and_review_skipping(monkeypatch):
    for action in ("switch_deepseek_pro", "accept_partial"):
        monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, _action=action, **_kwargs: {
            "choices": [{"message": {"content": '{"action":"' + _action + '","reason":"forbidden"}'}}]
        })
        try:
            hermes_agent.request_review_stage_supervision({"stage": "model_analysis"})
        except RuntimeError as exc:
            assert "非白名单" in str(exc)
        else:
            raise AssertionError(f"forbidden stage action was accepted: {action}")


def test_rescue_rejects_automatic_model_switch(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": '{"action":"switch_deepseek_pro","reason":"forbidden"}'}}]
    })

    try:
        hermes_agent.request_review_rescue({"stage": "model"})
    except RuntimeError as exc:
        assert "非白名单" in str(exc)
    else:
        raise AssertionError("Hermes must not switch the user-selected model")


def test_review_and_alex_use_isolated_gateway_sessions(monkeypatch):
    calls = []

    def fake_call(*_args, **kwargs):
        calls.append(kwargs)
        if str(kwargs.get("session_key", "")).startswith("review-intelligence:alex:"):
            return {"choices": [{"message": {"content": '{"question":"Q","response":"A"}'}}]}
        return {"choices": [{"message": {"content": '{"action":"continue","reason":"ok"}'}}]}

    monkeypatch.setattr(hermes_agent, "_call_chat_completion", fake_call)

    hermes_agent.request_review_stage_supervision({"job_id": "job-1", "stage": "analysis"})
    hermes_agent.request_alex_acquisition({"job_id": "job-1", "question_id": "AQ001", "question": "Q"})

    assert calls[0]["session_id"] == "ri-review-job-1"
    assert calls[0]["session_key"] == "review-intelligence:review:job-1"
    assert "session_id" not in calls[1]
    assert calls[1]["session_key"] == "review-intelligence:alex:job-1"
    assert calls[0]["idempotency_key"] != calls[1]["idempotency_key"]


def test_each_alex_question_is_stateless_and_has_an_independent_idempotency_key(monkeypatch):
    calls = []

    def fake_call(*_args, **kwargs):
        calls.append(kwargs)
        return {"choices": [{"message": {"content": '{"question":"Q","response":"A"}'}}]}

    monkeypatch.setattr(hermes_agent, "_call_chat_completion", fake_call)

    hermes_agent.request_alex_acquisition({"job_id": "job-1", "question_id": "AQ001", "question": "Q"})
    hermes_agent.request_alex_acquisition({"job_id": "job-1", "question_id": "AQ002", "question": "Q"})

    assert "session_id" not in calls[0]
    assert "session_id" not in calls[1]
    assert calls[0]["session_key"] == calls[1]["session_key"]
    assert calls[0]["idempotency_key"] != calls[1]["idempotency_key"]


def test_alex_runs_api_starts_pollable_single_question(monkeypatch):
    monkeypatch.setattr(hermes_agent, "get_settings", lambda: SimpleNamespace(hermes_agent_model="hermes-agent"))
    calls = []
    monkeypatch.setattr(
        hermes_agent,
        "_gateway_json",
        lambda method, path, payload=None, **kwargs: calls.append((method, path, payload, kwargs)) or {
            "run_id": "run_123", "status": "started",
        },
    )

    result = hermes_agent.start_alex_acquisition_run({
        "job_id": "job-1", "question_id": "AQ001", "question": "是否耐用？",
    })

    assert result["run_id"] == "run_123"
    method, path, payload, kwargs = calls[0]
    assert (method, path) == ("POST", "/runs")
    assert json.loads(payload["input"])["question"] == "是否耐用？"
    assert "amazon-alexa-qa" in payload["instructions"]
    assert kwargs["idempotency_key"].startswith("alex-run-job-1-AQ001-")
    assert len(kwargs["idempotency_key"].rsplit("-", 1)[-1]) == 12


def test_alex_runs_api_idempotency_tracks_question_content(monkeypatch):
    monkeypatch.setattr(hermes_agent, "get_settings", lambda: SimpleNamespace(hermes_agent_model="hermes-agent"))
    calls = []
    monkeypatch.setattr(
        hermes_agent,
        "_gateway_json",
        lambda method, path, payload=None, **kwargs: calls.append(kwargs["idempotency_key"]) or {
            "run_id": "run_123", "status": "started",
        },
    )

    base = {"job_id": "job-1", "question_id": "AQ001"}
    hermes_agent.start_alex_acquisition_run({**base, "question": "是否耐用？"})
    hermes_agent.start_alex_acquisition_run({**base, "question": "是否耐用？"})
    hermes_agent.start_alex_acquisition_run({**base, "question": "是否防锈？"})

    assert calls[0] == calls[1]
    assert calls[0] != calls[2]


def test_alex_runs_api_parses_completed_output():
    parsed = hermes_agent.parse_alex_acquisition_run({
        "status": "completed",
        "output": '{"question":"Q","response":"A","source":"Amazon Rufus/Alex"}',
    })

    assert parsed["response"] == "A"


def test_alex_plan_accepts_numbered_text_and_object_items(monkeypatch):
    monkeypatch.setattr(hermes_agent, "_call_chat_completion", lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": json.dumps({
            "questions": [
                {"question": "1. 购买前最担心什么？"},
                "2. 适合哪些使用场景？",
                "3. 规格如何选择？",
                "4. 是否容易损坏？",
                "5. 使用体验如何？",
                "6. 与常见配件是否兼容？",
            ],
        }, ensure_ascii=False)}}],
    })

    questions = hermes_agent.request_alex_question_plan({"job_id": "job-1"})

    assert len(questions) == 6
    assert questions[0] == "购买前最担心什么？"


def test_alex_plan_repairs_too_few_questions_once(monkeypatch):
    calls = []

    def fake_call(*_args, **_kwargs):
        calls.append(1)
        count = 2 if len(calls) == 1 else 8
        return {"choices": [{"message": {"content": json.dumps({
            "questions": [f"问题{i}？" for i in range(1, count + 1)],
        }, ensure_ascii=False)}}]}

    monkeypatch.setattr(hermes_agent, "_call_chat_completion", fake_call)

    questions = hermes_agent.request_alex_question_plan({"job_id": "job-1"})

    assert len(questions) == 8
    assert len(calls) == 2


def test_gateway_retries_429_then_returns_success(monkeypatch):
    settings = SimpleNamespace(
        hermes_agent_base_url_stripped="http://127.0.0.1:8642/v1",
        hermes_agent_model="hermes-agent", hermes_agent_api_key="configured",
        hermes_agent_timeout_seconds=1,
    )
    monkeypatch.setattr(hermes_agent, "get_settings", lambda: settings)
    monkeypatch.setattr(hermes_agent.time, "sleep", lambda _seconds: None)
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps({"choices": []}).encode()

    def fake_open(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise HTTPError("url", 429, "limited", {"Retry-After": "0"}, io.BytesIO(b"limited"))
        return Response()

    monkeypatch.setattr(hermes_agent, "urlopen", fake_open)

    assert hermes_agent._call_chat_completion([{"role": "user", "content": "x"}]) == {"choices": []}
    assert len(calls) == 2


def test_gateway_does_not_retry_auth_failure(monkeypatch):
    settings = SimpleNamespace(
        hermes_agent_base_url_stripped="http://127.0.0.1:8642/v1",
        hermes_agent_model="hermes-agent", hermes_agent_api_key="configured",
        hermes_agent_timeout_seconds=1,
    )
    monkeypatch.setattr(hermes_agent, "get_settings", lambda: settings)
    calls = []

    def fake_open(*_args, **_kwargs):
        calls.append(1)
        raise HTTPError("url", 401, "bad auth", {}, io.BytesIO(b"bad auth"))

    monkeypatch.setattr(hermes_agent, "urlopen", fake_open)

    try:
        hermes_agent._call_chat_completion([{"role": "user", "content": "x"}])
    except RuntimeError as exc:
        assert "鉴权失败" in str(exc)
    else:
        raise AssertionError("401 must stop immediately")
    assert len(calls) == 1
