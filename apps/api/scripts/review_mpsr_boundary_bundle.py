"""Independent, offline review of the boundary4 handoff (not a COS acceptance).

The package is read-only. Only test fixtures use temporary directories. Bundled
tests use the vendored uploader against ephemeral loopback HTTP endpoints.
On Windows, the test-only freeze writer emits LF, as Hermes on Linux does.
Seven Linux shell entry tests are explicitly skipped, never counted as passed.
No production services, credentials, database, or external URLs are used.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True


def integrity(root: Path) -> dict:
    manifest = root / 'SHA256SUMS_all.txt'
    prefix = '/home/leping/.hermes/reports/' + root.name + '/'
    checks, errors = [], []
    for line in manifest.read_text(encoding='utf-8-sig').splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})\s+(.+)', line)
        if not match or not match[2].startswith(prefix):
            errors.append('invalid/nonlocal manifest entry')
            continue
        relative = match[2][len(prefix):]
        parts = relative.split('/')
        if any(p in {'', '.', '..'} or '\\' in p or ':' in p for p in parts):
            errors.append('unsafe manifest entry')
            continue
        path = root.joinpath(*parts).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            errors.append('missing/nonlocal file: ' + relative)
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        checks.append({'file': relative, 'sha256': actual, 'matches': actual == match[1]})
        if actual != match[1]:
            errors.append('hash mismatch: ' + relative)
    return {'manifest_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest(),
            'checked': len(checks), 'errors': errors, 'files': checks}


def run(root: Path) -> dict:
    before = integrity(root)
    if before['errors']:
        return {'valid': False, 'integrity_before': before}
    sys.path.insert(0, str(root / 'scripts'))
    env = {
        'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1',
        'NO_PROXY': '127.0.0.1,localhost,::1',
        'MPSR_TEST_FIXTURE_ROOT': str(root / 'test_fixtures'),
        'MPSR_COS_TRANSFER_PATH': str(root / 'deps' / 'cos_artifact_transfer.py'),
    }
    log = io.StringIO()
    with patch.dict(os.environ, env):
        binding = importlib.import_module('test_upload_binding')
        manifests = importlib.import_module('test_response_artifact_manifest')
        original_freeze = binding.BaseBindingTest._freeze

        def freeze_lf(case, task_id=binding.TASK_NAME):
            value = original_freeze(case, task_id=task_id)
            # Test fixture only; never edit downloaded source, final reports or assertions.
            case.freeze_path.write_bytes(json.dumps(value, ensure_ascii=False, indent=1).encode('utf-8'))
            return value

        with patch.object(binding.BaseBindingTest, '_freeze', freeze_lf):
            suite = unittest.TestSuite()
            skipped_classes = {'EntryStageTests', 'EntryStageFailureTests'}
            for module in (binding, manifests):
                for name, cls in vars(module).items():
                    if not isinstance(cls, type) or not issubclass(cls, unittest.TestCase):
                        continue
                    if cls.__module__ != module.__name__:
                        continue
                    if name in skipped_classes:
                        # Preserve all seven tests in the accounting and list the reason.
                        cls.__unittest_skip__ = True
                        cls.__unittest_skip_why__ = 'Requires native Linux shell entry/runtime; not certified on Windows'
                    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
            result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)

            # Extra consumer integration: real helper -> loopback -> Hermes finalizer ->
            # our current application's actual 1.1 response validator (no DB/network).
            binding.BaseBindingTest.setUpClass()
            case = binding.BaseBindingTest()
            try:
                case.setUp()
                record = case.do_upload()
                final = case.run_finalize('--allow-offline-mock')
                if final.returncode != 0:
                    raise RuntimeError('local finalizer failed: ' + final.stdout + final.stderr)
                doc = case.completed()
                sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                from app.services.market_research_service import _validate_product_selection_result
                _validate_product_selection_result('generate_segment_report', doc)
                bytes_checks = []
                for item in doc['artifacts']:
                    blob = (case.out / item['filename']).read_bytes()
                    received = case.server.received_for('report.xlsx' if item['type'] == 'xlsx' else 'report.zip')
                    digest = hashlib.sha256(blob).hexdigest()
                    bytes_checks.append({
                        'type': item['type'], 'size_bytes': len(blob), 'sha256': digest,
                        'manifest_matches': item['size_bytes'] == len(blob) and item['sha256'] == digest,
                        'http_put_count': len(received),
                        'received_bytes_match': len(received) == 1 and received[0]['size_bytes'] == len(blob)
                                                and received[0]['sha256'] == digest,
                    })
                roundtrip = {
                    'backend_contract_accepted': True,
                    'hermes_finalizer_exit': final.returncode,
                    'hermes_validate_response_used': True,
                    'full_report_quality_validator_recomputed': False,
                    'quality_source': 'bundled immutable report_quality_audit fixture',
                    'completed_mode': doc['summary']['artifact_upload']['mode'],
                    'production_upload_credential': doc['summary']['artifact_upload']['production_upload_credential'],
                    'artifacts': bytes_checks,
                    'remote_cos_verified': False,
                }
            finally:
                case.tearDown()
                binding.BaseBindingTest.tearDownClass()

    after = integrity(root)
    identical = before == after
    all_bytes = all(i['manifest_matches'] and i['received_bytes_match'] for i in roundtrip['artifacts'])
    return {
        'valid': result.wasSuccessful() and identical and all_bytes,
        'kind': 'windows_offline_review_with_explicit_linux_fixture_newlines',
        'package': root.name, 'package_modified': not identical,
        'internet_or_cos_used': False, 'loopback_http_used': True,
        'linux_entry_acceptance_complete': False, 'remote_cos_verified': False,
        'test_adapter': 'Only BaseBindingTest._freeze writes test JSON with LF (Linux behavior); no assertion/source changes',
        'tests': {'ran': result.testsRun, 'passed': result.testsRun - len(result.skipped) - len(result.failures) - len(result.errors),
                  'failed': len(result.failures), 'errors': len(result.errors),
                  'skipped': [{'test': test.id(), 'reason': why} for test, why in result.skipped]},
        'test_log': log.getvalue(), 'roundtrip': roundtrip, 'integrity': after,
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--output', type=Path, required=True, help='New local review evidence JSON; must not already exist')
    args = parser.parse_args()
    if os.name == 'nt' and not sys.flags.utf8_mode:
        parser.error('Run Python with -X utf8 so captured child-process UTF-8 output is decoded correctly')
    root = args.package.resolve()
    output = args.output.resolve()
    if output.is_relative_to(root) or output.exists():
        parser.error('Evidence output must be new and outside the immutable package')
    captured = io.StringIO()
    with redirect_stdout(captured):
        report = run(root)
    report['captured_test_stdout'] = captured.getvalue()
    with output.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(json.dumps({k: v for k, v in report.items() if k not in {'test_log', 'integrity', 'captured_test_stdout'}},
                     ensure_ascii=True, indent=2))
    print('Evidence:', output)
    raise SystemExit(0 if report['valid'] else 1)
