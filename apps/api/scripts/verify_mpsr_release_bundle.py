"""Read-only, offline handoff check; never uploads or repairs artifacts.

Run from apps/api: python -B scripts/verify_mpsr_release_bundle.py <bundle>
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.market_research_service import _validate_product_selection_result


def inspect_bundle(root: Path) -> dict:
    errors: list[str] = []
    checks: list[dict] = []
    for manifest_name in ('SHA256SUMS_artifacts.txt', 'SHA256SUMS_auditfiles.txt'):
        manifest = root / manifest_name
        if not manifest.is_file():
            errors.append(f'missing: {manifest_name}')
            continue
        for line in manifest.read_text(encoding='utf-8-sig').splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r'([0-9a-f]{64})\s+(.+)', line)
            if not match:
                errors.append(f'invalid manifest line in {manifest_name}')
                continue
            expected, name = match.groups()
            # This handoff format is deliberately flat; never follow arbitrary paths.
            if '/' in name or '\\' in name or ':' in name or name in {'.', '..'}:
                errors.append(f'unsafe manifest entry in {manifest_name}')
                continue
            path = root / name
            if not path.is_file() or path.resolve().parent != root.resolve():
                errors.append(f'missing/nonlocal manifest file: {name}')
                continue
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            checks.append({'file': name, 'manifest_hash_matches': actual == expected})
            if actual != expected:
                errors.append(f'manifest hash mismatch: {name}')
    try:
        response = json.loads((root / 'response_completed.json').read_text(encoding='utf-8-sig'))
        _validate_product_selection_result('generate_segment_report', response)
        contract_valid = True
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        errors.append(f'response contract failed ({type(exc).__name__})')
        return {'valid': False, 'contract_valid': False, 'manifest_checks': checks, 'errors': errors}

    quality = json.loads((root / 'report_quality_audit.json').read_text(encoding='utf-8-sig'))
    if quality != response['summary']['report_quality_audit']:
        errors.append('report_quality_audit.json differs from response summary')
    artifacts = []
    for item in response['artifacts']:
        name = item.get('filename', '')
        if not name or '/' in name or '\\' in name or ':' in name:
            errors.append('invalid artifact filename')
            continue
        path = root / name
        if not path.is_file() or path.resolve().parent != root.resolve():
            errors.append('artifact is missing or outside bundle')
            continue
        content = path.read_bytes()
        actual_sha = hashlib.sha256(content).hexdigest()
        record = {
            'type': item['type'], 'actual_size_bytes': len(content), 'actual_sha256': actual_sha,
            'declared_size_bytes': item.get('size_bytes'), 'declared_sha256': item.get('sha256'),
            'size_matches': len(content) == item.get('size_bytes'),
            'sha256_matches': actual_sha == item.get('sha256'),
        }
        artifacts.append(record)
        if not record['size_matches'] or not record['sha256_matches']:
            errors.append(f"response artifact bytes mismatch: {item['type']}")
    return {
        'valid': not errors, 'contract_valid': contract_valid, 'manifest_checks': checks,
        'artifacts': artifacts, 'errors': errors, 'remote_cos_verified': False,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path)
    args = parser.parse_args()
    try:
        result = inspect_bundle(args.bundle)
    except (OSError, ValueError, TypeError, KeyError):
        result = {'valid': False, 'errors': ['bundle unreadable or malformed'], 'remote_cos_verified': False}
    print(json.dumps(result, ensure_ascii=True, indent=2))
    raise SystemExit(0 if result['valid'] else 1)
