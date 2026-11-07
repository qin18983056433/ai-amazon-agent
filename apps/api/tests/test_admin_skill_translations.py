from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import skill_catalog as catalog
from app.schemas.admin_skills import SkillFileContentResponse


class MainRuleTranslationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.assets = self.root / 'translations'
        self.assets.mkdir()
        self.name = 'market-operations-research'
        self.skill = self.root / catalog.SKILL_CATALOG[self.name]['path']
        self.skill.mkdir(parents=True)
        self.source = '# Original rules\n\nKeep evidence.\n'
        self.source_path = self.skill / 'SKILL.md'
        self.source_path.write_bytes(self.source.encode())
        self.translated = '# 中文规则\n\n保留证据。\n'
        (self.assets / f'{self.name}.zh-CN.md').write_text(self.translated, encoding='utf-8')
        (self.assets / 'manifest.json').write_text(json.dumps({
            self.name: hashlib.sha256(self.source.encode()).hexdigest(),
        }), encoding='utf-8')
        self.settings = SimpleNamespace(skill_catalog_root='', skill_management_root=str(self.root / 'management'))
        self.patch_assets = patch.object(catalog, 'TRANSLATION_ROOT', self.assets)
        self.patch_settings = patch.object(catalog, 'get_settings', return_value=self.settings)
        self.patch_assets.start()
        self.patch_settings.start()
        self.addCleanup(self.patch_assets.stop)
        self.addCleanup(self.patch_settings.stop)

    def get_file(self, path='SKILL.md'):
        return catalog.get_skill_file(self.name, path, self.root)

    def test_translation_is_additive_read_only_and_response_serializes(self):
        before = self.source_path.read_bytes()
        result = self.get_file()
        parsed = SkillFileContentResponse(**result)
        self.assertEqual(parsed.content, self.source)
        self.assertEqual(parsed.translation.status, 'available')
        self.assertEqual(parsed.translation.content, self.translated)
        self.assertEqual(parsed.translation.source_sha256, result['sha256'])
        self.assertEqual(self.source_path.read_bytes(), before)
        self.assertEqual([p.name for p in self.skill.iterdir()], ['SKILL.md'])

    def test_changed_original_does_not_serve_stale_translation(self):
        self.source_path.write_text('# Updated rules', encoding='utf-8')
        result = self.get_file()
        self.assertEqual(result['translation']['status'], 'stale')
        self.assertIsNone(result['translation']['content'])
        self.assertEqual(result['content'], '# Updated rules')

    def test_effective_published_override_is_used_instead_of_bundle(self):
        active = Path(self.settings.skill_management_root) / self.name / 'active'
        (active / 'files').mkdir(parents=True)
        (active / 'manifest.json').write_text(json.dumps({'skill_name': self.name}))
        (active / 'files' / 'SKILL.md').write_text('# Published rules', encoding='utf-8')
        result = self.get_file()
        self.assertEqual(result['content'], '# Published rules')
        self.assertEqual(result['translation']['status'], 'stale')
        self.assertIsNone(result['translation']['content'])

    def test_git_crlf_conversion_does_not_make_translation_stale(self):
        raw = self.source.replace('\n', '\r\n').encode()
        self.source_path.write_bytes(raw)
        result = self.get_file()
        self.assertEqual(result['translation']['status'], 'available')
        self.assertEqual(result['sha256'], hashlib.sha256(raw).hexdigest())

    def test_other_files_have_no_translation(self):
        (self.skill / 'notes.md').write_text('# Notes')
        self.assertIsNone(self.get_file('notes.md')['translation'])

    def test_missing_broken_assets_never_break_original(self):
        for raw in ('{broken json', '[]', '{}'):
            with self.subTest(raw=raw):
                (self.assets / 'manifest.json').write_text(raw)
                result = self.get_file()
                self.assertEqual(result['content'], self.source)
                self.assertEqual(result['translation']['status'], 'unavailable')

    def test_missing_translation_file_falls_back_to_original(self):
        (self.assets / f'{self.name}.zh-CN.md').unlink()
        self.assertEqual(self.get_file()['translation']['status'], 'unavailable')

    def test_translation_not_accessible_as_executable_skill_file(self):
        with self.assertRaises(FileNotFoundError):
            self.get_file('SKILL.zh-CN.md')
        with self.assertRaises(ValueError):
            self.get_file('../translations/manifest.json')


class BundledTranslationTests(unittest.TestCase):
    def test_all_four_bundled_translations_match_their_original_rules(self):
        repo = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(catalog, 'get_settings', return_value=SimpleNamespace(skill_catalog_root='', skill_management_root=temp)):
                for name in catalog.SKILL_CATALOG:
                    with self.subTest(skill=name):
                        result = catalog.get_skill_file(name, 'SKILL.md', repo)
                        self.assertEqual(result['translation']['status'], 'available')
                        self.assertIn('中文阅读版', result['translation']['content'])
                        self.assertGreater(len(result['translation']['content']), 1000)


if __name__ == '__main__':
    unittest.main()
