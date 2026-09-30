from __future__ import annotations

from typing import Any, Callable


TERMINAL_STATUSES = {"completed", "abandoned", "cancelled"}
RESUMABLE_STATUSES = {"paused", "blocked", "failed"}
INTERRUPTED_STATUSES = {"queued", "running"}


def public_state(state: dict[str, Any], sanitize_error: Callable[[str, int], str]) -> dict[str, Any]:
    """Return the stable API projection without leaking internal state fields."""
    items = list(state.get("questions") or [])
    completed = sum(1 for item in items if item.get("status") == "completed")
    failed = sum(1 for item in items if item.get("status") == "failed")
    status = str(state.get("status") or "idle")
    return {
        "status": status,
        "message": str(state.get("message") or ""),
        "total": len(items),
        "completed": completed,
        "failed": failed,
        "pending": max(0, len(items) - completed - failed),
        "current_question": next(
            (str(item.get("question") or "") for item in items if item.get("status") == "running"), ""
        ),
        "can_resume": status in RESUMABLE_STATUSES and completed < len(items),
        "questions": [
            {
                "id": item.get("id", ""),
                "question": item.get("question", ""),
                "status": item.get("status", "pending"),
                "attempts": int(item.get("attempts") or 0),
                "error": sanitize_error(str(item.get("error") or ""), 300),
            }
            for item in items
        ],
        "download": str(state.get("download") or ""),
    }


def plan_state(request: Any, questions: list[str]) -> dict[str, Any]:
    return {
        "contract": "review-intelligence-alex-auto-v1",
        "confirmed": bool(request.confirmed),
        "status": "planned",
        "message": "问题计划已生成；确认后才会向Amazon提交问题",
        "keyword": request.keyword,
        "scope_mode": request.scope_mode,
        "filter_query": request.filter_query,
        "model_choice": getattr(request, "model_choice", "local_qwen"),
        "questions": [
            {"id": f"AQ{index:03d}", "question": question, "status": "pending", "attempts": 0, "error": ""}
            for index, question in enumerate(questions, start=1)
        ],
    }


def prepare_resume(state: dict[str, Any]) -> dict[str, Any]:
    if state.get("status") not in RESUMABLE_STATUSES:
        raise ValueError("当前自动采集状态不支持续跑")
    for item in state.get("questions") or []:
        if item.get("status") in {"running", "failed"}:
            # 续跑是一次新的有限重试窗口；不把上一次窗口的次数带过来，
            # 但仍由本轮 max_attempts=3 限制，避免无限调用。
            # 同时丢掉上次的 Hermes run 断点：旧 run 即使状态是 completed，
            # 内容也往往是失败报告（无答案），复用会让续跑 0 秒内原地失败。
            item.update(status="pending", attempts=0, error="")
            item.pop("hermes_run_id", None)
            item.pop("hermes_status", None)
    state.update(status="queued", message="正在从未完成问题继续采集", confirmed=True)
    return state


def prepare_restart(state: dict[str, Any], auto_resume: bool) -> dict[str, Any] | None:
    if not state.get("confirmed") or state.get("status") not in INTERRUPTED_STATUSES:
        return None
    for item in state.get("questions") or []:
        if item.get("status") == "running":
            item.update(status="pending", error="")
    state.update(
        status="queued" if auto_resume else "paused",
        message=(
            "后端重启后已恢复队列，等待从未完成问题继续"
            if auto_resume else "检测到后端重启，检查点已保留；请确认额度和浏览器状态后续跑"
        ),
    )
    return state
