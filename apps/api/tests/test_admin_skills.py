from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.api.deps import get_current_admin
from app.api.v1.endpoints.admin_skills import list_skills as list_skills_endpoint
from app.api.v1.endpoints.admin_skills import router, skill_file as skill_file_endpoint
from app.services.skill_catalog import SKILL_CATALOG, get_skill_detail, get_skill_file, list_skill_summaries
from app.services.skill_drafts import create_draft, diff_draft, get_draft, list_versions, validate_draft


class SkillCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        for name, entry in SKILL_CATALOG.items():
            relative = Path(entry.get('path', name))
            skill_root = self.root / relative
            (skill_root / 'references').mkdir(parents=True)
            (skill_root / 'assets').mkdir()
            (skill_root / 'SKILL.md').write_text(f'# {name}\n', encoding='utf-8')
            (skill_root / 'references' / 'contract.md').write_text('只读契约', encoding='utf-8')
            (skill_root / 'assets' / 'template.xlsx').write_bytes(b'PK\x03\x04')
        self.market_root = self.root / SKILL_CATALOG['market-operations-research']['path']
        self.management_root = self.root / 'management'

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_catalog_returns_only_two_whitelisted_skills(self) -> None:
        items = list_skill_summaries(self.root)
        self.assertEqual([item['name'] for item in items], list(SKILL_CATALOG))
        self.assertTrue(all(item['version'].startswith('bundle-') for item in items))
        self.assertTrue(all(len(item['sha256']) == 64 for item in items))

    def test_detail_lists_text_and_binary_without_exposing_binary_content(self) -> None:
        detail = get_skill_detail('market-operations-research', self.root)
        files = {item['path']: item for item in detail['files']}
        self.assertTrue(files['SKILL.md']['viewable'])
        self.assertFalse(files['assets/template.xlsx']['viewable'])
        self.assertTrue(files['SKILL.md']['editable'])
        self.assertTrue(files['references/contract.md']['editable'])
        self.assertFalse(files['assets/template.xlsx']['editable'])
        content = get_skill_file('market-operations-research', 'references/contract.md', self.root)
        self.assertEqual(content['content'], '只读契约')

    def test_unknown_skill_and_path_traversal_are_rejected(self) -> None:
        with self.assertRaises(KeyError):
            get_skill_detail('another-skill', self.root)
        for invalid in ('../secret.txt', '/absolute.txt', 'references\\contract.md'):
            with self.subTest(path=invalid):
                with self.assertRaises(ValueError):
                    get_skill_file('market-operations-research', invalid, self.root)
        with self.assertRaises(ValueError):
            get_skill_file('market-operations-research', 'assets/template.xlsx', self.root)

    def test_admin_endpoints_require_admin_dependency(self) -> None:
        for route in router.routes:
            dependencies = [dependency.call for dependency in route.dependant.dependencies]
            self.assertIn(get_current_admin, dependencies, route.path)

    def test_endpoint_functions_return_read_only_content(self) -> None:
        admin = SimpleNamespace(id=1, is_superuser=True)
        with patch('app.services.skill_catalog.get_settings', return_value=SimpleNamespace(skill_catalog_root=str(self.root))):
            self.assertEqual(len(list_skills_endpoint(admin)), len(SKILL_CATALOG))
            content = skill_file_endpoint('market-operations-research', 'SKILL.md', admin)
            self.assertIn('market-operations-research', content['content'])

    def test_production_catalog_root_resolves_both_skill_families(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app_root = Path(directory) / 'app'
            catalog_root = app_root / 'hermes-skills'
            for name, entry in SKILL_CATALOG.items():
                skill_root = app_root / Path(entry['path'])
                skill_root.mkdir(parents=True)
                (skill_root / 'SKILL.md').write_text(f'# {name}\n', encoding='utf-8')
            settings = SimpleNamespace(skill_catalog_root=str(catalog_root))
            with patch('app.services.skill_catalog.get_settings', return_value=settings):
                items = list_skill_summaries()
            self.assertEqual([item['name'] for item in items], list(SKILL_CATALOG))

    def _settings_patches(self):
        settings = SimpleNamespace(skill_catalog_root=str(self.root), skill_management_root=str(self.management_root))
        return (
            patch('app.services.skill_catalog.get_settings', return_value=settings),
            patch('app.services.skill_drafts.get_settings', return_value=settings),
        )

    def test_baseline_is_archived_and_draft_does_not_change_source(self) -> None:
        catalog_patch, management_patch = self._settings_patches()
        with catalog_patch, management_patch:
            versions = list_versions('market-operations-research')
            self.assertEqual(len(versions), 1)
            self.assertEqual(versions[0]['kind'], 'baseline')
            baseline_root = self.management_root / 'market-operations-research' / 'versions' / versions[0]['version_id']
            self.assertTrue((baseline_root / 'files' / 'assets' / 'template.xlsx').is_file())
            source = (self.market_root / 'SKILL.md').read_text(encoding='utf-8')
            source_hash = hashlib.sha256((self.market_root / 'SKILL.md').read_bytes()).hexdigest()
            draft = create_draft(
                'market-operations-research', 'SKILL.md', source + '\n新增规则\n', source_hash, '测试草稿', 'admin'
            )
            self.assertEqual(draft['status'], 'draft')
            self.assertEqual((self.market_root / 'SKILL.md').read_text(encoding='utf-8'), source)
            self.assertEqual(len(list_versions('market-operations-research')), 2)
            (self.market_root / 'references' / 'contract.md').write_text('source changed', encoding='utf-8')
            baseline_versions = [item for item in list_versions('market-operations-research') if item['kind'] == 'baseline']
            self.assertEqual(len(baseline_versions), 1)
            self.assertEqual(baseline_versions[0]['version_id'], versions[0]['version_id'])

    def test_draft_diff_validation_and_integrity(self) -> None:
        catalog_patch, management_patch = self._settings_patches()
        with catalog_patch, management_patch:
            source_path = self.market_root / 'SKILL.md'
            source_path.write_text(
                '---\nname: market-operations-research\ndescription: test\n---\n\n# Rules\n\n[contract](references/contract.md)\n',
                encoding='utf-8',
            )
            source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
            content = source_path.read_text(encoding='utf-8') + '\n- 新增审核规则\n'
            draft = create_draft('market-operations-research', 'SKILL.md', content, source_hash, '增加审核规则', 'admin')
            diff = diff_draft('market-operations-research', draft['version_id'])
            self.assertIn('+\n+- 新增审核规则', diff['unified_diff'])
            validation = validate_draft('market-operations-research', draft['version_id'])
            self.assertTrue(validation['valid'], validation['issues'])
            self.assertEqual(get_draft('market-operations-research', draft['version_id'])['validation'], validation)

    def test_invalid_paths_stale_source_and_secrets_are_rejected(self) -> None:
        catalog_patch, management_patch = self._settings_patches()
        with catalog_patch, management_patch:
            source_path = self.market_root / 'SKILL.md'
            source_path.write_text('---\nname: market-operations-research\ndescription: test\n---\n# Rules\n', encoding='utf-8')
            source_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                create_draft('market-operations-research', 'scripts/run.py', 'print(1)', source_hash, '非法路径', 'admin')
            with self.assertRaises(ValueError):
                create_draft('market-operations-research', 'SKILL.md', 'changed', source_hash, '  ', 'admin')
            with self.assertRaises(RuntimeError):
                create_draft('market-operations-research', 'SKILL.md', 'changed', '0' * 64, '过期版本', 'admin')
            secret_content = source_path.read_text(encoding='utf-8') + '\napi_key: abcdefghijklmnopqrstuvwxyz123456\n'
            draft = create_draft('market-operations-research', 'SKILL.md', secret_content, source_hash, '密钥测试', 'admin')
            validation = validate_draft('market-operations-research', draft['version_id'])
            self.assertFalse(validation['valid'])
            self.assertIn('possible_secret', {item['code'] for item in validation['issues']})


if __name__ == '__main__':
    unittest.main()
