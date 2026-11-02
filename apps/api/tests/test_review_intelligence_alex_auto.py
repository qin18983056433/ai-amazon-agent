from __future__ import annotations

import json
import contextlib
from types import SimpleNamespace

import pytest

from app.services import review_intelligence_jobs as jobs


def _request(**changes):
    values = {
        "questions": [], "keyword": "", "scope_mode": "product",
        "filter_query": "", "confirmed": False,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def test_auto_plan_requires_confirmation_before_launch(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_alex_auto_plan_context", lambda *_args: {"product_asin": "B000000001"})
    monkeypatch.setattr(jobs, "request_alex_question_plan", lambda _context: ["购买前最担心什么？", "适合哪些场景？"])
    # Use a deterministic local planner fixture; never call a real LLM in this test.
    monkeypatch.setattr(jobs, "generate_alex_question_set", lambda *_args, **_kwargs: {
        "items": [{"问题": "购买前最担心什么？"}, {"问题": "适合哪些场景？"}],
    })
    launched = []
    monkeypatch.setattr(jobs, "_launch_alex_auto", lambda job_id: launched.append(job_id))

    result = jobs.start_alex_qa_auto("job-1", _request())

    assert result["status"] == "planned"
    assert result["total"] == 2
    assert launched == []
    state = json.loads(jobs._alex_auto_state_path("job-1").read_text(encoding="utf-8"))
    assert all(item["status"] == "pending" for item in state["questions"])


def test_confirmed_auto_launches_only_supplied_plan(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "request_alex_question_plan", lambda _context: (_ for _ in ()).throw(AssertionError("must not replan")))
    launched = []
    monkeypatch.setattr(jobs, "_launch_alex_auto", lambda job_id: launched.append(job_id))

    result = jobs.start_alex_qa_auto("job-1", _request(questions=["问题一"], confirmed=True))

    assert result["status"] == "queued"
    assert launched == ["job-1"]


def test_auto_preflight_requires_gateway_auth_for_session_isolation(monkeypatch, tmp_path):
    settings = SimpleNamespace(
        review_intelligence_alex_auto_enabled=True,
        hermes_agent_base_url_stripped="http://127.0.0.1:8642/v1",
        hermes_agent_api_key="",
        review_intelligence_alex_skill_root=str(tmp_path),
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)

    ready, message = jobs._alex_gateway_preflight()

    assert ready is False
    assert "API密钥" in message


def test_collect_question_uses_gateway_contract(monkeypatch, tmp_path):
    received = []
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(hermes_agent_timeout_seconds=1))
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs, "start_alex_acquisition_run", lambda context: received.append(context) or {
        "run_id": "run_123", "status": "started",
    })
    monkeypatch.setattr(jobs, "get_alex_acquisition_run", lambda _run_id: {
        "run_id": "run_123", "status": "completed", "output": "{}",
    })
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "页面回答"})

    item = {"id": "AQ003"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "页面回答"
    assert received == [{"job_id": "job-1", "question_id": "AQ003", "question": "是否耐用？"}]
    assert item["hermes_run_id"] == "run_123"


def test_collect_question_reuses_completed_run_after_restart(monkeypatch):
    monkeypatch.setattr(jobs, "get_alex_acquisition_run", lambda run_id: {
        "run_id": run_id, "status": "completed", "output": "{}",
    })
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "已找回的页面回答"})
    monkeypatch.setattr(
        jobs,
        "start_alex_acquisition_run",
        lambda _context: (_ for _ in ()).throw(AssertionError("must not create a duplicate run")),
    )

    item = {"id": "AQ004", "hermes_run_id": "run_existing", "status": "running"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "已找回的页面回答"
    assert item["hermes_status"] == "completed"


def test_callback_only_wakes_registered_run_and_does_not_mutate_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    original = {
        "status": "running",
        "scope_mode": "product",
        "model_choice": "local_qwen",
        "questions": [{
            "id": "AQ004", "question": "Q4", "status": "running",
            "hermes_run_id": "run_004", "attempts": 1,
        }],
    }
    jobs._save_alex_auto_state("job-1", original)

    result = jobs.handle_alex_auto_callback("job-1", {
        "question_id": "AQ004",
        "status": "completed",
        "answer": "callback must not be trusted",
    })

    saved = json.loads(jobs._alex_auto_state_path("job-1").read_text(encoding="utf-8"))
    signal = json.loads(jobs._alex_auto_callback_path("job-1", "AQ004").read_text(encoding="utf-8"))
    assert result == {"accepted": True, "question_id": "AQ004"}
    assert saved["scope_mode"] == "product"
    assert saved["model_choice"] == "local_qwen"
    assert saved["questions"][0]["status"] == "running"
    assert "answer" not in saved["questions"][0]
    assert signal["run_id"] == "run_004"


def test_collect_question_uses_callback_signal_then_reads_runs_api(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(hermes_agent_timeout_seconds=2))
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    responses = iter([
        {"status": "running"},
        {"status": "completed", "output": "{}"},
    ])
    monkeypatch.setattr(jobs, "get_alex_acquisition_run", lambda _run_id: next(responses))
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "authoritative answer"})
    item = {"id": "AQ004", "status": "running", "hermes_run_id": "run_004"}
    signal_path = jobs._alex_auto_callback_path("job-1", "AQ004")
    jobs._write_json(signal_path, {"question_id": "AQ004", "run_id": "run_004"})

    result = jobs._alex_collect_question("job-1", item, "Q4")

    assert result["response"] == "authoritative answer"
    assert not signal_path.exists()


def test_collect_question_stops_remote_run_when_task_is_stopped(monkeypatch):
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(hermes_agent_timeout_seconds=1))
    monkeypatch.setattr(jobs, "start_alex_acquisition_run", lambda _context: {"run_id": "run_123", "status": "started"})
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "paused")
    stopped = []
    monkeypatch.setattr(jobs, "stop_alex_acquisition_run", lambda run_id: stopped.append(run_id) or {"status": "stopping"})

    with pytest.raises(jobs.JobPausedError):
        jobs._alex_collect_question("job-1", {"id": "AQ001"}, "Q1")

    assert stopped == ["run_123"]


def test_auto_collects_incrementally_and_keeps_selected_model(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_root", lambda: tmp_path)
    monkeypatch.setattr(jobs, "_alex_gateway_preflight", lambda: (True, "ok"))
    monkeypatch.setattr(jobs, "_alex_cross_process_gate", lambda _job_id: contextlib.nullcontext())
    monkeypatch.setattr(jobs, "_alex_collect_question", lambda _job_id, _item, question, _state=None: {"response": f"answer:{question}"})
    saved = []
    monkeypatch.setattr(jobs, "store_alex_qa", lambda _job_id, rows, _source: saved.extend(rows))
    analyzed = []
    monkeypatch.setattr(
        jobs,
        "analyze_alex_qa_and_refresh_report",
        lambda job_id, scope, query, model: analyzed.append((job_id, scope, query, model)) or {"downloads": {"qa_xlsx": "/qa.xlsx"}},
    )
    jobs._save_alex_auto_state("job-1", {
        "status": "queued", "scope_mode": "product", "filter_query": "", "model_choice": "deepseek_v4_1_flash",
        "questions": [
            {"id": "AQ001", "question": "Q1", "status": "pending", "attempts": 0, "error": ""},
            {"id": "AQ002", "question": "Q2", "status": "pending", "attempts": 0, "error": ""},
        ],
    })

    jobs._run_alex_auto("job-1")

    state = json.loads(jobs._alex_auto_state_path("job-1").read_text(encoding="utf-8"))
    assert state["status"] == "completed"
    assert [item["status"] for item in state["questions"]] == ["completed", "completed"]
    assert len(saved) == 2
    assert analyzed == [("job-1", "product", "", "deepseek_v4_1_flash")]


def test_auto_stops_after_gateway_disconnect_and_preserves_pending(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_root", lambda: tmp_path)
    gateway_checks = iter([
        (True, "ok"),
        (False, "disconnected"),
        (False, "disconnected"),
        (False, "disconnected"),
    ])
    monkeypatch.setattr(jobs, "_alex_gateway_preflight", lambda: next(gateway_checks))
    monkeypatch.setattr(jobs, "_alex_cross_process_gate", lambda _job_id: contextlib.nullcontext())
    monkeypatch.setattr(jobs.time, "sleep", lambda _seconds: None)
    calls = []

    def disconnected(_job_id, item, _question, _state=None):
        calls.append(item["id"])
        raise RuntimeError("Hermes-agent connection failed after 2 attempts: timed out")

    monkeypatch.setattr(jobs, "_alex_collect_question", disconnected)
    jobs._save_alex_auto_state("job-1", {
        "status": "queued", "scope_mode": "product", "filter_query": "", "model_choice": "local_qwen",
        "questions": [
            {"id": "AQ001", "question": "Q1", "status": "pending", "attempts": 0, "error": ""},
            {"id": "AQ002", "question": "Q2", "status": "pending", "attempts": 0, "error": ""},
        ],
    })

    jobs._run_alex_auto("job-1")

    state = json.loads(jobs._alex_auto_state_path("job-1").read_text(encoding="utf-8"))
    assert state["status"] == "blocked"
    assert [item["status"] for item in state["questions"]] == ["failed", "pending"]
    assert calls == ["AQ001"]


def test_auto_launch_allows_different_jobs_to_wait_in_single_channel(monkeypatch):
    started = []

    class FakeThread:
        def __init__(self, *, target, args, name, daemon):
            self.name = name

        def is_alive(self):
            return False

        def start(self):
            started.append(self.name)

    monkeypatch.setattr(jobs.threading, "Thread", FakeThread)
    jobs._launch_alex_auto("job-waiting")

    assert started == ["alex-auto-job-wait"]
    jobs._ALEX_AUTO_THREADS.pop("job-waiting", None)


def test_resume_keeps_completed_questions_and_requeues_only_unfinished(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    state = {
        "status": "paused", "message": "stopped",
        "questions": [
            {"id": "AQ001", "question": "已完成", "status": "completed", "attempts": 1, "error": ""},
            {"id": "AQ002", "question": "失败", "status": "failed", "attempts": 2, "error": "bad"},
            {"id": "AQ003", "question": "未开始", "status": "pending", "attempts": 0, "error": ""},
        ],
    }
    jobs._save_alex_auto_state("job-1", state)
    launched = []
    monkeypatch.setattr(jobs, "_launch_alex_auto", lambda job_id: launched.append(job_id))

    result = jobs.resume_alex_qa_auto("job-1")

    saved = json.loads(jobs._alex_auto_state_path("job-1").read_text(encoding="utf-8"))
    assert saved["questions"][0]["status"] == "completed"
    assert saved["questions"][1]["status"] == "pending"
    # Explicit resume starts a fresh bounded retry window while preserving
    # completed answers. Historical failures remain in the audit log rather
    # than consuming the new window's three attempts.
    assert saved["questions"][1]["attempts"] == 0
    assert result["completed"] == 1
    assert launched == ["job-1"]


def test_cross_validation_exposes_fact_and_review_conflicts():
    classified = [{
        "qa_id": "QA0001", "demand_type": "爽点", "demand_label": "耐用性",
        "topic_question": "是否耐用", "topic_answer_summary": "材料声称耐用",
        "related_review_labels": ["容易断裂"], "validation_status": "评论支持",
        "product_fact_status": "事实冲突", "product_fact_basis": "输入属性未包含所声称材质",
        "improvement": "核实材质", "confidence_score": 0.92,
    }]
    records = {"QA0001": {
        "qa_id": "QA0001", "question": "是否耐用", "answer": "耐用",
        "source": "Amazon", "scope_status": "独立ASIN明确", "asin": "B000000001",
    }}
    label_rows = {"容易断裂": [{
        "asin": "B000000001", "type": "pain_point", "mention_count": 3,
        "evidence_review_keys": ["B000000001-R0001"],
    }]}

    enriched, insights = jobs._aggregate_alex_insights(classified, records, label_rows)

    assert enriched[0]["evidence_status"] == "冲突"
    assert enriched[0]["product_fact_status"] == "事实冲突"
    assert "只匹配到差评证据" in enriched[0]["conflict_reason"]
    assert "商品属性冲突" in enriched[0]["conflict_reason"]
    assert insights[0]["validation_status"] == "冲突"


def test_startup_recovery_pauses_without_explicit_auto_resume(monkeypatch, tmp_path):
    root = tmp_path / "review-data"
    job_id = "11111111-1111-4111-8111-111111111111"
    state_path = root / "jobs" / job_id / "alex_qa" / "auto-run.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({
        "confirmed": True,
        "status": "running",
        "questions": [{"id": "AQ001", "question": "Q", "status": "running", "hermes_run_id": "run_old"}],
    }), encoding="utf-8")
    monkeypatch.setattr(jobs, "_root", lambda: root)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(
        review_intelligence_alex_resume_on_startup=False,
    ))
    monkeypatch.setattr(jobs, "_launch_alex_auto", lambda _job_id: (_ for _ in ()).throw(AssertionError("must not launch")))
    stopped = []
    monkeypatch.setattr(jobs, "get_alex_acquisition_run", lambda _run_id: {"status": "running"})
    monkeypatch.setattr(jobs, "stop_alex_acquisition_run", lambda run_id: stopped.append(run_id) or {"status": "stopping"})

    assert jobs.recover_alex_auto_jobs() == 1
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["status"] == "paused"
    assert saved["questions"][0]["status"] == "pending"
    assert stopped == ["run_old"]


def test_startup_recovery_saves_completed_remote_run_before_resume(monkeypatch, tmp_path):
    root = tmp_path / "review-data"
    job_id = "22222222-2222-4222-8222-222222222222"
    state_path = root / "jobs" / job_id / "alex_qa" / "auto-run.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({
        "confirmed": True,
        "status": "running",
        "questions": [
            {"id": "AQ001", "question": "Q1", "status": "completed"},
            {"id": "AQ002", "question": "Q2", "status": "running", "hermes_run_id": "run_done"},
            {"id": "AQ003", "question": "Q3", "status": "pending"},
        ],
    }), encoding="utf-8")
    monkeypatch.setattr(jobs, "_root", lambda: root)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(review_intelligence_alex_resume_on_startup=True))
    monkeypatch.setattr(jobs, "get_alex_acquisition_run", lambda _run_id: {"status": "completed", "output": "{}"})
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "A2"})
    saved_rows = []
    monkeypatch.setattr(jobs, "store_alex_qa", lambda _job_id, rows, _source: saved_rows.extend(rows))
    launched = []
    monkeypatch.setattr(jobs, "_launch_alex_auto", lambda recovered_job_id: launched.append(recovered_job_id))

    assert jobs.recover_alex_auto_jobs() == 1

    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["questions"][1]["status"] == "completed"
    assert saved["questions"][1]["answer_saved"] is True
    assert saved_rows[0]["answer"] == "A2"
    assert launched == [job_id]


def _alex_settings(timeout=1):
    return SimpleNamespace(hermes_agent_timeout_seconds=timeout, review_intelligence_queue_poll_seconds=0.01)


def test_collect_question_rebuilds_run_after_gateway_lost_it(monkeypatch, tmp_path):
    """网关重启后旧 run_id 永远 404：必须丢掉断点并重新采集，而不是每次都失败。"""
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: _alex_settings())
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs.time, "sleep", lambda *_args: None)
    started = []

    def _start(context):
        started.append(context)
        return {"run_id": f"run_new{len(started)}", "status": "started"}

    monkeypatch.setattr(jobs, "start_alex_acquisition_run", _start)

    def _get(run_id):
        if run_id == "run_dead":
            raise RuntimeError(
                'Hermes Runs API HTTP 404: {"error": {"message": "Run not found: run_dead", '
                '"code": "run_not_found"}}'
            )
        return {"run_id": run_id, "status": "completed", "output": "{}"}

    monkeypatch.setattr(jobs, "get_alex_acquisition_run", _get)
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "重建后的回答"})
    stopped = []
    monkeypatch.setattr(jobs, "stop_alex_acquisition_run", lambda run_id: stopped.append(run_id) or {"status": "stopping"})

    item = {"id": "AQ007", "hermes_run_id": "run_dead", "hermes_status": "running"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "重建后的回答"
    assert len(started) == 1
    assert item["hermes_run_id"] == "run_new1"
    assert stopped == []  # 已丢失的 run 无可停：不该再打注定 404 的 stop 请求


def test_collect_question_survives_transient_poll_failures(monkeypatch, tmp_path):
    """两次轮询抖动不能丢回答：run 仍在跑，回答稍后才可取回。"""
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: _alex_settings())
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs.time, "sleep", lambda *_args: None)
    monkeypatch.setattr(jobs, "start_alex_acquisition_run", lambda _context: {"run_id": "run_1", "status": "started"})
    calls = {"n": 0}

    def _get(run_id):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("Hermes Runs API连接失败：<urlopen error timed out>")
        return {"run_id": run_id, "status": "completed", "output": "{}"}

    monkeypatch.setattr(jobs, "get_alex_acquisition_run", _get)
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "抖动后取回的回答"})

    item = {"id": "AQ007"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "抖动后取回的回答"
    assert calls["n"] == 3


def test_collect_question_stops_orphan_run_when_poll_keeps_failing(monkeypatch, tmp_path):
    """轮询持续失败到底：停掉远端 run，不留孤儿采集，题目标失败可续跑。"""
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: _alex_settings())
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs.time, "sleep", lambda *_args: None)
    monkeypatch.setattr(jobs, "start_alex_acquisition_run", lambda _context: {"run_id": "run_1", "status": "started"})
    monkeypatch.setattr(
        jobs,
        "get_alex_acquisition_run",
        lambda _run_id: (_ for _ in ()).throw(RuntimeError("Hermes Runs API连接失败：<urlopen error timed out>")),
    )
    stopped = []
    monkeypatch.setattr(jobs, "stop_alex_acquisition_run", lambda run_id: stopped.append(run_id) or {"status": "stopping"})

    item = {"id": "AQ007"}
    with pytest.raises(RuntimeError):
        jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert stopped == ["run_1"]


def _fake_clock(step=5.0):
    """每次调用 monotonic 前进 step 秒，让空闲/硬上限判定在测试里真的跑到。"""
    state = {"t": 0.0}

    def _monotonic():
        state["t"] += step
        return state["t"]

    return _monotonic


def test_idle_run_is_stopped_and_answer_rescued_from_session_log(monkeypatch, tmp_path):
    """真卡死（长时间零进展）：停掉该 run，并先从 Hermes 会话记录抢救已产出的回答。"""
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: _alex_settings())
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs.time, "sleep", lambda *_args: None)
    monkeypatch.setattr(jobs.time, "monotonic", _fake_clock())
    monkeypatch.setattr(jobs, "start_alex_acquisition_run", lambda _context: {"run_id": "run_1", "status": "started"})
    monkeypatch.setattr(jobs, "recover_alex_acquisition_answer", lambda _run_id: {"response": "会话记录里的回答"})
    # 状态一直 running 且 updated_at 不变 -> 零进展
    monkeypatch.setattr(
        jobs, "get_alex_acquisition_run",
        lambda rid: {"run_id": rid, "status": "running", "updated_at": 111.0},
    )
    stopped = []
    monkeypatch.setattr(jobs, "stop_alex_acquisition_run", lambda rid: stopped.append(rid) or {"status": "stopping"})

    item = {"id": "AQ006"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "会话记录里的回答"
    assert stopped == ["run_1"]  # 卡死的 run 被停掉，不留孤儿
    assert item["hermes_status"] == "recovered"


def test_long_but_progressing_run_is_not_killed(monkeypatch, tmp_path):
    """长但一直在进展的 run 不能被掐：旧代码 600 秒总时长上限会白丢回答。"""
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: _alex_settings())
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs.time, "sleep", lambda *_args: None)
    monkeypatch.setattr(jobs.time, "monotonic", _fake_clock())
    monkeypatch.setattr(jobs, "start_alex_acquisition_run", lambda _context: {"run_id": "run_1", "status": "started"})
    monkeypatch.setattr(jobs, "recover_alex_acquisition_answer", lambda _run_id: None)
    polls = {"n": 0}

    def _get(rid):
        polls["n"] += 1
        if polls["n"] < 80:  # 80 次 × 10 秒 ≈ 800 秒，明显超过旧的 600 秒总上限
            return {"run_id": rid, "status": "running", "updated_at": float(polls["n"])}
        return {"run_id": rid, "status": "completed", "updated_at": 999.0, "output": "{}"}

    monkeypatch.setattr(jobs, "get_alex_acquisition_run", _get)
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "长跑后的回答"})
    stopped = []
    monkeypatch.setattr(jobs, "stop_alex_acquisition_run", lambda rid: stopped.append(rid) or {"status": "stopping"})

    item = {"id": "AQ007"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "长跑后的回答"
    assert polls["n"] == 80
    assert stopped == []


def test_collect_question_recovers_answer_from_session_log_when_run_lost(monkeypatch, tmp_path):
    """网关重启后 run 404：先从 Hermes 会话记录零成本取回回答，不重新采集。"""
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: _alex_settings())
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs.time, "sleep", lambda *_args: None)
    monkeypatch.setattr(
        jobs,
        "get_alex_acquisition_run",
        lambda _run_id: (_ for _ in ()).throw(
            RuntimeError('Hermes Runs API HTTP 404: {"error": {"code": "run_not_found"}}')
        ),
    )
    monkeypatch.setattr(jobs, "recover_alex_acquisition_answer", lambda run_id: {
        "question": "是否耐用？", "response": "会话记录里的回答", "recovered_from_run": run_id,
    })
    monkeypatch.setattr(
        jobs,
        "start_alex_acquisition_run",
        lambda _context: (_ for _ in ()).throw(AssertionError("已取回回答，不应重新采集")),
    )

    item = {"id": "AQ007", "hermes_run_id": "run_dead", "hermes_status": "running"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "会话记录里的回答"
    assert item["hermes_run_id"] == "run_dead"  # 保留原 run，便于追溯
    assert item["hermes_status"] == "recovered"


def test_collect_question_rebuilds_when_session_log_has_no_answer(monkeypatch, tmp_path):
    """会话记录里也找不到回答时，才重建采集。"""
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_settings", lambda: _alex_settings())
    monkeypatch.setattr(jobs, "_alex_should_stop", lambda _job_id: "")
    monkeypatch.setattr(jobs.time, "sleep", lambda *_args: None)
    monkeypatch.setattr(jobs, "recover_alex_acquisition_answer", lambda _run_id: None)
    started = []

    def _start(context):
        started.append(context)
        return {"run_id": "run_new1", "status": "started"}

    monkeypatch.setattr(jobs, "start_alex_acquisition_run", _start)

    def _get(run_id):
        if run_id == "run_dead":
            raise RuntimeError('Hermes Runs API HTTP 404: {"code": "run_not_found"}')
        return {"run_id": run_id, "status": "completed", "output": "{}"}

    monkeypatch.setattr(jobs, "get_alex_acquisition_run", _get)
    monkeypatch.setattr(jobs, "parse_alex_acquisition_run", lambda _result: {"response": "重采的回答"})

    item = {"id": "AQ007", "hermes_run_id": "run_dead"}
    result = jobs._alex_collect_question("job-1", item, "是否耐用？")

    assert result["response"] == "重采的回答"
    assert len(started) == 1
    assert item["hermes_run_id"] == "run_new1"


def test_acquisition_instructions_ban_image_tools():
    """禁止把图片送进模型：deepseek 收到图片会 400，整题拿不到回答（今天 13:18 实测）。"""
    from app.integrations.hermes_agent import _alex_acquisition_instructions

    text = _alex_acquisition_instructions()

    assert "禁止使用任何会把图片送进模型的工具" in text
    assert "vision_analyze" in text


def test_auto_preflight_reports_gateway_offline(monkeypatch, tmp_path):
    """Gateway 由开发人员手动启动：没起网关时要给出可读原因，而不是中途连接失败。"""
    skill_root = tmp_path / "amazon-alexa-qa"
    skill_root.mkdir()
    (skill_root / "SKILL.md").write_text("# skill", encoding="utf-8")
    settings = SimpleNamespace(
        review_intelligence_alex_auto_enabled=True,
        hermes_agent_base_url_stripped="http://127.0.0.1:8642/v1",
        hermes_agent_api_key="k" * 32,
        review_intelligence_alex_skill_root=str(skill_root),
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "probe_alex_gateway", lambda: (False, "Hermes Runs API连接失败：connection refused"))

    ready, message = jobs._alex_gateway_preflight()

    assert ready is False
    assert "手动启动" in message
    assert "续跑" in message


def test_auto_preflight_passes_when_gateway_is_online(monkeypatch, tmp_path):
    skill_root = tmp_path / "amazon-alexa-qa"
    skill_root.mkdir()
    (skill_root / "SKILL.md").write_text("# skill", encoding="utf-8")
    settings = SimpleNamespace(
        review_intelligence_alex_auto_enabled=True,
        hermes_agent_base_url_stripped="http://127.0.0.1:8642/v1",
        hermes_agent_api_key="k" * 32,
        review_intelligence_alex_skill_root=str(skill_root),
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "probe_alex_gateway", lambda: (True, ""))

    ready, _message = jobs._alex_gateway_preflight()

    assert ready is True
