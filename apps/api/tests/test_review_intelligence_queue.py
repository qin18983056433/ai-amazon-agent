from __future__ import annotations

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.schemas.review_intelligence import ReviewJobOptions
from app.services import review_intelligence_jobs as jobs


def test_process_probe_does_not_terminate_live_process():
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert jobs._process_is_alive(process.pid) is True
        time.sleep(0.1)
        assert process.poll() is None
        assert jobs._process_is_alive(process.pid) is True
        assert process.poll() is None
    finally:
        process.terminate()
        process.wait(timeout=5)
    assert jobs._process_is_alive(process.pid) is False


def test_atomic_cache_publish_survives_concurrent_writers(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    target = tmp_path / "shared" / "reviews.csv"
    first.write_text("source,review\nfirst,A\n", encoding="utf-8")
    second.write_text("source,review\nsecond,B\n", encoding="utf-8")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda source: jobs._copy_atomic(source, target), (first, second)))

    assert results == [True, True]
    assert target.read_text(encoding="utf-8") in {
        first.read_text(encoding="utf-8"),
        second.read_text(encoding="utf-8"),
    }
    assert list(target.parent.glob("*.tmp")) == []


def test_status_updates_do_not_lose_concurrent_fields(monkeypatch, tmp_path):
    (tmp_path / "status.json").write_text(
        json.dumps({"job_id": "job-1", "status": "running", "metrics": {}}), encoding="utf-8"
    )
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda item: jobs._update("job-1", **item), ({"processed": 10}, {"message": "alive"})))

    status = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert status["processed"] == 10
    assert status["message"] == "alive"


def test_error_message_redacts_mcp_query_credentials():
    message = jobs._safe_error_message(
        "429 for https://provider.invalid/mcp?mcp_token=sensitive&site=US"
    )
    assert "sensitive" not in message
    assert "mcp_token=[REDACTED]" in message
    assert "site=US" in message


def test_protocol_failure_is_detected_from_checkpoint(tmp_path):
    (tmp_path / "checkpoint.json").write_text(
        json.dumps({"batches": {"batch-1": {
            "status": "failed",
            "error": "ProviderProtocolError: output reviews must be an array",
        }}}),
        encoding="utf-8",
    )
    assert jobs._has_model_protocol_failure(tmp_path) is True


def test_model_scheduling_and_output_limits_are_bounded(tmp_path):
    flash = ReviewJobOptions(product_asin="B000000001", model_choice="deepseek_v4_flash", max_reviews_per_batch=25, concurrency=4)
    pro = ReviewJobOptions(product_asin="B000000001", model_choice="deepseek_v4_pro", max_reviews_per_batch=25, concurrency=4)
    local = ReviewJobOptions(product_asin="B000000001", model_choice="local_qwen", max_reviews_per_batch=25, concurrency=4)
    gpt = ReviewJobOptions(product_asin="B000000001", model_choice="gpt_5_6_sol", max_reviews_per_batch=50, concurrency=4)
    assert jobs._runtime_scheduling(flash) == (25, 4)
    assert jobs._runtime_scheduling(pro) == (25, 4)
    assert jobs._runtime_scheduling(local) == (15, 2)
    assert jobs._runtime_scheduling(gpt) == (20, 4)
    assert jobs._model_output_token_limits(tmp_path, "deepseek_v4_flash") == (32000, 64000)
    assert jobs._model_output_token_limits(tmp_path, "local_qwen") == (32000, 48000)


def options(**changes) -> ReviewJobOptions:
    return ReviewJobOptions(product_asin="B012345678", **changes)


def test_overview_summary_combines_same_parent_label_across_asins():
    payload = {
        "模型执行状态": {"completed_reviews": 100},
        "aggregates": [
            {"asin": "B000000001", "type": "pain_point", "canonical_en": "bending", "canonical_zh": "容易弯曲", "mention_count": 8},
            {"asin": "B000000002", "type": "pain_point", "canonical_en": "bending", "canonical_zh": "容易弯曲", "mention_count": 7},
            {"asin": "B000000001", "type": "scenario", "canonical_en": "fence securing", "canonical_zh": "固定围栏", "mention_count": 6},
            {"asin": "B000000002", "type": "scenario", "canonical_en": "fence securing", "canonical_zh": "固定围栏", "mention_count": 9},
        ],
    }

    summary = jobs._build_summary(payload)

    assert summary["top_pains"][0] == {
        "name": "容易弯曲", "count": 15, "rate": 1.0,
        "reason": "", "type": "pain_point", "fine_labels": [],
    }
    assert summary["top_scenes"][0] == {
        "name": "固定围栏", "count": 15, "rate": 1.0,
        "reason": "", "type": "scenario", "fine_labels": [],
    }
    assert summary["kpis"]["core_scenes"] == 1


def test_overview_top_keeps_product_and_competitor_combined_when_zh_translation_varies():
    payload = {
        "模型执行状态": {"completed_reviews": 100},
        "aggregates": [
            {"asin": "PRODUCT", "type": "scenario", "canonical_en": "pet enclosure", "canonical_zh": "宠物围栏固定", "mention_count": 12},
            {"asin": "COMPETITOR", "type": "scenario", "canonical_en": "PET ENCLOSURE", "canonical_zh": "宠物与牲畜圈养", "mention_count": 8},
            {"asin": "COMPETITOR", "type": "scenario", "canonical_en": "boundary marking", "canonical_zh": "边界标记", "mention_count": 9},
        ],
    }

    summary = jobs._build_summary(payload)

    assert summary["kpis"]["core_scenes"] == 2
    assert summary["top_scenes"][0]["name"] == "宠物围栏固定"
    assert summary["top_scenes"][0]["count"] == 20
    assert summary["top_scenes"][0]["rate"] == 20 / 29
    assert summary["top_scenes"][1]["name"] == "边界标记"


def test_core_differences_rank_supported_gaps_not_raw_outliers():
    payload = {
        "模型执行状态": {"completed_reviews": 200},
        "comparison": [
            {"canonical_zh": "低样本大差异", "type_zh": "场景", "difference": 0.30, "comparison_score": 0.0, "comparison_eligible": False},
            {"canonical_zh": "可靠差异", "type_zh": "场景", "difference": -0.08, "comparison_score": 0.04, "comparison_eligible": True,
             "product_rate": 0.12, "competitor_average_rate": 0.20, "product_mentions": 12, "product_review_total": 100,
             "competitor_mentions": 20, "competitor_review_total": 100},
            {"canonical_zh": "次要差异", "type_zh": "痛点", "difference": 0.12, "comparison_score": 0.01, "comparison_eligible": True},
        ],
    }
    differences = jobs._build_summary(payload)["core_differences"]
    assert [item["name"] for item in differences] == ["可靠差异", "次要差异"]
    assert differences[0]["type_zh"] == "场景"
    assert differences[0]["competitor_rate"] == 0.20


def test_removed_frontend_modes_are_rejected_and_50_reviews_is_supported():
    assert options(max_reviews_per_asin=50).max_reviews_per_asin == 50
    with pytest.raises(ValueError):
        options(analysis_mode="INCREMENTAL")
    with pytest.raises(ValueError):
        options(variant_mode="merge_parent")


def test_dynamic_limits_are_model_specific():
    assert jobs._runtime_scheduling(options(model_choice="local_qwen", max_reviews_per_batch=25, concurrency=4)) == (15, 2)
    assert jobs._runtime_scheduling(options(model_choice="deepseek_v4_1_flash", max_reviews_per_batch=50, concurrency=4)) == (50, 4)
    assert jobs._runtime_scheduling(options(model_choice="deepseek_v4_flash", max_reviews_per_batch=25, concurrency=4)) == (25, 4)
    assert jobs._runtime_scheduling(options(model_choice="deepseek_v4_pro", max_reviews_per_batch=25, concurrency=4)) == (25, 4)
    assert jobs._runtime_scheduling(options(model_choice="deepseek_v4_pro", max_reviews_per_batch=25, concurrency=4, dynamic_scheduling=False)) == (25, 4)
    assert jobs._runtime_scheduling(options(model_choice="gpt_5_6_sol", max_reviews_per_batch=50, concurrency=4)) == (20, 4)
    assert jobs._queue_lane(options(model_choice="gpt_5_6_sol")) == "cloud"


def test_v4_1_flash_and_legacy_flash_are_supported_and_local_is_the_default_model():
    assert options(model_choice="deepseek_v4_1_flash").model_choice == "deepseek_v4_1_flash"
    assert options(model_choice="deepseek_v4_flash").model_choice == "deepseek_v4_flash"
    assert options().model_choice == "local_qwen"
    assert options().variant_mode == "separate_children"


def test_competitor_asins_split_chinese_delimiters_and_validate():
    parsed = options(competitor_asins=["B000000001、B000000002，B000000003 B000000004"])
    assert parsed.competitor_asins == ["B000000001", "B000000002", "B000000003", "B000000004"]
    with pytest.raises(ValueError, match="ASIN必须是10位"):
        options(competitor_asins=["B000000001、NOT-AN-ASIN"])


def test_local_skill_worker_is_default_checkpoint_owner():
    assert options().hermes_rescue is False


def test_persisted_queued_job_is_discovered_after_restart(tmp_path):
    job_dir = tmp_path / "job-1"
    job_dir.mkdir()
    (job_dir / "options.json").write_text(options().model_dump_json(), encoding="utf-8")
    (job_dir / "status.json").write_text(json.dumps({"job_id": "job-1", "status": "queued", "stage": "queued"}), encoding="utf-8")

    records = jobs._load_persisted_queue_records(tmp_path)

    assert len(records) == 1
    assert records[0][1]["status"] == "queued"
    assert jobs._queue_lane(records[0][2]) == "local"


def test_stale_hermes_dispatch_is_requeued_without_changing_model(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "queued", "stage": "dispatching_agent",
        "updated_at": (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(),
        "metrics": {},
    }
    settings = SimpleNamespace(
        review_intelligence_dispatch_stale_seconds=60,
        review_intelligence_worker_stale_seconds=3600,
        review_intelligence_hermes_rescue_max_attempts=2,
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_append_audit_event", lambda *_args, **_kwargs: None)

    job_options = options(model_choice="deepseek_v4_1_flash", execution_owner="hermes", hermes_rescue=True)
    assert jobs._reconcile_stale_record(tmp_path, state, job_options) is True
    assert state["status"] == "queued"
    assert state["stage"] == "queued"
    assert state["metrics"]["automatic_restarts"] == 1
    assert job_options.model_choice == "deepseek_v4_1_flash"


def test_dead_worker_completes_user_pause_without_requeue(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "pause_requested", "stage": "pause_requested",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "metrics": {"worker_execution_pid": 999999},
    }
    settings = SimpleNamespace(
        review_intelligence_dispatch_stale_seconds=60,
        review_intelligence_worker_stale_seconds=3600,
        review_intelligence_hermes_rescue_max_attempts=2,
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "_process_is_alive", lambda _pid: False)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_append_audit_event", lambda *_args, **_kwargs: None)

    assert jobs._reconcile_stale_record(tmp_path, state, options(execution_owner="hermes", hermes_rescue=True)) is True
    assert state["status"] == "paused"
    assert state["stage"] == "paused"
    assert state["metrics"]["automatic_restarts"] == 0


def test_cancel_only_accepts_waiting_queue(monkeypatch):
    updates = {}
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: {"status": "queued", "stage": "queued", "metrics": {"queue_position": 2}})
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: updates.update(changes) or changes)

    result = jobs.cancel_queued_job("job-1")

    assert result["status"] == "cancelled"
    assert "queue_position" not in result["metrics"]


def test_pause_running_job_requests_cooperative_pause(monkeypatch):
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: {"status": "running", "stage": "model", "metrics": {}})
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: changes)
    monkeypatch.setattr(jobs, "_stop_alex_auto", lambda *_args, **_kwargs: None)

    result = jobs.pause_running_job("job-1")

    assert result["status"] == "pause_requested"
    assert result["stage"] == "pause_requested"


def test_abandon_running_job_stops_worker_and_keeps_terminal_state(monkeypatch, tmp_path):
    state = {"status": "running", "stage": "model", "metrics": {"worker_execution_pid": 1234, "queue_position": 1}}
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: state)
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_write_json", lambda *_args, **_kwargs: None)
    stopped = []
    monkeypatch.setattr(jobs, "_terminate_worker_process", lambda status: stopped.append(status) or True)

    result = jobs.abandon_job("job-1")

    assert result["status"] == "abandoned"
    assert result["stage"] == "abandoned"
    assert result["metrics"]["worker_process_stopped"] is True
    assert "queue_position" not in result["metrics"]
    assert stopped


def test_abandoned_job_cannot_be_resumed(monkeypatch):
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: {"status": "abandoned", "stage": "abandoned", "metrics": {}})

    with pytest.raises(ValueError, match="已放弃"):
        jobs.retry_codex_dispatch("job-1")


def test_live_hermes_worker_is_not_mistaken_for_stale_uuid_dispatch(monkeypatch, tmp_path):
    original = options(model_choice="local_qwen", execution_owner="hermes")
    options_path = tmp_path / "options.json"
    options_path.write_text(original.model_dump_json(), encoding="utf-8")
    state = {
        "status": "running", "stage": "model", "updated_at": "2026-09-16T00:00:00+00:00",
        "metrics": {"agent_execution_id": "not-a-pid-uuid", "worker_execution_pid": 1234},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_process_is_alive", lambda pid: pid == 1234)
    dispatched = []
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: dispatched.append(True))

    with pytest.raises(ValueError, match="没有可恢复"):
        jobs.retry_codex_dispatch("job-1", model_choice="deepseek_v4_1_flash")

    assert not dispatched
    assert options_path.read_text(encoding="utf-8") == original.model_dump_json()


def test_recent_hermes_dispatch_uuid_does_not_enable_duplicate_claim(monkeypatch, tmp_path):
    state = {
        "status": "queued", "stage": "dispatching_agent",
        "metrics": {"agent_execution_id": "thread-uuid", "worker_execution_pid": None},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    dispatched = []
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: dispatched.append(True))

    with pytest.raises(ValueError, match="没有可恢复"):
        jobs.retry_codex_dispatch("job-1", execution_owner="hermes")

    assert not dispatched


def test_paused_job_waits_for_old_worker_exit_before_hermes_resume(monkeypatch, tmp_path):
    run_dir = tmp_path / "skill-workspace" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    (tmp_path / "options.json").write_text(options().model_dump_json(), encoding="utf-8")
    state = {"status": "paused", "stage": "paused", "metrics": {"resume_run_dir": str(run_dir), "worker_execution_pid": 1234}}
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_process_is_alive", lambda pid: pid == 1234)
    dispatched = []
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: dispatched.append(True))

    with pytest.raises(ValueError, match="旧工作进程仍在运行"):
        jobs.retry_codex_dispatch("job-1", execution_owner="hermes")

    assert not dispatched


def test_manual_resume_enables_safe_consolidation_after_invalid_json(monkeypatch, tmp_path):
    run_dir = tmp_path / "skill-workspace" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    for name in ("manifest.json", "checkpoint.json"):
        (run_dir / name).write_text("{}", encoding="utf-8")
    (run_dir / "batch-plan.jsonl").write_text("", encoding="utf-8")
    (run_dir / "raw-reviews.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "options.json").write_text(options().model_dump_json(), encoding="utf-8")
    state = {
        "status": "failed", "stage": "failed",
        "error": "label model returned invalid JSON",
        "metrics": {"failure_stage": "aggregation", "resume_run_dir": str(run_dir)},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: state.update(dispatched=True))

    result = jobs.retry_codex_dispatch("job-1")

    assert result["metrics"]["consolidation_safe_mode"] is True
    assert result["metrics"]["consolidation_concurrency"] == 1
    assert result["dispatched"] is True


@pytest.mark.parametrize(("requested_model", "changed"), [
    ("deepseek_v4_pro", False), ("deepseek_v4_flash", True),
])
def test_resume_records_only_explicit_model_change(monkeypatch, tmp_path, requested_model, changed):
    run_dir = tmp_path / "skill-workspace" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    for name in ("manifest.json", "checkpoint.json"):
        (run_dir / name).write_text("{}", encoding="utf-8")
    (run_dir / "batch-plan.jsonl").write_text("", encoding="utf-8")
    (run_dir / "raw-reviews.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "options.json").write_text(
        options(model_choice="deepseek_v4_pro").model_dump_json(), encoding="utf-8",
    )
    state = {
        "status": "paused", "stage": "paused", "error": None,
        "metrics": {"resume_run_dir": str(run_dir), "pause_from_stage": "model"},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: state.update(dispatched=True))

    result = jobs.retry_codex_dispatch("job-1", model_choice=requested_model)

    assert result["metrics"]["resume_model_changed"] is changed


def test_legacy_paused_checkpoint_is_discoverable_for_resume(monkeypatch, tmp_path):
    job_dir = tmp_path / "jobs" / "job-1"
    run_dir = job_dir / "skill-workspace" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    for name in ("manifest.json", "checkpoint.json"):
        (run_dir / name).write_text("{}", encoding="utf-8")
    (run_dir / "batch-plan.jsonl").write_text("", encoding="utf-8")
    (run_dir / "raw-reviews.jsonl").write_text("", encoding="utf-8")
    status = {"job_id": "job-1", "status": "failed", "stage": "paused_checkpoint", "metrics": {}}
    options_path = job_dir / "options.json"
    options_path.write_text(options().model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: job_dir)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: status)
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: status.update(changes) or status)
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: status.update({"dispatched": True}))

    result = jobs.retry_codex_dispatch("job-1")

    assert result["metrics"]["resume_run_dir"] == str(run_dir)
    assert result["dispatched"] is True


def test_failed_mcp_fetch_can_resume_without_skill_checkpoint(monkeypatch, tmp_path):
    job_dir = tmp_path / "job-1"
    stream = job_dir / "mcp-stream" / "B012345678"
    stream.mkdir(parents=True)
    (stream / "reviews.ndjson").write_text('{"page":1,"row_count":10}\n', encoding="utf-8")
    (job_dir / "options.json").write_text(options(source_mode="mcp").model_dump_json(), encoding="utf-8")
    state = {
        "job_id": "job-1", "status": "failed", "stage": "failed",
        "metrics": {"failure_stage": "fetching_mcp"},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: job_dir)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: state.update(dispatched=True))

    result = jobs.retry_codex_dispatch("job-1")

    assert result["dispatched"] is True


@pytest.mark.parametrize("error", [
    "Expecting value: line 1 column 1 (char 0)",
    "MCP返回空响应（已尝试2次，可从断点续跑）",
])
def test_failed_xydc_empty_response_can_resume_from_cached_enrichment(monkeypatch, tmp_path, error):
    job_dir = tmp_path / "job-1"
    job_dir.mkdir(parents=True)
    (job_dir / "options.json").write_text(options(source_mode="mcp").model_dump_json(), encoding="utf-8")
    state = {
        "job_id": "job-1", "status": "failed", "stage": "failed", "error": error,
        "metrics": {"failure_stage": "fetching_xydc"},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: job_dir)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: state.update(dispatched=True))

    result = jobs.retry_codex_dispatch("job-1")

    assert result["dispatched"] is True


def test_empty_shared_mcp_cache_is_not_restored_or_published(monkeypatch, tmp_path):
    job_dir = tmp_path / "jobs" / "job-1"
    cache_root = tmp_path / "root"
    opts = options(source_mode="mcp")
    monkeypatch.setattr(jobs, "_root", lambda: cache_root)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: job_dir)
    cache = jobs._mcp_cache_dir(opts, opts.product_asin)
    cache.mkdir(parents=True)
    (cache / "metadata.json").write_text(json.dumps({"created_at": "2026-09-04T00:00:00+00:00"}), encoding="utf-8")
    (cache / "reviews.csv").write_text("ASIN,内容\n", encoding="utf-8")

    assert jobs._restore_mcp_cache("job-1", opts) == []

    source = job_dir / "inputs" / f"mcp-{opts.product_asin}.csv"
    source.parent.mkdir(parents=True)
    source.write_text("ASIN,内容\n", encoding="utf-8")
    jobs._publish_mcp_cache("job-1", opts)
    assert jobs._csv_data_row_count(cache / "reviews.csv") == 0


def test_review_cache_key_is_independent_of_time_window(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_root", lambda: tmp_path)
    twelve_months = options(source_mode="mcp", time_window="12m")
    all_time = options(source_mode="mcp", time_window="all")

    assert jobs._mcp_cache_dir(twelve_months, twelve_months.product_asin) == jobs._mcp_cache_dir(
        all_time, all_time.product_asin,
    )


def test_variant_probe_detects_shared_parent_pool():
    shared = [{"reviewId": f"R{index}", "content": f"review {index}"} for index in range(10)]
    strategy, metrics = jobs._classify_variant_review_samples({
        "B000000001": list(shared), "B000000002": list(shared), "B000000003": list(shared),
    })

    assert strategy == "parent_route"
    assert metrics["reason"] == "shared_parent_review_pool"


def test_variant_probe_detects_independent_child_pools():
    strategy, metrics = jobs._classify_variant_review_samples({
        "B000000001": [{"reviewId": f"A{index}"} for index in range(10)],
        "B000000002": [{"reviewId": f"B{index}"} for index in range(10)],
        "B000000003": [{"reviewId": f"C{index}"} for index in range(10)],
    })

    assert strategy == "child_direct"
    assert metrics["reason"] == "independent_child_review_pools"


def test_variant_probe_falls_back_when_evidence_is_ambiguous():
    strategy, metrics = jobs._classify_variant_review_samples({
        "B000000001": [{"reviewId": "R1"}, {"reviewId": "R2"}],
        "B000000002": [{"reviewId": "R2"}, {"reviewId": "R3"}],
    })

    assert strategy == "parent_route"
    assert metrics["reason"] == "ambiguous_probe_fallback"


def test_direct_child_fetch_writes_auditable_unique_assignments(monkeypatch, tmp_path):
    job_dir = tmp_path / "job-1"
    inputs = job_dir / "inputs"
    inputs.mkdir(parents=True)
    child = "B000000001"
    (inputs / f"mcp-{child}.csv").write_text(
        "ASIN,评论ID,型号,内容\nB000000001,R1,Small,one\nB000000001,R2,Small,two\n",
        encoding="utf-8-sig",
    )
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: job_dir)

    jobs._append_direct_variant_audit("job-1", {"B000000099": [child]})

    payload = json.loads((job_dir / "enrichment" / "子体归属数据.json").read_text(encoding="utf-8"))
    assert payload["子体分类概览"][0]["归属评论数"] == 2
    assert [row["归属子ASIN"] for row in payload["评论子体归属"]] == [child, child]
    assert {row["归属状态"] for row in payload["评论子体归属"]} == {"direct"}


def test_variant_probe_is_cached_and_seeds_independent_first_pages(monkeypatch, tmp_path):
    class FakeClient:
        def __init__(self):
            self.request_count = 0

        def call_tool(self, _name, arguments):
            self.request_count += 1
            prefix = arguments["asin"][-1]
            return {"data": {"reviews": [
                {"reviewId": f"{prefix}-{index}", "content": f"review {prefix}-{index}"}
                for index in range(10)
            ], "total": 10}}

    root = tmp_path / "root"
    job_dir = root / "jobs" / "job-1"
    monkeypatch.setattr(jobs, "_root", lambda: root)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: job_dir)
    monkeypatch.setattr(jobs.time, "sleep", lambda _seconds: None)
    opts = options(source_mode="mcp", variant_mode="separate_children")
    children = ["B000000001", "B000000002", "B000000003"]
    client = FakeClient()

    strategy, metrics = jobs._detect_variant_fetch_strategy(
        "job-1", opts, client, "B000000099", children,
    )
    second_client = FakeClient()
    cached_strategy, cached_metrics = jobs._detect_variant_fetch_strategy(
        "job-1", opts, second_client, "B000000099", children,
    )

    assert strategy == cached_strategy == "child_direct"
    assert metrics["mcp_requests"] == 3
    assert cached_metrics["cache_hit"] is True
    assert second_client.request_count == 0
    assert all((job_dir / "mcp-stream" / child / "reviews.ndjson").is_file() for child in children)


def test_complete_legacy_review_cache_is_reused_across_time_windows(monkeypatch, tmp_path):
    cache_root = tmp_path / "root"
    job_dir = tmp_path / "jobs" / "job-1"
    cache = cache_root / "mcp-cache" / "legacy-time-specific-key"
    stream = cache / "stream"
    stream.mkdir(parents=True)
    opts = options(source_mode="mcp", time_window="12m", max_reviews_per_asin=500)
    (cache / "metadata.json").write_text(json.dumps({
        "source_job_id": "legacy-job", "asin": opts.product_asin,
        "marketplace": opts.marketplace, "time_window": "36m",
        "max_reviews": 500, "created_at": jobs.datetime.now(jobs.timezone.utc).isoformat(),
    }), encoding="utf-8")
    (cache / "reviews.csv").write_text(
        "ASIN,内容\nB012345678,first\nB012345678,second\n", encoding="utf-8",
    )
    (stream / "checkpoint.json").write_text(json.dumps({
        "completed": True, "accepted_partial": False, "total_available": 2,
    }), encoding="utf-8")
    monkeypatch.setattr(jobs, "_root", lambda: cache_root)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: job_dir)

    hits = jobs._restore_mcp_cache("job-1", opts)

    assert hits[0]["source_job_id"] == "legacy-job"
    assert jobs._csv_data_row_count(job_dir / "inputs" / f"mcp-{opts.product_asin}.csv") == 2


def test_aggregation_retry_switches_the_whole_pipeline_model(monkeypatch, tmp_path):
    run_dir = tmp_path / "skill-workspace" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    for name, content in {
        "manifest.json": "{}", "checkpoint.json": "{}",
        "batch-plan.jsonl": "", "raw-reviews.jsonl": "",
    }.items():
        (run_dir / name).write_text(content, encoding="utf-8")
    original = options(model_choice="deepseek_v4_flash")
    (tmp_path / "options.json").write_text(original.model_dump_json(), encoding="utf-8")
    state = {
        "job_id": "job-1", "status": "failed", "stage": "failed",
        "metrics": {"failure_stage": "aggregation", "resume_run_dir": str(run_dir)},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_dispatch_to_agent", lambda _job_id: state.update(dispatched=True))
    monkeypatch.setattr(jobs, "_split_failed_batches", lambda *_args: pytest.fail("aggregation retry must not split review batches"))

    jobs.retry_codex_dispatch("job-1", model_choice="deepseek_v4_pro")

    updated = ReviewJobOptions.model_validate_json((tmp_path / "options.json").read_text(encoding="utf-8"))
    assert updated.model_choice == "deepseek_v4_pro"
    assert state["dispatched"] is True


def test_persisted_job_has_only_one_cross_process_claim(tmp_path):
    job_dir = tmp_path / "job-1"
    job_dir.mkdir()

    assert jobs._claim_persisted_job(job_dir) is True
    assert jobs._claim_persisted_job(job_dir) is False


def test_hermes_claim_does_not_launch_backend_worker(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "queued", "stage": "dispatching_agent",
        "progress": 1, "executor": "hermes", "metrics": {"dispatch_generation": "g-1"},
    }
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_append_audit_event", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(jobs.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("backend must not launch Hermes worker"))

    claimed = jobs.claim_agent_job("job-1", "hermes", "g-1", launch_worker=False)

    assert claimed["status"] == "running"
    assert claimed["metrics"]["hermes_claimed"] is True
    assert claimed["metrics"]["worker_execution_pid"] is None


def test_register_hermes_execution_rejects_duplicate_worker(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "running", "stage": "agent_claimed",
        "progress": 3, "executor": "hermes", "metrics": {
            "dispatch_generation": "g-1", "worker_execution_pid": None,
        },
    }
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_append_audit_event", lambda *_args, **_kwargs: None)

    registered = jobs.register_agent_execution(
        "job-1", executor="hermes", execution_id="321", worker_pid=321,
        dispatch_generation="g-1",
    )
    assert registered["metrics"]["worker_execution_pid"] == 321
    assert registered["metrics"]["hermes_skill_started"] is True

    with pytest.raises(ValueError, match="其他工作进程"):
        jobs.register_agent_execution(
            "job-1", executor="hermes", execution_id="654", worker_pid=654,
            dispatch_generation="g-1",
        )


@pytest.mark.parametrize("source_mode", ["xlsx", "mcp", "mixed"])
def test_all_sources_run_xydc_enrichment(monkeypatch, tmp_path, source_mode):
    calls: list[str] = []

    class FakeXydc:
        request_count = 0

        def __init__(self, *_args):
            pass

        def list_tools(self):
            return {"get_asin_info": {}, "get_asin_keywords": {}}

        def call_asin_tool(self, _tools, name, asin, _marketplace):
            calls.append(name)
            self.request_count += 1
            if name == "get_asin_keywords":
                return {"data": {"list": [{"searchTerm": "tent stakes"}]}}
            return {"data": {"asin": asin}}

    monkeypatch.setattr(jobs, "XydcMCP", FakeXydc)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(xydc_mcp_url="https://example.invalid/mcp"))
    monkeypatch.setattr(jobs, "_root", lambda: tmp_path / "shared-cache")
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: {"metrics": {}})
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: changes)

    result = jobs._fetch_xydc("job-1", options(source_mode=source_mode, fetch_keyword_detail=False))

    assert result == {"B012345678": ["B012345678"]}
    assert calls == ["get_asin_variations", "get_asin_info", "get_asin_keywords"]
    assert (tmp_path / "enrichment" / "商品数据.json").is_file()
    assert (tmp_path / "enrichment" / "关键词数据.json").is_file()


def test_xydc_cache_is_shared_between_jobs_and_refresh_bypasses(monkeypatch, tmp_path):
    calls = 0
    monkeypatch.setattr(jobs, "_root", lambda: tmp_path)
    opts = options(cache_mode="prefer", cache_ttl_hours=24)

    def fetch():
        nonlocal calls
        calls += 1
        return {"data": {"entities": [{"asin": "B012345678"}]}}

    first, first_hit = jobs._xydc_cached_call(opts, "get_asin_info", {"asin": "B012345678"}, fetch)
    second, second_hit = jobs._xydc_cached_call(opts, "get_asin_info", {"asin": "B012345678"}, fetch)
    refreshed, refresh_hit = jobs._xydc_cached_call(
        opts.model_copy(update={"cache_mode": "refresh"}),
        "get_asin_info", {"asin": "B012345678"}, fetch,
    )

    assert first == second == refreshed
    assert (first_hit, second_hit, refresh_hit) == (False, True, False)
    assert calls == 2


def test_xydc_cache_rejects_error_and_empty_payloads(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_root", lambda: tmp_path)
    opts = options(cache_mode="prefer")
    error = {"status": 429, "data": {"error": True, "message": "limited"}}

    _, error_hit = jobs._xydc_cached_call(opts, "get_asin_keywords", {"asin": "B012345678"}, lambda: error)
    _, empty_hit = jobs._xydc_cached_call(opts, "get_asin_keywords", {"asin": "B012345678"}, lambda: {"data": {}})

    assert error_hit is False
    assert empty_hit is False
    assert not (tmp_path / "xydc-cache" / "get_asin_keywords").exists()


def test_sales_enrichment_writes_asin_and_category_trends(monkeypatch, tmp_path):
    class FakeSeller:
        request_count = 1
        def __init__(self, *_args): pass
        def call_tool(self, name, arguments):
            assert name == "asin_sales_trend"
            return {"data": [{"month": "2026-01", "sales": 1200, "salesAmount": 24000}]}

    class FakeXydc:
        def __init__(self, *_args): pass
        def list_tools(self): return {"get_category_market_size_trends": {}}
        def call_category_tool(self, _tools, name, _marketplace, context):
            assert name == "get_category_market_size_trends"
            assert context["category_id"] == "c1"
            return {"data": [{"month": "2026-01", "sales": 50000, "salesAmount": 1000000}]}

    (tmp_path / "xydc-raw").mkdir()
    (tmp_path / "xydc-raw" / "B012345678-商品详情.json").write_text(
        json.dumps({"payload": {"resourceId": "r1", "categoryId": "c1"}}), encoding="utf-8"
    )
    monkeypatch.setattr(jobs, "SellerSpriteMCP", FakeSeller)
    monkeypatch.setattr(jobs, "XydcMCP", FakeXydc)
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(sellersprite_mcp_url="https://example.invalid/mcp", xydc_mcp_url="https://example.invalid/mcp"))
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_root", lambda: tmp_path / "cache-root")
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: {"metrics": {}})
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: changes)

    jobs._fetch_sales_trends("job-1", options(cache_mode="refresh"), ["B012345678"])

    payload = json.loads((tmp_path / "enrichment" / "销量数据.json").read_text(encoding="utf-8"))
    assert payload["ASIN销量趋势"][0]["销量"] == 1200
    assert payload["类目市场趋势"][0]["销量"] == 50000


def test_model_switch_resets_checkpoint_identity_and_batch_outputs(tmp_path):
    run_dir = tmp_path / "run"
    batches = run_dir / "batches"
    batches.mkdir(parents=True)
    output = batches / "batch-1.json"
    output.write_text("{}", encoding="utf-8")
    (run_dir / "manifest.json").write_text(json.dumps({
        "status": "partial_failed", "analysis_identity": {"model_id": "qwen3.8:27b", "model_version": "local", "prompt_version": "extract-v1"},
    }), encoding="utf-8")
    (run_dir / "checkpoint.json").write_text(json.dumps({
        "status": "partial_failed", "execution_version_key": "old", "provider": {"model_id": "qwen3.8:27b"},
        "batches": {"batch-1": {"status": "failed", "attempts": 2, "error": "404", "output_file": str(output)}},
    }), encoding="utf-8")

    assert jobs._reset_run_for_model_switch(run_dir, "deepseek-v4-f", "deepseek-api", "extract-v1") is True

    checkpoint = json.loads((run_dir / "checkpoint.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert checkpoint["batches"]["batch-1"] == {"status": "planned", "attempts": 0}
    assert "execution_version_key" not in checkpoint
    assert not output.exists()
    assert manifest["analysis_identity"]["model_id"] == "deepseek-v4-f"


def test_shared_cache_copy_is_atomically_published(tmp_path):
    source = tmp_path / "source.json"
    target = tmp_path / "cache" / "result.json"
    source.write_text('{"value":1}', encoding="utf-8")

    jobs._copy_atomic(source, target)

    assert target.read_text(encoding="utf-8") == '{"value":1}'
    assert list(target.parent.glob("*.tmp")) == []


def test_completed_batch_model_counts_preserve_mixed_model_provenance(tmp_path):
    run_dir = tmp_path / "run"
    batches = run_dir / "batches"
    batches.mkdir(parents=True)
    (run_dir / "batch-plan.jsonl").write_text(
        '\n'.join([
            json.dumps({"batch_id": "b1", "review_count": 3}),
            json.dumps({"batch_id": "b2", "review_count": 2}),
        ]), encoding="utf-8",
    )
    (batches / "b1.json").write_text(json.dumps({"provider": "deepseek-v4-pro", "reviews": [{}, {}, {}]}), encoding="utf-8")
    (batches / "b2.json").write_text(json.dumps({"provider": "deepseek-v4-f", "reviews": [{}, {}]}), encoding="utf-8")
    (run_dir / "checkpoint.json").write_text(json.dumps({"batches": {
        "b1": {"status": "completed", "output_file": str(batches / "b1.json")},
        "b2": {"status": "completed", "output_file": str(batches / "b2.json")},
    }}), encoding="utf-8")

    assert jobs._completed_batch_model_counts(run_dir) == {
        "deepseek-v4-f": 2, "deepseek-v4-pro": 3,
    }


def test_incomplete_review_crawl_resumes_from_last_persisted_page():
    assert jobs._next_review_page(
        checkpoint_page=12, last_stream_page=11, row_count=110,
        total_available=224, limit=500,
    ) == 12
    assert jobs._review_fetch_incomplete(row_count=110, total_available=224, limit=500) is True


def test_complete_or_unknown_review_crawl_uses_checkpoint_page():
    assert jobs._next_review_page(
        checkpoint_page=12, last_stream_page=11, row_count=224,
        total_available=224, limit=500,
    ) == 13
    assert jobs._review_fetch_incomplete(row_count=0, total_available=None, limit=500) is False


def test_mcp_review_crawl_detects_empty_and_truncated_cache(tmp_path):
    asin = "B012345678"
    stream = tmp_path / "mcp-stream" / asin
    inputs = tmp_path / "inputs"
    stream.mkdir(parents=True)
    inputs.mkdir()
    (inputs / f"mcp-{asin}.csv").write_text("ASIN,内容\nB012345678,one\n", encoding="utf-8")
    (stream / "reviews.ndjson").write_text(json.dumps({
        "page": 1, "payload": {"data": {"total": 2, "items": [{"content": "one"}]}}
    }) + "\n", encoding="utf-8")
    (stream / "checkpoint.json").write_text(json.dumps({"completed": True, "rows": 1}), encoding="utf-8")

    assert jobs._mcp_review_crawl_needs_repair(tmp_path, [asin], 500) is True

    (inputs / f"mcp-{asin}.csv").write_text("ASIN,内容\nB012345678,one\nB012345678,two\n", encoding="utf-8")
    assert jobs._mcp_review_crawl_needs_repair(tmp_path, [asin], 500) is False


def test_mcp_resume_reads_total_from_persisted_stream(tmp_path):
    asin = "B012345678"
    stream = tmp_path / "mcp-stream" / asin
    inputs = tmp_path / "inputs"
    stream.mkdir(parents=True)
    inputs.mkdir()
    (inputs / f"mcp-{asin}.csv").write_text("ASIN,内容\nB012345678,one\n", encoding="utf-8")
    (stream / "reviews.ndjson").write_text(json.dumps({
        "page": 1, "row_count": 1,
        "payload": {"data": {"page": 1, "total": 387, "items": [{"content": "one"}]}},
    }) + "\n", encoding="utf-8")
    (stream / "checkpoint.json").write_text(json.dumps({
        "completed": False, "last_page": 1, "rows": 1, "total_available": 387,
    }), encoding="utf-8")

    assert jobs._mcp_review_crawl_needs_repair(tmp_path, [asin], 500) is True


def test_accepted_partial_mcp_asin_does_not_force_same_task_refetch(tmp_path):
    asin = "B012345678"
    stream = tmp_path / "mcp-stream" / asin
    inputs = tmp_path / "inputs"
    stream.mkdir(parents=True)
    inputs.mkdir()
    (inputs / f"mcp-{asin}.csv").write_text("ASIN,内容\nB012345678,one\n", encoding="utf-8")
    (stream / "checkpoint.json").write_text(json.dumps({
        "completed": False, "accepted_partial": True, "rows": 1,
        "total_available": 10, "empty_page": 2,
    }), encoding="utf-8")

    assert jobs._mcp_review_crawl_needs_repair(tmp_path, [asin], 500) is False


def test_rechunk_unfinished_preserves_completed_and_splits_only_remaining(tmp_path):
    run_dir = tmp_path / "run"
    batches = run_dir / "batches"
    batches.mkdir(parents=True)
    completed_output = batches / "done.json"
    completed_output.write_text("{}", encoding="utf-8")
    rows = [
        {"batch_id": "done", "asin": "B000000001", "review_hashes": [f"d{i}" for i in range(40)], "review_count": 40, "estimated_input_tokens": 4000},
        {"batch_id": "pending", "asin": "B000000001", "review_hashes": [f"p{i}" for i in range(40)], "review_count": 40, "estimated_input_tokens": 4000},
    ]
    (run_dir / "batch-plan.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    (run_dir / "checkpoint.json").write_text(json.dumps({"status": "paused", "batches": {
        "done": {"status": "completed", "output_file": str(completed_output)},
        "pending": {"status": "pending", "attempts": 1},
    }}), encoding="utf-8")
    (run_dir / "manifest.json").write_text(json.dumps({"status": "partial_failed", "batch_count": 2}), encoding="utf-8")

    assert jobs._rechunk_unfinished_batches(run_dir, 20) == 1

    plan = [json.loads(line) for line in (run_dir / "batch-plan.jsonl").read_text(encoding="utf-8").splitlines()]
    checkpoint = json.loads((run_dir / "checkpoint.json").read_text(encoding="utf-8"))
    assert [row["review_count"] for row in plan] == [40, 20, 20]
    assert checkpoint["batches"]["done"]["status"] == "completed"
    assert completed_output.exists()
    assert "pending" not in checkpoint["batches"]


def test_prompt_switch_resets_checkpoint_even_when_model_is_unchanged(tmp_path):
    run_dir = tmp_path / "run"
    batches = run_dir / "batches"
    batches.mkdir(parents=True)
    output = batches / "batch-1.json"
    output.write_text("{}", encoding="utf-8")
    (run_dir / "manifest.json").write_text(json.dumps({
        "status": "completed", "analysis_identity": {
            "model_id": "deepseek-v4-f", "model_version": "deepseek-api", "prompt_version": "extract-v3",
        },
    }), encoding="utf-8")
    (run_dir / "checkpoint.json").write_text(json.dumps({
        "status": "completed", "execution_version_key": "old",
        "provider": {"model_id": "deepseek-v4-f", "model_version": "deepseek-api"},
        "batches": {"batch-1": {
            "status": "completed", "attempts": 1, "input_hash": "old", "output_file": str(output),
        }},
    }), encoding="utf-8")

    assert jobs._reset_run_for_model_switch(
        run_dir, "deepseek-v4-f", "deepseek-api", "extract-v5"
    ) is True

    checkpoint = json.loads((run_dir / "checkpoint.json").read_text(encoding="utf-8"))
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert checkpoint["batches"]["batch-1"] == {"status": "planned", "attempts": 0}
    assert not output.exists()
    assert manifest["analysis_identity"]["prompt_version"] == "extract-v5"


def test_same_model_and_prompt_keep_resume_checkpoint(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_text(json.dumps({
        "analysis_identity": {
            "model_id": "deepseek-v4-f", "model_version": "deepseek-api", "prompt_version": "extract-v5",
        },
    }), encoding="utf-8")
    (run_dir / "checkpoint.json").write_text(json.dumps({"batches": {}}), encoding="utf-8")

    assert jobs._reset_run_for_model_switch(
        run_dir, "deepseek-v4-f", "deepseek-api", "extract-v5"
    ) is False


def test_short_ref_protocol_upgrade_preserves_completed_v4_batches(tmp_path):
    run_dir = tmp_path / "run"
    batches = run_dir / "batches"
    batches.mkdir(parents=True)
    output = batches / "batch-1.json"
    output.write_text("{}", encoding="utf-8")
    (run_dir / "manifest.json").write_text(json.dumps({
        "schema_version": "review-file-v1", "planner_version": "token-plan-v1",
        "analysis_identity": {
            "model_id": "deepseek-v4-pro", "model_version": "deepseek-api",
            "prompt_version": "extract-v4",
        },
    }), encoding="utf-8")
    (run_dir / "checkpoint.json").write_text(json.dumps({
        "execution_version_key": "review-file-v1:token-plan-v1:deepseek-v4-pro:deepseek-api:extract-v4",
        "batches": {"batch-1": {"status": "completed", "output_file": str(output)}},
    }), encoding="utf-8")

    assert jobs._reset_run_for_model_switch(
        run_dir, "deepseek-v4-pro", "deepseek-api", "extract-v5"
    ) is False

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    checkpoint = json.loads((run_dir / "checkpoint.json").read_text(encoding="utf-8"))
    assert manifest["analysis_identity"]["prompt_version"] == "extract-v5"
    assert checkpoint["batches"]["batch-1"]["status"] == "completed"
    assert checkpoint["execution_version_key"].endswith(":extract-v5")
    assert output.exists()


def test_batch_execution_summary_supports_partial_success(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "batch-plan.jsonl").write_text("".join([
        json.dumps({"batch_id": "ok", "review_count": 10}) + "\n",
        json.dumps({"batch_id": "failed", "review_count": 4}) + "\n",
        json.dumps({"batch_id": "not-run", "review_count": 6}) + "\n",
    ]), encoding="utf-8")
    (run_dir / "checkpoint.json").write_text(json.dumps({"batches": {
        "ok": {"status": "completed"}, "failed": {"status": "failed"}, "not-run": {"status": "skipped"},
    }}), encoding="utf-8")

    assert jobs._batch_execution_summary(run_dir) == {
        "total_batches": 3, "completed_batches": 1, "failed_batches": 1,
        "pending_batches": 0, "skipped_batches": 1,
        "completed_reviews": 10, "failed_reviews": 4,
        "pending_reviews": 0, "skipped_reviews": 6,
    }


def test_batch_execution_summary_keeps_unrun_batches_pending(tmp_path):
    (tmp_path / "batch-plan.jsonl").write_text(
        json.dumps({"batch_id": "waiting", "review_count": 7}) + "\n", encoding="utf-8"
    )
    (tmp_path / "checkpoint.json").write_text(
        json.dumps({"batches": {"waiting": {"status": "pending"}}}), encoding="utf-8"
    )
    summary = jobs._batch_execution_summary(tmp_path)
    assert summary["pending_batches"] == 1
    assert summary["pending_reviews"] == 7
    assert summary["skipped_reviews"] == 0


def test_backend_detects_skill_circuit_breaker_result():
    assert jobs._is_model_circuit_breaker_error('{"circuit_breaker_triggered": true}') is True
    assert jobs._is_model_circuit_breaker_error('reason=consecutive_batch_failures') is True
    assert jobs._is_model_circuit_breaker_error('ordinary provider timeout') is False


def test_hermes_rescue_retries_failed_job_with_bounded_runtime_changes(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "failed", "stage": "failed", "error": "model timeout",
        "metrics": {}, "summary": None,
    }
    (tmp_path / "inputs").mkdir()
    input_file = tmp_path / "inputs" / "01.xlsx"
    input_file.write_bytes(b"placeholder")

    settings = SimpleNamespace(
        review_intelligence_hermes_rescue_enabled=True,
        review_intelligence_hermes_rescue_max_attempts=1,
        review_intelligence_hermes_partial_threshold=0.3,
        deepseek_api_key="",
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))

    def update(_job_id, **changes):
        state.update(changes)
        return dict(state)

    monkeypatch.setattr(jobs, "_update", update)
    monkeypatch.setattr(jobs, "request_review_rescue", lambda _context: {
        "action": "retry_same_model", "reason": "缩批重试", "batch_size": 8, "concurrency": 1,
    })

    def run_job(_job_id, updated, _saved):
        assert updated.max_reviews_per_batch == 8
        assert updated.concurrency == 1
        assert updated.hermes_rescue is False
        state.update(status="completed", stage="completed", error=None, metrics=state["metrics"])

    monkeypatch.setattr(jobs, "_run_job", run_job)
    job_options = options(
        model_choice="local_qwen", fetch_product_detail=False,
        fetch_keyword_overview=False, fetch_keyword_detail=False, fetch_sales_trend=False,
        hermes_rescue=True,
    )

    assert jobs._attempt_hermes_rescue("job-1", job_options, [str(input_file)]) is True
    assert state["metrics"]["hermes_rescue_attempts"] == 1
    assert state["metrics"]["hermes_rescue_completed"] is True
    assert json.loads((tmp_path / "hermes-rescue.json").read_text(encoding="utf-8"))["decision"]["action"] == "retry_same_model"


def test_hermes_recovery_uses_second_bounded_attempt_and_keeps_model(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "failed", "stage": "failed", "error": "model timeout",
        "metrics": {}, "summary": None,
    }
    (tmp_path / "inputs").mkdir()
    input_file = tmp_path / "inputs" / "01.xlsx"
    input_file.write_bytes(b"placeholder")
    settings = SimpleNamespace(
        review_intelligence_hermes_rescue_enabled=True,
        review_intelligence_hermes_rescue_max_attempts=2,
        review_intelligence_hermes_partial_threshold=0.3,
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "_append_audit_event", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(jobs, "request_review_rescue", lambda _context: {
        "action": "adjust_runtime", "reason": "reduce pressure", "batch_size": 8, "concurrency": 1,
    })
    attempts: list[str] = []

    def run_job(_job_id, updated, _saved):
        attempts.append(updated.model_choice)
        state.update(status="failed" if len(attempts) == 1 else "completed", stage="completed" if len(attempts) == 2 else "failed", error=None if len(attempts) == 2 else "model timeout")

    monkeypatch.setattr(jobs, "_run_job", run_job)
    job_options = options(
        model_choice="deepseek_v4_1_flash", fetch_product_detail=False,
        fetch_keyword_overview=False, fetch_keyword_detail=False, fetch_sales_trend=False,
        hermes_rescue=True,
    )

    assert jobs._attempt_hermes_rescue("job-1", job_options, [str(input_file)]) is True
    assert attempts == ["deepseek_v4_1_flash", "deepseek_v4_1_flash"]
    assert state["metrics"]["hermes_rescue_attempts"] == 2


def test_hermes_rescue_enables_safe_consolidation_after_invalid_json(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "failed", "stage": "failed",
        "error": "aggregation failed: label model returned invalid JSON",
        "metrics": {"failure_stage": "aggregation"}, "summary": None,
    }
    (tmp_path / "inputs").mkdir()
    input_file = tmp_path / "inputs" / "01.xlsx"
    input_file.write_bytes(b"placeholder")
    settings = SimpleNamespace(
        review_intelligence_hermes_rescue_enabled=True,
        review_intelligence_hermes_rescue_max_attempts=1,
        review_intelligence_hermes_partial_threshold=0.3,
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "request_review_rescue", lambda _context: {
        "action": "adjust_runtime", "reason": "invalid json", "batch_size": None, "concurrency": 1,
    })

    def run_job(_job_id, updated, _saved):
        assert updated.model_choice == "local_qwen"
        assert state["metrics"]["consolidation_safe_mode"] is True
        assert state["metrics"]["consolidation_concurrency"] == 1
        assert state["metrics"]["consolidation_taxonomy_chunk"] == 30
        assert state["metrics"]["consolidation_assignment_chunk"] == 10
        state.update(status="completed", stage="completed", error=None)

    monkeypatch.setattr(jobs, "_run_job", run_job)
    job_options = options(
        model_choice="local_qwen", fetch_product_detail=False,
        fetch_keyword_overview=False, fetch_keyword_detail=False, fetch_sales_trend=False,
        hermes_rescue=True,
    )

    assert jobs._attempt_hermes_rescue("job-1", job_options, [str(input_file)]) is True


def test_hermes_stop_persists_redacted_diagnostic_and_patch_advice(monkeypatch, tmp_path):
    state = {
        "job_id": "job-1", "status": "failed", "stage": "failed",
        "error": "provider failed https://example.test?api_key=secret-value",
        "metrics": {"failure_stage": "aggregation"}, "summary": None, "downloads": {},
    }
    settings = SimpleNamespace(
        review_intelligence_hermes_rescue_enabled=True,
        review_intelligence_hermes_rescue_max_attempts=1,
        review_intelligence_hermes_partial_threshold=0.3,
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: dict(state))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or dict(state))
    monkeypatch.setattr(jobs, "request_review_rescue", lambda _context: {
        "action": "stop", "reason": "需要修改解析契约", "batch_size": None, "concurrency": None,
        "failure_class": "schema_mismatch", "suspected_component": "structured_json",
        "patch_summary": "兼容经过验证的字段别名", "reproduction_hint": "复用失败响应",
        "verification_plan": "增加回归测试并从断点验证",
    })
    job_options = options(
        model_choice="local_qwen", fetch_product_detail=False,
        fetch_keyword_overview=False, fetch_keyword_detail=False, fetch_sales_trend=False,
        hermes_rescue=True,
    )

    assert jobs._attempt_hermes_rescue("job-1", job_options, []) is False
    diagnostic = json.loads((tmp_path / "Hermes故障诊断.json").read_text(encoding="utf-8"))
    advice = (tmp_path / "Hermes补丁建议.md").read_text(encoding="utf-8")
    assert diagnostic["source_modified"] is False
    assert diagnostic["failure_class"] == "schema_mismatch"
    assert "secret-value" not in diagnostic["error_summary"]
    assert "未执行" in advice
    assert state["metrics"]["hermes_incident_recorded"] is True
    assert set(state["downloads"]) >= {"hermes_diagnostic", "hermes_patch_advice"}


def test_hermes_stage_supervision_ignores_unsupported_pause_on_healthy_metrics(monkeypatch, tmp_path):
    state = {"job_id": "job-1", "status": "running", "metrics": {}}
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(
        review_intelligence_hermes_stage_supervision_enabled=True,
        review_intelligence_queue_poll_seconds=1,
    ))
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: state)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "request_review_stage_supervision", lambda _context: {
        "action": "pause", "reason": "unspecified", "batch_size": None, "concurrency": None,
    })
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or state)

    decision = jobs._supervise_hermes_stage(
        "job-1", options(execution_owner="hermes"), "model_analysis",
        {"coverage": 1.0, "failed_batches": 0, "skipped_batches": 0},
    )

    assert decision["action"] == "continue"
    assert state["metrics"]["hermes_stage_reviews"][-1]["requested_action"] == "pause"


def test_hermes_stage_supervision_pauses_when_deterministic_gate_fails(monkeypatch, tmp_path):
    state = {"job_id": "job-1", "status": "running", "metrics": {}}
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(review_intelligence_hermes_stage_supervision_enabled=True))
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: state)
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "request_review_stage_supervision", lambda _context: {
        "action": "continue", "reason": "looks fine", "batch_size": None, "concurrency": None,
    })
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or state)

    with pytest.raises(jobs.JobPausedError, match="incomplete_coverage"):
        jobs._supervise_hermes_stage(
            "job-1", options(execution_owner="hermes"), "model_analysis",
            {"coverage": 0.9, "failed_batches": 0, "skipped_batches": 0},
        )


def test_disabled_stage_supervision_uses_no_hermes_tokens_but_keeps_quality_gate(monkeypatch):
    state = {"job_id": "job-1", "status": "running", "metrics": {}}
    monkeypatch.setattr(jobs, "get_settings", lambda: SimpleNamespace(review_intelligence_hermes_stage_supervision_enabled=False))
    monkeypatch.setattr(jobs, "get_job", lambda _job_id: state)
    monkeypatch.setattr(jobs, "request_review_stage_supervision", lambda _context: pytest.fail("normal stage must not call Hermes"))
    monkeypatch.setattr(jobs, "_update", lambda _job_id, **changes: state.update(changes) or state)

    decision = jobs._supervise_hermes_stage(
        "job-1", options(execution_owner="hermes"), "model_analysis",
        {"coverage": 1.0, "failed_batches": 0, "skipped_batches": 0},
    )
    assert decision["action"] == "continue"

    with pytest.raises(jobs.JobPausedError, match="incomplete_coverage"):
        jobs._supervise_hermes_stage(
            "job-1", options(execution_owner="hermes"), "model_analysis",
            {"coverage": 0.8, "failed_batches": 0, "skipped_batches": 0},
        )
    assert state["metrics"]["deterministic_stage_blockers"] == ["incomplete_coverage"]
