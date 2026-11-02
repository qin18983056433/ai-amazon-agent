from pydantic import BaseModel, Field


class FeaturePermissionItem(BaseModel):
    code: str
    label: str
    description: str


class AdminUserGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class AdminUserGroupUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class AdminUserGroupMembersUpdate(BaseModel):
    user_ids: list[int] = Field(default_factory=list)


class AdminUserGroupPermissionsUpdate(BaseModel):
    permission_codes: list[str] = Field(default_factory=list)


class AdminUserGroupItem(BaseModel):
    id: int
    name: str
    member_ids: list[int]
    permission_codes: list[str]
    created_at: str
    updated_at: str
