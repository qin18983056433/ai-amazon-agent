from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_db
from app.models.user import User
from app.models.model_version import ModelVersionNotice, ModelVersionPreference
from app.services import model_versions as versions

router = APIRouter(prefix='/admin/model-versions', tags=['admin-model-versions'])


@router.get('')
def overview(response: Response, admin: Annotated[User, Depends(get_current_admin)], db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    return versions.snapshot(db, admin.id)


@router.post('/check', status_code=202)
def check(background: BackgroundTasks, _: Annotated[User, Depends(get_current_admin)], db: Session = Depends(get_db)):
    token = versions.claim(db, 'manual')
    if not token:
        raise HTTPException(409, '检查正在进行或距上次启动不足一分钟，请稍后重试。')
    background.add_task(versions.execute, token)
    return {'run_id': token, 'status': 'running', 'automatic_upgrade': False}


class NoticeAction(BaseModel):
    action: Literal['read', 'ignored', 'snoozed', 'unread']


@router.post('/notices/{notice_id}/action')
def action(notice_id: str, payload: NoticeAction, admin: Annotated[User, Depends(get_current_admin)], db: Session = Depends(get_db)):
    if not db.get(ModelVersionNotice, notice_id):
        raise HTTPException(404, '提醒不存在')
    pref = db.get(ModelVersionPreference, (admin.id, notice_id))
    if pref is None:
        pref = ModelVersionPreference(user_id=admin.id, notice_id=notice_id)
        db.add(pref)
    pref.action = payload.action
    pref.snoozed_until = versions.utcnow() + versions.timedelta(days=7) if payload.action == 'snoozed' else None
    db.commit()
    return {'ok': True}
