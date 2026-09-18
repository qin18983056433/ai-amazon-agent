from types import SimpleNamespace

from app.services.review_intelligence.runtime_policy import queue_lane, runtime_scheduling


def options(**changes):
    values = dict(model_choice="local_qwen", dynamic_scheduling=True, max_reviews_per_batch=99, concurrency=9)
    values.update(changes)
    return SimpleNamespace(**values)


def test_model_accounts_use_separate_capacity_lanes():
    assert queue_lane(options(model_choice="local_qwen")) == "local"
    assert queue_lane(options(model_choice="deepseek_v4_1_flash")) == "deepseek"
    assert queue_lane(options(model_choice="gpt_5_6_sol")) == "cloud"


def test_runtime_policy_bounds_each_provider():
    assert runtime_scheduling(options(model_choice="local_qwen")) == (15, 2)
    assert runtime_scheduling(options(model_choice="deepseek_v4_1_flash")) == (50, 4)
    assert runtime_scheduling(options(model_choice="deepseek_v4_pro")) == (40, 4)
    assert runtime_scheduling(options(model_choice="gpt_5_6_sol")) == (20, 4)


def test_manual_runtime_settings_are_preserved():
    assert runtime_scheduling(options(dynamic_scheduling=False, max_reviews_per_batch=37, concurrency=3)) == (37, 3)
