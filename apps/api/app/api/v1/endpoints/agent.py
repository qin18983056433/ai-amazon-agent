from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.modules import user_has_module_access
from app.models.user import User
from app.schemas.agent import AgentChatTaskCreate, AgentChatTaskResponse, AgentActionResult
from app.schemas.listing import ListingGenerateRequest
from app.services.listing import generate_listing
from app.services import agent_chat_tasks as tasks

class AgentChatRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def compatible_handler(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = exc.errors()
                if request.method == 'POST' and self.path.endswith('/agent/chat') and errors and all(
                    tuple(error.get('loc', ())) == ('body', 'client_request_id') and error.get('type') == 'missing'
                    for error in errors
                ):
                    # An already-open immutable old bundle cannot consume the
                    # new task contract. Do not submit a task or invent an ID.
                    return JSONResponse(status_code=409, content={
                        'detail': '聊天页面版本已更新，请按 Ctrl+F5 刷新页面后重新发送。本次消息未提交、未执行，不会重复操作。',
                        'code': 'CLIENT_UPDATE_REQUIRED', 'submitted': False,
                    }, headers={'Cache-Control': 'no-store', 'X-Agent-Client-Update': 'required'})
                raise

        return compatible_handler


router = APIRouter(prefix='/agent', tags=['agent'], route_class=AgentChatRoute)

ACTION_MODULES = {
    'create_listing_draft': 'listing_draft',
    'generate_daily_report': 'reports',
    'summarize_reviews': 'review_demand',
    'generate_image_prompt': 'visual',
    'optimize_ads': 'advertising',
}


def ensure_action_access(user: User, action: str) -> None:
    module_key = ACTION_MODULES.get(action)
    if module_key and not user_has_module_access(user, module_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='当前账号没有此模块的访问权限，请联系管理员',
        )


def execute_whitelist_action(action: str, message: str) -> AgentActionResult:
    if action == 'create_listing_draft':
        result = generate_listing(
            ListingGenerateRequest(
                product_name='乐萍电商示例产品',
                market='US',
                brand='Leping',
                keywords=['ai assistant', 'workflow', 'listing'],
                selling_points=['Fast draft creation', 'Better operational consistency', 'Team-friendly output'],
                tone='professional',
            )
        )
        return AgentActionResult(
            action=action,
            status='executed',
            detail='已生成 Listing 草稿',
            data=result.model_dump(),
        )

    if action == 'generate_daily_report':
        return AgentActionResult(
            action=action,
            status='executed',
            detail='已生成日报草稿',
            data={
                'title': '今日运营摘要',
                'items': ['核心任务已归档', '待办已更新', '系统状态正常'],
            },
        )

    if action == 'summarize_reviews':
        return AgentActionResult(
            action=action,
            status='executed',
            detail='已生成评论分析建议',
            data={
                'summary': '将评论拆分为问题、优点和改进建议三部分。',
                'recommendations': ['关注重复出现的差评关键词', '优先修复高频问题', '形成可追踪建议清单'],
            },
        )

    if action == 'generate_image_prompt':
        return AgentActionResult(
            action=action,
            status='executed',
            detail='已生成文生图提示词',
            data={
                'prompt': 'A modern dark commerce control room, blue violet neon glow, enterprise AI dashboard, cinematic lighting',
            },
        )

    if action == 'optimize_ads':
        return AgentActionResult(
            action=action,
            status='executed',
            detail='已生成广告优化建议',
            data={
                'suggestions': ['降低低效关键词出价', '保留高转化词', '按目标 ACOS 拆分投放'],
            },
        )

    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Unsupported action')


@router.post('/chat', response_model=AgentChatTaskResponse, status_code=202)
def chat_with_agent(
    body: AgentChatTaskCreate,
    background: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Session = Depends(get_db),
) -> dict:
    action = body.action.strip() if body.action else None
    if action and action not in ACTION_MODULES:
        raise HTTPException(400, 'Unsupported action')
    if action:
        ensure_action_access(current_user, action)
    task = tasks.create(db, current_user.id, body, action)
    payload = tasks.pack(task)
    if task.status == 'queued':
        background.add_task(tasks.prepare, task.id)
    return payload


@router.get('/chat/tasks/{task_id}', response_model=AgentChatTaskResponse)
def chat_task(task_id: str, response: Response, background: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)], db: Session = Depends(get_db)) -> dict:
    response.headers['Cache-Control'] = 'no-store'
    payload = tasks.poll(db, current_user.id, task_id=task_id)
    if payload['status'] == 'queued':
        background.add_task(tasks.prepare, payload['id'])
    return payload


@router.get('/chat/requests/{client_request_id}', response_model=AgentChatTaskResponse)
def chat_request(client_request_id: str, response: Response, background: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_user)], db: Session = Depends(get_db)) -> dict:
    response.headers['Cache-Control'] = 'no-store'
    payload = tasks.poll(db, current_user.id, client_request_id=client_request_id)
    if payload['status'] == 'queued':
        background.add_task(tasks.prepare, payload['id'])
    return payload
