from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_current_admin
from app.models.user import User
from app.schemas.admin_skills import (
    SkillDetailResponse,
    SkillDiffResponse,
    SkillDraftResponse,
    SkillDraftSaveRequest,
    SkillFileContentResponse,
    SkillSummaryItem,
    SkillValidationResult,
    SkillVersionItem,
)
from app.services.skill_catalog import get_skill_detail, get_skill_file, list_skill_summaries
from app.services.skill_drafts import create_draft, diff_draft, get_draft, list_versions, validate_draft


router = APIRouter(prefix='/admin/skills', tags=['admin-skills'])


def _management_error(exc: Exception) -> HTTPException:
    if isinstance(exc, KeyError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Skill not found')
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, RuntimeError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get('', response_model=list[SkillSummaryItem])
def list_skills(_: Annotated[User, Depends(get_current_admin)]) -> list[dict]:
    try:
        return list_skill_summaries()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get('/{skill_name}/versions', response_model=list[SkillVersionItem])
def skill_versions(skill_name: str, _: Annotated[User, Depends(get_current_admin)]) -> list[dict]:
    try:
        return list_versions(skill_name)
    except (KeyError, FileNotFoundError, RuntimeError, ValueError) as exc:
        raise _management_error(exc) from exc


@router.post('/{skill_name}/drafts', response_model=SkillDraftResponse, status_code=status.HTTP_201_CREATED)
def save_skill_draft(
    skill_name: str,
    payload: SkillDraftSaveRequest,
    current_admin: Annotated[User, Depends(get_current_admin)],
) -> dict:
    try:
        return create_draft(
            skill_name,
            payload.file_path,
            payload.content,
            payload.base_sha256,
            payload.change_note,
            current_admin.username,
        )
    except (KeyError, FileNotFoundError, RuntimeError, UnicodeError, ValueError) as exc:
        raise _management_error(exc) from exc


@router.get('/{skill_name}/drafts/{version_id}', response_model=SkillDraftResponse)
def skill_draft(skill_name: str, version_id: str, _: Annotated[User, Depends(get_current_admin)]) -> dict:
    try:
        return get_draft(skill_name, version_id)
    except (KeyError, FileNotFoundError, UnicodeError, ValueError) as exc:
        raise _management_error(exc) from exc


@router.get('/{skill_name}/drafts/{version_id}/diff', response_model=SkillDiffResponse)
def skill_draft_diff(skill_name: str, version_id: str, _: Annotated[User, Depends(get_current_admin)]) -> dict:
    try:
        return diff_draft(skill_name, version_id)
    except (KeyError, FileNotFoundError, UnicodeError, ValueError) as exc:
        raise _management_error(exc) from exc


@router.post('/{skill_name}/drafts/{version_id}/validate', response_model=SkillValidationResult)
def validate_skill_draft(skill_name: str, version_id: str, _: Annotated[User, Depends(get_current_admin)]) -> dict:
    try:
        return validate_draft(skill_name, version_id)
    except (KeyError, FileNotFoundError, UnicodeError, ValueError) as exc:
        raise _management_error(exc) from exc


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
