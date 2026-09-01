from __future__ import annotations

import unittest

from app.services.market_research_contract import MarketResearchContractError, validate_market_research_result


def final_result() -> dict:
    counts = {'未上架': 8, '数据源无记录': 9, '待人工审核': 2, 'AI图片识别，待复核': 2}
    return {
        'skill': 'market-operations-research',
        'status': 'completed',
        'summary': {'status_cell_counts': dict(counts)},
        'status_cell_audit': {
            'expected_cells': 44,
            'real_value_cells': 23,
            'blank_cells': 0,
            'status_counts': counts,
        },
        'artifacts': [{'type': 'xlsx'}, {'type': 'md'}],
    }


class MarketResearchResultContractTests(unittest.TestCase):
    def test_valid_final_operations_result(self) -> None:
        validate_market_research_result(final_result(), 'operations', 'research_after_review')

    def test_safe_success_alias_is_accepted_as_completed(self) -> None:
        result = final_result()
        result['status'] = 'success'
        validate_market_research_result(result, 'operations', 'research_after_review')

    def test_unknown_status_is_reported_verbatim(self) -> None:
        result = final_result()
        result['status'] = 'mystery_state'
        with self.assertRaisesRegex(MarketResearchContractError, 'mystery_state'):
            validate_market_research_result(result, 'operations', 'research_after_review')

    def test_final_result_rejects_silent_blank(self) -> None:
        result = final_result()
        result['status_cell_audit']['blank_cells'] = 1
        with self.assertRaisesRegex(MarketResearchContractError, '空白单元格'):
            validate_market_research_result(result, 'operations', 'research_after_review')

    def test_final_result_rejects_unreconciled_summary(self) -> None:
        result = final_result()
        result['summary']['status_cell_counts']['数据源无记录'] = 8
        with self.assertRaisesRegex(MarketResearchContractError, '审计不一致'):
            validate_market_research_result(result, 'operations', 'research_after_review')

    def test_cleaning_stage_requires_review_message_and_single_artifact(self) -> None:
        result = {
            'skill': 'market-operations-research',
            'status': 'awaiting_review',
            'assistant_message': '请审核当前已清洗完成的表格，审核通过后继续。',
            'artifacts': [{'type': 'cleaned_xlsx'}],
        }
        validate_market_research_result(result, 'operations', 'clean')

    def test_cleaning_stage_rejects_early_final_artifact(self) -> None:
        result = {
            'skill': 'market-operations-research',
            'status': 'awaiting_review',
            'assistant_message': '请审核当前已清洗完成的表格。',
            'artifacts': [{'type': 'xlsx'}, {'type': 'md'}],
        }
        with self.assertRaises(MarketResearchContractError):
            validate_market_research_result(result, 'operations', 'clean')

    def test_review_modification_can_return_to_awaiting_review(self) -> None:
        result = {
            'skill': 'market-operations-research',
            'status': 'awaiting_review',
            'assistant_message': '请审核当前已清洗完成的表格，确认修改无误后继续执行。',
            'artifacts': [{'type': 'cleaned_xlsx'}],
        }
        validate_market_research_result(result, 'operations', 'research_after_review')


if __name__ == '__main__':
    unittest.main()
