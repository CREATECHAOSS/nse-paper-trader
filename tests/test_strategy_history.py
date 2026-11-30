import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from strategy_history import timeline


class HistoricalTimelineTests(unittest.TestCase):
    def test_drawdown_and_recovery_are_anchored_to_observations(self):
        points = [
            ["2019-08-30", 90], ["2019-12-31", 100], ["2020-02-28", 110],
            ["2020-03-31", 77], ["2020-11-30", 99], ["2020-12-31", 115],
            ["2021-01-29", 114], ["2021-02-26", 120],
        ]
        result = timeline(points)
        events = {event["id"]: event for event in result["events"]}
        self.assertTrue(result["years"][0]["partial"])
        self.assertTrue(result["years"][-1]["partial"])
        self.assertEqual(events["best-year"]["year"], 2020)
        self.assertEqual(events["drawdown"]["start"], "2020-02-28")
        self.assertEqual(events["drawdown"]["date"], "2020-03-31")
        self.assertAlmostEqual(events["drawdown"]["value"], -0.30)
        self.assertEqual(events["recovery"]["date"], "2020-12-31")
        self.assertIn("covid-selloff", events)


if __name__ == "__main__":
    unittest.main()
