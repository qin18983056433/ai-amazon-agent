import json
from types import SimpleNamespace

from app.services import wecom_notifier
from app.services import review_intelligence_jobs as jobs


def settings(**changes):
    values = dict(
        wecom_notify_enabled=True,
        wecom_corp_id="corp-id",
        wecom_agent_id="1000005",
        wecom_corp_secret="secret-value",
        wecom_notify_statuses="completed,failed",
        wecom_web_base_url="https://agent.example.com",
        wecom_timeout_seconds=8,
    )
    values.update(changes)
    return SimpleNamespace(**values)


def test_completed_message_contains_summary_and_report_link(monkeypatch):
    monkeypatch.setattr(wecom_notifier, "get_settings", lambda: settings())
    message = wecom_notifier.build_review_job_message({
        "job_id": "job-123",
        "status": "completed",
        "message": "分析完成",
        "created_at": "2026-10-27T01:00:00+00:00",
        "updated_at": "2026-10-27T01:20:00+00:00",
        "analysis_scope": {
            "product_asin": "B000000001",
            "market_segment": "庭院围栏",
            "total_asin_count": 12,
            "web_base_url": "http://192.168.10.80:5173",
        },
        "metrics": {"model_choice": "deepseek_v4_1_flash"},
        "summary": {
            "kpis": {
                "raw_reviews": 1595,
                "effective_reviews": 1560,
                "core_scenes": 18,
                "priority_pains": 9,
            },
            "top_scenes": [{"name": "固定围栏", "rate": 0.31}],
            "top_pains": [{"name": f"痛点{index}", "rate": 0.1} for index in range(1, 7)],
            "top_unmet": [{"name": "缺少安装说明", "rate": 0.08}],
            "top_personas": [{"name": "园艺用户", "rate": 0.42}],
            "top_selling": [{"name": "安装方便", "rate": 0.27}],
            "purchase_motives": [{"name": "加固庭院结构", "rate": 0.18}],
        },
    })

    assert "评论分析已完成" in message
    assert "有效评论：1,560" in message
    assert "固定围栏（31.0%）" in message
    assert "痛点5" in message
    assert "痛点6" not in message
    assert "DeepSeek V4.1 Flash" in message
    for label in (
        "消费者画像 Top 5", "使用场景 Top 5", "未满足需求 Top 5",
        "好评 Top 5", "差评 Top 5", "购买动机 Top 5",
    ):
        assert label in message
    assert "http://192.168.10.80:5173/workspace/review-insights/operations?job=job-123" in message


def test_send_markdown_uses_configured_recipient_and_agent(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"errcode": 0, "errmsg": "ok"}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return Response()

    monkeypatch.setattr(wecom_notifier, "get_settings", lambda: settings())
    monkeypatch.setattr(wecom_notifier, "_get_access_token", lambda force=False: "token")
    monkeypatch.setattr(wecom_notifier.requests, "post", fake_post)

    wecom_notifier._send_markdown("hello", "zhangsan")

    assert captured["params"] == {"access_token": "token"}
    assert captured["json"]["agentid"] == 1000005
    assert captured["json"]["touser"] == "zhangsan"
    assert captured["json"]["markdown"]["content"] == "hello"


def test_notification_skips_unconfigured_or_disabled_status(monkeypatch):
    assert wecom_notifier.notify_review_job_status({"job_id": "job-1", "status": "queued"}) is False
    monkeypatch.setattr(
        wecom_notifier,
        "get_settings",
        lambda: settings(wecom_corp_secret=""),
    )
    assert wecom_notifier.notify_review_job_status({"job_id": "job-1", "status": "completed"}) is False


def test_job_status_change_schedules_notification_once(monkeypatch, tmp_path):
    (tmp_path / "status.json").write_text(
        json.dumps({"job_id": "job-1", "status": "queued", "metrics": {}}),
        encoding="utf-8",
    )
    notified = []
    monkeypatch.setattr(jobs, "_job_dir", lambda _job_id: tmp_path)
    monkeypatch.setattr(jobs, "_schedule_wecom_notification", lambda job: notified.append(job["status"]))

    jobs._update("job-1", status="running", message="开始分析")
    jobs._update("job-1", message="仍在分析")

    assert notified == ["running"]


def test_notification_targets_job_owner(monkeypatch):
    captured = {}
    monkeypatch.setattr(wecom_notifier, "get_settings", lambda: settings())
    monkeypatch.setattr(wecom_notifier, "_owner_wecom_user_id", lambda job: "owner-wecom-id")
    monkeypatch.setattr(
        wecom_notifier,
        "_send_markdown",
        lambda content, touser: captured.update(content=content, touser=touser),
    )

    assert wecom_notifier.notify_review_job_status({
        "job_id": "job-1",
        "owner_id": 7,
        "status": "completed",
        "summary": {},
    }) is True
    assert captured["touser"] == "owner-wecom-id"
