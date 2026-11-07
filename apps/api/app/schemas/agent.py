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


class AgentChatTaskCreate(AgentChatRequest):
    client_request_id: str = Field(min_length=32, max_length=32, pattern=r'^[a-f0-9]{32}$')


class AgentChatTaskResponse(BaseModel):
    id: str
    client_request_id: str
    message: str
    status: str
    reply: str | None = None
    action_result: AgentActionResult | None = None
    error: str | None = None
    poll_warning: str | None = None
