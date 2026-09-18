from __future__ import annotations

from typing import Any


VALID_STATUSES = {'completed', 'partial', 'awaiting_review', 'needs_input', 'failed'}
STATUS_ALIASES = {
    'success': 'completed',
    'succeeded': 'completed',
    'complete': 'completed',
    'done': 'completed',
}
MISSING_STATUSES = ('未上架', '数据源无记录', '待人工审核', 'AI图片识别，待复核')
REVIEW_TEXT = '请审核当前已清洗完成的表格'
DATA_REVIEW_TEXT = '请下载并人工核对数据汇总表'


class MarketResearchContractError(RuntimeError):
    pass


def normalize_market_research_status(value: Any) -> str:
    status = str(value or '').strip().lower()
    return STATUS_ALIASES.get(status, status)


def _require_non_negative_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise MarketResearchContractError(f'{field}必须是非负整数')
    return value


def _artifact_types(result: dict[str, Any]) -> list[str]:
    artifacts = result.get('artifacts')
    if not isinstance(artifacts, list):
        raise MarketResearchContractError('Hermes响应缺少artifacts数组')
    types = []
    for item in artifacts:
        if not isinstance(item, dict):
            raise MarketResearchContractError('Hermes响应包含非法artifact')
        types.append(str(item.get('type') or '').lower())
    return types


def _validate_status_cell_audit(result: dict[str, Any]) -> dict[str, int]:
    audit = result.get('status_cell_audit')
    if not isinstance(audit, dict):
        raise MarketResearchContractError('最终响应缺少status_cell_audit')

    expected = _require_non_negative_int(audit.get('expected_cells'), 'expected_cells')
    real_values = _require_non_negative_int(audit.get('real_value_cells'), 'real_value_cells')
    blank_cells = _require_non_negative_int(audit.get('blank_cells'), 'blank_cells')
    if blank_cells != 0:
        raise MarketResearchContractError('最终表格仍有未解释的空白单元格')

    counts = audit.get('status_counts')
    if not isinstance(counts, dict) or set(counts) != set(MISSING_STATUSES):
        raise MarketResearchContractError('status_counts必须且只能包含四种缺失状态')
    normalized = {label: _require_non_negative_int(counts[label], label) for label in MISSING_STATUSES}
    if expected != real_values + sum(normalized.values()):
        raise MarketResearchContractError('status_cell_audit数量无法核对一致')

    summary = result.get('summary')
    summary_counts = summary.get('status_cell_counts') if isinstance(summary, dict) else None
    if not isinstance(summary_counts, dict) or any(summary_counts.get(label) != count for label, count in normalized.items()):
        raise MarketResearchContractError('summary.status_cell_counts与单元格审计不一致')
    return normalized


def _result_stage(result: dict[str, Any]) -> str:
    progress = result.get('progress')
    if isinstance(progress, dict) and progress.get('stage'):
        return str(progress['stage']).strip().lower()
    return str(result.get('stage') or '').strip().lower()


def validate_market_research_result(result: dict[str, Any], research_type: str, workflow_action: str) -> None:
    raw_status = str(result.get('status') or '').strip().lower()
    status = normalize_market_research_status(raw_status)
    if status not in VALID_STATUSES:
        raise MarketResearchContractError(f'Hermes返回了不支持的任务状态：{raw_status or "<empty>"}')

    expected_skill = 'market-operations-research' if research_type == 'operations' else 'market-product-selection-research'
    if str(result.get('skill') or '') != expected_skill:
        raise MarketResearchContractError('Hermes返回的Skill与任务类型不匹配')

    if status == 'awaiting_review':
        stage = _result_stage(result)
        if research_type == 'operations' and stage == 'data_review':
            if workflow_action not in {'research', 'research_after_review'} or _artifact_types(result) != ['review_xlsx']:
                raise MarketResearchContractError('数据审核阶段必须只返回一个review_xlsx，禁止提前生成分析报告')
            if DATA_REVIEW_TEXT not in str(result.get('assistant_message') or ''):
                raise MarketResearchContractError('数据审核响应缺少人工修改与重新上传指引')
            counts = _validate_status_cell_audit(result)
            if counts['待人工审核'] + counts['AI图片识别，待复核'] <= 0:
                raise MarketResearchContractError('数据审核阶段必须存在需要人工确认的单元格')
        else:
            review_actions = {'clean'}
            if workflow_action not in review_actions or _artifact_types(result) != ['cleaned_xlsx']:
                raise MarketResearchContractError('清洗审核阶段必须只返回一个cleaned_xlsx')
            if REVIEW_TEXT not in str(result.get('assistant_message') or ''):
                raise MarketResearchContractError('清洗响应缺少强制人工审核指引')
        return

    if status in {'completed', 'partial'}:
        types = sorted('md' if item == 'markdown' else item for item in _artifact_types(result))
        if types != ['md', 'xlsx']:
            raise MarketResearchContractError('最终阶段必须恰好返回xlsx和md')
        if research_type == 'operations':
            counts = _validate_status_cell_audit(result)
            if counts['待人工审核'] or counts['AI图片识别，待复核']:
                raise MarketResearchContractError('最终报告不得基于尚未完成人工审核的数据生成')
