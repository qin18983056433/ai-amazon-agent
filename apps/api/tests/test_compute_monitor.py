from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.api.v1.endpoints import admin_compute
from app.core.config import Settings
from app.db.base import Base
from app.models.image_workspace import ImageJob
from app.models.image_queue import ImageTaskBatch, ImageTaskBatchItem
from app.models.market_research import MarketResearchJob
from app.models.video_generation import VideoGenerationJob
from app.services import compute_monitor as monitor


def settings(tmp_path):
    return Settings(_env_file=None, review_intelligence_workspace=str(tmp_path / "reviews"),
                    review_intelligence_model_endpoint="http://model:11434/api/chat", review_rag_embedding_endpoint="http://model:11434",
                    compute_monitor_cache_seconds=10)


@pytest.mark.parametrize("value,expected", [(None, None), (True, None), (-1, None), ("NaN", None), ("inf", None), ("N/A", None), (0, 0), (1024, 1024)])
def test_numbers_are_not_fabricated(value, expected):
    assert monitor.number(value) == expected


def test_loaded_model_metrics_and_unavailable_inventory(monkeypatch, tmp_path):
    def read(url, *_args):
        if url.endswith("/api/ps"):
            return {"models": [{"name": "qwen", "size_vram": 1024 ** 3, "context_length": 32768}]}
        raise TimeoutError()
    monkeypatch.setattr(monitor, "read_json", read)
    host = monitor.collect_host("http://model:11434", settings(tmp_path))
    assert host["online"] and host["models_available"]
    assert not host["inventory_available"]
    assert host["models"][0]["vram_bytes"] == 1024 ** 3
    assert host["models"][0]["context_length"] == 32768
    assert host["models"][0]["gpu_assignment"] is None


def test_failure_not_mistaken_for_zero_loaded_models(monkeypatch, tmp_path):
    monkeypatch.setattr(monitor, "read_json", lambda *_: {"error": "not models"})
    host = monitor.collect_host("http://model:11434", settings(tmp_path))
    assert host["models_available"] is False
    assert host["online"] is False
    assert host["warnings"]


def test_empty_success_is_different_from_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(monitor, "read_json", lambda *_: {"models": []})
    host = monitor.collect_host("http://model:11434", settings(tmp_path))
    assert host["models_available"] and host["online"] and host["models"] == []


def test_gpu_units_missing_and_token(monkeypatch, tmp_path):
    config = settings(tmp_path)
    assert not monitor.collect_gpu(config)["available"]
    config.compute_metrics_url = "http://model:9109/metrics"
    config.compute_metrics_token = "token-for-test"
    reader = Mock(return_value={"schema_version": 1, "gpus": [{"index": 0, "name": "RTX", "memory_total_mib": 24576, "memory_used_mib": 12345, "temperature_c": None}]})
    monkeypatch.setattr(monitor, "read_json", reader)
    result = monitor.collect_gpu(config)
    assert result["available"]
    assert result["gpus"][0]["memory_total_mib"] == 24576
    assert result["gpus"][0]["temperature_c"] is None
    assert reader.call_args.args[2] == config.compute_metrics_token
    assert config.compute_metrics_token not in json.dumps(result)


def test_snapshot_cache_isolated_and_defensive_copy(monkeypatch, tmp_path):
    monitor._cache.clear()
    reader = Mock(return_value={"models": []})
    monkeypatch.setattr(monitor, "read_json", reader)
    config = settings(tmp_path)
    first = monitor.host_snapshot(config)
    first["hosts"].clear()
    second = monitor.host_snapshot(config)
    assert len(second["hosts"]) == 1
    assert reader.call_count == 2  # one deduplicated host, ps and tags only
    config.review_rag_embedding_endpoint = "http://other:11434"
    assert len(monitor.host_snapshot(config)["hosts"]) == 2


def test_metrics_token_file_missing_and_redaction(tmp_path):
    config = settings(tmp_path)
    secret = tmp_path / "metrics-token"
    config.compute_metrics_token_file = str(secret)
    assert monitor.metrics_token(config) == ""
    secret.write_text("file-secret-value\n", encoding="utf-8")
    assert monitor.metrics_token(config) == "file-secret-value"
    assert "file-secret-value" not in monitor.safe_error("error file-secret-value", config)
    config.compute_metrics_token = "environment-value"
    assert monitor.metrics_token(config) == "environment-value"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://user:pass@host/metrics", "https://host/metrics?token=foo"])
def test_reject_unsafe_endpoint(url):
    with pytest.raises(ValueError):
        monitor.read_json(url, 1)


def test_redaction(tmp_path):
    config = settings(tmp_path)
    config.smtp_password = "private-smtp-value"
    result = monitor.safe_error("private-smtp-value https://host/path?secret=abc Bearer unknown user@example.com api_key=unknown-key", config)
    for private in ("private-smtp-value", "host/path", "unknown-key", "Bearer unknown", "user@example.com"):
        assert private not in result


def test_queues_read_only_and_failed_error_redacted(tmp_path):
    config = settings(tmp_path)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    path = Path(config.review_intelligence_workspace) / "jobs" / "abc"
    path.mkdir(parents=True)
    status_file = path / "status.json"
    status_file.write_text(json.dumps({"status": "failed", "error": "Bearer secret", "created_at": "2026-10-30T00:00:00Z"}), encoding="utf-8")
    before = status_file.read_bytes()
    with Session(engine) as db:
        db.add(MarketResearchJob(id="m1", created_by=1, research_type="selection", product_name="test", status="queued", request_json={}))
        db.add(VideoGenerationJob(workflow_type="test", prompt="private prompt", status="failed", input_params={}))
        db.add(ImageTaskBatch(id=1, name="test batch", created_by=1))
        db.flush()
        db.add(ImageTaskBatchItem(batch_id=1, prompt="private batch prompt", status="running"))
        db.commit()
        queues, errors = monitor.queue_snapshot(db, config)
        assert next(q for q in queues if q["name"] == "市场调研")["statuses"] == {"queued": 1}
        assert next(q for q in queues if q["name"] == "评论分析")["statuses"] == {"failed": 1}
        assert next(q for q in queues if q["name"] == "图片批量队列")["statuses"] == {"running": 1}
        assert "secret" not in json.dumps(errors)
        assert "private prompt" not in json.dumps(errors)
        assert not db.new and not db.dirty and not db.deleted
    assert status_file.read_bytes() == before
    assert list(path.iterdir()) == [status_file]


def test_missing_review_directory_does_not_create_it(tmp_path):
    config = settings(tmp_path)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        queues, _ = monitor.queue_snapshot(db, config)
    assert not Path(config.review_intelligence_workspace).exists()
    assert not next(q for q in queues if q["name"] == "评论分析")["available"]


def test_admin_access_and_no_mutation_routes(monkeypatch):
    app = FastAPI()
    app.include_router(admin_compute.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: None
    reader = Mock(return_value={"hosts": []})
    monkeypatch.setattr(admin_compute, "get_overview", reader)
    with TestClient(app) as client:
        assert client.get("/api/v1/admin/compute").status_code == 401
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(is_superuser=False)
        assert client.get("/api/v1/admin/compute").status_code == 403
        reader.assert_not_called()
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(is_superuser=True)
        result = client.get("/api/v1/admin/compute")
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            assert client.request(method, "/api/v1/admin/compute").status_code == 405


def test_exporter_parser_and_read_only_http(monkeypatch):
    import threading
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    spec = importlib.util.spec_from_file_location("gpu_exporter", Path(__file__).resolve().parents[3] / "services/compute-metrics/server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    metrics = module.parse_gpus("0, NVIDIA RTX 4090, 24564, 12000, 12564, 25, N/A\n")
    assert metrics[0]["memory_used_mib"] == 12000
    assert metrics[0]["temperature_c"] is None
    with pytest.raises(ValueError):
        module.parse_gpus("broken output")
    read = Mock(return_value={"schema_version": 1, "gpus": metrics})
    monkeypatch.setattr(module, "snapshot", read)
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    server.token = "test-only-token"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/metrics"
        with pytest.raises(HTTPError) as error:
            urlopen(url)
        assert error.value.code == 401
        read.assert_not_called()
        headers = {"Authorization": "Bearer test-only-token"}
        server.allowed_clients = set()
        with pytest.raises(HTTPError) as error:
            urlopen(Request(url, headers=headers))
        assert error.value.code == 403
        read.assert_not_called()
        server.allowed_clients = {"127.0.0.1"}
        with urlopen(Request(url, headers=headers)) as response:
            assert json.load(response)["gpus"] == metrics
        with pytest.raises(HTTPError) as error:
            urlopen(Request(url, headers=headers, method="POST"))
        assert error.value.code == 501
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def exporter():
    spec = importlib.util.spec_from_file_location("gpu_exporter_models", Path(__file__).resolve().parents[3] / "services/compute-metrics/server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('health,expected', [({'status': 'ok', 'model_loaded': True}, True), ({'status': 'ok', 'model_loaded': False}, False), ({'status': 'ok'}, None), ({'status': 'ok', 'model_loaded': 'true'}, None)])
def test_external_model_health_does_not_guess_loaded(exporter, monkeypatch, tmp_path, health, expected):
    artifact = tmp_path / 'model.bin'
    artifact.write_bytes(b'fixture model')
    registry = tmp_path / 'models.json'
    registry.write_text(json.dumps([{'id': 'flux', 'name': 'FLUX2', 'runtime': 'Diffusers', 'artifact_paths': [str(artifact)], 'health_url': 'http://127.0.0.1:7866/health', 'loaded_field': 'model_loaded'}]), encoding='utf-8')
    monkeypatch.setenv('COMPUTE_METRICS_MODELS_FILE', str(registry))
    reader = Mock(return_value=health)
    monkeypatch.setattr(exporter, 'read_health', reader)
    result = exporter.deployed_models()
    assert result['deployments_available']
    model = result['deployed_models'][0]
    assert model['installed'] is True
    assert model['service_online'] is True
    assert model['loaded'] is expected
    assert model['vram_bytes'] is None
    assert artifact.read_bytes() == b'fixture model'
    reader.assert_called_once_with('http://127.0.0.1:7866/health')


def test_installed_ltx_with_unreachable_service_not_unloaded(exporter, monkeypatch, tmp_path):
    artifact = tmp_path / 'ltx.safetensors'
    artifact.write_bytes(b'checkpoint')
    registry = tmp_path / 'models.json'
    registry.write_text(json.dumps([{'id': 'ltx', 'name': 'LTX2.3', 'runtime': 'LTX Desktop', 'artifact_paths': [str(artifact)], 'health_url': 'http://127.0.0.1:41954/health', 'loaded_field': 'models_loaded'}]))
    monkeypatch.setenv('COMPUTE_METRICS_MODELS_FILE', str(registry))
    monkeypatch.setattr(exporter, 'read_health', Mock(side_effect=ConnectionRefusedError))
    model = exporter.deployed_models()['deployed_models'][0]
    assert model['installed'] and model['service_online'] is False and model['loaded'] is None


@pytest.mark.parametrize('url', ['http://example.com/health', 'http://127.0.0.1/predict', 'http://127.0.0.1:7866/health?token=foo', 'http://user:pass@127.0.0.1/health'])
def test_external_model_only_loopback_health_allowed(exporter, url):
    with pytest.raises(ValueError):
        exporter.read_health(url)


def test_malformed_registry_fails_closed(exporter, monkeypatch, tmp_path):
    registry = tmp_path / 'models.json'
    registry.write_text('[{"id":"bad"}]')
    monkeypatch.setenv('COMPUTE_METRICS_MODELS_FILE', str(registry))
    result = exporter.deployed_models()
    assert result['deployed_models'] == [] and not result['deployments_available']


def test_backend_normalizes_external_models_independently(monkeypatch, tmp_path):
    config = settings(tmp_path)
    config.compute_metrics_url = 'http://model:9109/metrics'
    config.compute_metrics_token = 'test-token'
    data = {'schema_version': 1, 'gpus': [], 'deployments_available': True, 'deployed_models': [
        {'id': 'flux2', 'name': 'FLUX2', 'runtime': 'Diffusers', 'installed': True, 'service_online': True, 'loaded': True},
        {'id': 'ltx', 'name': 'LTX2.3', 'runtime': 'LTX Desktop', 'installed': True, 'service_online': False, 'loaded': None}]}
    monkeypatch.setattr(monitor, 'read_json', lambda *_: data)
    result = monitor.collect_gpu(config)
    assert result['deployed_models'][0]['loaded'] is True
    assert result['deployed_models'][1]['loaded'] is None
    data['deployed_models'] = [{'id': 'invalid'}]
    result = monitor.collect_gpu(config)
    assert result['available'] is True and result['warning'] is None
    assert not result['deployments_available'] and result['deployments_warning']
