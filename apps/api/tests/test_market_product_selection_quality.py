from __future__ import annotations

from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.integrations.market_research_cos import MarketResearchCosError
from app.services.market_product_selection_quality import QUALITY_ZERO_COUNTS, REGISTRY_ZERO_COUNTS
from app.services.market_research_artifacts import cos_artifact
from app.services.market_research_service import (
    _validate_product_selection_result, build_product_selection_prompt, job_to_dict, run_job,
)
from scripts.verify_mpsr_release_bundle import inspect_bundle

FIXTURE = Path(__file__).parent / 'fixtures' / 'mpsr_v11_response.json'


def response() -> dict:
    return json.loads(FIXTURE.read_text(encoding='utf-8'))


def validate(value: dict) -> None:
    _validate_product_selection_result('generate_segment_report', value)


def sync_audits(value: dict) -> None:
    summary = value['summary']
    for name in ('outlier_audit', 'metric_quality_audit', 'conclusion_registry_audit'):
        summary['report_quality_audit'][name] = deepcopy(summary[name])


class SelectionQualityV11Tests(unittest.TestCase):
    def test_real_frozen_envelope_is_accepted_without_mutation(self):
        value = response()
        before = deepcopy(value)
        validate(value)
        self.assertEqual(value, before)
        # Distinct domains: hidden source findings != rendered metric rows.
        self.assertEqual(value['summary']['outlier_audit']['unverified_count'], 7)
        self.assertEqual(value['summary']['outlier_audit']['low_base_count'], 2)
        self.assertEqual(value['summary']['metric_quality_audit']['low_base_metric_count'], 5)

    def test_legacy_zero_refs_do_not_replace_registry(self):
        value = response()
        self.assertEqual(value['summary']['conclusion_eligibility_audit']['conclusion_metric_ref_count'], 0)
        validate(value)
        del value['summary']['conclusion_registry_audit']
        with self.assertRaisesRegex(RuntimeError, 'conclusion_registry_audit'):
            validate(value)

    def test_all_quality_zero_fields_reject_nonzero_missing_and_fake_zero(self):
        for field in QUALITY_ZERO_COUNTS:
            for bad in (1, -1, False, '0', 0.0, None):
                with self.subTest(field=field, bad=bad):
                    value = response()
                    value['summary']['report_quality_audit'][field] = bad
                    with self.assertRaisesRegex(RuntimeError, field):
                        validate(value)
            value = response()
            del value['summary']['report_quality_audit'][field]
            with self.subTest(field=field, missing=True), self.assertRaises(RuntimeError):
                validate(value)

    def test_all_registry_zero_fields_are_required_and_strict(self):
        for field in REGISTRY_ZERO_COUNTS:
            for bad in (1, -1, True, False, '0', 0.0, None):
                value = response()
                value['summary']['conclusion_registry_audit'][field] = bad
                sync_audits(value)
                with self.subTest(field=field, bad=bad), self.assertRaisesRegex(RuntimeError, field):
                    validate(value)
            value = response()
            del value['summary']['conclusion_registry_audit'][field]
            sync_audits(value)
            with self.subTest(field=field, missing=True), self.assertRaises(RuntimeError):
                validate(value)

    def test_all_audit_copies_must_match_including_types(self):
        for name, field in (
            ('outlier_audit', 'conflict_count'),
            ('metric_quality_audit', 'extreme_growth_unsafe_count'),
            ('conclusion_registry_audit', 'conclusion_unknown_id_count'),
        ):
            value = response()
            value['summary']['report_quality_audit'][name][field] = False
            with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, '双份审计'):
                validate(value)

    def test_registry_count_reconciliation(self):
        for field, bad in (
            ('conclusion_registry_count', 0), ('conclusion_displayed_count', 0),
            ('conclusion_display_occurrence_count', 85), ('conclusion_suppressed_count', 4),
            ('conclusion_retained_count', 56), ('conclusion_rewritten_count', -1),
        ):
            value = response()
            value['summary']['conclusion_registry_audit'][field] = bad
            sync_audits(value)
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                validate(value)

    def test_versions_and_registry_metadata_fail_closed(self):
        for field, bad in (
            ('contract_version', '1.0'), ('registry_file', '../conclusion_registry.json'),
            ('manifest_files', []), ('manifest_files', ['conclusion_display_markdown.json'] * 2),
        ):
            value = response()
            value['summary']['conclusion_registry_audit'][field] = bad
            sync_audits(value)
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, field):
                validate(value)
        value = response()
        value['summary']['report_quality_audit']['contract_version'] = '1.0'
        with self.assertRaisesRegex(RuntimeError, '版本'):
            validate(value)

    def test_nan_inf_and_non_numeric_lineage_coverage_rejected(self):
        for bad in (float('nan'), float('inf'), -float('inf'), True, '1', 0.99):
            value = response()
            value['summary']['report_quality_audit']['visible_metric_lineage_coverage'] = bad
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                validate(value)
        value = response()
        value['summary']['price_outlier_audit']['items'][0]['listing_price'] = float('nan')
        with self.assertRaisesRegex(RuntimeError, 'NaN'):
            validate(value)

    def test_low_base_cannot_be_zeroed_in_one_audit(self):
        value = response()
        value['summary']['metric_quality_audit']['low_base_metric_count'] = 0
        sync_audits(value)
        with self.assertRaisesRegex(RuntimeError, 'low_base_metric_count'):
            validate(value)

    def test_extreme_growth_and_metric_counts_reconcile(self):
        for field, bad in (
            ('extreme_growth_safely_disclosed_count', 16), ('low_base_period_count', 6),
            ('total_metric_row_count', 1),
        ):
            value = response()
            value['summary']['metric_quality_audit'][field] = bad
            if field != 'total_metric_row_count':
                value['summary']['report_quality_audit'][field] = bad
            sync_audits(value)
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                validate(value)

    def test_segment_duplicates_and_missing_zero_sample_segment_rejected(self):
        for mutate in ('duplicate', 'missing'):
            value = response()
            q = value['summary']['report_quality_audit']
            if mutate == 'duplicate':
                q['canonical_segment_order'][-1] = q['canonical_segment_order'][0]
            else:
                q['no_data_segment_count'] -= 1
            q['rendered_segment_order'] = list(q['canonical_segment_order'])
            with self.subTest(mutate=mutate), self.assertRaises(RuntimeError):
                validate(value)

    def test_product_counts_and_removed_asin_reconciliation(self):
        for field, bad in (('accepted_asin_count', 161), ('removed_asin_count', True),
                           ('categorized_asin_count', 159), ('removed_asins', ['B012345678'])):
            value = response()
            value['summary'][field] = bad
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                validate(value)

    def test_unsafe_price_candidate_cannot_enter_typical_price(self):
        for mutate in ('include', 'omit', 'count', 'scope', 'assert_only'):
            value = response()
            p = value['summary']['price_outlier_audit']
            if mutate == 'include':
                p['items'][0]['included_in_typical_price_metric'] = True
            elif mutate == 'omit':
                p['typical_price_excluded_asins'].remove('B0DBRZH6C3')
            elif mutate == 'count':
                p['typical_listing_price']['n'] += 1
            elif mutate == 'scope':
                p['scope'] = 'cleaned_sample'
            else:
                p['typical_listing_price']['pool_check']['reconciles'] = 1
            with self.subTest(mutate=mutate), self.assertRaises(RuntimeError):
                validate(value)

    def test_prompt_requests_frozen_contract_and_fresh_artifact_manifest(self):
        prompt = build_product_selection_prompt('mr-' + 'a' * 32, {
            'product_name': 'test', 'marketplace': 'US', 'workflow_action': 'generate_segment_report',
        })
        self.assertIn('"version": "1.1"', prompt)
        self.assertIn('conclusion_registry_audit', prompt)
        self.assertIn('不得沿用旧产物清单', prompt)

    def test_malformed_or_duplicate_final_artifact_is_rejected_without_cos(self):
        for extra in (None, 'invalid', {'type': 'xlsx'}):
            value = response()
            value['artifacts'].append(extra)
            with self.subTest(extra=extra), self.assertRaisesRegex(RuntimeError, '恰好返回'):
                validate(value)

    def test_custom_segment_labels_are_not_hardcoded_to_rebar_stakes(self):
        value = response()
        q = value['summary']['report_quality_audit']
        q['canonical_segment_order'] = [f'自定义细分{i}' for i in range(13)]
        q['rendered_segment_order'] = list(q['canonical_segment_order'])
        value['summary']['segment_order'] = [f'编号{i}' for i in range(13)]
        validate(value)


class SelectionWorkerReplayTests(unittest.TestCase):
    def make_job(self, value):
        return SimpleNamespace(
            id=value['request_id'], research_type='product_selection', product_name='rebar stakes',
            status='queued', stage='generating_segment_report', progress_percent=90,
            request_json={'workflow_action': 'generate_segment_report', 'product_name': 'rebar stakes',
                          'marketplace': 'US', 'previous_result': {'stage': 'segmentation_rule_selection'}},
            result_json=None, error_message=None, started_at=None, finished_at=None,
            created_at=None, updated_at=None, skill_name='market-product-selection-research',
            skill_version='1.1', skill_sha256=None,
        )

    def replay(self, value, verify_side_effect=None):
        job = self.make_job(value)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = job
        db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = job
        base = 'app.services.market_research_service.'
        with ExitStack() as stack:
            stack.enter_context(patch(base + 'SessionLocal', return_value=db))
            stack.enter_context(patch(base + 'get_settings', return_value=SimpleNamespace(
                market_research_cos_enabled=True, market_research_timeout_seconds=1, market_research_async_runs_enabled=False)))
            stack.enter_context(patch(base + 'prepare_cos_transport', return_value=([], [])))
            call = stack.enter_context(patch(base + 'call_hermes_agent_json', return_value=value))
            network = stack.enter_context(patch('app.integrations.market_research_cos._service_post',
                                                side_effect=verify_side_effect, return_value={}))
            executor = stack.enter_context(patch(base + '_executor'))
            stack.enter_context(patch(base + 'logger'))
            # Segment extraction is tested separately; this replay verifies the
            # quality/COS gates without allowing a second real download request.
            segment_mapping = stack.enter_context(patch('app.services.market_research_segments.attach_segment_mapping'))
            run_job(job.id)
            if job.status == 'completed':
                segment_mapping.assert_called_once_with(job, value)
        call.assert_called_once()
        executor.submit.assert_not_called()
        db.close.assert_called_once()
        return job, network

    def test_valid_metadata_reaches_existing_cos_verifier_then_completes(self):
        value = response()
        job, network = self.replay(value)
        self.assertEqual((job.status, job.stage), ('completed', 'completed'))
        network.assert_called_once()
        self.assertEqual(network.call_args.args[0], '/internal/artifacts/verify')
        self.assertEqual(network.call_args.args[1]['items'][0]['sha256'], value['artifacts'][0]['sha256'])
        self.assertEqual(job.result_json, value)

    def test_invalid_audit_kept_for_diagnostics_but_not_completed(self):
        value = response()
        value['summary']['report_quality_audit']['basis_difference_mislabel_count'] = 1
        job, network = self.replay(value)
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.result_json, value)
        self.assertEqual(job.request_json['previous_result']['stage'], 'segmentation_rule_selection')
        network.assert_not_called()

    def test_cos_byte_verification_failure_does_not_complete_or_retry(self):
        job, network = self.replay(response(), MarketResearchCosError('COS artifact service SHA-256 mismatch'))
        self.assertEqual(job.status, 'failed')
        self.assertIn('SHA-256 mismatch', job.error_message)
        network.assert_called_once()

    def test_historical_v10_result_is_readable_and_downloadable_without_revalidation(self):
        value = response()
        value['summary'] = {'report_quality_audit': {'contract_version': '1.0'}}
        job = self.make_job(value)
        job.status = job.stage = 'completed'
        job.result_json = value
        with patch('app.services.market_research_service._validate_product_selection_result') as validator:
            public = job_to_dict(job)
            artifact = cos_artifact(job, 'xlsx')
        validator.assert_not_called()
        self.assertEqual(public['result'], value)
        self.assertIn('xlsx', public['downloads'])
        self.assertEqual(artifact, value['artifacts'][0])


class OfflineBundleTests(unittest.TestCase):
    def test_consistent_offline_bytes_pass_without_claiming_cos_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = response()
            files = {}
            for item in value['artifacts']:
                data = b'offline-test-bytes-' + item['type'].encode()
                files[item['filename']] = data
                item.update(size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            files['response_completed.json'] = json.dumps(value).encode()
            files['report_quality_audit.json'] = json.dumps(value['summary']['report_quality_audit']).encode()
            for name, data in files.items():
                (root / name).write_bytes(data)
            manifest = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in files.items())
            (root / 'SHA256SUMS_artifacts.txt').write_text(manifest, encoding='utf-8')
            (root / 'SHA256SUMS_auditfiles.txt').write_text('', encoding='utf-8')
            result = inspect_bundle(root)
            self.assertTrue(result['valid'])
            self.assertFalse(result['remote_cos_verified'])

    def test_manifest_checks_do_not_hide_stale_response_artifact_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = response()
            files = {}
            for artifact in value['artifacts']:
                files[artifact['filename']] = b'new-final-bytes-' + artifact['type'].encode()
            files['response_completed.json'] = json.dumps(value).encode()
            files['report_quality_audit.json'] = json.dumps(value['summary']['report_quality_audit']).encode()
            for name, data in files.items():
                (root / name).write_bytes(data)
            manifest = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in files.items())
            (root / 'SHA256SUMS_artifacts.txt').write_text(manifest, encoding='utf-8')
            (root / 'SHA256SUMS_auditfiles.txt').write_text('', encoding='utf-8')
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            result = inspect_bundle(root)
            self.assertTrue(result['contract_valid'])
            self.assertTrue(all(item['manifest_hash_matches'] for item in result['manifest_checks']))
            self.assertFalse(result['valid'])
            self.assertEqual(len(result['errors']), 2)
            self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})


if __name__ == '__main__':
    unittest.main()
