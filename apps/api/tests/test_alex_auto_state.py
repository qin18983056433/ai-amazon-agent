from types import SimpleNamespace

import pytest

from app.services.review_intelligence.alex_auto_state import plan_state, prepare_restart, prepare_resume, public_state


def test_state_machine_plan_resume_and_public_projection():
    request = SimpleNamespace(confirmed=False, keyword="k", scope_mode="product", filter_query="")
    state = plan_state(request, ["Q1", "Q2"])
    state["status"] = "failed"
    state["questions"][0].update(status="completed", attempts=1)
    state["questions"][1].update(status="failed", attempts=2, error="bad")

    resumed = prepare_resume(state)
    visible = public_state(resumed, lambda value, _limit: value)

    assert resumed["confirmed"] is True
    assert resumed["questions"][1]["status"] == "pending"
    assert visible["completed"] == 1
    assert visible["pending"] == 1


def test_restart_requires_confirmation_and_resets_running_question():
    assert prepare_restart({"confirmed": False, "status": "running"}, False) is None
    state = {"confirmed": True, "status": "running", "questions": [{"status": "running", "error": "x"}]}

    restored = prepare_restart(state, False)

    assert restored["status"] == "paused"
    assert restored["questions"][0] == {"status": "pending", "error": ""}


def test_resume_rejects_non_resumable_state():
    with pytest.raises(ValueError):
        prepare_resume({"status": "completed", "questions": []})
