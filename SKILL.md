# near-portfolio-tracker

## Description
Track NEAR balances and fungible token holdings across multiple accounts via NEAR RPC.

## Commands
- `tracker.py --accounts acc1.near acc2.near` — Track accounts
- `tracker.py --accounts acc.near --tokens wrap.near usdt.tether-token.near` — Include FT balances
- `tracker.py --config config.json --json` — Full portfolio as JSON

## Output
Telegram-formatted markdown summary or JSON for programmatic use.
