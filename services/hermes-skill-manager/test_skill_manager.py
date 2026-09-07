from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app


class SkillManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.skills = root / 'skills'
        self.releases = root / 'releases'
        self.skill_name = 'market-operations-research'
        skill = self.skills / self.skill_name
        (skill / 'references').mkdir(parents=True)
        (skill / 'scripts').mkdir()
        (skill / 'SKILL.md').write_text(
            f'---\nname: {self.skill_name}\ndescription: test\n---\n\n# Rule\n\n[contract](references/contract.md)\n',
            encoding='utf-8',
        )
        (skill / 'references' / 'contract.md').write_text('# Contract\n', encoding='utf-8')
        (skill / 'scripts' / 'validate.py').write_text('print("ok")\n', encoding='utf-8')
        self.patches = [
            patch.object(app, 'SKILLS_ROOT', self.skills.resolve()),
            patch.object(app, 'RELEASES_ROOT', self.releases.resolve()),
            patch.object(app, 'INTERNAL_TOKEN', 'test-token'),
            patch.object(app, 'ALLOW_NOOP_RELOAD', True),
            patch.object(app, 'HERMES_RELOAD_URL', ''),
            patch.object(app, 'HERMES_HEALTH_URL', ''),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.directory.cleanup()

    @property
    def live(self) -> Path:
        return self.skills / self.skill_name

    def _publish_payload(self, content: str) -> app.PublishRequest:
        return app.PublishRequest(
            operation_id='sr-' + ('a' * 32),
            expected_active_sha256=app._tree_hash(self.live),
            change_note='更新规则',
            actor='admin',
            files=[app.PublishFile(path='SKILL.md', content=content, sha256=hashlib.sha256(content.encode()).hexdigest())],
        )

    def test_publish_and_rollback_preserve_immutable_versions(self) -> None:
        original = (self.live / 'SKILL.md').read_text(encoding='utf-8')
        changed = original + '\n- 新规则\n'
        published = app.publish(self.skill_name, self._publish_payload(changed), 'Bearer test-token')
        self.assertEqual((self.live / 'SKILL.md').read_text(encoding='utf-8'), changed)
        self.assertEqual(published['sha256'], app._tree_hash(self.live))
        self.assertGreaterEqual(len(published['active_files']), 2)
        versions = app.versions(self.skill_name, 'Bearer test-token')['items']
        original_version = next(item for item in versions if item['sha256'] != published['sha256'])
        rolled_back = app.rollback(self.skill_name, app.RollbackRequest(
            operation_id='sr-' + ('b' * 32),
            expected_active_sha256=published['sha256'],
            target_version_id=original_version['version_id'],
            change_note='回滚测试',
            actor='admin',
        ), 'Bearer test-token')
        self.assertEqual((self.live / 'SKILL.md').read_text(encoding='utf-8'), original)
        self.assertEqual(rolled_back['sha256'], app._tree_hash(self.live))

    def test_reload_failure_restores_previous_live_directory(self) -> None:
        original = (self.live / 'SKILL.md').read_text(encoding='utf-8')
        with patch.object(app, '_reload_and_health', side_effect=RuntimeError('reload failed')):
            with self.assertRaises(HTTPException) as context:
                app.publish(self.skill_name, self._publish_payload(original + '\n- broken\n'), 'Bearer test-token')
        self.assertEqual(context.exception.status_code, 502)
        self.assertEqual((self.live / 'SKILL.md').read_text(encoding='utf-8'), original)

    def test_rejects_non_whitelisted_file_and_wrong_token(self) -> None:
        with self.assertRaises(HTTPException) as context:
            app.status(self.skill_name, 'Bearer wrong')
        self.assertEqual(context.exception.status_code, 401)
        payload = self._publish_payload((self.live / 'SKILL.md').read_text(encoding='utf-8') + '\n- rule\n')
        payload.files[0].path = 'scripts/validate.py'
        with self.assertRaises(HTTPException) as context:
            app.publish(self.skill_name, payload, 'Bearer test-token')
        self.assertEqual(context.exception.status_code, 400)


if __name__ == '__main__':
    unittest.main()
