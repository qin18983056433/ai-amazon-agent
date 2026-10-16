from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Callable

from .contracts import BatchPlan, ReviewRecord
from .files import read_json, read_jsonl, utc_now, write_json
from .providers import LLMProvider, ProviderProtocolError, ProviderTemporaryError


class VersionMismatchError(RuntimeError):
    pass


def _diagnostic_path(error_dir: Path, batch_id: str, suffix: str) -> Path:
    """Collision-free, path-length-safe file name for a batch diagnostic dump.

    Deeply nested part-NN splits produce batch ids long enough to exceed the
    Windows path limit; the previous tail-truncation scheme mapped several
    sibling batches onto the same file name and silently overwrote them.
    """
    digest = hashlib.sha1(batch_id.encode("utf-8")).hexdigest()[:12]
    candidate = error_dir / f"{digest}-{batch_id[:72]}-{suffix}.json"
    if len(str(candidate)) > 220:
        candidate = error_dir / f"{digest}-{suffix}.json"
    return candidate


def _batch_output_path(run_path: Path, batch_id: str) -> Path:
    """Batch result path, digest-shortened when the plain name would overflow.

    Batch ids are capped at ~100 characters by the split guard, which still
    leaves the plain ``batches/<id>.json`` path just inside the Windows limit;
    any longer id would fail to write at all. Short ids (every existing batch)
    keep the plain name, so completed runs stay byte-for-byte compatible.
    """
    plain = run_path / "batches" / f"{batch_id}.json"
    if len(str(plain)) <= 240:
        return plain
    digest = hashlib.sha1(batch_id.encode("utf-8")).hexdigest()[:16]
    return run_path / "batches" / f"batch-{digest}.json"


@dataclass(slots=True)
class ExecutionResult:
    total_batches: int
    completed_batches: int
    failed_batches: int
    skipped_batches: int
    attempts: int
    circuit_breaker_triggered: bool = False


def execution_version_key(
    *, schema_version: str, planner_version: str, provider: LLMProvider, prompt_version: str
) -> str:
    return ":".join(
        [schema_version, planner_version, provider.model_id, provider.model_version, prompt_version]
    )


def _batch_input_hash(batch: BatchPlan) -> str:
    payload = json.dumps(
        {"asin": batch.asin, "review_hashes": batch.review_hashes},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_planned_run(run_dir: Path) -> tuple[dict, list[ReviewRecord], list[BatchPlan]]:
    manifest = read_json(run_dir / "manifest.json")
    review_fields = {item.name for item in fields(ReviewRecord)}
    reviews = [
        ReviewRecord(**{key: value for key, value in row.items() if key in review_fields})
        for row in read_jsonl(run_dir / "raw-reviews.jsonl")
    ]
    batches = [BatchPlan(**row) for row in read_jsonl(run_dir / "batch-plan.jsonl")]
    return manifest, reviews, batches


class BatchExecutor:
    def __init__(
        self,
        provider: LLMProvider,
        *,
        concurrency: int = 4,
        timeout_seconds: float = 120.0,
        max_attempts: int = 3,
        consecutive_failure_limit: int = 2,
        base_backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if concurrency < 1 or timeout_seconds <= 0 or max_attempts < 1 or consecutive_failure_limit < 1:
            raise ValueError("invalid executor limits")
        self.provider = provider
        self.concurrency = concurrency
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max_attempts
        self.consecutive_failure_limit = consecutive_failure_limit
        self.base_backoff_seconds = max(0.0, base_backoff_seconds)
        self.sleep = sleep
        self._checkpoint_lock = threading.Lock()

    def execute(
        self, run_dir: str | Path, *, prompt_version: str = "unconfigured",
        allow_mixed_model_resume: bool = False,
    ) -> ExecutionResult:
        run_path = Path(run_dir)
        manifest, reviews, batches = load_planned_run(run_path)
        checkpoint_path = run_path / "checkpoint.json"
        checkpoint = read_json(checkpoint_path)
        provider_prompt_version = getattr(self.provider, "prompt_version", None)
        if provider_prompt_version:
            if prompt_version == "unconfigured":
                prompt_version = provider_prompt_version
            elif prompt_version != provider_prompt_version:
                raise VersionMismatchError(
                    "executor prompt_version does not match provider prompt_version"
                )
        expected_key = execution_version_key(
            schema_version=manifest["schema_version"],
            planner_version=manifest["planner_version"],
            provider=self.provider,
            prompt_version=prompt_version,
        )
        existing_key = checkpoint.get("execution_version_key")
        if existing_key and existing_key != expected_key and not allow_mixed_model_resume:
            raise VersionMismatchError(
                f"checkpoint version mismatch: {existing_key} != {expected_key}"
            )
        if existing_key and existing_key != expected_key:
            history = checkpoint.setdefault("execution_version_history", [])
            if existing_key not in history:
                history.append(existing_key)
            if expected_key not in history:
                history.append(expected_key)
        checkpoint["execution_version_key"] = expected_key
        checkpoint["provider"] = {
            "model_id": self.provider.model_id,
            "model_version": self.provider.model_version,
        }
        checkpoint["status"] = "running_fake" if self.provider.model_id == "fake-no-llm" else "running"
        checkpoint.setdefault("batches", {})

        review_index = {(review.asin, review.content_hash): review for review in reviews}
        batch_inputs: dict[str, list[ReviewRecord]] = {}
        skipped = 0
        pending: list[BatchPlan] = []
        for batch in batches:
            rows = []
            for review_hash in batch.review_hashes:
                key = (batch.asin, review_hash)
                if key not in review_index:
                    raise ValueError(f"batch references missing review: {batch.batch_id}:{review_hash}")
                rows.append(review_index[key])
            batch_inputs[batch.batch_id] = rows
            state = checkpoint["batches"].get(batch.batch_id)
            output_path = _batch_output_path(run_path, batch.batch_id)
            if (
                isinstance(state, dict)
                and state.get("status") == "completed"
                and state.get("input_hash") == _batch_input_hash(batch)
                and output_path.is_file()
            ):
                skipped += 1
            else:
                pending.append(batch)
                checkpoint["batches"][batch.batch_id] = {
                    "status": "pending",
                    "attempts": 0,
                    "input_hash": _batch_input_hash(batch),
                    "error": None,
                    "output_file": str(output_path),
                }
        write_json(checkpoint_path, checkpoint)

        completed = failed = attempts = 0
        consecutive_failures = 0
        circuit_breaker_triggered = False
        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            pending_iter = iter(pending)
            futures = {}

            def submit_next() -> bool:
                try:
                    batch = next(pending_iter)
                except StopIteration:
                    return False
                future = pool.submit(
                    self._execute_one,
                    batch,
                    batch_inputs[batch.batch_id],
                    run_path,
                    checkpoint_path,
                    checkpoint,
                )
                futures[future] = batch
                return True

            for _ in range(min(self.concurrency, len(pending))):
                submit_next()
            while futures:
                done, _ = wait(set(futures), return_when=FIRST_COMPLETED)
                for future in done:
                    futures.pop(future)
                    ok, used_attempts = future.result()
                    attempts += used_attempts
                    if ok:
                        completed += 1
                        consecutive_failures = 0
                    else:
                        failed += 1
                        consecutive_failures += 1
                        if consecutive_failures >= self.consecutive_failure_limit:
                            circuit_breaker_triggered = True
                if circuit_breaker_triggered:
                    # Do not enqueue more work. Already-running calls are allowed
                    # to finish so their checkpoint writes remain consistent.
                    continue
                while len(futures) < self.concurrency and submit_next():
                    pass

        checkpoint["status"] = (
            "circuit_open" if circuit_breaker_triggered
            else "fake_completed" if failed == 0 and self.provider.model_id == "fake-no-llm"
            else "completed" if failed == 0
            else "partial_failed"
        )
        checkpoint["circuit_breaker"] = {
            "triggered": circuit_breaker_triggered,
            "consecutive_failure_limit": self.consecutive_failure_limit,
            "reason": "consecutive_batch_failures" if circuit_breaker_triggered else None,
        }
        checkpoint["finished_at"] = utc_now()
        write_json(checkpoint_path, checkpoint)
        manifest["execution_status"] = checkpoint["status"]
        manifest["execution_provider"] = self.provider.model_id
        providers = manifest.setdefault("execution_providers", [])
        if self.provider.model_id not in providers:
            providers.append(self.provider.model_id)
        manifest["execution_attempts_last_run"] = attempts
        manifest["execution_attempts_total"] = int(
            manifest.get("execution_attempts_total", 0)
        ) + attempts
        manifest["failed_batches"] = failed
        manifest["circuit_breaker_triggered"] = circuit_breaker_triggered
        if self.provider.model_id == "fake-no-llm":
            manifest["status"] = "fake_validated_no_semantic_result"
            manifest["llm_calls"] = 0
            manifest["analyzed_reviews"] = 0
            manifest["coverage"] = 0.0
        else:
            manifest["llm_calls"] = int(manifest.get("llm_calls", 0)) + attempts
            completed_reviews = sum(
                batch.review_count
                for batch in batches
                if isinstance(checkpoint["batches"].get(batch.batch_id), dict)
                and checkpoint["batches"][batch.batch_id].get("status") == "completed"
            )
            manifest["status"] = "circuit_open" if circuit_breaker_triggered else "completed" if failed == 0 else "partial_failed"
            manifest["analyzed_reviews"] = completed_reviews
            manifest["coverage"] = (
                round(completed_reviews / len(reviews), 6) if reviews else 0.0
            )
        write_json(run_path / "manifest.json", manifest)
        return ExecutionResult(len(batches), completed, failed, skipped, attempts, circuit_breaker_triggered)

    def _execute_one(
        self,
        batch: BatchPlan,
        reviews: list[ReviewRecord],
        run_path: Path,
        checkpoint_path: Path,
        checkpoint: dict,
    ) -> tuple[bool, int]:
        output_path = _batch_output_path(run_path, batch.batch_id)
        for attempt in range(1, self.max_attempts + 1):
            self._update_state(
                checkpoint_path,
                checkpoint,
                batch.batch_id,
                status="running",
                attempts=attempt,
                started_at=utc_now(),
                error=None,
            )
            started = time.monotonic()
            try:
                output = self.provider.extract_batch(
                    batch.batch_id, reviews, timeout_seconds=self.timeout_seconds
                )
                elapsed = time.monotonic() - started
                if elapsed > self.timeout_seconds:
                    raise TimeoutError(
                        f"batch exceeded cooperative timeout: {elapsed:.3f}s"
                    )
                returned = {
                    (row.get("asin"), row.get("content_hash"))
                    for row in output.get("reviews", [])
                }
                expected = {(row.asin, row.content_hash) for row in reviews}
                if returned != expected:
                    raise ValueError("provider output review coverage mismatch")
                write_json(output_path, output)
                self._update_state(
                    checkpoint_path,
                    checkpoint,
                    batch.batch_id,
                    status="completed",
                    attempts=attempt,
                    finished_at=utc_now(),
                    error=None,
                )
                return True, attempt
            except (ProviderTemporaryError, TimeoutError) as exc:
                if exc.__class__.__name__ == "ProviderTruncatedOutputError":
                    increase_budget = getattr(self.provider, "increase_output_budget", None)
                    if callable(increase_budget):
                        increase_budget()
                if attempt >= self.max_attempts:
                    self._mark_failed(checkpoint_path, checkpoint, batch.batch_id, attempt, exc)
                    return False, attempt
                self.sleep(self.base_backoff_seconds * (2 ** (attempt - 1)))
            except ProviderProtocolError as exc:
                error_dir = run_path / "model-errors"
                error_dir.mkdir(parents=True, exist_ok=True)
                error_path = _diagnostic_path(error_dir, batch.batch_id, f"attempt-{attempt}")
                write_json(
                    error_path,
                    {
                        "batch_id": batch.batch_id,
                        "attempt": attempt,
                        "error_type": exc.__class__.__name__,
                        "error": str(exc)[:500],
                        "response": exc.raw_response,
                    },
                )
                repair = getattr(self.provider, "repair_batch", None)
                if callable(repair) and attempt <= 1:
                    try:
                        output = repair(
                            batch.batch_id, reviews, str(exc)[:300],
                            timeout_seconds=self.timeout_seconds,
                        )
                    except Exception as repair_exc:
                        repair_error_path = _diagnostic_path(
                            error_dir, batch.batch_id, f"attempt-{attempt}-repair-failed"
                        )
                        write_json(
                            repair_error_path,
                            {"error": f"{repair_exc.__class__.__name__}: {str(repair_exc)[:500]}"},
                        )
                        output = None
                    if output is not None:
                        returned = {
                            (row.get("asin"), row.get("content_hash"))
                            for row in output.get("reviews", [])
                        }
                        expected = {(row.asin, row.content_hash) for row in reviews}
                        if returned == expected:
                            write_json(output_path, output)
                            self._update_state(
                                checkpoint_path,
                                checkpoint,
                                batch.batch_id,
                                status="completed",
                                attempts=attempt + 1,
                                finished_at=utc_now(),
                                error=None,
                                repaired=True,
                            )
                            return True, attempt + 1
                self._mark_failed(checkpoint_path, checkpoint, batch.batch_id, attempt, exc)
                return False, attempt
            except Exception as exc:
                self._mark_failed(checkpoint_path, checkpoint, batch.batch_id, attempt, exc)
                return False, attempt
        return False, self.max_attempts

    def _mark_failed(self, checkpoint_path: Path, checkpoint: dict, batch_id: str, attempts: int, exc: Exception) -> None:
        self._update_state(
            checkpoint_path,
            checkpoint,
            batch_id,
            status="failed",
            attempts=attempts,
            finished_at=utc_now(),
            error=f"{exc.__class__.__name__}: {str(exc)[:500]}",
        )

    def _update_state(self, checkpoint_path: Path, checkpoint: dict, batch_id: str, **changes) -> None:
        with self._checkpoint_lock:
            checkpoint["batches"].setdefault(batch_id, {}).update(changes)
            write_json(checkpoint_path, checkpoint)
