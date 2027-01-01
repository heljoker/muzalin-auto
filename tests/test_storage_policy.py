from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from storage_policy import report, catalog, dhash

NOW = datetime(2026, 2, 1, tzinfo=timezone.utc)
ROW = dict(job_id='job', file_id='one', active=False, recovery_required=False,
           verification_status='verified', completed_at='2026-01-01T00:00:00Z',
           retention_class='final', byte_size=10)


class StoragePolicyTests(unittest.TestCase):
    def test_quota(self):
        for usage, level in zip([59, 60, 75, 85, 95, 100],
                                ['normal', 'forecast', 'cleanup', 'restrict', 'critical', 'critical']):
            result = report(dict(limit='100', usage=str(usage), usageInDriveTrash='25'),
                            [ROW, ROW], now=NOW)
            self.assertEqual(result['level'], level)
            self.assertEqual(result['jobs_left'], (100 - usage) // 10)
            self.assertEqual(result['candidate_bytes'], 10)
            self.assertTrue(result['dry_run'])
        self.assertIsNone(report({'usage': '20'}, [])['free'])

    def test_protection(self):
        for change in (dict(pinned=True), dict(active=True), dict(recovery_required=True),
                       dict(completed_at=None), dict(retention_class='brand'),
                       dict(retention_class='preview'), dict(retention_class='approved_script')):
            self.assertFalse(report({}, [ROW, dict(ROW, **change)], now=NOW)['candidates'])
        preview = dict(ROW, retention_class='preview', approved_at='2026-01-30T00:00:00Z')
        self.assertFalse(report({}, [preview], now=NOW)['candidates'])
        self.assertEqual(report({}, [preview], now=NOW, retention={'preview': 2})['candidates'], ['one'])

    def test_catalog(self):
        from PIL import Image
        data = BytesIO()
        Image.new('RGB', (16, 16), 'red').save(data, format='PNG')
        first = dict(ROW, sha256='a'*64, perceptual_hash=dhash(data.getvalue()))
        rows = [first, dict(first, file_id='two'),
                dict(first, file_id='brand', sha256='b'*64, perceptual_hash='0000000000000003')]
        self.assertFalse(catalog(rows, 1)['similar'])
        result = catalog(rows, 2)
        self.assertEqual(result['similar'], [('one', 'brand', 2)])
        self.assertEqual(result['duplicates'], [('one', 'two')])
        self.assertEqual(len(result['assets']), 3)
