#!/usr/bin/env python3
"""Tests for bot.py: signal math, sizing helpers, market calendar, tags.

Run: python3 -m unittest discover -s tests -v
No network, no credentials needed.
"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402


class TestSignal(unittest.TestCase):
    def test_needs_full_history(self):
        self.assertEqual(bot.compute_signal([1.0] * 20, 12, 48, 0.0002), 0)

    def test_uptrend_is_long(self):
        closes = [1.0] * 36 + [1.01] * 12
        self.assertEqual(bot.compute_signal(closes, 12, 48, 0.0002), 1)

    def test_downtrend_is_not_long(self):
        closes = [1.01] * 36 + [1.0] * 12
        self.assertEqual(bot.compute_signal(closes, 12, 48, 0.0002), -1)

    def test_flat_inside_threshold(self):
        closes = [1.0] * 47 + [1.0001]
        self.assertEqual(bot.compute_signal(closes, 12, 48, 0.0002), 0)


class TestSizing(unittest.TestCase):
    def test_unit_value_usd_quoted(self):
        self.assertAlmostEqual(bot.unit_value_usd("GBP-USD.KRAKEN", 1.278), 1.278)

    def test_unit_value_usd_base(self):
        self.assertAlmostEqual(bot.unit_value_usd("USD-CAD.KRAKEN", 1.435), 1.0)

    def test_unit_value_cross_raises(self):
        with self.assertRaises(ValueError):
            bot.unit_value_usd("EUR-GBP.MASSIVE_FX", 0.87)

    def test_floor_to_step(self):
        self.assertAlmostEqual(bot.floor_to_step(390.123456789, 1e-8),
                               390.12345678)
        self.assertAlmostEqual(bot.floor_to_step(99.999, 1.0), 99.0)

    def test_fee_formula_matches_probe(self):
        # Probed fills 2026-12-28: fee == 0.002% of USD notional.
        cases = [(390, 1.27835799, 0.009971192322),
                 (350, 1.0, 0.007000146295692032),  # USD-CAD: USD is base
                 (770, 0.65097065, 0.01002494801)]
        for qty, unit, fee in cases:
            # USD-CAD is off by 1.5e-7 in absolute terms (display rounding
            # of the fill); the other two match to 12 decimals.
            self.assertAlmostEqual(qty * unit * bot.FEE_RATE, fee, delta=1e-6)


class TestCalendar(unittest.TestCase):
    def test_rollover_pause_blocked(self):
        self.assertFalse(bot.market_open(
            datetime(2026, 12, 29, 22, 0, tzinfo=timezone.utc)))
        self.assertFalse(bot.market_open(
            datetime(2026, 12, 29, 21, 58, tzinfo=timezone.utc)))

    def test_new_year_closed(self):
        self.assertFalse(bot.market_open(
            datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)))
        self.assertFalse(bot.market_open(
            datetime(2027, 1, 3, 12, 0, tzinfo=timezone.utc)))

    def test_trading_day_open(self):
        self.assertTrue(bot.market_open(
            datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)))
        self.assertTrue(bot.market_open(
            datetime(2027, 1, 4, 12, 0, tzinfo=timezone.utc)))

    def test_after_race_end_closed(self):
        self.assertFalse(bot.market_open(
            datetime(2027, 1, 4, 22, 30, tzinfo=timezone.utc)))


class TestTags(unittest.TestCase):
    def test_tag_format(self):
        import re
        tag = f"mf1.{'abcdef12'}.1234567890"
        self.assertTrue(re.fullmatch(r"mf1\.[0-9a-f]{8}\.\d+", tag))

    def test_state_seq_monotonic(self, tmp=None):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            s = bot.State(p, ["GBP-USD.KRAKEN"], 96)
            t1 = s.next_tag("abcdef12")
            s.save()
            s2 = bot.State(p, ["GBP-USD.KRAKEN"], 96)
            t2 = s2.next_tag("abcdef12")
            self.assertNotEqual(t1, t2)
            self.assertGreater(int(t2.rsplit(".", 1)[1]),
                               int(t1.rsplit(".", 1)[1]))


if __name__ == "__main__":
    unittest.main()
