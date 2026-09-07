from typing import Literal

from pydantic import BaseModel, Field


class SkillDependencyItem(BaseModel):
    name: str
    kind: str
    role: str


class SkillSummaryItem(BaseModel):
    name: str
    display_name: str
    module_key: str
    description: str
    operating_principle: str
    workflow_steps: list[str]
    responsibilities: list[str]
    dependencies: list[SkillDependencyItem]
    version: str
    sha256: str
    file_count: int
    source_label: str
    runtime_status: str


class SkillFileItem(BaseModel):
    path: str
    category: str
    size_bytes: int
    sha256: str
    viewable: bool
    editable: bool = False


class SkillDetailResponse(SkillSummaryItem):
    files: list[SkillFileItem]


class SkillFileContentResponse(BaseModel):
    skill_name: str
    path: str
    category: str
    language: str
    size_bytes: int
    sha256: str
    content: str
    editable: bool = False


class SkillDraftSaveRequest(BaseModel):
    file_path: str
    content: str = Field(min_length=1, max_length=524288)
    base_sha256: str = Field(min_length=64, max_length=64, pattern=r'^[0-9a-f]{64}$')
    change_note: str = Field(min_length=2, max_length=240)


class SkillValidationIssue(BaseModel):
    severity: Literal['error', 'warning']
    code: str
    message: str
    file_path: str | None = None


class SkillValidationResult(BaseModel):
    valid: bool
    checks: list[str]
    issues: list[SkillValidationIssue]
    validated_at: str


class SkillVersionItem(BaseModel):
    version_id: str
    kind: Literal['baseline', 'draft']
    status: Literal['archived', 'draft']
    skill_name: str
    file_path: str | None = None
    created_at: str
    created_by: str
    change_note: str
    base_version: str
    base_sha256: str
    content_sha256: str | None = None
    validation: SkillValidationResult | None = None


class SkillDraftResponse(SkillVersionItem):
    content: str


class SkillDiffResponse(BaseModel):
    version_id: str
    skill_name: str
    file_path: str
    base_sha256: str
    content_sha256: str
    unified_diff: str
