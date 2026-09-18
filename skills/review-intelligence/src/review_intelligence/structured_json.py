from __future__ import annotations

import json
import re
from typing import Any


_FENCE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)


def _repair_structural_punctuation(text: str) -> str:
    """Repair commas only outside JSON strings; never touch evidence text."""
    output: list[str] = []
    in_string = False
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if in_string:
            output.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            output.append(char)
            index += 1
            continue
        if char == ",":
            cursor = index + 1
            while cursor < len(text) and text[cursor].isspace():
                cursor += 1
            if cursor >= len(text) or text[cursor] in "}]":
                index += 1
                continue
            previous = next((value for value in reversed(output) if not value.isspace()), "")
            if previous in "[{,":
                index += 1
                continue
        if char == "{":
            previous = next((value for value in reversed(output) if not value.isspace()), "")
            if previous == "}":
                output.append(",")
        output.append(char)
        index += 1
    return "".join(output)


def _syntax_variants(text: str) -> list[str]:
    """Return conservative syntax-only repairs without inventing values."""
    base = text.strip().lstrip("\ufeff")
    variants = [base]
    fenced = _FENCE.findall(base)
    variants.extend(part.strip() for part in fenced if part.strip())
    for candidate in list(variants):
        repaired = candidate
        for _ in range(3):
            previous = repaired
            repaired = _repair_structural_punctuation(repaired)
            if repaired == previous:
                break
        if repaired != candidate:
            variants.append(repaired)
    return list(dict.fromkeys(value for value in variants if value))


def parse_json_value(text: str, *, expected_keys: tuple[str, ...] = ()) -> Any:
    """Parse model JSON with safe wrappers/punctuation tolerance.

    Deliberately does not auto-close truncated JSON or guess missing string
    quotes, because either can silently discard or alter model evidence.
    """
    last_error: json.JSONDecodeError | None = None
    fallback: Any = None
    for candidate in _syntax_variants(text):
        attempts = [candidate]
        attempts.extend(candidate[index:] for index, char in enumerate(candidate) if char in "{[")
        for attempt in attempts:
            try:
                parsed, _ = json.JSONDecoder().raw_decode(attempt)
                if isinstance(parsed, str):
                    parsed = json.loads(parsed)
                if not expected_keys:
                    return parsed
                unwrapped = unwrap_object(parsed)
                if isinstance(unwrapped, dict) and any(key in unwrapped for key in expected_keys):
                    return parsed
                if fallback is None:
                    fallback = parsed
            except (json.JSONDecodeError, TypeError) as exc:
                if isinstance(exc, json.JSONDecodeError):
                    last_error = exc
    if expected_keys and fallback is not None:
        raise json.JSONDecodeError("model JSON missing expected root keys", text, 0)
    if last_error is not None:
        raise last_error
    raise json.JSONDecodeError("empty model JSON", text, 0)


def unwrap_object(value: Any) -> dict[str, Any] | None:
    """Unwrap common provider envelopes while preserving the actual payload."""
    if not isinstance(value, dict):
        return None
    current = value
    for _ in range(3):
        if any(key in current for key in ("reviews", "parents", "mappings")):
            return current
        # Some otherwise compliant models rename the assignment array despite
        # receiving a strict schema. Normalize only when every row proves that
        # it is a label-to-parent mapping; no values or semantics are changed.
        for alias in ("assignments", "labels", "results"):
            rows = current.get(alias)
            if (
                isinstance(rows, list) and rows
                and all(
                    isinstance(row, dict)
                    and "label_id" in row and "parent_id" in row
                    for row in rows
                )
            ):
                return {"mappings": rows}
        # Some models collapse an assignment array into a direct
        # {label_id: parent_id} object. Accept it only when every key/value is
        # a non-empty scalar identifier, so ordinary provider envelopes and
        # taxonomy objects cannot be mistaken for assignments.
        if (
            current
            and all(
                isinstance(label_id, str)
                and re.fullmatch(r"[0-9a-fA-F]{16}", label_id.strip()) is not None
                and isinstance(parent_id, str) and bool(parent_id.strip())
                for label_id, parent_id in current.items()
            )
        ):
            return {
                "mappings": [
                    {"label_id": label_id, "parent_id": parent_id}
                    for label_id, parent_id in current.items()
                ]
            }
        # Preserve the alternative {parent_id: [label_id, ...]} shape for the
        # assignment validator. It is converted only after that validator can
        # prove every parent and label belongs to the current request.
        if (
            current
            and all(
                isinstance(parent_id, str) and bool(parent_id.strip())
                and isinstance(label_ids, list)
                and all(isinstance(label_id, str) for label_id in label_ids)
                for parent_id, label_ids in current.items()
            )
        ):
            return {"grouped_mappings": current}
        nested = next(
            (current.get(key) for key in ("data", "result", "output") if isinstance(current.get(key), dict)),
            None,
        )
        if nested is None:
            return current
        current = nested
    return current
