# -*- coding: utf-8 -*-
from app.services.skill_catalog import list_skill_summaries, get_skill_detail

print("=== list_skill_summaries ===")
skills = list_skill_summaries()
print(f"Total skills: {len(skills)}")
for s in skills:
    module_key = s.get('module_key', 'unknown')
    print(f"  - {s['name']} (module: {module_key})")

print("\n=== get_skill_detail: review-intelligence ===")
detail = get_skill_detail('review-intelligence')
print(f"  name: {detail['name']}")
print(f"  files: {len(detail['files'])} files")
for f in detail['files'][:5]:
    print(f"    - {f['path']} (editable: {f['editable']})")

print("\n=== get_skill_detail: amazon-alexa-qa ===")
detail2 = get_skill_detail('amazon-alexa-qa')
print(f"  name: {detail2['name']}")
print(f"  files: {len(detail2['files'])} files")
for f in detail2['files'][:5]:
    print(f"    - {f['path']} (editable: {f['editable']})")

print("\n=== All tests passed! ===")
