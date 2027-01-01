import unittest
import json
from unittest.mock import patch

import bot


class IndicatorTests(unittest.TestCase):
    def test_sma_uses_last_n_values(self):
        self.assertEqual(bot.sma([1, 2, 3, 4, 5], 3), 4)

    def test_rsi_for_flat_series_is_neutral(self):
        self.assertEqual(bot.rsi([10] * 20, 14), 50.0)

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



    def test_kill_switch_closes_open_positions(self):
        state = self.make_state()
        state["cash"] = 60.0
        state["start_usdt"] = 100.0
        with patch.object(bot, "signal", return_value="hold"):
            bot.step(state, "2027-01-01 01:00:00", {"BTCUSDT": [100.0] * 30})
        self.assertTrue(state["halted"])
        self.assertEqual(state["halt_reason"], "kill_switch")
        self.assertEqual(state["positions"], {})
        self.assertEqual(state["trades"][-1]["note"], "kill-switch")

    def test_daily_halt_resets_on_next_utc_day(self):
        state = bot.new_state(1000)
        state["start_usdt"] = 100.0
        state["cash"] = 100.0
        state["day"] = "2027-01-01"
        state["day_start_equity"] = 100.0
        state["halted"] = True
        state["halt_reason"] = "daily"
        with patch.object(bot, "signal", return_value="hold"):
            bot.step(state, "2027-01-02 00:00:00", {"BTCUSDT": [100.0] * 30})
        self.assertFalse(state["halted"])
        self.assertEqual(state["halt_reason"], "")

    def test_entry_respects_position_cap_and_fee(self):
        state = bot.new_state(1000)
        state["start_usdt"] = 100.0
        state["cash"] = 100.0
        with patch.object(bot, "signal", return_value="buy"):
            bot.step(state, "2027-01-01 01:00:00", {"BTCUSDT": [100.0] * 30})
        position = state["positions"]["BTCUSDT"]
        self.assertAlmostEqual(position["cost"], 20.0)
        self.assertAlmostEqual(position["qty"] * 100.0, 19.98)
        self.assertAlmostEqual(state["cash"], 80.0)



    def test_step_refuses_to_value_an_open_position_without_price(self):
        state = bot.new_state(1000)
        state["positions"]["BTCUSDT"] = {
            "entry": 100.0, "qty": 0.2, "cost": 20.0, "time": "2027-01-01 00:00:00"
        }
        with self.assertRaisesRegex(ValueError, "missing current prices for open positions"):
            bot.step(state, "2027-01-01 01:00:00", {"ETHUSDT": [100.0] * 30})

    def test_live_run_skips_if_an_open_position_has_no_fresh_price(self):
        state = bot.new_state(1500.0)
        state["positions"]["BTCUSDT"] = {
            "entry": 100.0, "qty": 0.2, "cost": 20.0, "time": "2027-01-01 00:00:00"
        }
        with patch.object(bot, "fetch_ngn_rate", return_value=1500.0), \
             patch.object(bot, "load_state", return_value=state), \
             patch.object(bot, "fetch_closes", side_effect=[None, [100.0] * 30, [100.0] * 30, [100.0] * 30, [100.0] * 30]), \
             patch.object(bot, "step") as step:
            bot.run_live()
        step.assert_not_called()


    def test_step_uses_previous_candle_for_signal_and_current_close_for_execution(self):
        state = bot.new_state(1000)
        state["start_usdt"] = 100.0
        state["cash"] = 100.0
        closes = [100.0] * 30
        with patch.object(bot, "signal", return_value="buy") as signal:
            bot.step(state, "2027-01-01 01:00:00", {"BTCUSDT": closes})
        signal.assert_called_once_with(closes[:-1])
        self.assertEqual(state["positions"]["BTCUSDT"]["entry"], closes[-1])


class ReliabilityTests(unittest.TestCase):


    def test_load_state_rejects_invalid_numeric_fields(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            state = bot.new_state(1500.0)
            state["cash"] = "not-a-number"
            path.write_text(json.dumps(state), encoding="utf-8")
            with patch.object(bot, "STATE_FILE", str(path)):
                with self.assertRaisesRegex(RuntimeError, "state file is invalid"):
                    bot.load_state(1500.0)





    def test_doctor_reports_ready_without_placing_trades(self):
        import tempfile
        state = bot.new_state(1500.0)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(bot, "fetch_closes", return_value=[100.0] * 40), \
             patch.object(bot, "fetch_ngn_rate", return_value=1500.0), \
             patch.object(bot, "load_state", return_value=state), \
             patch.object(bot, "DATA_DIR", tmp), \
             patch("builtins.print"):
            self.assertTrue(bot.run_doctor())

    def test_historical_backtest_runs_on_aligned_fixture_data(self):
        candles = {index * 3_600_000: 100.0 + index for index in range(60)}
        with patch.object(bot, "fetch_historical_candles", return_value=candles), \
             patch.object(bot, "fetch_ngn_rate", return_value=1500.0), \
             patch.object(bot, "make_dashboard") as dashboard:
            state = bot.run_historical_backtest(limit=60)
        self.assertIsNotNone(state)
        self.assertGreater(len(state["equity_history"]), 0)
        dashboard.assert_called_once()

    def test_historical_candles_keep_only_closed_positive_prices(self):
        now_ms = 10_000_000
        closed = [0, "0", "0", "0", "100", "0", now_ms - 1]
        forming = [0, "0", "0", "0", "200", "0", now_ms + 3_600_000]
        invalid = [0, "0", "0", "0", "0", "0", now_ms - 2]
        with patch.object(bot.time, "time", return_value=now_ms / 1000), \
             patch.object(bot, "http_json", return_value=[closed, forming, invalid]):
            self.assertEqual(bot.fetch_historical_candles("BTCUSDT"), {now_ms - 1: 100.0})

    def test_align_historical_data_uses_only_common_timestamps(self):
        data = {
            "BTCUSDT": {1: 10.0, 2: 11.0, 3: 12.0},
            "ETHUSDT": {2: 20.0, 3: 21.0, 4: 22.0},
        }
        timestamps, aligned = bot.align_historical_data(data)
        self.assertEqual(timestamps, [2, 3])
        self.assertEqual(aligned, {"BTCUSDT": [11.0, 12.0], "ETHUSDT": [20.0, 21.0]})

    def test_fetch_closes_keeps_history_but_checks_latest_candle_freshness(self):
        now_ms = 10_000_000
        candles = []
        for index in range(40):
            close_time = now_ms - (39 - index) * 3_600_000
            candles.append([0, "0", "0", "0", str(100 + index), "0", close_time])
        with patch.object(bot.time, "time", return_value=now_ms / 1000):
            with patch.object(bot, "http_json", return_value=candles):
                closes = bot.fetch_closes("BTCUSDT")
        self.assertEqual(len(closes), 40)
        self.assertEqual(closes[-1], 139.0)

    def test_yahoo_fallback_parses_only_closed_hourly_candles(self):
        now = 10_000_000
        payload = {"chart": {"result": [{
            "timestamp": [now - 7200, now - 1800],
            "indicators": {"quote": [{"close": [100.0, 200.0]}]}
        }]}}
        with patch.object(bot.time, "time", return_value=now):
            with patch.object(bot, "http_json", return_value=payload):
                candles = bot.fetch_yahoo_candles("BTCUSDT")
        self.assertEqual(candles, {(now - 3600) * 1000: 100.0})

    def test_fetch_closes_ignores_unclosed_binance_candle(self):
        now_ms = 10_000_000
        closed = [0, "0", "0", "0", "100", "0", now_ms - 1]
        forming = [0, "0", "0", "0", "999", "0", now_ms + 3_600_000]
        with patch.object(bot.time, "time", return_value=now_ms / 1000), \
             patch.object(bot, "http_json", return_value=[closed, forming]):
            self.assertEqual(bot.fetch_closes("BTCUSDT"), [100.0])

    def test_fetch_closes_rejects_stale_binance_and_coingecko_prices(self):
        now_ms = 10_000_000
        stale_candle = [0, "0", "0", "0", "100", "0", now_ms - 3 * 3_600_000]
        stale_chart = {"prices": [[now_ms - 3 * 3_600_000, 100.0]]}
        with patch.object(bot.time, "time", return_value=now_ms / 1000), \
             patch.object(bot, "http_json", side_effect=[[stale_candle], stale_chart, {"chart": {"result": []}}]):
            self.assertIsNone(bot.fetch_closes("BTCUSDT"))

    def test_fx_fallback_is_visible_when_provider_fails(self):
        with patch.object(bot, "http_json", side_effect=OSError("offline")):
            with patch("builtins.print") as output:
                rate = bot.fetch_ngn_rate()
        self.assertEqual(rate, bot.NGN_PER_USDT)
        self.assertIn("WARNING", output.call_args.args[0])

    def test_new_state_rejects_invalid_exchange_rates(self):
        for rate in (0, -1, float("nan"), float("inf")):
            with self.subTest(rate=rate):
                with self.assertRaisesRegex(ValueError, "exchange rate must be finite and positive"):
                    bot.new_state(rate)

    def test_valid_closes_rejects_non_positive_and_non_finite_prices(self):
        self.assertFalse(bot.valid_closes([100.0, 0.0, 101.0]))
        self.assertFalse(bot.valid_closes([100.0, float("nan"), 101.0]))
        self.assertTrue(bot.valid_closes([100.0, 101.0, 102.0]))

    def test_live_run_refuses_to_trade_with_too_few_markets(self):
        with patch.object(bot, "fetch_ngn_rate", return_value=1500.0), \
             patch.object(bot, "fetch_closes", side_effect=[[100.0] * 30, None, None, None, None]), \
             patch.object(bot, "step") as step, \
             patch.object(bot, "STATE_FILE", "unused-state.json"), \
             patch.object(bot, "DASHBOARD_FILE", "unused-dashboard.html"):
            bot.run_live()
        step.assert_not_called()

    def test_corrupt_state_fails_closed_with_clear_error(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{broken", encoding="utf-8")
            with patch.object(bot, "STATE_FILE", str(path)):
                with self.assertRaisesRegex(RuntimeError, "state file is invalid"):
                    bot.load_state(1500.0)


    def test_dashboard_creates_directory_when_reporting_first_run(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reports" / "dashboard.html"
            with patch.object(bot, "DASHBOARD_FILE", str(path)):
                bot.make_dashboard(bot.new_state(1500.0), "test")
            self.assertTrue(path.exists())

    def test_save_state_creates_directory_and_writes_json(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "state.json"
            with patch.object(bot, "STATE_FILE", str(path)):
                state = bot.new_state(1500.0)
                bot.save_state(state)
                self.assertTrue(path.exists())
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["cash"], state["cash"])


if __name__ == "__main__":
    unittest.main()
