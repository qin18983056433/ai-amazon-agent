from __future__ import annotations

import argparse
import contextlib
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.review_intelligence_jobs import register_worker_runtime_pid, run_claimed_job


def main() -> int:
    parser = argparse.ArgumentParser(description="运行已由智能体认领的评论分析任务")
    parser.add_argument("job_id")
    parser.add_argument("--start-gate")
    parser.add_argument("--executor", default="local_skill_worker")
    parser.add_argument("--dispatch-generation", default="")
    parser.add_argument("--job-log")
    args = parser.parse_args()
    gate_path = Path(args.start_gate).resolve() if args.start_gate else None
    if gate_path:
        deadline = time.monotonic() + 15
        while not gate_path.is_file() and time.monotonic() < deadline:
            time.sleep(0.1)
        if not gate_path.is_file():
            raise RuntimeError("Hermes执行登记超时，Skill工作进程未启动")
    log_path = Path(args.job_log).resolve() if args.job_log else None
    stream = log_path.open("a", encoding="utf-8", buffering=1) if log_path else None
    try:
        stdout_context = contextlib.redirect_stdout(stream) if stream else contextlib.nullcontext()
        stderr_context = contextlib.redirect_stderr(stream) if stream else contextlib.nullcontext()
        with stdout_context, stderr_context:
            print(f"worker runtime started pid={os.getpid()} executor={args.executor}", flush=True)
            if args.dispatch_generation:
                register_worker_runtime_pid(
                    args.job_id,
                    executor=args.executor,
                    worker_pid=os.getpid(),
                    dispatch_generation=args.dispatch_generation,
                )
            try:
                run_claimed_job(args.job_id)
            except Exception:
                traceback.print_exc()
                raise
            finally:
                print(f"worker runtime stopped pid={os.getpid()}", flush=True)
    finally:
        if stream:
            stream.close()
        if gate_path:
            gate_path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
