from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.models.market_research import MarketResearchJob
from app.models.skill_release import SkillRelease, SkillRuntimeState
from app.models.user import User
from app.services import skill_publish


class SkillPublishTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.admin = User(username='admin', password_hash='x', is_superuser=True)
        self.db.add(self.admin)
        self.db.commit()
        self.db.refresh(self.admin)
        self.skill_name = 'market-operations-research'
        self.content = '---\nname: market-operations-research\ndescription: test\n---\n# Rule\n'
        self.content_hash = hashlib.sha256(self.content.encode()).hexdigest()
        skill_publish._publish_operation.clear()

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()
        self.directory.cleanup()
        skill_publish._publish_operation.clear()

    def _patches(self, manager: Mock):
        return (
            patch.object(skill_publish, 'get_settings', return_value=SimpleNamespace(skill_management_root=str(self.root))),
            patch.object(skill_publish, 'get_draft', return_value={
                'change_note': '发布测试',
                'file_path': 'SKILL.md',
                'content': self.content,
                'content_sha256': self.content_hash,
            }),
            patch.object(skill_publish, 'validate_draft', return_value={'valid': True, 'issues': []}),
            patch.object(skill_publish, 'manager_status', return_value={'sha256': '1' * 64}),
            patch.object(skill_publish, '_manager_request', manager),
        )

    def test_publish_records_runtime_snapshot_audit_and_git_outbox(self) -> None:
        manager = Mock(return_value={
            'version_id': 'release-20260907T120000Z-' + ('2' * 8),
            'sha256': '2' * 64,
            'previous_sha256': '1' * 64,
            'reload_status': 'ok',
            'health_status': 'ok',
            'active_files': [{'path': 'SKILL.md', 'content': self.content, 'sha256': self.content_hash}],
        })
        patches = self._patches(manager)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            release = skill_publish.publish_draft(self.db, self.skill_name, 'draft-test', self.admin)
        self.assertEqual(release.status, 'completed')
        self.assertEqual(release.git_status, 'pending')
        state = self.db.query(SkillRuntimeState).filter_by(skill_name=self.skill_name).one()
        self.assertEqual(state.sha256, '2' * 64)
        self.assertTrue((self.root / self.skill_name / 'active' / 'files' / 'SKILL.md').is_file())
        outbox = self.root / 'git-outbox' / release.id
        self.assertTrue((outbox / 'manifest.json').is_file())
        self.assertTrue((outbox / 'files' / 'SKILL.md').is_file())

    def test_running_job_blocks_publish_before_manager_cutover(self) -> None:
        job = MarketResearchJob(
            id='mr-' + ('a' * 32),
            created_by=self.admin.id,
            research_type='operations',
            product_name='test',
            status='running',
            stage='running',
            progress_percent=10,
            request_json={},
        )
        self.db.add(job)
        self.db.commit()
        manager = Mock()
        patches = self._patches(manager)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            with self.assertRaises(skill_publish.SkillManagerError):
                skill_publish.publish_draft(self.db, self.skill_name, 'draft-test', self.admin)
        manager.assert_not_called()
        release = self.db.query(SkillRelease).one()
        self.assertEqual(release.status, 'failed')

    def test_task_admission_closes_while_publish_operation_is_active(self) -> None:
        skill_publish._publish_operation[self.skill_name] = 'sr-' + ('f' * 32)
        with self.assertRaises(ValueError):
            with skill_publish.market_task_admission('operations'):
                pass


if __name__ == '__main__':
    unittest.main()
