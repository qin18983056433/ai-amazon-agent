"""Token-protected NVIDIA read-only exporter. Python standard library only.

No shell, arbitrary commands, model loading, or control endpoints are supported.
"""
import argparse
import csv
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import ipaddress
import io
import json
import math
import os
from pathlib import Path
import subprocess
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

FIELDS = ("index", "name", "memory_total_mib", "memory_used_mib", "memory_free_mib", "utilization_percent", "temperature_c")
COMMAND = ["nvidia-smi", "--query-gpu=index,name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"]
_lock = threading.Lock()
_snapshot = None
_snapshot_time = 0.0


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_health(url):
    parsed = urlsplit(url)
    # Registry is local administrator configuration, never a client-supplied URL.
    # Only the pre-inspected loopback health endpoint may be queried.
    if parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', '::1', 'localhost'} or parsed.path != '/health' or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError('Only loopback /health endpoints are allowed')
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(Request(url, method='GET'), timeout=1) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError('Health response too large')
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('status') != 'ok':
        raise ValueError('Invalid health response')
    return data


def deployed_models():
    registry = Path(os.environ.get('COMPUTE_METRICS_MODELS_FILE') or Path(__file__).with_name('models.json'))
    result = {'deployed_models': [], 'deployments_available': False, 'deployments_warning': None}
    try:
        if registry.stat().st_size > 65536:
            raise ValueError('Registry too large')
        entries = json.loads(registry.read_text(encoding='utf-8-sig'))
        if not isinstance(entries, list) or len(entries) > 16:
            raise ValueError('Invalid registry')
        identities = set()
        for entry in entries:
            if not isinstance(entry, dict) or any(not isinstance(entry.get(k), str) or not entry[k].strip() for k in ('id', 'name', 'runtime')) or entry['id'] in identities:
                raise ValueError('Invalid model identity')
            identities.add(entry['id'])
            paths = entry.get('artifact_paths')
            if not isinstance(paths, list) or not 1 <= len(paths) <= 32 or any(not isinstance(p, str) or not Path(p).is_absolute() for p in paths):
                raise ValueError('Invalid artifact list')
            model = {k: entry[k][:200] for k in ('id', 'name', 'runtime')}
            model.update(installed=None, service_online=None, loaded=None, active_model=None, vram_bytes=None, context_length=None, warning=None)
            try:
                model['installed'] = all(Path(path).stat().st_size > 0 for path in paths)
            except FileNotFoundError:
                model['installed'] = False
            except OSError:
                model['warning'] = '模型文件不可读取，安装状态未知'
            url = entry.get('health_url')
            field = entry.get('loaded_field')
            if url and field in {'model_loaded', 'models_loaded'}:
                try:
                    health = read_health(url)
                    model['service_online'] = True
                    # Missing/invalid loaded field must NOT become False or True.
                    value = health.get(field)
                    if type(value) is bool:
                        model['loaded'] = value
                    else:
                        model['warning'] = '健康接口未提供有效加载状态'
                    active = health.get('active_model')
                    if isinstance(active, str):
                        model['active_model'] = active[:200]
                except Exception:
                    model['service_online'] = False
                    model['warning'] = '未检测到有效健康响应；加载状态未知，未启动或加载模型'
            else:
                model['warning'] = '未配置只读健康接口，加载状态未知'
            result['deployed_models'].append(model)
        result['deployments_available'] = True
    except FileNotFoundError:
        result['deployments_warning'] = '未配置非 Ollama 模型登记表'
    except Exception:
        result['deployed_models'] = []
        result['deployments_warning'] = '非 Ollama 模型登记表不可读取或格式无效'
    return result


def parse_gpus(raw):
    gpus = []
    for row in csv.reader(io.StringIO(raw)):
        if not row:
            continue
        if len(row) != len(FIELDS):
            raise ValueError("Invalid nvidia-smi output")
        gpu = dict(zip(FIELDS, (value.strip() for value in row)))
        for key in FIELDS[2:]:
            try:
                value = float(gpu[key])
                gpu[key] = value if math.isfinite(value) and value >= 0 else None
            except ValueError:
                gpu[key] = None
        gpus.append(gpu)
    if not gpus:
        raise ValueError("No NVIDIA devices found")
    return gpus


def snapshot():
    global _snapshot, _snapshot_time
    with _lock:
        if _snapshot is not None and time.monotonic() - _snapshot_time < 5:
            return _snapshot
        result = subprocess.run(COMMAND, capture_output=True, text=True, timeout=3, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        _snapshot = {"schema_version": 1, "observed_at": datetime.now(timezone.utc).isoformat(), "gpus": parse_gpus(result.stdout), **deployed_models()}
        _snapshot_time = time.monotonic()
        return _snapshot


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        allowed = getattr(self.server, "allowed_clients", {"127.0.0.1", "::1"})
        if self.client_address[0] not in allowed:
            self.send_json(403, {"error": "Forbidden"})
            return
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), ("Bearer " + self.server.token).encode()):
            self.send_json(401, {"error": "Unauthorized"})
            return
        if self.path != "/metrics":
            self.send_json(404, {"error": "Not found"})
            return
        try:
            self.send_json(200, snapshot())
        except Exception:
            self.send_json(503, {"error": "NVIDIA metrics unavailable"})

    def send_json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # Do not log headers, credentials or client-supplied paths.


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9109)
    args = parser.parse_args()
    token = os.environ.get("COMPUTE_METRICS_TOKEN", "").strip()
    if len(token) < 32:
        parser.error("COMPUTE_METRICS_TOKEN must contain at least 32 characters")
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    server.token = token
    server.allowed_clients = {str(ipaddress.ip_address(value.strip())) for value in
                              os.environ.get("COMPUTE_METRICS_ALLOWED_CLIENTS", "127.0.0.1,::1").split(",") if value.strip()}
    server.serve_forever()


if __name__ == "__main__":
    main()
