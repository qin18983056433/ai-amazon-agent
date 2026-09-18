from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from sqlalchemy import create_engine, inspect, text
from unittest.mock import patch

from app.db.base import Base
from app.db.session import ensure_image_quota_columns
from app.models import product_analytics  # noqa: F401
from app.services.product_analytics import module_for_api_path, record_module_usage


class ProductAnalyticsTests(unittest.TestCase):
    def test_new_analytics_tables_can_be_created(self):
        engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(engine)
        tables = set(inspect(engine).get_table_names())
        self.assertIn('module_usage_daily', tables)
        self.assertIn('user_feedback', tables)

    def test_legacy_quota_table_receives_request_count_marker(self):
        engine = create_engine('sqlite:///:memory:')
        with engine.begin() as connection:
            connection.execute(text('CREATE TABLE image_quota_usage (id INTEGER PRIMARY KEY, used_count INTEGER NOT NULL)'))
        with patch('app.db.session.engine', engine):
            ensure_image_quota_columns()
        columns = {column['name'] for column in inspect(engine).get_columns('image_quota_usage')}
        self.assertIn('counting_mode', columns)
        with engine.connect() as connection:
            connection.execute(text('INSERT INTO image_quota_usage (id, used_count) VALUES (1, 4)'))
            mode = connection.execute(text('SELECT counting_mode FROM image_quota_usage WHERE id=1')).scalar_one()
        self.assertEqual(mode, 'requests')

    def test_api_paths_are_mapped_to_business_modules(self):
        cases = {
            '/api/v1/image-workspace/jobs': 'visual',
            '/api/v1/image-queue/batches': 'visual',
            '/api/v1/listing/generate': 'listing_draft',
            '/api/v1/market-research/jobs': 'market_competitor',
            '/api/v1/reports': 'reports',
            '/api/v1/minimax-h3/tasks': 'visual',
            '/api/v1/agent/actions': 'agent',
            '/api/v1/analytics/feedback': None,
            '/api/v1/health': None,
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(module_for_api_path(path), expected)

    def test_daily_usage_increments_each_counter(self):
        row = SimpleNamespace(
            page_view_count=2,
            api_request_count=3,
            api_success_count=2,
            api_failure_count=1,
            last_used_at=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = row
        result = record_module_usage(
            db,
            user_id=9,
            module_key='listing',
            page_views=1,
            api_requests=1,
            api_successes=1,
        )
        self.assertIs(result, row)
        self.assertEqual(row.page_view_count, 3)
        self.assertEqual(row.api_request_count, 4)
        self.assertEqual(row.api_success_count, 3)
        self.assertEqual(row.api_failure_count, 1)
        db.flush.assert_called_once()

    def test_first_daily_usage_initializes_all_counters(self):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None

        row = record_module_usage(
            db,
            user_id=9,
            module_key='market_research',
            page_views=1,
        )

        self.assertEqual(row.page_view_count, 1)
        self.assertEqual(row.api_request_count, 0)
        self.assertEqual(row.api_success_count, 0)
        self.assertEqual(row.api_failure_count, 0)
        db.add.assert_called_once_with(row)
        db.flush.assert_called_once()

    def test_daily_usage_recovers_legacy_null_counters(self):
        row = SimpleNamespace(
            page_view_count=None,
            api_request_count=None,
            api_success_count=None,
            api_failure_count=None,
            last_used_at=None,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = row

        record_module_usage(db, user_id=9, module_key='listing', api_requests=1, api_failures=1)

        self.assertEqual(row.page_view_count, 0)
        self.assertEqual(row.api_request_count, 1)
        self.assertEqual(row.api_success_count, 0)
        self.assertEqual(row.api_failure_count, 1)


if __name__ == '__main__':
    unittest.main()
