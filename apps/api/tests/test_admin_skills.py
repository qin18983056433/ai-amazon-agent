from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.api.deps import get_current_admin
from app.api.v1.endpoints.admin_skills import list_skills as list_skills_endpoint
from app.api.v1.endpoints.admin_skills import router, skill_file as skill_file_endpoint
from app.services.skill_catalog import get_skill_detail, get_skill_file, list_skill_summaries


class SkillCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        for name in ('market-operations-research', 'market-product-selection-research'):
            skill_root = self.root / name
            (skill_root / 'references').mkdir(parents=True)
            (skill_root / 'assets').mkdir()
            (skill_root / 'SKILL.md').write_text(f'# {name}\n', encoding='utf-8')
            (skill_root / 'references' / 'contract.md').write_text('只读契约', encoding='utf-8')
            (skill_root / 'assets' / 'template.xlsx').write_bytes(b'PK\x03\x04')

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_catalog_returns_only_two_whitelisted_skills(self) -> None:
        items = list_skill_summaries(self.root)
        self.assertEqual([item['name'] for item in items], [
            'market-operations-research',
            'market-product-selection-research',
        ])
        self.assertTrue(all(item['version'].startswith('bundle-') for item in items))
        self.assertTrue(all(len(item['sha256']) == 64 for item in items))

    def test_detail_lists_text_and_binary_without_exposing_binary_content(self) -> None:
        detail = get_skill_detail('market-operations-research', self.root)
        files = {item['path']: item for item in detail['files']}
        self.assertTrue(files['SKILL.md']['viewable'])
        self.assertFalse(files['assets/template.xlsx']['viewable'])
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
            self.assertEqual(len(list_skills_endpoint(admin)), 2)
            content = skill_file_endpoint('market-operations-research', 'SKILL.md', admin)
            self.assertIn('market-operations-research', content['content'])


if __name__ == '__main__':
    unittest.main()
