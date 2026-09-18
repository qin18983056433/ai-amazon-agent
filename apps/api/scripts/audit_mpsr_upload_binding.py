"""Isolated review probes for a downloaded Hermes upload-binding package.

No network, shell entrypoint, COS helper, real credentials or production files
are used. The transfer helper is an in-memory call recorder. The response
validator is stubbed to isolate the finalizer's pre-validation failure handling;
these probes do NOT constitute full Hermes validation or end-to-end acceptance.
Only newly created TemporaryDirectory test data can be written/deleted.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

JOB_ID = 'mr-' + 'a' * 32
OTHER_ID = 'mr-' + 'b' * 32


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def invoke(function, argv):
    with patch.object(sys, 'argv', argv), redirect_stdout(io.StringIO()):
        try:
            return {'exit': function(), 'exception': None}
        except SystemExit as exc:
            return {'exit': exc.code if isinstance(exc.code, int) else 1, 'exception': 'SystemExit'}
        except Exception as exc:
            return {'exit': None, 'exception': type(exc).__name__}


def probe(package: Path) -> dict:
    scripts = package / 'scripts'
    man = load_module('build_response_artifact_manifest', scripts / 'build_response_artifact_manifest.py')
    uploader = load_module('audited_uploader', scripts / 'upload_frozen_artifacts.py')
    requires_validator_exit = '--validator-exit' in (
        scripts / 'finalize_response_completed.py'
    ).read_text(encoding='utf-8')
    vr = ModuleType('validate_response')
    vr.validate = lambda *a, **kw: []
    with patch.dict(sys.modules, {'validate_response': vr}):
        finalizer = load_module('audited_finalizer', scripts / 'finalize_response_completed.py')

    results = []
    cases = (
        'control_success', 'duplicate_target', 'extra_target', 'foreign_key_both_sources',
        'wrong_key_suffix_both_sources', 'second_file_drift', 'second_file_missing',
        'fresh_scratch_task_without_prior_artifacts', 'invalid_audit_keeps_stale_completed',
        'null_record_keeps_stale_completed', 'control_audit_false_clears_stale_completed',
    )
    for case in cases:
        with tempfile.TemporaryDirectory(prefix='mpsr_local_probe_') as tmp:
            root = Path(tmp)
            task = root / ('task' if case.startswith('fresh_scratch') else JOB_ID)
            out = task / 'output'
            out.mkdir(parents=True)
            files = {'xlsx': out / 'report.xlsx', 'report_zip': out / 'report_Markdown报告.zip'}
            for atype, path in files.items():
                path.write_bytes(b'synthetic-control-flow-test-' + atype.encode())
            response = {'request_id': JOB_ID, 'status': 'running', 'summary': {}, 'artifacts': []}
            response_path = out / 'response.json'
            response_path.write_text(json.dumps(response), encoding='utf-8')
            if case.startswith('fresh_scratch'):
                try:
                    man.build_manifest(str(task), str(out), task_id=JOB_ID)
                    blocked = False
                except SystemExit:
                    blocked = True
                results.append({'case': case, 'build_blocked': blocked,
                                'contract_satisfied': not blocked})
                continue

            freeze = man.build_manifest(str(task), str(out))
            targets = [{
                'type': a['type'], 'object_key': a['object_key'], 'method': 'PUT',
                'upload_url': 'https://mock.invalid/' + a['type'],
                'headers': {'Content-Type': (
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                    if a['type'] == 'xlsx' else 'application/zip'
                )},
            } for a in freeze['artifacts']]
            if case == 'duplicate_target':
                targets.append(dict(targets[0]))
            elif case == 'extra_target':
                targets.append({**targets[0], 'type': 'md'})
            elif case == 'foreign_key_both_sources':
                for a, t in zip(freeze['artifacts'], targets):
                    a['object_key'] = a['object_key'].replace(JOB_ID, OTHER_ID)
                    t['object_key'] = a['object_key']
            elif case == 'wrong_key_suffix_both_sources':
                freeze['artifacts'][0]['object_key'] = f'market-research/{JOB_ID}/reports/other.xlsx'
                targets[0]['object_key'] = freeze['artifacts'][0]['object_key']
            elif case == 'second_file_drift':
                files['report_zip'].write_bytes(b'changed-after-freeze')
            elif case == 'second_file_missing':
                files['report_zip'].unlink()  # Only this probe's temporary test file.

            freeze_path = out / 'response_artifact_manifest.json'
            targets_path = root / 'targets.json'
            record_path = out / 'upload_record.json'
            freeze_path.write_text(json.dumps(freeze), encoding='utf-8')
            targets_path.write_text(json.dumps(targets), encoding='utf-8')
            calls = []

            def fake_put(url, path, **kwargs):
                # Deliberately no HTTP client or socket. Capture would-be PUTs.
                calls.append({'type': url.rsplit('/', 1)[-1],
                              'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
                return {'ok': True, 'status': 200, 'etag': 'synthetic-etag'}

            helper = SimpleNamespace(
                validate_upload_targets=lambda value: {'ok': False, 'message': 'classic xlsx+md pair'},
                upload_file=fake_put,
            )
            with patch.object(uploader, 'load_transfer_helper', return_value=(helper, 'in_memory_test_stub')):
                outcome = invoke(uploader.main, [
                    'upload', '--freeze-manifest', str(freeze_path), '--targets', str(targets_path),
                    '--record', str(record_path), '--artifacts-dir', str(out),
                ])

            if 'stale_completed' in case:
                completed = out / 'response_completed.json'
                completed.write_text('{"status":"completed","stale":true}', encoding='utf-8')
                audit_path = root / 'audit.out'
                audit_path.write_text('{"validation_passed":true}', encoding='utf-8')
                if case.startswith('invalid_audit'):
                    audit_path.write_text('invalid-json', encoding='utf-8')
                elif case.startswith('null_record'):
                    record_path.write_text('null', encoding='utf-8')
                else:
                    audit_path.write_text('{"validation_passed":false}', encoding='utf-8')
                outcome = invoke(finalizer.main, [
                    'finalize', str(task), str(audit_path), str(root / 'archive'),
                    '--freeze-manifest', str(freeze_path), '--upload-record', str(record_path),
                    *(['--validator-exit', '0'] if requires_validator_exit else []),
                ])
                satisfied = outcome['exit'] != 0 and not completed.exists()
                results.append({'case': case, **outcome, 'stale_completed_remains': completed.exists(),
                                'contract_satisfied': satisfied})
                continue

            if case == 'control_success':
                satisfied = outcome['exit'] == 0 and len(calls) == 2 and record_path.exists()
            else:
                satisfied = outcome['exit'] not in (None, 0) and len(calls) == 0
            results.append({'case': case, **outcome, 'would_be_put_calls': len(calls),
                            'record_written': record_path.exists(), 'contract_satisfied': satisfied})
    return {
        'kind': 'isolated_control_flow_probes', 'network_used': False,
        'full_hermes_validator_executed': False,
        'validator_exit_argument_supported': requires_validator_exit,
        'downloaded_package_modified': False, 'results': results,
        'passed': sum(r['contract_satisfied'] for r in results),
        'failed': sum(not r['contract_satisfied'] for r in results),
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    args = parser.parse_args()
    result = probe(args.package.resolve())
    print(json.dumps(result, ensure_ascii=True, indent=2))
    raise SystemExit(1 if result['failed'] else 0)
