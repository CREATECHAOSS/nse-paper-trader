import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from paper_accounts import PaperRules, paper_book


START = date(2026, 11, 30)
NEXT = START + timedelta(days=1)
RULES = PaperRules(0.06, 0.0000374, 0.00015, 0.001, 15.04)


class PaperLedgerTests(unittest.TestCase):
    def make_book(self, sessions, weights):
        return paper_book(10_000, START, sessions, weights,
                          {"date": NEXT, "weights": {"NIFTYBEES": 1}, "detail": "Hold"},
                          "close", 0.05, RULES)

    def test_planned_at_seed_and_only_filled_from_later_close(self):
        seed = {"open": {"NIFTYBEES": 95}, "close": {"NIFTYBEES": 100}}
        next_session = {"open": {"NIFTYBEES": 110}, "close": {"NIFTYBEES": 120}}
        before = self.make_book({START: seed}, {})
        self.assertEqual(before["trades"], [])
        self.assertEqual(before["plannedOrders"][0]["units"], 100)
        sessions = {START: seed, NEXT: next_session}
        targets = {NEXT: {"NIFTYBEES": 1}}
        after = self.make_book(sessions, targets)
        self.assertEqual(after, self.make_book(sessions, targets))
        self.assertEqual(len(after["trades"]), 1)
        trade = after["trades"][0]
        self.assertEqual(trade["signalDate"], START.isoformat())
        self.assertEqual(trade["date"], NEXT.isoformat())
        self.assertEqual(trade["units"], 83)
        self.assertAlmostEqual(trade["price"], 120.12)
        self.assertGreaterEqual(after["cash"], 0)


if __name__ == "__main__":
    unittest.main()
