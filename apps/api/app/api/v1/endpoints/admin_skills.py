from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_current_admin
from app.models.user import User
from app.schemas.admin_skills import SkillDetailResponse, SkillFileContentResponse, SkillSummaryItem
from app.services.skill_catalog import get_skill_detail, get_skill_file, list_skill_summaries


router = APIRouter(prefix='/admin/skills', tags=['admin-skills'])


@router.get('', response_model=list[SkillSummaryItem])
def list_skills(_: Annotated[User, Depends(get_current_admin)]) -> list[dict]:
    try:
        return list_skill_summaries()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get('/{skill_name}', response_model=SkillDetailResponse)
def skill_detail(skill_name: str, _: Annotated[User, Depends(get_current_admin)]) -> dict:
    try:
        return get_skill_detail(skill_name)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Skill not found') from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get('/{skill_name}/files/{file_path:path}', response_model=SkillFileContentResponse)
def skill_file(skill_name: str, file_path: str, _: Annotated[User, Depends(get_current_admin)]) -> dict:
    try:
        return get_skill_file(skill_name, file_path)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Skill not found') from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
