from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_db
from app.models.user import User
from app.services.compute_monitor import get_overview

router = APIRouter(prefix="/admin/compute", tags=["admin-compute"])


@router.get("")
def overview(response: Response, _: Annotated[User, Depends(get_current_admin)], db: Session = Depends(get_db)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return get_overview(db)
