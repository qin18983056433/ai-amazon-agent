from __future__ import annotations

import contextlib
import csv
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

try:  # Windows: cross-process file locking for checkpoint files.
    import msvcrt
except ImportError:  # pragma: no cover - non-Windows fallback
    msvcrt = None  # type: ignore[assignment]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextlib.contextmanager
def file_lock(path: Path, timeout: float = 5.0) -> Iterator[None]:
    """Cross-process mutual exclusion for files that multiple processes may
    rewrite (checkpoint.json etc).  On Windows, os.replace fails while another
    process holds a read handle (no FILE_SHARE_DELETE), so readers AND writers
    must take the same lock.  Falls back to a no-op on non-Windows."""
    lock_path = path.parent / f".{path.name}.lock"
    if msvcrt is None:
        yield
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        deadline = time.monotonic() + timeout
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)
        try:
            yield
        finally:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass


def _read_json_text(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_text_atomic(path: Path, payload: str, write_temp: Callable[[Path], None]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{path.name}.{uuid.uuid4().hex[:12]}.tmp"
    try:
        write_temp(temp)
        last_error: OSError | None = None
        for attempt in range(6):
            try:
                temp.replace(path)
                return
            except OSError as exc:
                last_error = exc
                time.sleep(min(0.05 * (2 ** attempt), 0.4))
        raise last_error  # type: ignore[misc]
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def read_json(path: Path) -> Any:
    with file_lock(path):
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                return _read_json_text(path)
            except (json.JSONDecodeError, OSError) as exc:
                last_error = exc
                time.sleep(min(0.05 * (2 ** attempt), 0.4))
        raise last_error  # type: ignore[misc]


def read_csv_rows(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
        return list(csv.DictReader(handle, delimiter=delimiter))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSONL at {path.name}:{line_number}") from exc
    return rows


def write_json(path: Path, data: Any) -> None:
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with file_lock(path):
        _write_text_atomic(path, payload, lambda temp: temp.write_text(payload, encoding="utf-8"))


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with file_lock(path):
        _write_text_atomic(
            path,
            "",
            lambda temp: _write_jsonl_temp(temp, rows),
        )


def _write_jsonl_temp(temp: Path, rows: Iterable[dict[str, Any]]) -> None:
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
