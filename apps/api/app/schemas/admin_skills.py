from pydantic import BaseModel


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
