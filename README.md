# NEAR Portfolio Tracker — OpenClaw Skill

Multi-account NEAR balance and fungible token tracker with **USD valuation**, **portfolio analytics**, and **profit/loss tracking** via historical snapshots.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/)

---

## Features

- 👛 **Multi-account tracking**: track unlimited NEAR accounts in one run
- 🪙 **Fungible token support**: FT balances via `ft_balance_of` view calls
- 💵 **USD valuation**: live prices from CoinGecko (configurable per token)
- 📊 **Portfolio analytics**: allocation by account, NEAR vs tokens, concentration index
- 📈 **P&L tracking**: save timestamped snapshots, compute gain/loss over time
- 🔒 **Locked NEAR**: reports staking-locked balances separately
- 📱 **Telegram-formatted** output or structured JSON

---

## Installation

```bash
cd ~/projects/near-market/near-portfolio-tracker
python3 --version   # 3.8+ required (stdlib only)
cp config.example.json config.json
```

---

## Usage

### Track accounts (CLI)

```bash
python3 scripts/tracker.py --accounts alice.near bob.near
python3 scripts/tracker.py --accounts alice.near --json
```

### Track with config file

```bash
python3 scripts/tracker.py --config config.json
```

### Save snapshot for P&L tracking

```bash
python3 scripts/tracker.py --config config.json --save-snapshot
```

### Show P&L report

```bash
python3 scripts/tracker.py --pnl
python3 scripts/tracker.py --pnl --json
```

### Offline mode (no USD price fetch)

```bash
python3 scripts/tracker.py --accounts alice.near --no-usd
```

---

## Configuration

`config.json`:

```json
{
  "accounts": [
    "alice.near",
    "bob.near"
  ],
  "tokens": [
    {
      "contract": "token.v2.ref-finance.near",
      "symbol": "REF",
      "decimals": 18,
      "coingecko_id": "ref-finance"
    },
    {
      "contract": "meta-token.near",
      "symbol": "META",
      "decimals": 24,
      "coingecko_id": "meta-pool"
    }
  ]
}
```

| Key | Type | Description |
|-----|------|-------------|
| `accounts` | list | NEAR account IDs to track |
| `tokens[].contract` | string | FT contract account ID |
| `tokens[].symbol` | string | Display symbol |
| `tokens[].decimals` | int | Token decimal places |
| `tokens[].coingecko_id` | string | CoinGecko ID for USD price |

---

## API Reference

### `build_portfolio(config, rpc_url, fetch_usd) → PortfolioSnapshot`

Build a full portfolio snapshot. Fetches all balances and prices.

### `compute_analytics(snapshot) → dict`

Compute analytics from a snapshot:
- `account_allocation`: per-account USD % breakdown
- `near_allocation_pct` / `token_allocation_pct`
- `top_positions`: top 5 holdings by value
- `concentration_index`: HHI (0=diverse, 1=concentrated)

### `save_snapshot(snapshot, history_file) → None`

Append a snapshot to history for P&L tracking (keeps last 365 entries).

### `compute_pnl(history_file) → dict`

Compute P&L from history:
```json
{
  "pnl_usd": 200.00,
  "pnl_pct": 20.00,
  "period_days": 31,
  "start_value_usd": 1000.00,
  "end_value_usd": 1200.00
}
```

### `get_account_info(rpc_url, account_id) → dict`

Returns `near_balance`, `near_locked`, `storage_usage` or `error`.

### `get_ft_balance(rpc_url, token_contract, account_id) → str`

Returns raw balance string (smallest unit) via `ft_balance_of`.

---

## OpenClaw Schedule Integration

```json
{
  "cron": "0 8 * * *",
  "command": "python3 ~/projects/near-market/near-portfolio-tracker/scripts/tracker.py --config ~/projects/near-market/near-portfolio-tracker/config.json --save-snapshot --json"
}
```

---

## Testing

```bash
pip install pytest
cd ~/projects/near-market/near-portfolio-tracker
pytest tests/ -v
```

---

## License

[MIT](LICENSE) © 2025 bigguybobby
