from pydantic import BaseModel, Field


class AgentChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    action: str | None = Field(default=None, max_length=64)


class AgentActionRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=64)
    payload: dict = Field(default_factory=dict)


class AgentActionResult(BaseModel):
    action: str
    status: str
    detail: str
    data: dict = Field(default_factory=dict)


class AgentChatResponse(BaseModel):
    reply: str
    action_result: AgentActionResult | None = None
