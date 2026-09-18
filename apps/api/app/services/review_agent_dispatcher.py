from __future__ import annotations

import os
import subprocess
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.core.config import Settings
from app.integrations.hermes_agent import request_review_execution_claim


@dataclass(frozen=True, slots=True)
class AgentTaskRequest:
    job_id: str
    dispatch_generation: str
    dispatch_python: Path
    worker_script: Path
    api_root: Path
    skill_root: Path
    workspace_root: Path
    log_path: Path

    @property
    def instruction(self) -> str:
        return (
            "这是评论分析任务的自动执行请求。只运行既定接管脚本，不查看或复述上传的评论内容，"
            "不修改任何项目源码，不创建其他任务，不询问用户。只执行一次脚本；脚本完成认领后立即退出，"
            "长时间分析由后端后台执行，不要等待分析完成，也不要重复运行。"
            f"Python解释器路径：{self.dispatch_python}。脚本路径：{self.worker_script}。"
            f"任务编号：{self.job_id}。调用脚本时追加参数 --dispatch-generation {self.dispatch_generation}。"
        )


class DispatchHandle(Protocol):
    executor: str
    execution_id: str

    def wait(self) -> int: ...


@dataclass(slots=True)
class ProcessDispatchHandle:
    executor: str
    execution_id: str
    process: subprocess.Popen[str]

    def wait(self) -> int:
        return self.process.wait()


class ThreadDispatchHandle:
    executor = "hermes"

    def __init__(self, target) -> None:
        self.execution_id = str(uuid.uuid4())
        self._return_code = 1
        self.error: str | None = None

        def run() -> None:
            try:
                target()
                self._return_code = 0
            except Exception as exc:  # The watcher reports failure; do not leak a thread traceback.
                self.error = f"{type(exc).__name__}: {exc}"

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def wait(self) -> int:
        self._thread.join()
        return self._return_code


class AgentDispatcher(Protocol):
    name: str

    def dispatch(self, request: AgentTaskRequest) -> DispatchHandle: ...


class LocalSkillWorkerDispatcher:
    """Deterministic local handoff to the background Skill worker.

    The previous implementation asked a second Codex CLI process to reconstruct
    and run a Windows command from prose. That added model/network latency and
    could corrupt backslashes in non-ASCII absolute paths. The worker script is
    already the complete, audited claim contract, so launch it directly.
    """
    name = "local_skill_worker"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def dispatch(self, request: AgentTaskRequest) -> ProcessDispatchHandle:
        command = [
            str(request.dispatch_python), str(request.worker_script), request.job_id,
            "--dispatch-generation", request.dispatch_generation,
        ]
        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with request.log_path.open("w", encoding="utf-8") as log_stream:
            process = subprocess.Popen(
                command, cwd=request.api_root, stdout=log_stream,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="strict",
                creationflags=creation_flags,
            )
        return ProcessDispatchHandle(self.name, str(process.pid), process)


class HermesDispatcher:
    name = "hermes"

    def dispatch(self, request: AgentTaskRequest) -> ThreadDispatchHandle:
        # Reject a bad local contract before spending a Hermes turn. In
        # particular, a missing Windows path must not be handed to search_files.
        required_files = {
            "Python解释器": request.dispatch_python,
            "任务接管脚本": request.worker_script,
            "Skill入口": request.skill_root / "SKILL.md",
        }
        missing = [name for name, path in required_files.items() if not path.is_file()]
        if not request.api_root.is_dir() or missing:
            raise RuntimeError(f"Hermes本机接管路径不可用：{'、'.join(missing) or '工作目录'}")

        def submit() -> None:
            try:
                decision = request_review_execution_claim({
                    "contract": "review-intelligence-hermes-execution-v2",
                    "job_id": request.job_id,
                    "dispatch_generation": request.dispatch_generation,
                    "execution_mode": "hermes_runs_skill_launcher",
                    "skill_root": str(request.skill_root),
                    "skill_entry": str(request.skill_root / "SKILL.md"),
                    "working_directory": str(request.api_root),
                    "local_paths_verified": True,
                    "argv": [
                        str(request.dispatch_python), str(request.worker_script), request.job_id,
                        "--dispatch-generation", request.dispatch_generation,
                        "--executor", "hermes",
                        "--job-log", str(request.log_path.parent / "job-worker.log"),
                    ],
                    "data_policy": "no_review_text_sent_to_hermes",
                })
                request.log_path.write_text(
                    f"Hermes action={decision['action']} reason={decision['reason']}\n",
                    encoding="utf-8",
                )
                if decision["action"] != "skill_started":
                    raise RuntimeError(f"Hermes 拒绝接管：{decision['reason']}")
                with request.log_path.open("a", encoding="utf-8") as stream:
                    stream.write(f"Hermes execution_id={decision.get('execution_id') or 'not-reported'}\n")
            except Exception as exc:
                with request.log_path.open("a", encoding="utf-8") as stream:
                    stream.write(f"Hermes dispatch failed: {type(exc).__name__}: {str(exc)[:1000]}\n")
                raise

        return ThreadDispatchHandle(submit)


def create_agent_dispatcher(executor: str, settings: Settings) -> AgentDispatcher:
    normalized = executor.strip().lower()
    if normalized in {"local_skill_worker", "codex", "codex_cli"}:
        # codex/codex_cli remain migration aliases for older .env files. This
        # lane does not invoke a Codex agent or Codex CLI process.
        return LocalSkillWorkerDispatcher(settings)
    if normalized in {"hermes", "hermes_http"}:
        return HermesDispatcher()
    raise ValueError(f"不支持的智能体执行器：{executor}")
