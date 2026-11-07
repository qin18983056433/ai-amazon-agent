import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user, get_db
from app.api.v1.endpoints.admin_model_versions import router
from app.models.model_version import ModelVersionNotice, ModelVersionPreference, ModelVersionRun, ModelVersionState
from app.services import model_versions as v


def settings(**values):
    return SimpleNamespace(review_intelligence_model_id='qwen3:27b', review_rag_embedding_model='qwen3-embedding:latest',
        deepseek_model_id='deepseek-v3-pro', deepseek_flash_model_id='deepseek-flash', ephone_model_id='gpt-4.1',
        hermes_agent_model='hermes-agent', model_version_http_timeout_seconds=2, model_version_checks_enabled=True, **values)


NOW = datetime(2026, 11, 5, 3, tzinfo=timezone.utc)


class DiscoveryTests(unittest.TestCase):
    def test_schedule_boundaries_in_shanghai_and_year_rollover(self):
        for now, previous, following in [
            ('2026-11-01T00:59:00+00:00', '2026-10-15T01:00:00+00:00', '2026-11-01T01:00:00+00:00'),
            ('2026-11-01T01:00:00+00:00', '2026-11-01T01:00:00+00:00', '2026-11-15T01:00:00+00:00'),
            ('2026-12-31T12:00:00+00:00', '2026-12-15T01:00:00+00:00', '2027-01-01T01:00:00+00:00'),
        ]:
            with self.subTest(now=now):
                due, next_due = v.schedule(datetime.fromisoformat(now))
                self.assertEqual(due.isoformat(), previous)
                self.assertEqual(next_due.isoformat(), following)

    def test_version_comparison_is_numeric_not_lexical(self):
        self.assertGreater(v.version('Qwen3.10-27B', 'qwen'), v.version('qwen3.9:27b', 'qwen'))
        self.assertIsNone(v.version('deepseek-flash', 'deepseek'))
        self.assertIsNone(v.version('hermes-agent', 'unknown'))

    def test_inventory_does_not_infer_models_from_custom_alias(self):
        config = settings()
        config.review_intelligence_model_id = 'custom-private'
        self.assertEqual(v.inventory(config)[0]['family'], 'unknown')

    def test_hf_filters_out_community_and_wrong_modality(self):
        item = v.inventory(settings())[0]
        body = json.dumps([{'id':'Qwen/Qwen4-27B'}, {'id':'Someone/Qwen99'}, {'id':'Qwen/Qwen5-Embedding'}])
        found = v.candidates('huggingface', body, item, 'https://huggingface.co/api/models')
        self.assertEqual([r['candidate'] for r in found], ['Qwen/Qwen4-27B'])

    def test_missing_source_schema_does_not_pass(self):
        with self.assertRaises(ValueError):
            v.candidates('huggingface', '{}', v.inventory(settings())[0], '')
        with self.assertRaises(ValueError):
            v.candidates('openai', '<html>blocked</html>', v.inventory(settings())[4], '')

    def test_flux_other_task_models_are_not_image_upgrade_candidates(self):
        item = next(i for i in v.inventory(settings()) if i['key']=='flux')
        body = json.dumps([{'id':'black-forest-labs/flux-3-action-droid','pipeline_tag':'robotics'},
            {'id':'black-forest-labs/FLUX.3-image','pipeline_tag':'text-to-image'}])
        found = v.candidates('huggingface',body,item,'')
        self.assertEqual([n['candidate'] for n in found],['black-forest-labs/FLUX.3-image'])

    def test_retirement_requires_same_paragraph_exact_model(self):
        item = {'current_model':'gpt-4.1', 'family':'gpt'}
        body = '<p>gpt-4.1 continues serving successfully and has standard API access.</p><p>gpt-4 is deprecated and shutting down in 2027.</p>'
        self.assertEqual(v.candidates('deprecations',body,item,'https://developers.openai.com/api/docs/deprecations'), [])
        body += '<p>gpt-4.1 is deprecated; shutdown 2027-01-01. Review the migration guidance.</p>'
        found = v.candidates('deprecations',body,item,'https://developers.openai.com/api/docs/deprecations')
        self.assertEqual(len(found),1)
        self.assertIn('2027-01-01',found[0]['evidence'])

    def test_official_fetch_rejects_arbitrary_and_credential_urls_without_network(self):
        for url in ('http://huggingface.co/x','https://127.0.0.1/x','https://huggingface.co.evil/x','https://user:secret@huggingface.co/x','https://huggingface.co:443/x'):
            with self.subTest(url=url), patch.object(v, 'build_opener') as opener:
                with self.assertRaises(ValueError):
                    v.official_get(url, 1)
                opener.assert_not_called()

    def test_retirement_table_does_not_alert_for_replacement_model(self):
        html = '<table><tr><th>Shutdown date</th><th>Model</th><th>Recommended replacement</th></tr><tr><td>2027-01-01</td><td>gpt-4</td><td>gpt-4.1</td></tr></table>'
        self.assertEqual(v.retirement_rows(html,'gpt-4.1'),[])
        self.assertEqual(len(v.retirement_rows(html,'gpt-4')),1)
        html = html.replace('2027-01-01','deprecated; shutdown 2027-01-01')
        html = '<p>Official model lifecycle announcement. Verify the retired model column, not the recommended replacement column.</p>' + html
        self.assertEqual(v.candidates('deprecations',html,{'current_model':'gpt-4.1','family':'gpt'},''),[])

    def test_inspection_uses_bounded_gets_and_preserves_failures(self):
        calls = []
        def fetch(url, timeout):
            calls.append(url)
            if 'huggingface.co' in url:
                return json.dumps([{'id':'Qwen/Qwen4-27B','createdAt':'2026-11-01T00:00:00Z'}])
            raise OSError('network unavailable')
        results, notices = v.inspect_models(settings(), fetch)
        self.assertLessEqual(len(calls), 7)
        self.assertTrue(any(r['status']=='failed' for r in results))
        self.assertTrue(any(n['candidate']=='Qwen/Qwen4-27B' for n in notices))
        self.assertEqual(next(r for r in results if r['key']=='hermes')['status'], 'unmapped')

    def test_alias_announcements_not_claimed_as_confirmed_upgrade(self):
        item = {'key':'flash','current_model':'deepseek-flash','family':'deepseek','runtime':'cloud','module':'test'}
        with patch.object(v, 'inventory', return_value=[item]):
            results, notices = v.inspect_models(settings(), lambda *_:'<p>DeepSeek-V4.1-Flash released.</p>' * 8)
        self.assertEqual(notices[0]['kind'], 'announcement')
        self.assertEqual(results[0]['status'], 'candidate_found')


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=StaticPool)
        for model in (ModelVersionState,ModelVersionRun,ModelVersionNotice,ModelVersionPreference):
            model.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)
        self.db = self.factory()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.config_patch = patch.object(v,'get_settings',return_value=settings())
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)

    def notice(self, **changes):
        return dict(model_key='review',current_model='qwen3:27b',candidate='Qwen/Qwen4-27B',kind='version',
            source_url='https://huggingface.co/Qwen/Qwen4-27B',evidence='Official release',published_at=None,**changes)

    def success(self, trigger='scheduled', now=NOW):
        token = v.claim(self.db,trigger,now)
        self.assertIsNotNone(token)
        rows = [{**v.inventory(settings())[0], 'status':'no_candidate'}]
        v.finish(self.db,token,rows,[self.notice()],now+timedelta(seconds=5))
        return token

    def test_single_flight_across_sessions(self):
        self.assertTrue(v.claim(self.db,'manual',NOW))
        with self.factory() as other:
            self.assertIsNone(v.claim(other,'manual',NOW))

    def test_success_not_repeated_same_half_month(self):
        self.success()
        self.assertIsNone(v.claim(self.db,'scheduled',NOW+timedelta(days=1)))
        self.assertIsNotNone(v.claim(self.db,'scheduled',datetime(2026,11,15,1,tzinfo=timezone.utc)))

    def test_duplicate_finish_is_a_no_op(self):
        token = self.success()
        v.finish(self.db,token,[],[],NOW+timedelta(seconds=10))
        self.assertEqual(self.db.get(ModelVersionRun,token).status,'completed')

    def test_three_attempt_limit_with_six_hour_backoff(self):
        for attempt in range(3):
            now = NOW + timedelta(hours=6*attempt)
            token = v.claim(self.db,'scheduled',now)
            self.assertTrue(token)
            v.finish(self.db,token,[{'status':'failed'}],[],now+timedelta(seconds=1))
            self.assertIsNone(v.claim(self.db,'scheduled',now+timedelta(minutes=1)))
        self.assertIsNone(v.claim(self.db,'scheduled',NOW+timedelta(hours=20)))

    def test_stale_worker_cannot_finish_new_run(self):
        old = v.claim(self.db,'manual',NOW)
        new = v.claim(self.db,'manual',NOW+timedelta(minutes=21))
        self.assertTrue(new)
        v.finish(self.db,old,[],[self.notice()],NOW+timedelta(minutes=22))
        self.assertEqual(len(list(self.db.scalars(select(ModelVersionNotice)))),0)
        self.assertEqual(self.db.get(ModelVersionRun,old).status,'interrupted')

    def test_duplicate_candidate_does_not_reset_read_state(self):
        self.success()
        n = self.db.scalar(select(ModelVersionNotice))
        self.db.add(ModelVersionPreference(user_id=1,notice_id=n.id,action='read'))
        self.db.commit()
        self.success('manual',NOW+timedelta(minutes=2))
        self.assertEqual(len(list(self.db.scalars(select(ModelVersionNotice)))),1)
        self.assertEqual(v.snapshot(self.db,1,NOW+timedelta(minutes=3))['unread_count'],0)
        self.assertEqual(v.snapshot(self.db,2,NOW+timedelta(minutes=3))['unread_count'],1)

    def test_snooze_expires_and_config_change_hides_old_notice(self):
        self.success()
        n = self.db.scalar(select(ModelVersionNotice))
        self.db.add(ModelVersionPreference(user_id=1,notice_id=n.id,action='snoozed',snoozed_until=NOW+timedelta(days=7)))
        self.db.commit()
        self.assertEqual(v.snapshot(self.db,1,NOW)['unread_count'],0)
        self.assertEqual(v.snapshot(self.db,1,NOW+timedelta(days=8))['unread_count'],1)
        config = settings(); config.review_intelligence_model_id='qwen4:27b'
        with patch.object(v,'get_settings',return_value=config):
            self.assertEqual(v.snapshot(self.db,1,NOW)['notices'],[])

    def test_failure_keeps_existing_notices(self):
        self.success()
        token = v.claim(self.db,'manual',NOW+timedelta(minutes=2))
        v.finish(self.db,token,[],[],NOW+timedelta(minutes=3),error='failed')
        snap = v.snapshot(self.db,1,NOW+timedelta(minutes=4))
        self.assertEqual(snap['last_status'],'failed')
        self.assertEqual(snap['unread_count'],1)
        self.assertFalse(snap['automatic_upgrade'])

    def test_admin_http_permissions_actions_and_async_check(self):
        app = FastAPI(); app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.db
        client = TestClient(app)
        self.assertEqual(client.get('/admin/model-versions').status_code,401)
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1,is_superuser=False)
        for method,path,body in [('GET','',None),('POST','/check',{}),('POST','/notices/fake/action',{'action':'read'})]:
            self.assertEqual(client.request(method,'/admin/model-versions'+path,json=body).status_code,403)
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1,is_superuser=True)
        self.success()
        n = self.db.scalar(select(ModelVersionNotice))
        for action in ('read','ignored','snoozed','unread'):
            self.assertEqual(client.post(f'/admin/model-versions/notices/{n.id}/action',json={'action':action}).status_code,200)
        self.assertEqual(client.post(f'/admin/model-versions/notices/{n.id}/action',json={'action':'upgrade'}).status_code,422)
        self.assertEqual(client.post('/admin/model-versions/notices/missing/action',json={'action':'read'}).status_code,404)
        with patch.object(v,'utcnow',return_value=NOW+timedelta(minutes=2)), patch.object(v,'execute') as execute:
            self.assertEqual(client.post('/admin/model-versions/check').status_code,202)
            execute.assert_called_once()
        self.assertEqual(client.get('/admin/model-versions').headers['cache-control'],'no-store')


if __name__ == '__main__':
    unittest.main()
