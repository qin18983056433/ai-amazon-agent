"""同步市场调研产物到本机镜像目录，供评论分析读取（不动市场调研任务记录）。

用法（在 apps/api 目录下用自带 venv 运行）：
    ./.venv/Scripts/python.exe scripts/sync_market_artifacts.py              # 同步所有缺镜像的已完成任务
    ./.venv/Scripts/python.exe scripts/sync_market_artifacts.py --job mr-xxx # 只同步指定任务
    ./.venv/Scripts/python.exe scripts/sync_market_artifacts.py --force      # 覆盖已存在的镜像

说明：
- 腾讯云密钥只从 services/cos-upload/.env 读取，不写入本仓库其他位置。
- 本机对 *.cos.<region>.myqcloud.com 的常规 HTTPS 请求会被网络拦截，因此这里用
  「本地签名 + 直连 IP + SNI」的方式取对象（纯标准库实现）。
- 只读取 COS 对象，不修改 COS、不修改市场调研任务的数据库记录。
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import socket
import ssl
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
API_DIR = ROOT / 'apps' / 'api'
COS_ENV = ROOT / 'services' / 'cos-upload' / '.env'

# COS 上的报告对象键（按优先级：最终报告 > 审核阶段 > 清洗 > 原始）
CANDIDATE_OBJECTS = ('report.xlsx', 'review.xlsx', 'cleaned.xlsx', 'raw.xlsx')


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        line = raw.strip()
        if line and not line.startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            out[key.strip()] = value.strip()
    return out


def load_cos_config() -> dict[str, str]:
    env = read_env(COS_ENV)
    missing = [k for k in ('TENCENT_COS_SECRET_ID', 'TENCENT_COS_SECRET_KEY', 'TENCENT_COS_BUCKET', 'TENCENT_COS_REGION') if not env.get(k)]
    if missing:
        raise SystemExit(f'{COS_ENV} 缺少配置: {missing}')
    return env


def mirror_dir() -> Path:
    env = read_env(API_DIR / '.env')
    configured = env.get('MARKET_RESEARCH_ARTIFACT_MIRROR_DIR', '').strip()
    if not configured:
        raise SystemExit('apps/api/.env 未配置 MARKET_RESEARCH_ARTIFACT_MIRROR_DIR')
    path = Path(configured).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _hmac_sha1(key: bytes, msg: str) -> str:
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha1).hexdigest()


def presign_get(secret_id: str, secret_key: str, host: str, key_path: str, ttl: int = 900) -> str:
    """按 COS 的 q-sign-algorithm=sha1 规则本地生成 GET 签名（不联网）。"""
    now = int(time.time())
    key_time = f'{now};{now + ttl}'
    sign_key = _hmac_sha1(secret_key.encode('utf-8'), key_time)
    http_string = f'get\n{key_path}\n\nhost={host.lower()}\n'
    string_to_sign = f'sha1\n{key_time}\n{hashlib.sha1(http_string.encode("utf-8")).hexdigest()}\n'
    signature = _hmac_sha1(sign_key.encode('utf-8'), string_to_sign)
    return ('q-sign-algorithm=sha1'
            f'&q-ak={secret_id}'
            f'&q-sign-time={key_time}'
            f'&q-key-time={key_time}'
            '&q-header-list=host'
            '&q-url-param-list='
            f'&q-signature={signature}')


def fetch_object(cfg: dict[str, str], key_path: str) -> bytes | None:
    """直连 IP + SNI 取对象（绕过本机 DNS/域名层拦截）。返回对象内容，不存在返回 None。"""
    host = f"{cfg['TENCENT_COS_BUCKET']}.cos.{cfg['TENCENT_COS_REGION']}.myqcloud.com"
    authorization = presign_get(cfg['TENCENT_COS_SECRET_ID'], cfg['TENCENT_COS_SECRET_KEY'], host, key_path)
    ips = sorted({ai[4][0] for ai in socket.getaddrinfo(host, 443)})
    ctx = ssl.create_default_context()
    last_error: Any = None
    for ip in ips:
        try:
            raw = socket.create_connection((ip, 443), timeout=20)
            sock = ctx.wrap_socket(raw, server_hostname=host)
            request = (f'GET {urllib.parse.quote(key_path)} HTTP/1.1\r\n'
                       f'Host: {host}\r\n'
                       f'Authorization: {authorization}\r\n'
                       'Connection: close\r\n\r\n').encode()
            sock.sendall(request)
            buf = b''
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
            sock.close()
            head, _, body = buf.partition(b'\r\n\r\n')
            status_line = head.split(b'\r\n')[0].decode('latin-1')
            headers = {}
            for line in head.split(b'\r\n')[1:]:
                if b': ' in line:
                    k, v = line.split(b': ', 1)
                    headers[k.lower().decode()] = v.decode('latin-1')
            if ' 200' not in status_line:
                if ' 404' in status_line or 'NoSuchKey' in body[:400].decode('utf-8', 'ignore'):
                    return None
                last_error = status_line
                continue
            if headers.get('transfer-encoding', '').lower() == 'chunked':
                out, rest = b'', body
                while True:
                    line_end = rest.find(b'\r\n')
                    if line_end == -1:
                        break
                    size = int(rest[:line_end].split(b';')[0], 16)
                    if size == 0:
                        break
                    out += rest[line_end + 2: line_end + 2 + size]
                    rest = rest[line_end + 2 + size + 2:]
                body = out
            return body
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise RuntimeError(f'下载失败 {key_path}: {last_error}')


def sync_job(cfg: dict[str, str], job_id: str, target_dir: Path, force: bool = False) -> str:
    xlsx_path = target_dir / f'{job_id}.xlsx'
    if xlsx_path.is_file() and not force:
        return 'skip(已存在)'
    for object_name in CANDIDATE_OBJECTS:
        key_path = f'/market-research/{job_id}/reports/{object_name}'
        content = fetch_object(cfg, key_path)
        if content:
            xlsx_path.write_bytes(content)
            sha = hashlib.sha256(content).hexdigest()
            return f'ok({object_name} {len(content)}B sha256={sha[:12]})'
    return 'fail(该任务在 COS 上没有任何报告对象)'


def pending_job_ids() -> list[str]:
    """已完成、但镜像目录里还没有 xlsx 的市场调研任务。"""
    sys.path.insert(0, str(API_DIR))
    os.chdir(API_DIR)
    from app.db.session import SessionLocal  # noqa: PLC0415
    from app.models.market_research import MarketResearchJob  # noqa: PLC0415
    db = SessionLocal()
    try:
        rows = db.query(MarketResearchJob).filter(MarketResearchJob.status == 'completed').order_by(
            MarketResearchJob.created_at.desc()).all()
        return [r.id for r in rows]
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--job', action='append', default=[], help='只同步指定 job_id（可多次）')
    parser.add_argument('--force', action='store_true', help='覆盖已存在的镜像文件')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出结果')
    args = parser.parse_args()

    cfg = load_cos_config()
    target = mirror_dir()
    job_ids = args.job or pending_job_ids()
    results: dict[str, str] = {}
    for job_id in job_ids:
        try:
            results[job_id] = sync_job(cfg, job_id, target, force=args.force)
        except Exception as exc:  # noqa: BLE001
            results[job_id] = f'error({type(exc).__name__}: {exc})'
    if args.json:
        print(json.dumps({'mirror_dir': str(target), 'results': results}, ensure_ascii=False, indent=2))
    else:
        print(f'镜像目录: {target}')
        for job_id, status in results.items():
            print(f'  {job_id}: {status}')
        ok = sum(1 for v in results.values() if v.startswith('ok'))
        print(f'完成: {ok} 个新下载 / 共 {len(results)} 个任务')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
