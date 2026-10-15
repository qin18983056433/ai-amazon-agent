from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class EmailCodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    purpose: Literal['login', 'reset']


class EmailLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=6, max_length=6)


class ResetPasswordRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=6, max_length=6)
    new_password: str = Field(min_length=6, max_length=128)


class EmailBindCodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class EmailBindRequest(EmailBindCodeRequest):
    code: str = Field(min_length=6, max_length=6)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserPublic(BaseModel):
    id: int
    username: str
    email: str | None = None
    is_superuser: bool = False
    module_permissions: dict[str, bool]
    permission_mode: str = 'individual'
    gpt_image_2_monthly_limit: int | None = None
    report_person_name: str | None = None

    model_config = {"from_attributes": True}
