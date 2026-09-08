from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_current_user
from app.core.modules import user_has_module_access
from app.integrations.hermes_agent import call_hermes_agent, suggest_whitelist_action
from app.models.user import User
from app.schemas.agent import AgentChatRequest, AgentChatResponse, AgentActionResult
from app.schemas.listing import ListingGenerateRequest
from app.services.listing import generate_listing

router = APIRouter(prefix='/agent', tags=['agent'])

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


@router.post('/chat', response_model=AgentChatResponse)
def chat_with_agent(
    body: AgentChatRequest,
    current_user: Annotated[User, Depends(get_current_user)],
) -> AgentChatResponse:
    try:
        action_result = None
        action_name = body.action.strip() if body.action else None
        if action_name:
            if action_name not in {'create_listing_draft', 'generate_daily_report', 'summarize_reviews', 'generate_image_prompt', 'optimize_ads'}:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Unsupported action')
            ensure_action_access(current_user, action_name)
            action_result = execute_whitelist_action(action_name, body.message)
            reply = call_hermes_agent(
                f"用户显式选择白名单动作 {action_name}。请结合动作结果生成简洁回复。原始消息：{body.message}"
            )
            return AgentChatResponse(reply=reply, action_result=action_result)

        suggestion = suggest_whitelist_action(body.message)
        if suggestion is not None:
            ensure_action_access(current_user, suggestion['action'])
            action_result = execute_whitelist_action(suggestion['action'], body.message)
            reply = call_hermes_agent(
                f"用户意图已触发白名单动作 {suggestion['action']}，原因：{suggestion['reason']}。请在回复中说明已完成的动作，并给出简短结果摘要。原始消息：{body.message}"
            )
            return AgentChatResponse(reply=reply, action_result=action_result)

        reply = call_hermes_agent(body.message)
        return AgentChatResponse(reply=reply)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
