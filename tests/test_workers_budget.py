"""SQLite is a local, file-backed CAS test double only."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import multiprocessing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from flux_stills import FreeAllowance, StillUnavailable, generate_still
from workers_budget import Attempt, Ledger

ACCOUNT = 'a' * 32
class TestClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


NOW = TestClock(2026, 1, 1, 12, tzinfo=timezone.utc)
DAY = NOW.date()
FREE = FreeAllowance(ACCOUNT, NOW, 10_000, True)


def packed(row):
    return json.dumps([row.ceiling, row.total, row.images, sorted(row.attempts)])


class LocalCAS:
    def __init__(self, path):
        self.path = path

    def provision(self, day):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS spend (account, day, data, PRIMARY KEY(account, day))')
            db.execute('INSERT INTO spend VALUES(?,?,?)', (ACCOUNT, day.isoformat(), packed(Ledger())))

    def read(self, account, day):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT data FROM spend WHERE account=? AND day=?',
                             (account, day.isoformat())).fetchone()
        if row:
            cap, total, images, ids = json.loads(row[0])
            return Ledger(cap, total, images, frozenset(ids))

    def replace(self, account, day, old, new, expires):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if NOW >= expires:
                raise TimeoutError
            return db.execute('UPDATE spend SET data=? WHERE account=? AND day=? AND data=?',
                              (packed(new), account, day.isoformat(), packed(old))).rowcount == 1


def race(path, index):
    with patch('workers_budget.utc_now', return_value=NOW):
        attempt = Attempt(LocalCAS(path), ACCOUNT, DAY, str(index))
        if index % 2:
            return attempt.reserve_image(ACCOUNT, DAY, 105, 4500, FREE)
        return attempt.reserve_text(FREE, 105)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = LocalCAS(str(Path(folder.name)/'test.sqlite'))
        self.db.provision(DAY)
        self.clock = patch('workers_budget.utc_now', return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def attempt(self, key='job', day=DAY):
        return Attempt(self.db, ACCOUNT, day, key)

    def test_mixed_processes_and_restart(self):
        self.assertTrue(self.attempt().reserve_text(FREE, 8895))
        with ProcessPoolExecutor(3, mp_context=multiprocessing.get_context('spawn')) as pool:
            results = list(pool.map(race, [self.db.path]*12, range(12)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(LocalCAS(self.db.path).read(ACCOUNT, DAY).total, 9000)
        self.assertFalse(race(self.db.path, results.index(True)))

    def test_image_limit_and_attempt_replay(self):
        for i in range(43):
            granted = self.attempt(str(i)).reserve_image(ACCOUNT, DAY, 105, 4500, FREE)
            self.assertEqual(granted, i < 42)
        self.assertFalse(self.attempt('0').reserve_text(FREE, 1))
        self.assertEqual(self.db.read(ACCOUNT, DAY).images, 4410)

    def test_allowance_does_not_replenish(self):
        low = FreeAllowance(ACCOUNT, NOW, 1105, True)
        self.assertTrue(self.attempt().reserve_text(low, 105))
        self.assertFalse(self.attempt('next').reserve_text(FREE, 1))
        for cost in (None, False, 0, -1, 1.5):
            self.assertFalse(self.attempt('other').reserve_text(FREE, cost))

    def test_stale_future_missing_and_rollover(self):
        for seconds in (-301, 1):
            snapshot = FreeAllowance(ACCOUNT, NOW+timedelta(seconds=seconds), 5000, True)
            self.assertFalse(self.attempt().reserve_text(snapshot, 1))
        tomorrow = NOW+timedelta(days=1)
        fresh = FreeAllowance(ACCOUNT, tomorrow, 10_000, True)
        with patch('workers_budget.utc_now', return_value=tomorrow):
            attempt = self.attempt(day=tomorrow.date())
            self.assertFalse(attempt.reserve_text(fresh, 1))
            self.db.provision(tomorrow.date())
            self.assertFalse(attempt.reserve_text(FREE, 1))
            self.assertFalse(self.attempt().reserve_text(fresh, 1))
            self.assertTrue(attempt.reserve_text(fresh, 1))

    def test_ambiguous_commit_is_consumed(self):
        real = self.db.replace
        def lose_ack(*args):
            self.assertTrue(real(*args))
            raise TimeoutError
        with patch.object(self.db, 'replace', side_effect=lose_ack):
            self.assertFalse(self.attempt().reserve_text(FREE, 300))
        self.assertFalse(self.attempt().reserve_text(FREE, 300))
        self.assertEqual(self.db.read(ACCOUNT, DAY).total, 300)

    def test_flux_cancel_and_retry(self):
        send = Mock(side_effect=InterruptedError)
        cfg = {'flux_stills': {'enabled': True, 'daily_image_neurons': 4500}}
        def call():
            generate_still('mouse', cfg, account_id=ACCOUNT, token='mock', allowance=FREE,
                           reserve=self.attempt().reserve_image, post=send)
        with patch('flux_stills.datetime', TestClock):
            with self.assertRaises(InterruptedError):
                call()
            with self.assertRaisesRegex(StillUnavailable, 'reservation_denied'):
                call()
        send.assert_called_once()
        self.assertEqual(self.db.read(ACCOUNT, DAY).images, 105)


    def test_crossing_deadline_never_authorizes_send(self):
        with patch('workers_budget.utc_now', side_effect=[NOW, NOW+timedelta(seconds=301)]):
            self.assertFalse(self.attempt().reserve_text(FREE, 105))
        self.assertEqual(self.db.read(ACCOUNT, DAY).total, 105)
        late = NOW.replace(hour=23, minute=59)
        with patch('workers_budget.utc_now', return_value=late):
            self.assertFalse(self.attempt('late').reserve_text(FreeAllowance(ACCOUNT, late, 2000, True), 1))

    def test_same_attempt_competes_across_processes(self):
        with ProcessPoolExecutor(3, mp_context=multiprocessing.get_context('spawn')) as pool:
            self.assertEqual(sum(pool.map(race, [self.db.path]*6, [1]*6)), 1)
        self.assertEqual(self.db.read(ACCOUNT, DAY).total, 105)
