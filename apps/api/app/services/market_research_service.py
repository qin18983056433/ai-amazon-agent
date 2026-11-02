from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.integrations.hermes_agent import call_hermes_agent_json
from app.integrations.market_research_cos import prepare_cos_transport, verify_cos_artifacts
from app.models.market_research import MarketResearchJob
from app.services.market_research_artifacts import download_urls
from app.services.market_research_contract import normalize_market_research_status, validate_market_research_result
from app.services.market_product_selection_quality import REPORT_QUALITY_VERSION, validate_v11_audits
from app.services.skill_publish import market_task_admission, runtime_identity
from app.services.market_research_execution import execution, submit_market_run, start_polling


logger = logging.getLogger(__name__)
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='market-research')
FINAL_STATUSES = {'completed', 'partial', 'awaiting_review', 'needs_input', 'failed'}
RECOVERABLE_STATUSES = {'queued', 'running'}
HERMES_INTERMEDIATE_STATUSES = {'in_progress', 'processing'}
MAX_HERMES_CONTINUATIONS = 12
PRODUCT_SELECTION_REPORT_QUALITY_CONTRACT_VERSION = REPORT_QUALITY_VERSION
STAGE_BY_ACTION = {
    'clean': 'cleaning',
    'research_after_review': 'hermes_research',
    'research': 'hermes_research',
    'report_after_data_review': 'generating_report',
    'collect_raw': 'collecting_raw_pages',
    'clean_after_raw': 'cleaning_raw_market_data',
    'build_data_summary': 'building_data_summary',
    'accept_data_review': 'validating_data_review',
    'generate_segment_report': 'generating_segment_report',
}
PROGRESS_BY_ACTION = {
    'clean': 10,
    'collect_raw': 10,
    'clean_after_raw': 55,
    'build_data_summary': 62,
    'accept_data_review': 80,
    'generate_segment_report': 90,
}
HERMES_FAST_FAILURE_CODES = {
    'TOOL_APPROVAL_REQUIRED',
    'TOOL_COMMAND_BLOCKED',
    'MCP_TOOL_UNAVAILABLE',
    'MCP_AUTH_FAILED',
    'INPUT_FILE_UNAVAILABLE',
    'ARTIFACT_UPLOAD_FAILED',
}
RAW_READY_MESSAGE = '原始产品市场数据文件已生成，请在右侧下载，数据清洗请输入需要清洗的关键词，我会按现有的清洗规则进行数据清洗'
IMAGE_REVIEW_MESSAGE = '请审核当前已清洗完成的表格'
DATA_REVIEW_MESSAGE = '数据汇总表已生成，请下载并人工核对'
SEGMENTATION_MESSAGE = '请选择或输入您需要的细分市场报告规则'
DATA_REVIEW_REJECTED_STATUS = 'data_review_rejected'
COLLECT_PARTIAL_MESSAGE = (
    '原始数据采集未完整或已达数据源分页上限，已停止于 collect_raw 阶段；'
    '不得继续清洗或生成报告，请修正取数后重试'
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _structured_failure_metadata(result: dict[str, Any] | None) -> tuple[str, bool, str] | None:
    if not isinstance(result, dict) or str(result.get('status') or '').strip().lower() != 'failed':
        return None
    raw_code = str(result.get('code') or '').strip().upper()
    code = raw_code if raw_code in HERMES_FAST_FAILURE_CODES else 'HERMES_TASK_FAILED'
    errors = result.get('errors')
    message = ''
    if isinstance(errors, list):
        message = next((str(item).strip() for item in errors if str(item).strip()), '')
    if not message:
        message = str(result.get('error') or result.get('message') or 'Hermes 任务执行失败').strip()
    return code, bool(result.get('retryable')), message[:4000]


def _job_failure_metadata(job: MarketResearchJob) -> tuple[str | None, bool | None]:
    if job.status != 'failed':
        return None, None
    supports_retry = getattr(job, 'research_type', None) == 'product_selection'
    marker = execution(job)
    if marker.get('state') in {'unknown', 'submitting', 'result_invalid'}:
        return 'HERMES_STATE_UNKNOWN', False
    if marker.get('state') in {'queued', 'running', 'waiting_for_approval', 'stopping'}:
        return 'HERMES_STILL_RUNNING', False
    if marker.get('state') == 'failed':
        return 'HERMES_TASK_FAILED', supports_retry
    if marker.get('state') == 'rejected':
        return 'HERMES_SUBMIT_REJECTED', supports_retry
    message = str(job.error_message or '').lower()
    if 'cos artifact service' in message:
        return 'COS_ARTIFACT_FAILED', supports_retry
    if 'timed out' in message or 'timeout' in message:
        return 'HERMES_TIMEOUT', False
    if 'connection failed' in message or 'connection refused' in message:
        refused = any(value in message for value in ('connection refused', '10061', 'errno 111'))
        return 'HERMES_CONNECTION_FAILED', supports_retry and refused
    structured = _structured_failure_metadata(job.result_json if isinstance(job.result_json, dict) else None)
    if structured:
        return structured[0], structured[1] and supports_retry
    return 'MARKET_RESEARCH_FAILED', False


def _failure_stage(workflow_action: str, current_stage: str | None = None) -> str:
    return STAGE_BY_ACTION.get(workflow_action, current_stage or 'failed')


def recover_incomplete_jobs() -> int:
    """Resume GET polling only. Never replay unfinished work after a restart."""
    db = SessionLocal()
    attached = 0
    try:
        jobs = db.query(MarketResearchJob).filter(
            MarketResearchJob.status.in_(RECOVERABLE_STATUSES)
        ).with_for_update().all()
        for job in jobs:
            marker = execution(job)
            if marker.get('transport') == 'runs' and marker.get('run_id'):
                job.status = 'running'
                job.error_message = None
                job.finished_at = None
                attached += 1
            else:
                marker.update(state='unknown', note='服务重启前的任务执行状态待确认，未重新排队；请管理员核对 Hermes 原任务。')
                job.request_json = {**(getattr(job, 'request_json', None) or {}), 'hermes_execution': marker}
                job.status = 'failed'
                job.error_message = marker['note']
                job.finished_at = _utcnow()
            db.add(job)
        if jobs:
            db.commit()
    except Exception:
        db.rollback()
        logger.exception('Failed to reconcile incomplete market research jobs')
        return 0
    finally:
        db.close()
    if attached:
        start_polling()
        logger.warning('Resumed status polling only for %d Hermes run(s)', attached)
    return attached


def _prompt_input_files(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {key: value for key, value in item.items() if key != 'source_path'}
        for item in (payload.get('input_files') or [])
        if isinstance(item, dict)
    ]


def build_operations_prompt(request_id: str, payload: dict[str, Any]) -> str:
    action = str(payload.get('workflow_action') or '').strip()
    if not action:
        action = 'clean' if payload.get('input_files') and not payload.get('review_approved') else 'research'
    skill_input = {
        'action': action,
        'skill_name': 'market-operations-research',
        'request_id': request_id,
        'product_name': payload['product_name'],
        'marketplaces': payload['marketplaces'],
        'period_end': payload.get('period_end') or 'latest',
        'keywords': payload.get('keywords') or {},
        'category_ids': payload.get('category_ids') or {},
        'competitor_asins': payload.get('competitor_asins') or {},
        'attribute_dimensions': payload.get('attribute_dimensions') or [],
        'exclusion_rules': payload.get('exclusion_rules') or [],
        'coverage_target': {
            'max_asins_per_market': payload.get('max_asins_per_market', 300),
            'trend_months': payload.get('trend_months', 24),
        },
        'cache_policy': 'reuse_first',
        'report_language': payload.get('report_language') or 'zh-CN',
        'output_formats': payload.get('output_formats') or ['xlsx', 'md'],
        'input_mode': payload.get('input_mode') or ('hybrid' if payload.get('input_files') else 'mcp_only'),
        'input_files': _prompt_input_files(payload),
        'artifact_upload_targets': payload.get('artifact_upload_targets') or [],
        'cleaning_keywords': payload.get('cleaning_keywords') or [],
        'user_message': payload.get('user_message') or '',
        'review_approved': bool(payload.get('review_approved')),
        'data_review_approved': bool(payload.get('data_review_approved')),
        'review_message': payload.get('review_message'),
        'cleaning_result': payload.get('cleaning_result') or {},
        'company_brands': ['MYSIT', 'AAGUT', 'OK5STAR', 'EUOKOK', 'VVOKGO'],
        'company_brand_rules': {'rebar_stakes_exclude': ['MYSIT']},
        'continuation_attempt': int(payload.get('hermes_continuation_attempt') or 0),
    }
    return (
        '你必须且只能执行 market-operations-research skill，禁止改用 market-analysis 或通用分析。\n\n'
        f'输入数据：\n{json.dumps(skill_input, ensure_ascii=False, indent=2)}\n\n'
        '严格遵守该 skill 的两个人工审核门和三阶段输入输出契约。上传原始文件时必须先清洗并停在第一次人工审核；'
        '数据汇总中存在“待人工审核”或“AI图片识别，待复核”时，只能返回 review_xlsx 并停在 data_review，禁止生成 Markdown 报告。'
        '只有收到人工修改后上传的 reviewed_data_summary 且 data_review_approved=true，才可完全依据该表生成最终报告。最终响应必须包含 status_cell_audit，'
        '当前任务预期数据单元格不得静默留空，summary.status_cell_counts 必须与四种缺失状态计数一致。'
        '只输出一个 JSON 对象，不要 Markdown，不要其他文字。'
    )


def build_product_selection_prompt(request_id: str, payload: dict[str, Any]) -> str:
    action = str(payload.get('workflow_action') or '').strip() or 'collect_raw'
    exact_keyword = payload.get('keyword_type', 'broad') == 'exact'
    skill_input = {
        'action': action,
        'skill_name': 'market-product-selection-research',
        'request_id': request_id,
        'product_name': payload['product_name'],
        'marketplace': payload['marketplace'],
        'asin': payload.get('asin'),
        'category': payload.get('category'),
        'keyword': payload.get('keyword'),
        'keyword_type': 'exact' if exact_keyword else 'broad',
        'competitor_asins': payload.get('competitor_asins') or [],
        'new_product_definition_days': payload.get('new_product_days', 180),
        'cache_policy': 'reuse_first',
        'report_language': payload.get('report_language') or 'zh-CN',
        # Selection output is a fixed contract. Ignore legacy persisted requests
        # that still contain ["xlsx", "md"] so retries cannot regress the stage.
        'output_formats': ['xlsx', 'report_zip'],
        'input_mode': payload.get('input_mode') or ('hybrid' if payload.get('input_files') else 'mcp_only'),
        'input_files': _prompt_input_files(payload),
        'artifact_upload_targets': payload.get('artifact_upload_targets') or [],
        'cleaning_keywords': payload.get('cleaning_keywords') or [],
        'user_message': payload.get('user_message') or '',
        'previous_result': payload.get('previous_result') or {},
        'segmentation_rule_title': payload.get('segmentation_rule_title'),
        'custom_segmentation_rules': payload.get('custom_segmentation_rules'),
        'reviewed_data_summary': payload.get('reviewed_data_summary') or {},
        'continuation_attempt': int(payload.get('hermes_continuation_attempt') or 0),
        'collection_policy': {
            'fetch_all_pages': True,
            'page_size': 100,
            'max_asins_per_market': None,
            'metadata_concurrency': 2,
            'image_concurrency': 8,
            'cache_each_page': True,
            'resume_from_successful_pages': True,
            'embed_images_during_raw_collection': False,
            'embed_images_after_cleaning': not exact_keyword,
            'skip_automatic_cleaning': exact_keyword,
            'embed_all_images_before_manual_review': exact_keyword,
        },
        'execution_policy': {
            'reuse_successful_cache': True,
            'no_runtime_script_copy_from_other_jobs': True,
            'no_runtime_config_discovery_or_network_diagnostics': True,
            'vision_failure_policy': 'keep_missing_values_marked_for_human_review',
            'vision_request_timeout_seconds': 45,
            'vision_consecutive_failure_limit': 2,
            'vision_total_budget_seconds': 300,
        },
        'final_report_quality_contract': {
            'version': PRODUCT_SELECTION_REPORT_QUALITY_CONTRACT_VERSION,
            'segment_order': 'strictly_follow_declared_segmentation_rule_order',
            'include_zero_sample_segments': True,
            'growth_basis': 'displayed_amounts_and_growth_rate_must_use_the_same_cohort',
            'quarter_growth_columns': ['full_market', 'comparable_asin'],
            'low_base_threshold_usd': 5000,
            'minimum_comparable_asins': 10,
            'unverified_metric_policy': 'retain_in_audit_but_hide_numeric_value_and_exclude_from_rankings_and_conclusions',
            'price_outlier_policy': 'flag_and_normalize_per_unit_when_pack_count_is_available; never_delete_automatically',
            'required_summary_field': 'report_quality_audit',
            'required_summary_fields': [
                'report_quality_audit', 'outlier_audit', 'metric_quality_audit',
                'conclusion_registry_audit', 'price_outlier_audit',
            ],
            'conclusion_evidence_contract': 'conclusion_registry_and_actual_artifact_display_v1.1',
        },
    }
    return (
        '你必须且只能执行 market-product-selection-research skill，禁止改用 market-analysis、'
        'market-operations-research 或通用分析。如果该 skill 未安装，返回 status=failed 和 '
        'code=SKILL_NOT_INSTALLED，不得伪造结果。\n\n'
        f'输入数据：\n{json.dumps(skill_input, ensure_ascii=False, indent=2)}\n\n'
        'collect_raw 必须获取工具报告的全部分页，每页成功后立即缓存；先保存含图片URL的完整原始表。'
        'keyword_type=exact 时，原始表生成后必须跳过自动清洗：使用 prepare_manual_review.py 保留全部商品和源值，'
        '再用 embed_cleaned_images.py 把图片嵌入图片列单元格，验证 ASIN 集合、顺序与源值未变化；'
        '返回 awaiting_review/clean_review 和 cleaned_xlsx，禁止返回仅含URL的 raw_xlsx 供人工审核。'
        'keyword_type=broad（含旧任务未提供此字段）保持原流程：返回 needs_input/raw_data_ready，等待清洗关键词。'
        '关键词类型仅决定工作流程，不改变 SellerSprite matchType=3 或采集范围参数。'
        '所有后续动作必须严格遵守该 skill 的五阶段状态机和两次人工审核边界。'
        '最终报告前必须完成离群指标复核；无法复核的高影响指标必须停在 outlier_review，禁止用其生成选品结论。'
        '非阻断的未验证指标可以保留在审计计数中，但具体数值必须从 Markdown/XLSX、排名和结论中隐藏，不得为了通过验收将 unverified_count 伪报为 0。'
        '最终报告必须执行 final_report_quality_contract，并在 summary.report_quality_audit 返回可机读验收结果；'
        '细分表严格按规则声明顺序输出并包含零样本行，金额、分母与增长率必须使用同一统计口径。'
        '按已冻结的 1.1 契约返回 summary.conclusion_registry_audit（十项错误计数必须为 0）；'
        'report_quality_audit 与 summary 中的 outlier_audit、metric_quality_audit、conclusion_registry_audit 必须逐字段一致。'
        '低基数来源审计与指标行审计是不同统计域，不得为了数字相同修改真实计数。'
        '必须在最后一次重建 XLSX/ZIP 后上传该最终文件，再从实际上传的字节生成 artifacts.size_bytes/sha256；'
        '不得沿用旧产物清单，不得回传签名 URL 或服务器绝对路径。'
        '当 continuation_attempt > 0 时，这是同一 request_id 的后台续执行；必须复用已有分页和 MCP 缓存，'
        '从未完成部分继续，不得重新开始或覆盖已完成的真实数据。'
        'build_data_summary 的图片属性补充必须有超时和熔断；连续失败达到上限时，'
        '将未确认字段按既有契约标记“待人工审核”，保留失败原因，生成待审核数据汇总并停在 data_review。'
        '不得把图片识别失败当成已识别成功，不得猜测参数；不得临时复制其他任务脚本、检索配置/密钥或执行网络诊断命令。'
        '严格返回 skill 规定的结构化 JSON，只输出一个 JSON 对象，不要其他文字。'
    )


def _is_hermes_intermediate_result(result: dict[str, Any]) -> bool:
    return str(result.get('status') or '').strip().lower() in HERMES_INTERMEDIATE_STATUSES


def _require_non_negative_int(container: dict[str, Any], field: str, label: str) -> int:
    value = container.get(field)
    if type(value) is not int or value < 0:
        raise RuntimeError(f'{label}.{field} 必须是非负整数')
    return value


def _validate_product_selection_report_quality(summary: dict[str, Any]) -> None:
    outlier_audit = summary.get('outlier_audit')
    if not isinstance(outlier_audit, dict):
        raise RuntimeError('Hermes 最终选品报告缺少 summary.outlier_audit')

    required_outlier_counts = (
        'total_checked_count',
        'verified_count',
        'unverified_count',
        'conflict_count',
        'low_coverage_count',
        'low_base_count',
        'blocking_unverified_count',
        'displayed_unverified_count',
        'used_in_conclusions_unverified_count',
    )
    outlier_counts = {
        field: _require_non_negative_int(outlier_audit, field, 'summary.outlier_audit')
        for field in required_outlier_counts
    }
    classified_count = (
        outlier_counts['verified_count']
        + outlier_counts['unverified_count']
        + outlier_counts['conflict_count']
    )
    if outlier_counts['total_checked_count'] != classified_count:
        raise RuntimeError('Hermes 离群指标审计总数与验证/未验证/冲突分类不一致')
    if outlier_counts['blocking_unverified_count'] != 0 or outlier_counts['conflict_count'] != 0:
        raise RuntimeError('Hermes 最终选品报告仍包含阻断级未验证或冲突指标')
    if outlier_counts['displayed_unverified_count'] != 0:
        raise RuntimeError('Hermes 最终选品报告仍展示未验证指标的具体数值')
    if outlier_counts['used_in_conclusions_unverified_count'] != 0:
        raise RuntimeError('Hermes 最终选品报告仍使用未验证指标生成排名或结论')

    quality = summary.get('report_quality_audit')
    if not isinstance(quality, dict):
        raise RuntimeError('Hermes 最终选品报告缺少 summary.report_quality_audit')
    if quality.get('contract_version') != PRODUCT_SELECTION_REPORT_QUALITY_CONTRACT_VERSION:
        raise RuntimeError('Hermes 最终选品报告质量契约版本不匹配')

    canonical_order = quality.get('canonical_segment_order')
    rendered_order = quality.get('rendered_segment_order')
    if (
        not isinstance(canonical_order, list)
        or not canonical_order
        or any(not isinstance(item, str) or not item.strip() for item in canonical_order)
    ):
        raise RuntimeError('Hermes 最终选品报告缺少有效的标准细分顺序')
    if rendered_order != canonical_order:
        raise RuntimeError('Hermes 最终选品报告未严格按标准细分顺序输出')

    required_true_fields = (
        'zero_sample_segments_included',
        'amount_growth_basis_consistent',
        'quarter_growth_basis_explicit',
        'workbook_markdown_consistent',
        'low_base_rules_applied',
        'price_outlier_rules_applied',
        'validation_passed',
    )
    for field in required_true_fields:
        if quality.get(field) is not True:
            raise RuntimeError(f'Hermes 最终选品报告质量检查未通过：{field}')

    if quality.get('low_base_threshold_usd') != 5000:
        raise RuntimeError('Hermes 最终选品报告低基数阈值必须为 5000 USD')
    if quality.get('minimum_comparable_asins') != 10:
        raise RuntimeError('Hermes 最终选品报告可比 ASIN 最小样本数必须为 10')

    required_zero_counts = (
        'segment_order_mismatch_count',
        'row_math_mismatch_count',
        'markdown_invalid_table_count',
        'xlsx_formula_error_count',
        'unexplained_reconciliation_count',
        'unverified_metrics_displayed_count',
        'unverified_metrics_used_in_conclusions_count',
        'low_base_metrics_used_in_rankings_count',
        'low_coverage_metrics_used_in_rankings_count',
        'price_outliers_unhandled_count',
    )
    for field in required_zero_counts:
        if _require_non_negative_int(quality, field, 'summary.report_quality_audit') != 0:
            raise RuntimeError(f'Hermes 最终选品报告质量检查存在未解决问题：{field}')

    validate_v11_audits(summary)


def _validate_product_selection_result(workflow_action: str, result: dict[str, Any], keyword_type: str = 'broad') -> None:
    status = str(result.get('status') or '').strip().lower()
    if status == 'failed':
        return
    progress = result.get('progress')
    stage = str(progress.get('stage') or '') if isinstance(progress, dict) else ''
    stage = stage or str(result.get('stage') or '')
    manifest = result.get('artifacts') or result.get('artifact_manifest')
    artifact_types = [str(item.get('type') or '').strip().lower() for item in manifest if isinstance(item, dict)] if isinstance(manifest, list) else []
    assistant_message = str(result.get('assistant_message') or result.get('message') or '')

    if workflow_action == 'collect_raw':
        if status == 'needs_input' and stage == 'collect_partial':
            summary = result.get('summary')
            if artifact_types:
                raise RuntimeError('Hermes 原始数据采集未完整时不得返回文件')
            if not isinstance(summary, dict) or summary.get('status') != 'partial':
                raise RuntimeError('Hermes 原始数据采集未完整时缺少 partial 摘要')
            if COLLECT_PARTIAL_MESSAGE not in assistant_message:
                raise RuntimeError('Hermes 原始数据采集未完整时缺少重试引导消息')
            return
        if keyword_type == 'exact':
            if status != 'awaiting_review' or stage != 'clean_review' or artifact_types != ['cleaned_xlsx']:
                raise RuntimeError('精准词采集后必须返回嵌图人工审核表 awaiting_review/clean_review 和 cleaned_xlsx')
            summary = result.get('summary')
            audit = summary.get('manual_review_audit') if isinstance(summary, dict) else None
            if not isinstance(audit, dict) or any(audit.get(key) is not True for key in (
                'source_values_preserved', 'asin_order_preserved', 'images_verified',
            )) or audit.get('automatic_cleaning_applied') is not False:
                raise RuntimeError('精准词人工审核表缺少保留源值、ASIN顺序及图片核验审计')
            if '人工审核' not in assistant_message:
                raise RuntimeError('精准词人工审核表缺少人工审核引导消息')
            return
        if status != 'needs_input' or stage != 'raw_data_ready' or artifact_types != ['raw_xlsx']:
            raise RuntimeError('Hermes 原始市场数据阶段必须返回 needs_input/raw_data_ready 和一个 raw_xlsx')
        if RAW_READY_MESSAGE not in assistant_message:
            raise RuntimeError('Hermes 原始市场数据阶段缺少数据清洗引导消息')
    elif workflow_action == 'clean_after_raw':
        if status != 'awaiting_review' or stage != 'clean_review' or artifact_types != ['cleaned_xlsx']:
            raise RuntimeError('Hermes 数据清洗阶段必须返回 awaiting_review/clean_review 和一个 cleaned_xlsx')
        if IMAGE_REVIEW_MESSAGE not in assistant_message:
            raise RuntimeError('Hermes 数据清洗阶段缺少人工图片审核引导消息')
    elif workflow_action == 'build_data_summary':
        if status != 'awaiting_review' or stage != 'data_review' or artifact_types != ['review_xlsx']:
            raise RuntimeError('Hermes 数据汇总阶段必须返回 awaiting_review/data_review 和一个 review_xlsx')
        if DATA_REVIEW_MESSAGE not in assistant_message or result.get('conclusions') not in (None, []):
            raise RuntimeError('Hermes 数据汇总审核阶段不得生成市场结论')
    elif workflow_action == 'accept_data_review':
        summary = result.get('summary') if isinstance(result.get('summary'), dict) else {}
        if status == 'needs_input' and stage == 'data_review':
            if artifact_types:
                raise RuntimeError('Hermes 拒绝数据汇总审核时不得返回文件')
            if summary.get('status') != DATA_REVIEW_REJECTED_STATUS:
                raise RuntimeError('Hermes 数据汇总审核拒绝响应缺少 data_review_rejected 状态')
            if '上传' not in assistant_message:
                raise RuntimeError('Hermes 数据汇总审核拒绝响应缺少重新上传指引')
            if result.get('conclusions') not in (None, []):
                raise RuntimeError('Hermes 数据汇总审核拒绝响应不得生成市场结论')
            return
        if status != 'needs_input' or stage != 'segmentation_rule_selection' or artifact_types:
            raise RuntimeError('Hermes 数据汇总确认阶段必须停在细分规则选择且不返回文件')
        if SEGMENTATION_MESSAGE not in assistant_message:
            raise RuntimeError('Hermes 未提示用户选择细分市场规则')
        counts = summary.get('review_state_counts')
        if not isinstance(counts, dict) or counts.get('待人工审核') != 0 or counts.get('AI图片识别，待复核') != 0:
            raise RuntimeError('数据汇总仍有待复核单元格，请人工修改完成后再上传')
    elif workflow_action == 'generate_segment_report':
        if status == 'needs_input' and stage == 'outlier_review':
            summary = result.get('summary') if isinstance(result.get('summary'), dict) else {}
            audit = summary.get('outlier_audit') if isinstance(summary.get('outlier_audit'), dict) else {}
            if artifact_types or not (audit.get('unverified_count') or audit.get('conflict_count')):
                raise RuntimeError('Hermes 离群复核未通过时必须返回审计计数且不得返回最终文件')
            return
        if (status != 'completed' or stage != 'completed' or not isinstance(manifest, list)
                or len(manifest) != 2 or sorted(artifact_types) != ['report_zip', 'xlsx']):
            raise RuntimeError('Hermes 最终选品报告阶段必须恰好返回 xlsx 和 report_zip')
        summary = result.get('summary') if isinstance(result.get('summary'), dict) else {}
        _validate_product_selection_report_quality(summary)


def _commit_and_submit(db: Session, job: MarketResearchJob) -> MarketResearchJob:
    with market_task_admission(job.research_type):
        skill_name, skill_version, skill_sha256 = runtime_identity(db, job.research_type)
        request_payload = dict(job.request_json or {})
        previous_execution = request_payload.pop('hermes_execution', None)
        if previous_execution:
            attempts = list(request_payload.get('hermes_execution_history') or [])
            request_payload['hermes_execution_history'] = (attempts + [previous_execution])[-30:]
        history = list(request_payload.get('skill_execution_history') or [])
        identity = {'skill_name': skill_name, 'skill_version': skill_version, 'skill_sha256': skill_sha256}
        if not history or history[-1] != identity:
            history.append(identity)
        request_payload['skill_execution_history'] = history
        job.request_json = request_payload
        job.skill_name = skill_name
        job.skill_version = skill_version
        job.skill_sha256 = skill_sha256
        db.add(job)
        db.commit()
        db.refresh(job)
        _executor.submit(run_job, job.id)
    return job


def create_job(db: Session, user_id: int, research_type: str, payload: dict[str, Any]) -> MarketResearchJob:
    request_id = f'mr-{uuid4().hex}'
    job = MarketResearchJob(
        id=request_id,
        created_by=user_id,
        research_type=research_type,
        product_name=str(payload['product_name']).strip(),
        request_json=payload,
        status='queued',
        stage='queued',
        progress_percent=0,
    )
    return _commit_and_submit(db, job)


def continue_operations_job(db: Session, job: MarketResearchJob, payload: dict[str, Any]) -> MarketResearchJob:
    if job.research_type != 'operations':
        raise ValueError('仅运营调研任务支持人工审核后继续执行')
    if job.status != 'awaiting_review':
        raise ValueError('当前任务不在等待人工审核状态')
    message = str(payload.get('message') or '').strip()
    if not any(keyword in message for keyword in ('继续执行', '审核通过', '已修改')):
        raise ValueError('请回复“继续执行”或“审核通过”；如上传修改文件请回复“已修改，继续执行”')
    request_payload = dict(job.request_json or {})
    request_payload.pop('hermes_continuation_attempt', None)
    revised_files = payload.get('input_files') or []
    result_stage = ''
    if isinstance(job.result_json, dict):
        progress = job.result_json.get('progress')
        result_stage = str(progress.get('stage') or '') if isinstance(progress, dict) else ''
        result_stage = result_stage or str(job.result_json.get('stage') or '')
    review_stage = result_stage or job.stage
    if review_stage == 'data_review':
        if len(revised_files) != 1 or revised_files[0].get('role') != 'reviewed_data_summary':
            raise ValueError('请上传一份已完成修改的数据汇总.xlsx，系统确认无待复核单元格后才能生成报告')
        inspection = revised_files[0].get('inspection') if isinstance(revised_files[0], dict) else {}
        pending_cells = int(inspection.get('pending_review_cells') or 0) if isinstance(inspection, dict) else 0
        if pending_cells:
            locations = inspection.get('pending_review_locations') or []
            location_text = f'；示例位置：数据汇总!{", 数据汇总!".join(str(item) for item in locations[:10])}' if locations else ''
            raise ValueError(f'已接收文件，但数据汇总仍有 {pending_cells} 个待复核单元格{location_text}。请修改并保存后重新上传')
        request_payload['input_files'] = revised_files
        request_payload['data_review_approved'] = True
        request_payload['workflow_action'] = 'report_after_data_review'
        next_stage = 'approved_for_report'
        next_progress = 90
    else:
        if revised_files:
            request_payload['input_files'] = revised_files
        request_payload['review_approved'] = True
        request_payload['workflow_action'] = 'research_after_review'
        next_stage = 'approved_for_research'
        next_progress = 55
    request_payload['review_message'] = message
    if isinstance(job.result_json, dict):
        request_payload['cleaning_result'] = {
            key: job.result_json.get(key)
            for key in ('cleaning_audit', 'assistant_message', 'artifacts')
            if job.result_json.get(key) is not None
        }
    job.request_json = request_payload
    job.status = 'queued'
    job.stage = next_stage
    job.progress_percent = next_progress
    job.error_message = None
    job.finished_at = None
    return _commit_and_submit(db, job)


def continue_product_selection_job(db: Session, job: MarketResearchJob, payload: dict[str, Any]) -> MarketResearchJob:
    if job.research_type != 'product_selection':
        raise ValueError('仅选品调研任务支持此继续操作')
    request_payload = dict(job.request_json or {})
    request_payload.pop('hermes_continuation_attempt', None)
    request_payload['user_message'] = str(payload.get('message') or '').strip()
    input_files = payload.get('input_files') or []
    retry_failed = False
    if job.status == 'failed':
        failed_action = str(request_payload.get('workflow_action') or '')
        saved_result = job.result_json if isinstance(job.result_json, dict) else {}
        saved_progress = saved_result.get('progress') if isinstance(saved_result.get('progress'), dict) else {}
        saved_stage = str(saved_progress.get('stage') or saved_result.get('stage') or '')
        saved_summary = saved_result.get('summary') if isinstance(saved_result.get('summary'), dict) else {}
        if (
            failed_action == 'accept_data_review'
            and str(saved_result.get('status') or '').lower() == 'needs_input'
            and saved_stage == 'data_review'
            and saved_summary.get('status') == DATA_REVIEW_REJECTED_STATUS
        ):
            # The response was rejected only because an older backend did not
            # model this recoverable branch. Revalidate and restore it without
            # charging another Hermes run or reprocessing the wrong upload.
            _validate_product_selection_result(failed_action, saved_result)
            job.status = 'needs_input'
            job.stage = 'data_review'
            job.progress_percent = 85
            job.error_message = None
            job.finished_at = None
            db.add(job)
            db.commit()
            db.refresh(job)
            return job
        retry_stages = {
            # Retry eligibility is checked below; unknown upstream state is blocked.
            'collect_raw': ('queued_for_collection_retry', 10),
            'clean_after_raw': ('queued_for_cleaning_retry', 45),
            'build_data_summary': ('queued_for_data_summary_retry', 58),
            'accept_data_review': ('queued_for_data_review_retry', 78),
            'generate_segment_report': ('queued_for_segment_report_retry', 88),
        }
        if failed_action not in retry_stages:
            raise ValueError('该失败任务没有可安全重试的选品阶段')
        if _job_failure_metadata(job)[1] is not True:
            raise ValueError('原任务可能仍在 Hermes 执行或结果待核对，禁止重复提交；请管理员核对原会话。')
        if _job_failure_metadata(job)[0] == 'COS_ARTIFACT_FAILED' and saved_result.get('status') in {'completed', 'partial', 'awaiting_review', 'needs_input'}:
            phase = {'collect_raw': 'selection_raw', 'clean_after_raw': 'selection_clean',
                     'build_data_summary': 'selection_data_review', 'accept_data_review': 'selection_rule_prompt'}.get(failed_action, 'final')
            if failed_action == 'collect_raw' and request_payload.get('keyword_type') == 'exact':
                phase = 'selection_clean'
            try:
                _apply_hermes_result(db, job, saved_result, failed_action, phase, hold_lock=True)
            except RuntimeError as exc:
                db.rollback()
                raise ValueError('原结果仍未通过文件校验，未重新调用 Hermes；请管理员检查 COS 文件。') from exc
            return job
        next_stage, next_progress = retry_stages[failed_action]
        retry_failed = True
    elif job.status == 'needs_input' and job.stage == 'collect_partial':
        request_payload['workflow_action'] = 'collect_raw'
        next_stage, next_progress = 'queued_for_collection_retry', 10
    elif job.status == 'needs_input' and job.stage == 'raw_data_ready':
        cleaning_keywords = payload.get('cleaning_keywords') or []
        if not cleaning_keywords:
            raise ValueError('请输入至少一个数据清洗关键词')
        request_payload['cleaning_keywords'] = cleaning_keywords
        request_payload['workflow_action'] = 'clean_after_raw'
        next_stage, next_progress = 'queued_for_cleaning', 45
    elif job.status == 'awaiting_review' and job.stage == 'clean_review':
        if len(input_files) != 1 or input_files[0].get('role') != 'reviewed_cleaned':
            raise ValueError('请上传一份人工审核后的清洗表')
        request_payload['input_files'] = input_files
        request_payload['workflow_action'] = 'build_data_summary'
        next_stage, next_progress = 'queued_for_data_summary', 58
    elif job.status in {'awaiting_review', 'needs_input'} and job.stage == 'data_review':
        if len(input_files) != 1 or input_files[0].get('role') != 'reviewed_data_summary':
            raise ValueError('请上传一份人工审核后的数据汇总表')
        inspection = input_files[0].get('inspection') if isinstance(input_files[0], dict) else {}
        pending_cells = int(inspection.get('pending_review_cells') or 0) if isinstance(inspection, dict) else 0
        if pending_cells:
            raise ValueError(f'数据汇总仍有 {pending_cells} 个待复核单元格，请人工修改完成后再上传')
        request_payload['input_files'] = input_files
        request_payload['reviewed_data_summary'] = {
            key: input_files[0].get(key)
            for key in ('file_id', 'original_name', 'content_type', 'size_bytes', 'sha256', 'role')
        }
        request_payload['workflow_action'] = 'accept_data_review'
        next_stage, next_progress = 'validating_data_review', 78
    elif job.status == 'needs_input' and job.stage == 'segmentation_rule_selection':
        rule_title = str(payload.get('segmentation_rule_title') or '').strip()
        custom_rules = str(payload.get('custom_segmentation_rules') or '').strip()
        if not rule_title and not custom_rules:
            raise ValueError('请选择已有细分规则或输入自定义细分市场规则')
        request_payload['segmentation_rule_title'] = rule_title or None
        request_payload['custom_segmentation_rules'] = custom_rules or None
        request_payload['workflow_action'] = 'generate_segment_report'
        next_stage, next_progress = 'queued_for_segment_report', 88
    elif job.status == 'needs_input' and job.stage == 'outlier_review':
        request_payload['workflow_action'] = 'generate_segment_report'
        next_stage, next_progress = 'queued_for_outlier_recheck', 90
    else:
        raise ValueError('当前选品任务不支持此继续操作')
    if not retry_failed and isinstance(job.result_json, dict):
        request_payload['previous_result'] = {
            key: job.result_json.get(key)
            for key in ('summary', 'data_quality', 'artifacts', 'evidence_index')
            if job.result_json.get(key) is not None
        }
    job.request_json = request_payload
    job.status = 'queued'
    job.stage = next_stage
    job.progress_percent = next_progress
    job.error_message = None
    job.finished_at = None
    return _commit_and_submit(db, job)


def run_job(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(MarketResearchJob).filter(MarketResearchJob.id == job_id).with_for_update(skip_locked=True).first()
        if job is None or job.status != 'queued':
            return
        job.status = 'running'
        runtime_request = dict(job.request_json or {})
        workflow_action = str(runtime_request.get('workflow_action') or '')
        if not workflow_action:
            if job.research_type == 'operations':
                workflow_action = 'clean' if runtime_request.get('input_files') else 'research'
            else:
                workflow_action = 'collect_raw'
        job.stage = STAGE_BY_ACTION.get(workflow_action, 'hermes_research')
        job.progress_percent = max(job.progress_percent, PROGRESS_BY_ACTION.get(workflow_action, 60))
        job.started_at = _utcnow()
        runtime_request['workflow_action'] = workflow_action
        job.request_json = runtime_request
        db.add(job)
        db.commit()

        settings = get_settings()
        runtime_payload = dict(job.request_json or {})
        runtime_payload['workflow_action'] = workflow_action
        if job.research_type == 'product_selection' and workflow_action == 'collect_raw':
            cos_phase = 'selection_clean' if runtime_payload.get('keyword_type') == 'exact' else 'selection_raw'
        elif job.research_type == 'product_selection' and workflow_action == 'clean_after_raw':
            cos_phase = 'selection_clean'
        elif job.research_type == 'product_selection' and workflow_action == 'build_data_summary':
            cos_phase = 'selection_data_review'
        elif job.research_type == 'product_selection' and workflow_action == 'accept_data_review':
            cos_phase = 'selection_rule_prompt'
        elif workflow_action == 'clean':
            cos_phase = 'clean'
        elif job.research_type == 'operations' and workflow_action in {'research', 'research_after_review'}:
            cos_phase = 'research'
        else:
            cos_phase = 'final'
        if settings.market_research_cos_enabled:
            hermes_files, upload_targets = prepare_cos_transport(
                job.id,
                job.research_type,
                job.product_name,
                list(runtime_payload.get('input_files') or []),
                phase=cos_phase,
            )
            runtime_payload['input_files'] = hermes_files
            runtime_payload['artifact_upload_targets'] = upload_targets

        prompt = (
            build_operations_prompt(job.id, runtime_payload)
            if job.research_type == 'operations'
            else build_product_selection_prompt(job.id, runtime_payload)
        )
        if job.research_type == 'product_selection' and settings.market_research_async_runs_enabled:
            submit_market_run(db, job, prompt, workflow_action, cos_phase)
            return
        result = call_hermes_agent_json(prompt, timeout_seconds=settings.market_research_timeout_seconds)
        if not result:
            raise RuntimeError('Hermes 返回为空或不是有效 JSON')

        _apply_hermes_result(db, job, result, workflow_action, cos_phase)
    except Exception as exc:
        db.rollback()
        logger.exception('Market research job failed: %s', job_id)
        job = db.query(MarketResearchJob).filter(MarketResearchJob.id == job_id).first()
        if job is not None:
            failed_action = str((job.request_json or {}).get('workflow_action') or '')
            job.status = 'failed'
            job.stage = _failure_stage(failed_action, job.stage)
            job.progress_percent = 100
            job.error_message = str(exc)[:4000]
            job.finished_at = _utcnow()
            db.add(job)
            db.commit()
    finally:
        db.close()



def _apply_hermes_result(db: Session, job: MarketResearchJob, result: dict[str, Any], workflow_action: str, cos_phase: str, *, hold_lock: bool = False) -> None:
    settings = get_settings()
    runtime_request = dict(job.request_json or {})
    if _is_hermes_intermediate_result(result):
        continuation_attempt = int(runtime_request.get('hermes_continuation_attempt') or 0) + 1
        if continuation_attempt > MAX_HERMES_CONTINUATIONS:
            raise RuntimeError(f'Hermes 连续 {MAX_HERMES_CONTINUATIONS} 次只返回中间进度，已停止自动续执行')
        next_request = dict(job.request_json or {})
        previous_execution = next_request.pop('hermes_execution', None)
        if previous_execution:
            next_request['hermes_execution_history'] = (list(next_request.get('hermes_execution_history') or []) + [previous_execution])[-30:]
        next_request['hermes_continuation_attempt'] = continuation_attempt
        job.request_json = next_request
        job.result_json = result
        job.status = 'queued'
        job.stage = STAGE_BY_ACTION.get(workflow_action, 'hermes_research')
        job.progress_percent = min(95, max(job.progress_percent, PROGRESS_BY_ACTION.get(workflow_action, 60)) + 2)
        job.error_message = None
        job.finished_at = None
        db.add(job)
        db.commit()
        logger.info(
            'Hermes returned intermediate progress for %s action=%s continuation=%d/%d',
            job.id, workflow_action, continuation_attempt, MAX_HERMES_CONTINUATIONS,
        )
        _executor.submit(run_job, job.id)
        return

    raw_result_status = str(result.get('status') or 'completed').strip().lower()
    result_status = normalize_market_research_status(raw_result_status)
    if result_status != raw_result_status:
        result = dict(result)
        result['source_status'] = raw_result_status
        result['status'] = result_status
    # Preserve the exact Hermes response before contract/COS validation so a
    # rejected response remains auditable instead of silently retaining an
    # older successful stage result.
    job.result_json = result
    db.add(job)
    if not hold_lock:
        db.commit()
    if job.research_type == 'product_selection':
        _validate_product_selection_result(workflow_action, result, (job.request_json or {}).get('keyword_type', 'broad'))
    else:
        validate_market_research_result(result, job.research_type, workflow_action)
    progress = result.get('progress')
    result_stage = str(progress.get('stage') or '') if isinstance(progress, dict) else ''
    result_stage = result_stage or str(result.get('stage') or '')
    should_verify_cos = result_status in {'completed', 'partial', 'awaiting_review'} or (
        cos_phase == 'selection_raw' and result_status == 'needs_input' and result_stage == 'raw_data_ready'
    )
    if settings.market_research_cos_enabled and should_verify_cos:
        if job.research_type == 'product_selection':
            artifact_phase = cos_phase
        else:
            artifact_phase = ('data_review' if result_status == 'awaiting_review' and result_stage == 'data_review'
                              else 'clean' if result_status == 'awaiting_review' else 'final')
        verify_cos_artifacts(job.id, result, phase=artifact_phase)
    # 报告完成时把（ASIN → 细分市场）写进 result_json，评论分析不再依赖产物目录
    if result_status in {'completed', 'partial'}:
        try:
            from app.services.market_research_segments import attach_segment_mapping
            attach_segment_mapping(job, result)
        except Exception:  # noqa: BLE001
            pass
    job.status = result_status if result_status in FINAL_STATUSES else 'completed'
    job.stage = result_stage or (_failure_stage(workflow_action, job.status) if job.status == 'failed' else job.status)
    if job.status == 'needs_input' and job.stage == 'collect_partial':
        job.progress_percent = 10
    elif job.status in {'awaiting_review', 'needs_input'}:
        job.progress_percent = 85 if job.stage == 'data_review' else 50
    else:
        job.progress_percent = 100
    job.result_json = result
    job.error_message = None
    if job.status == 'failed':
        failure = _structured_failure_metadata(result)
        if failure:
            code, retryable, message = failure
            job.error_message = message
            logger.warning(
                'Hermes market research task failed: job_id=%s action=%s code=%s retryable=%s',
                job.id, workflow_action, code, retryable,
            )
    job.finished_at = None if job.status in {'awaiting_review', 'needs_input'} else _utcnow()
    db.add(job)
    db.commit()

def job_to_dict(job: MarketResearchJob) -> dict[str, Any]:
    error_code, retryable = _job_failure_metadata(job)
    public_request = dict(job.request_json or {})
    marker = public_request.pop('hermes_execution', {})
    public_request.pop('hermes_execution_history', None)
    public_files = []
    for item in public_request.get('input_files') or []:
        if isinstance(item, dict):
            public_files.append({key: item.get(key) for key in ('file_id', 'original_name', 'content_type', 'size_bytes', 'sha256', 'role')})
    if 'input_files' in public_request:
        public_request['input_files'] = public_files
    return {
        'id': job.id,
        'research_type': job.research_type,
        'product_name': job.product_name,
        'status': job.status,
        'stage': job.stage,
        'progress_percent': job.progress_percent,
        'request': public_request,
        'result': job.result_json,
        'error_message': job.error_message,
        'error_code': error_code,
        'retryable': retryable,
        'execution': {key: marker.get(key) for key in ('state', 'note', 'last_checked_at') if key in marker},
        'skill_name': job.skill_name,
        'skill_version': job.skill_version,
        'skill_sha256': job.skill_sha256,
        'started_at': job.started_at,
        'finished_at': job.finished_at,
        'created_at': job.created_at,
        'updated_at': job.updated_at,
        'downloads': download_urls(
            job.id,
            review_stage=(
                job.stage if job.status == 'awaiting_review' or (job.status == 'needs_input' and job.stage == 'data_review')
                else 'raw_data_ready' if job.status == 'needs_input' and job.stage == 'raw_data_ready'
                else None
            ),
            research_type=job.research_type,
        ) if job.result_json else {},
    }
