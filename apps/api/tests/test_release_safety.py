from types import SimpleNamespace
from app.services import review_intelligence_jobs as jobs


def test_retention_zero_disables_cleanup_without_reading_or_mutating_jobs(monkeypatch):
    monkeypatch.setattr(jobs, 'get_settings', lambda: SimpleNamespace(review_cos_retention_days=0))
    def forbidden():
        raise AssertionError('disabled cleanup must not access or create workspace')
    monkeypatch.setattr(jobs, '_root', forbidden)
    assert jobs.cleanup_expired_review_artifacts() == {'expired': 0, 'failed': 0}
