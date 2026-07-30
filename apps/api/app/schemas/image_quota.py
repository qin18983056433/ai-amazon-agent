from pydantic import BaseModel


class ImageQuotaResponse(BaseModel):
    model: str
    monthly_limit: int | None = None
    used_count: int
    remaining_count: int | None = None
    unlimited: bool = False
