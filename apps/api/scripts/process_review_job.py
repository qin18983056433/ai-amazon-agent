from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description="由 Codex 接管一个前端评论分析文件任务")
    parser.add_argument("job_id")
    parser.add_argument("--dispatch-generation")
    parser.add_argument("--executor", choices=("local_skill_worker", "hermes"), default="local_skill_worker")
    parser.add_argument("--job-log")
    args = parser.parse_args()
    launch_worker = args.executor != "hermes"
    request = Request(
        f"http://127.0.0.1:8000/api/v1/review-intelligence/jobs/{args.job_id}/claim?{urlencode({'executor': args.executor, 'dispatch_generation': args.dispatch_generation or '', 'launch_worker': str(launch_worker).lower()})}",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"任务接管HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"无法连接本机评论任务API: {exc}") from exc
    worker_pid = payload.get("metrics", {}).get("worker_execution_pid")
    if args.executor == "hermes":
        api_root = Path(__file__).resolve().parents[1]
        if not args.job_log:
            raise RuntimeError("Hermes接管必须提供任务日志路径")
        log_path = Path(args.job_log).resolve()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        generation_token = re.sub(r"[^A-Za-z0-9_-]", "-", args.dispatch_generation or "unknown")[:120]
        gate_path = log_path.parent / f".hermes-start-{generation_token}.gate"
        gate_path.unlink(missing_ok=True)
        command = [
            sys.executable, str(api_root / "scripts" / "run_review_job_worker.py"), args.job_id,
            "--start-gate", str(gate_path),
            "--executor", "hermes",
            "--dispatch-generation", args.dispatch_generation or "",
            "--job-log", str(log_path),
        ]
        creation_flags = 0
        if os.name == "nt":
            creation_flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        log_stream = log_path.open("a", encoding="utf-8")
        try:
            process = subprocess.Popen(
                command, cwd=api_root, stdin=subprocess.DEVNULL,
                stdout=log_stream, stderr=subprocess.STDOUT,
                creationflags=creation_flags, close_fds=True,
            )
        finally:
            log_stream.close()
        worker_pid = process.pid
        try:
            event_request = Request(
                f"http://127.0.0.1:8000/api/v1/review-intelligence/jobs/{args.job_id}/execution-started",
                data=json.dumps({
                    "executor": "hermes", "execution_id": str(worker_pid),
                    "worker_pid": worker_pid, "dispatch_generation": args.dispatch_generation,
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urlopen(event_request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
            gate_path.write_text("start", encoding="utf-8")
        except Exception:
            process.terminate()
            process.wait(timeout=10)
            raise
    print(json.dumps({
        "job_id": args.job_id, "status": payload.get("status"),
        "stage": payload.get("stage"), "worker_pid": worker_pid,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
