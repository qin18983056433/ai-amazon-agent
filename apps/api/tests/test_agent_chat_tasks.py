from datetime import timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user, get_db
from app.api.v1.endpoints import agent
from app.models.agent_chat import AgentChatTask
from app.models.user import User
from app.services import agent_chat_tasks as tasks


class AgentTaskTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        User.__table__.create(self.engine)
        AgentChatTask.__table__.create(self.engine)
        self.factory = sessionmaker(bind=self.engine)
        self.db = self.factory()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        for identity in (1,2):
            self.db.add(User(id=identity,username=f'user{identity}',password_hash='test',is_active=True,is_superuser=True))
        self.db.commit()
        self.app = FastAPI(); self.app.include_router(agent.router)
        self.app.dependency_overrides[get_db] = lambda:self.db
        self.app.dependency_overrides[get_current_user] = lambda:self.db.get(User,1)
        self.client = TestClient(self.app)
        self.session = patch.object(tasks,'SessionLocal',self.factory)
        self.classifier = patch.object(tasks,'_call_chat_completion',return_value={'choices':[{'message':{'content':'{"action":"NONE"}'}}]})
        self.gateway = patch.object(tasks,'_gateway_json',side_effect=self.fake_gateway)
        self.action = patch.object(agent,'execute_whitelist_action',return_value=agent.AgentActionResult(action='generate_daily_report',status='executed',detail='done',data={}))
        self.session.start(); self.classify = self.classifier.start(); self.remote = self.gateway.start(); self.execute = self.action.start()
        self.addCleanup(self.session.stop);self.addCleanup(self.classifier.stop);self.addCleanup(self.gateway.stop);self.addCleanup(self.action.stop)
        self.remote_status = 'running'

    def fake_gateway(self, method, path, *args, **kwargs):
        if method == 'POST':
            self.assertEqual(path,'/runs')
            self.assertLessEqual(kwargs['timeout'],15)
            return {'run_id':'run_test1','status':'started'}
        self.assertLessEqual(kwargs['timeout'],10)
        return {'status':self.remote_status,'output':'测试回复' if self.remote_status=='completed' else None}

    def post(self, nonce='a'*32, message='你好', action=None):
        return self.client.post('/agent/chat',json={'client_request_id':nonce,'message':message,'action':action})

    def read(self, task_id):
        return self.client.get('/agent/chat/tasks/'+task_id)

    def test_post_returns_202_without_waiting_for_model_completion(self):
        result = self.post()
        self.assertEqual(result.status_code,202)
        self.assertIsNone(result.json()['reply'])
        self.assertEqual([c.args[0] for c in self.remote.call_args_list],['POST'])
        self.assertEqual(self.read(result.json()['id']).json()['status'],'running')
        self.assertEqual(self.classify.call_args.kwargs['retries'],0)

    def test_old_frontend_gets_actionable_update_hint_without_execution(self):
        response=self.client.post('/agent/chat',json={'message':'你好','action':None})
        self.assertEqual(response.status_code,409)
        self.assertEqual(response.json()['code'],'CLIENT_UPDATE_REQUIRED')
        self.assertFalse(response.json()['submitted'])
        self.assertIn('Ctrl+F5',response.json()['detail'])
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertEqual(self.db.query(AgentChatTask).count(),0)
        self.classify.assert_not_called();self.remote.assert_not_called();self.execute.assert_not_called()

    def test_malformed_new_request_still_uses_standard_validation(self):
        self.assertEqual(self.client.post('/agent/chat',json={'message':'你好','client_request_id':'bad'}).status_code,422)
        self.assertEqual(self.client.post('/agent/chat',json={}).status_code,422)
        self.remote.assert_not_called();self.execute.assert_not_called()

    def test_inferred_action_is_permission_checked_and_executed_once(self):
        self.classify.return_value={'choices':[{'message':{'content':'{"action":"generate_daily_report"}'}}]}
        self.post(); self.post()
        self.assertEqual(self.execute.call_count,1)
        self.assertEqual(self.classify.call_count,1)
        self.assertEqual(self.remote.call_count,1)

    def test_owner_scope_for_id_and_request_lookup(self):
        task_id = self.post().json()['id']
        self.app.dependency_overrides[get_current_user] = lambda:self.db.get(User,2)
        self.assertEqual(self.read(task_id).status_code,404)
        self.assertEqual(self.client.get('/agent/chat/requests/'+'a'*32).status_code,404)
        self.assertEqual(self.post().status_code,202)
        self.assertEqual(self.remote.call_count,2)

    def test_authentication_required(self):
        self.app.dependency_overrides.pop(get_current_user)
        self.assertEqual(self.post().status_code,401)
        self.assertEqual(self.read('unknown').status_code,401)
        self.remote.assert_not_called()

    def test_duplicate_same_request_executes_action_and_submission_once(self):
        first = self.post(action='generate_daily_report')
        second = self.post(action='generate_daily_report')
        self.assertEqual(first.json()['id'],second.json()['id'])
        self.assertEqual(self.execute.call_count,1)
        self.assertEqual(self.remote.call_count,1)

    def test_conflicting_reuse_is_rejected(self):
        self.post()
        self.assertEqual(self.post(message='其他内容').status_code,409)
        self.assertEqual(self.remote.call_count,1)

    def test_action_permissions_checked_before_submission(self):
        with patch.object(agent,'ensure_action_access',side_effect=HTTPException(403,'denied')):
            self.assertEqual(self.post(action='generate_daily_report').status_code,403)
        self.remote.assert_not_called(); self.execute.assert_not_called()
        self.assertEqual(self.post(action='not-allowed').status_code,400)

    def test_permission_revocation_checked_in_worker(self):
        with patch.object(agent,'ensure_action_access',side_effect=[None,HTTPException(403,'revoked')]):
            task_id = self.post(action='generate_daily_report').json()['id']
        self.assertEqual(self.read(task_id).json()['status'],'failed')
        self.execute.assert_not_called();self.remote.assert_not_called()

    def test_ambiguous_submit_is_never_retried(self):
        self.remote.side_effect = RuntimeError('lost acknowledgement')
        task_id = self.post(action='generate_daily_report').json()['id']
        self.assertEqual(self.read(task_id).json()['status'],'unknown')
        self.post(action='generate_daily_report')
        self.assertEqual(self.remote.call_count,1)
        self.assertEqual(self.execute.call_count,1)
        self.assertIsNotNone(self.read(task_id).json()['action_result'])

    def test_long_running_task_can_be_polled_without_resubmission(self):
        task_id=self.post().json()['id']
        for _ in range(5):
            self.assertEqual(self.read(task_id).json()['status'],'running')
        self.remote_status='completed'
        result=self.read(task_id)
        self.assertEqual(result.json()['reply'],'测试回复')
        before=self.remote.call_count
        self.assertEqual(self.read(task_id).json()['reply'],'测试回复')
        self.assertEqual(self.remote.call_count,before)
        self.assertEqual(len([c for c in self.remote.call_args_list if c.args[0]=='POST']),1)

    def test_temporary_poll_failure_keeps_same_task(self):
        task_id=self.post().json()['id']
        self.remote.side_effect=RuntimeError('temporary failure')
        data=self.read(task_id).json()
        self.assertEqual(data['status'],'running')
        self.assertTrue(data['poll_warning'])
        self.remote.side_effect=self.fake_gateway
        self.remote_status='completed'
        self.assertEqual(self.read(task_id).json()['status'],'completed')

    def test_lost_gateway_run_stays_unknown_not_resubmitted(self):
        task_id=self.post().json()['id']
        self.remote.side_effect=RuntimeError('Hermes Runs API HTTP 404: missing')
        self.assertEqual(self.read(task_id).json()['status'],'unknown')
        self.assertEqual(self.post().json()['id'],task_id)
        self.assertEqual(len([c for c in self.remote.call_args_list if c.args[0]=='POST']),1)

    def test_interrupted_preparation_not_replayed(self):
        with patch.object(tasks,'prepare'):
            task_id=self.post(action='generate_daily_report').json()['id']
        task=self.db.get(AgentChatTask,task_id)
        task.status='preparing';task.updated_at=tasks.now()-timedelta(minutes=11);self.db.commit()
        self.assertEqual(self.read(task_id).json()['status'],'unknown')
        self.remote.assert_not_called();self.execute.assert_not_called()

    def test_waiting_approval_does_not_auto_approve(self):
        task_id=self.post().json()['id'];self.remote_status='waiting_for_approval'
        self.assertEqual(self.read(task_id).json()['status'],'waiting_for_approval')
        self.assertTrue(all(c.args[1]=='/runs' or c.args[1].endswith('run_test1') for c in self.remote.call_args_list))

    def test_empty_completion_is_not_reported_success(self):
        task_id=self.post().json()['id']
        self.remote.side_effect=lambda *_a,**_kw:{'status':'completed','output':''}
        self.assertEqual(self.read(task_id).json()['status'],'failed')

    def test_short_queries_have_no_store_and_no_open_db_transaction(self):
        task_id=self.post().json()['id']
        def poll(*args,**kwargs):
            self.assertFalse(self.db.in_transaction())
            return {'status':'running'}
        self.remote.side_effect=poll
        result=self.read(task_id)
        self.assertEqual(result.headers['cache-control'],'no-store')


if __name__=='__main__':
    unittest.main()
