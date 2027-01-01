import unittest
from unittest.mock import patch

import bot


class IndicatorTests(unittest.TestCase):
    def test_sma_uses_last_n_values(self):
        self.assertEqual(bot.sma([1, 2, 3, 4, 5], 3), 4)

    def test_rsi_for_flat_series_is_100_under_current_implementation(self):
        # Current implementation treats a zero-loss series as RSI 100.
        self.assertEqual(bot.rsi([10] * 20, 14), 100.0)

    def test_signal_holds_when_history_is_too_short(self):
        self.assertEqual(bot.signal(list(range(bot.SLOW + 1))), "hold")


class PortfolioTests(unittest.TestCase):
    def make_state(self):
        state = bot.new_state(1000)
        state["start_usdt"] = 100.0
        state["cash"] = 80.0
        state["day_start_equity"] = 100.0
        state["day"] = "2027-01-01"
        state["positions"]["BTCUSDT"] = {
            "entry": 100.0,
            "qty": 0.2,
            "cost": 20.0,
            "time": "2027-01-01 00:00:00",
        }
        return state

    def test_equity_includes_cash_and_marked_positions(self):
        state = self.make_state()
        self.assertAlmostEqual(bot.equity(state, {"BTCUSDT": 110.0}), 102.0)

    def test_stop_loss_closes_position_and_records_trade(self):
        state = self.make_state()
        with patch.object(bot, "signal", return_value="hold"):
            bot.step(state, "2027-01-01 01:00:00", {"BTCUSDT": [90.0] * 30})
        self.assertNotIn("BTCUSDT", state["positions"])
        self.assertEqual(state["trades"][-1]["side"], "SELL")
        self.assertEqual(state["trades"][-1]["note"], "stop-loss")

    def test_daily_loss_halt_prevents_new_entries(self):
        state = bot.new_state(1000)
        state["start_usdt"] = 100.0
        state["cash"] = 94.0
        state["day_start_equity"] = 100.0
        state["day"] = "2027-01-01"
        with patch.object(bot, "signal", return_value="buy"):
            bot.step(state, "2027-01-01 01:00:00", {"BTCUSDT": [100.0] * 30})
        self.assertTrue(state["halted"])
        self.assertEqual(state["halt_reason"], "daily")
        self.assertEqual(state["positions"], {})


if __name__ == "__main__":
    unittest.main()
