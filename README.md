# Paper-Bots

A small Python paper-trading simulator for experimenting with rule-based cryptocurrency strategies using a virtual portfolio denominated in Nigerian naira.

> **Simulation only.** Paper-Bots does not place real orders, connect to exchange accounts, request API keys, or move money. Its historical and simulated results are not evidence of future performance and are not investment advice.

## What it does

- Starts a virtual portfolio with a configurable NGN balance (default: ₦100,000).
- Retrieves public market-price history from Binance, with CoinGecko and Yahoo Finance fallbacks.
- Keeps the full recent candle history needed by indicators while checking that the newest completed candle is fresh.
- Converts the starting balance using a public USDT/NGN quote, with a configurable fallback rate.
- Tests a simple moving-average crossover strategy with an RSI filter.
- Evaluates each signal using completed prior-candle data, then simulates execution at the next available candle close to avoid same-candle look-ahead in backtests.
- Simulates entries and exits with configurable position sizing, trading fees, stop-loss, take-profit, daily-loss halt, and portfolio kill-switch rules.
- Saves portfolio state and trade history outside the repository, under `~/.paper-bots/` by default.
- Builds a standalone HTML report at `~/.paper-bots/dashboard.html` by default.
- Refuses to trade when fewer than three monitored markets have valid recent price history.

The strategy and risk settings are deliberately simple examples for learning and experimentation. They are not a recommendation to trade.

## Requirements

- Python 3.9 or later
- Internet connection for the live-price paper-trading mode
- No third-party Python packages are required by the current implementation

## Run it

Clone the repository and enter its directory:

```bash
git clone https://github.com/nelsonfimin-code/Paper-Bots.git
cd Paper-Bots
```

Run a single paper-trading cycle using public market data:

```bash
python3 bot.py live
```

Run the offline simulated backtest (generated data, no internet required):

```bash
python3 bot.py backtest
```

Run a historical backtest on recent, closed hourly candles (Binance first, then public fallbacks):

```bash
python3 bot.py historical
```

Run read-only diagnostics for storage, market data, and existing portfolio state:

```bash
python3 bot.py doctor
```

The diagnostic does not trade or change the portfolio. It exits with a non-zero status when the paper cycle is blocked.

The historical mode aligns timestamps across the available markets and skips the run if fewer than three markets or too few common candles are available. It tries Binance first, then Yahoo Finance and CoinGecko public hourly data (no API key). Yahoo/CoinGecko fallback history is limited to roughly five days, and the result is still a limited sample—not proof of a durable trading edge. It writes its report to the same local dashboard path.

Rebuild the HTML report from the saved state:

```bash
python3 bot.py report
```

Open the report with `open ~/.paper-bots/dashboard.html` on macOS (or open that file in your browser).

The `live` command means that it uses current public market prices to simulate decisions. It does **not** mean live exchange trading. To run repeated cycles, schedule the command yourself (for example, with cron) and review the output and saved state.

## Configuration

The main settings are near the top of `bot.py`. Runtime files are stored in `~/.paper-bots/` by default; set the `PAPER_BOTS_DATA_DIR` environment variable before running the program to use a different folder.

| Setting | Purpose |
| --- | --- |
| `START_NGN` | Starting virtual balance |
| `NGN_PER_USDT` | Fallback conversion rate if the public quote is unavailable |
| `COINS` | Symbols monitored by the strategy |
| `CANDLE_INTERVAL` | Market-data interval |
| `FAST`, `SLOW` | Moving-average windows |
| `RSI_LEN` | RSI lookback |
| `MAX_PER_TRADE_PCT` | Maximum virtual portfolio allocation per position |
| `MAX_OPEN_POSITIONS` | Maximum simultaneous positions |
| `STOP_LOSS_PCT`, `TAKE_PROFIT_PCT` | Simulated exit thresholds |
| `DAILY_LOSS_HALT_PCT` | Daily loss threshold that pauses new entries |
| `KILL_SWITCH_PCT` | Portfolio drawdown threshold that stops the simulation |
| `FEE_PCT` | Simulated fee per transaction |

Review the code and data-provider terms before relying on any output. Public endpoints can change, become unavailable, rate-limit requests, or return data with different sampling characteristics.

## Data and limitations

- Market data is fetched from public endpoints; no API credentials are configured.
- `backtest` uses generated/simulated price inputs; it is a code-path demonstration, not a statistically meaningful strategy evaluation. `historical` uses up to 1,000 recent closed hourly Binance candles when available; fallback providers currently supply roughly five days. Either way, the sample is limited and does not include realistic slippage, liquidity, or all execution constraints.
- The current strategy is intentionally basic and does not model slippage, order-book depth, taxes, exchange outages, or all execution constraints.
- The dashboard reflects the locally saved simulation state. Results may differ between runs and data-provider responses.
- Live mode requires usable price history for at least three monitored markets. If fewer are available, it safely skips that cycle.
- Market candles used for live decisions must be closed. The latest completed candle must be no more than two hours old; older candles within the lookback are retained for indicators. Unfinished or stale latest candles are ignored.
- If an open position has no fresh market price, the whole live cycle is skipped; the bot will not value that position at its old entry price and continue trading.
- If the NGN/USDT quote cannot be fetched, the program warns that it is using the fallback conversion rate; displayed naira values may then be inaccurate.
- If the saved state is damaged or incomplete, the program stops and asks for the state file to be reviewed rather than silently creating a fresh portfolio.
- Do not interpret the sample state or dashboard as independently audited performance.

## Project status

This is an independent experimental project. The code, documentation, test coverage, and reporting are still evolving. Contributions that improve correctness, reproducibility, documentation, accessibility, and safety are welcome.

## Contributing

Before opening a pull request:

1. Explain the problem or proposed change.
2. Keep changes focused and include reproducible steps.
3. Add tests for strategy, accounting, and risk-control behaviour where practical.
4. Do not include API keys, personal data, or private trading information in commits.
5. Clearly label simulation assumptions and limitations.

Issues and pull requests are welcome. Please do not submit real credentials or financial account details.

## Security

This project is not designed to store exchange credentials and currently does not require them. If you find a security issue, avoid publishing secrets or exploit details in a public issue; contact the maintainer through GitHub.

## Maintainer

Created and maintained by [nelsonfimin-code](https://github.com/nelsonfimin-code).
