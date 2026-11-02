from pydantic import BaseModel, Field


class AdminUserItem(BaseModel):
    id: int
    username: str
    email: str | None = None
    is_active: bool
    is_superuser: bool
    module_permissions: dict[str, bool]
    permission_mode: str = 'individual'
    gpt_image_2_monthly_limit: int | None = None
    report_person_name: str | None = None
    wecom_user_id: str | None = None
    created_at: str


class AdminUserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=6, max_length=128)
    email: str | None = Field(default=None, max_length=254)
    is_active: bool = True
    is_superuser: bool = False
    module_permissions: dict[str, bool] | None = None
    gpt_image_2_monthly_limit: int | None = Field(default=None, ge=0, le=10000)
    report_person_name: str | None = Field(default=None, max_length=128)
    wecom_user_id: str | None = Field(default=None, max_length=128)


class AdminUserUpdate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=6, max_length=128)
    email: str | None = Field(default=None, max_length=254)
    is_active: bool
    is_superuser: bool
    module_permissions: dict[str, bool] | None = None
    gpt_image_2_monthly_limit: int | None = Field(default=None, ge=0, le=10000)
    report_person_name: str | None = Field(default=None, max_length=128)
    wecom_user_id: str | None = Field(default=None, max_length=128)
