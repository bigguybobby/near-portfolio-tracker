#!/usr/bin/env python3
"""
NEAR Portfolio Tracker — OpenClaw Skill.

Multi-account NEAR balance and fungible token tracker with:
  - Portfolio analytics (USD valuation via CoinGecko)
  - Historical snapshots for profit/loss calculation
  - Diversification and concentration analysis
  - Human-readable and JSON output modes
"""

import argparse
import base64
import json
import logging
import sys
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("near-portfolio-tracker")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_RPC = "https://rpc.mainnet.near.org"
DEFAULT_HISTORY_FILE = "portfolio_history.json"
NEAR_DECIMALS = 24
COINGECKO_PRICE_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    "?ids={ids}&vs_currencies=usd"
)

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class TokenBalance:
    """Represents a single token balance for one account."""

    contract: str
    symbol: str
    raw_amount: str
    decimals: int
    amount: float
    price_usd: Optional[float] = None
    value_usd: Optional[float] = None


@dataclass
class AccountSnapshot:
    """Full snapshot of one NEAR account."""

    account_id: str
    near_balance: Optional[float]
    near_locked: Optional[float]
    near_value_usd: Optional[float]
    tokens: list[TokenBalance] = field(default_factory=list)
    total_value_usd: Optional[float] = None
    error: Optional[str] = None


@dataclass
class PortfolioSnapshot:
    """Aggregated portfolio across all tracked accounts."""

    timestamp: str
    accounts: list[AccountSnapshot] = field(default_factory=list)
    total_near: float = 0.0
    total_value_usd: Optional[float] = None
    near_price_usd: Optional[float] = None
    analytics: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# RPC helpers
# ---------------------------------------------------------------------------


def rpc_call(rpc_url: str, method: str, params: dict) -> dict:
    """
    Make a NEAR JSON-RPC call.

    Args:
        rpc_url: NEAR RPC endpoint URL.
        method:  RPC method name.
        params:  Method parameters.

    Returns:
        Parsed JSON response.

    Raises:
        RuntimeError: On HTTP error or invalid JSON.
    """
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": "1",
        "method": method,
        "params": params,
    }).encode()
    req = urllib.request.Request(
        rpc_url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "OpenClaw-NEAR-Portfolio/2.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"RPC HTTP error {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"RPC connection error: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON from RPC: {exc}") from exc


def get_account_info(rpc_url: str, account_id: str) -> dict:
    """
    Fetch NEAR account information (balance, locked amount, storage).

    Args:
        rpc_url:    NEAR RPC endpoint.
        account_id: NEAR account ID.

    Returns:
        Dict with ``near_balance``, ``near_locked``, or ``error``.
    """
    try:
        result = rpc_call(rpc_url, "query", {
            "request_type": "view_account",
            "finality": "final",
            "account_id": account_id,
        })
        if "result" in result:
            r = result["result"]
            amount_yocto = int(r.get("amount", 0))
            locked_yocto = int(r.get("locked", 0))
            return {
                "near_balance": amount_yocto / 10 ** NEAR_DECIMALS,
                "near_locked": locked_yocto / 10 ** NEAR_DECIMALS,
                "storage_usage": r.get("storage_usage", 0),
            }
        return {"error": result.get("error", {}).get("name", "RPC error")}
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Failed to fetch account %s: %s", account_id, exc)
        return {"error": str(exc)}


def get_ft_balance(rpc_url: str, token_contract: str, account_id: str) -> str:
    """
    Query fungible token balance via ft_balance_of view call.

    Args:
        rpc_url:        NEAR RPC endpoint.
        token_contract: FT contract account ID.
        account_id:     Account to query.

    Returns:
        Raw balance string (in token's smallest unit).
    """
    try:
        args_b64 = base64.b64encode(
            json.dumps({"account_id": account_id}).encode()
        ).decode()
        result = rpc_call(rpc_url, "query", {
            "request_type": "call_function",
            "finality": "final",
            "account_id": token_contract,
            "method_name": "ft_balance_of",
            "args_base64": args_b64,
        })
        if "result" in result and "result" in result["result"]:
            raw = bytes(result["result"]["result"]).decode()
            return json.loads(raw)
        return "0"
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("FT balance error %s/%s: %s", token_contract, account_id, exc)
        return "0"


# ---------------------------------------------------------------------------
# Price fetching
# ---------------------------------------------------------------------------


def fetch_prices(coingecko_ids: list[str]) -> dict[str, float]:
    """
    Fetch USD prices for multiple assets from CoinGecko.

    Args:
        coingecko_ids: List of CoinGecko asset IDs (e.g. ``["near", "ref-finance"]``).

    Returns:
        Dict mapping CoinGecko ID → price in USD. Missing assets map to 0.
    """
    if not coingecko_ids:
        return {}
    url = COINGECKO_PRICE_URL.format(ids=",".join(coingecko_ids))
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "OpenClaw-NEAR-Portfolio/2.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        return {k: v.get("usd", 0.0) for k, v in data.items()}
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Price fetch failed: %s", exc)
        return {}


# ---------------------------------------------------------------------------
# Portfolio tracking
# ---------------------------------------------------------------------------


def build_portfolio(
    config: dict,
    rpc_url: str,
    fetch_usd: bool = True,
) -> PortfolioSnapshot:
    """
    Build a full portfolio snapshot from config.

    Config format::

        {
          "accounts": ["alice.near", "bob.near"],
          "tokens": [
            {
              "contract": "token.v2.ref-finance.near",
              "symbol": "REF",
              "decimals": 18,
              "coingecko_id": "ref-finance"
            }
          ]
        }

    Args:
        config:    Portfolio configuration dict.
        rpc_url:   NEAR RPC endpoint.
        fetch_usd: Whether to fetch USD prices from CoinGecko.

    Returns:
        PortfolioSnapshot with all account data populated.
    """
    ts = datetime.now(timezone.utc).isoformat()
    snapshot = PortfolioSnapshot(timestamp=ts)

    # Collect CoinGecko IDs for batch price fetch
    cg_ids = ["near-protocol"]
    token_configs = config.get("tokens", [])
    for t in token_configs:
        cg_id = t.get("coingecko_id")
        if cg_id:
            cg_ids.append(cg_id)

    prices: dict[str, float] = {}
    if fetch_usd:
        prices = fetch_prices(cg_ids)
        logger.info("Prices fetched: %s", prices)

    near_price = prices.get("near-protocol", 0.0)
    snapshot.near_price_usd = near_price or None

    for acc_cfg in config.get("accounts", []):
        account_id = acc_cfg if isinstance(acc_cfg, str) else acc_cfg.get("account_id", "")
        info = get_account_info(rpc_url, account_id)

        acc_snap = AccountSnapshot(
            account_id=account_id,
            near_balance=info.get("near_balance"),
            near_locked=info.get("near_locked"),
            near_value_usd=(
                (info.get("near_balance", 0.0) or 0.0) * near_price
                if near_price else None
            ),
            error=info.get("error"),
        )

        if isinstance(info.get("near_balance"), float):
            snapshot.total_near += info["near_balance"]

        token_total_usd = 0.0
        for tok in token_configs:
            contract = tok.get("contract", "")
            decimals = tok.get("decimals", 24)
            symbol = tok.get("symbol", contract[:8])
            cg_id = tok.get("coingecko_id")
            price_usd = prices.get(cg_id, 0.0) if cg_id else 0.0

            raw = get_ft_balance(rpc_url, contract, account_id)
            try:
                amount = int(raw) / 10 ** decimals
            except (ValueError, TypeError):
                amount = 0.0

            value_usd = amount * price_usd if price_usd else None
            if value_usd:
                token_total_usd += value_usd

            acc_snap.tokens.append(TokenBalance(
                contract=contract,
                symbol=symbol,
                raw_amount=str(raw),
                decimals=decimals,
                amount=amount,
                price_usd=price_usd or None,
                value_usd=value_usd,
            ))

        near_usd = acc_snap.near_value_usd or 0.0
        acc_snap.total_value_usd = (near_usd + token_total_usd) if near_price else None
        snapshot.accounts.append(acc_snap)

    # Aggregate totals
    total_usd = sum(
        a.total_value_usd for a in snapshot.accounts if a.total_value_usd is not None
    )
    snapshot.total_value_usd = total_usd if near_price else None

    # Analytics
    snapshot.analytics = compute_analytics(snapshot)
    return snapshot


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


def compute_analytics(snapshot: PortfolioSnapshot) -> dict[str, Any]:
    """
    Compute portfolio analytics from a snapshot.

    Includes:
      - USD value distribution per account
      - NEAR vs token allocation percentages
      - Largest positions (concentration)

    Args:
        snapshot: A completed PortfolioSnapshot.

    Returns:
        Dict with analytics fields.
    """
    total_usd = snapshot.total_value_usd or 0.0
    analytics: dict[str, Any] = {
        "account_count": len(snapshot.accounts),
        "total_near": snapshot.total_near,
        "near_price_usd": snapshot.near_price_usd,
        "total_value_usd": total_usd,
    }

    if total_usd > 0:
        # Per-account allocation
        analytics["account_allocation"] = [
            {
                "account_id": a.account_id,
                "value_usd": a.total_value_usd,
                "pct": round((a.total_value_usd or 0.0) / total_usd * 100, 2),
            }
            for a in snapshot.accounts
        ]

        # NEAR vs tokens
        near_total_usd = sum(
            (a.near_value_usd or 0.0) for a in snapshot.accounts
        )
        token_total_usd = total_usd - near_total_usd
        analytics["near_allocation_pct"] = round(near_total_usd / total_usd * 100, 2)
        analytics["token_allocation_pct"] = round(token_total_usd / total_usd * 100, 2)

        # Top positions
        positions = []
        for acc in snapshot.accounts:
            if acc.near_value_usd:
                positions.append(("NEAR", acc.near_value_usd))
            for tok in acc.tokens:
                if tok.value_usd:
                    positions.append((tok.symbol, tok.value_usd))
        positions.sort(key=lambda x: x[1], reverse=True)
        analytics["top_positions"] = [
            {"asset": sym, "value_usd": val, "pct": round(val / total_usd * 100, 2)}
            for sym, val in positions[:5]
        ]

        # Herfindahl-Hirschman concentration index (0=diverse, 1=concentrated)
        if len(positions) > 1:
            hhi = sum((v / total_usd) ** 2 for _, v in positions)
            analytics["concentration_index"] = round(hhi, 4)
            analytics["concentration_label"] = (
                "high" if hhi > 0.5 else "medium" if hhi > 0.25 else "low"
            )

    return analytics


# ---------------------------------------------------------------------------
# Profit/Loss tracking
# ---------------------------------------------------------------------------


def save_snapshot(snapshot: PortfolioSnapshot, history_file: str) -> None:
    """
    Append portfolio snapshot to history file for P&L tracking.

    Args:
        snapshot:     PortfolioSnapshot to save.
        history_file: Path to JSON history file.
    """
    path = Path(history_file)
    history: list[dict] = []
    if path.exists():
        try:
            history = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            history = []

    history.append({
        "timestamp": snapshot.timestamp,
        "total_near": snapshot.total_near,
        "total_value_usd": snapshot.total_value_usd,
        "near_price_usd": snapshot.near_price_usd,
        "account_count": len(snapshot.accounts),
    })

    # Keep last 365 entries
    history = history[-365:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("Snapshot saved to %s (%d entries)", history_file, len(history))


def compute_pnl(history_file: str) -> dict[str, Any]:
    """
    Compute profit/loss metrics from historical snapshots.

    Compares the most recent snapshot to the oldest available.

    Args:
        history_file: Path to JSON history file.

    Returns:
        Dict with ``pnl_usd``, ``pnl_pct``, ``period_days``, ``from``, ``to``.
    """
    path = Path(history_file)
    if not path.exists():
        return {"error": "No history file found. Run --save-snapshot first."}
    try:
        history = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return {"error": str(exc)}

    history = [h for h in history if h.get("total_value_usd") is not None]
    if len(history) < 2:
        return {"error": "Need at least 2 USD-valued snapshots for P&L calculation."}

    first = history[0]
    last = history[-1]

    start_val = first["total_value_usd"]
    end_val = last["total_value_usd"]
    pnl_usd = end_val - start_val
    pnl_pct = (pnl_usd / start_val * 100) if start_val else 0.0

    # Calculate period
    try:
        dt_first = datetime.fromisoformat(first["timestamp"].rstrip("Z"))
        dt_last = datetime.fromisoformat(last["timestamp"].rstrip("Z"))
        days = (dt_last - dt_first).days
    except (ValueError, KeyError):
        days = None

    return {
        "from_timestamp": first["timestamp"],
        "to_timestamp": last["timestamp"],
        "period_days": days,
        "start_value_usd": round(start_val, 2),
        "end_value_usd": round(end_val, 2),
        "pnl_usd": round(pnl_usd, 2),
        "pnl_pct": round(pnl_pct, 2),
        "snapshots_count": len(history),
        "near_price_change": {
            "from": first.get("near_price_usd"),
            "to": last.get("near_price_usd"),
        },
    }


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------


def format_display(snapshot: PortfolioSnapshot) -> str:
    """Format portfolio snapshot as Telegram-friendly markdown."""
    lines = ["📊 *NEAR Portfolio Summary*", ""]
    for acc in snapshot.accounts:
        if acc.error:
            lines.append(f"❌ `{acc.account_id}`: {acc.error}")
            continue

        bal_str = f"{acc.near_balance:.4f} Ⓝ" if acc.near_balance is not None else "?"
        usd_str = f" (${acc.near_value_usd:.2f})" if acc.near_value_usd else ""
        lines.append(f"👤 `{acc.account_id}`")
        lines.append(f"   NEAR: {bal_str}{usd_str}")

        if acc.near_locked and acc.near_locked > 0:
            lines.append(f"   Locked: {acc.near_locked:.4f} Ⓝ")

        for tok in acc.tokens:
            tok_str = f"{tok.amount:.4f} {tok.symbol}"
            tok_usd = f" (${tok.value_usd:.2f})" if tok.value_usd else ""
            lines.append(f"   {tok_str}{tok_usd}")

        if acc.total_value_usd is not None:
            lines.append(f"   *Account total: ${acc.total_value_usd:.2f}*")
        lines.append("")

    lines.append(f"💰 Total NEAR: {snapshot.total_near:.4f} Ⓝ")
    if snapshot.total_value_usd is not None:
        lines.append(f"💵 Total Value: ${snapshot.total_value_usd:.2f}")
    if snapshot.near_price_usd:
        lines.append(f"📈 NEAR Price: ${snapshot.near_price_usd:.4f}")

    an = snapshot.analytics
    if an.get("concentration_label"):
        lines.append(f"🎯 Concentration: {an['concentration_label']} (HHI: {an.get('concentration_index', '?')})")

    return "\n".join(lines)


def format_pnl(pnl: dict) -> str:
    """Format P&L data as human-readable text."""
    if "error" in pnl:
        return f"❌ P&L Error: {pnl['error']}"

    sign = "📈" if pnl["pnl_usd"] >= 0 else "📉"
    lines = [
        "📊 *Portfolio P&L Report*",
        f"Period: {pnl.get('period_days', '?')} days",
        f"From: {pnl['from_timestamp'][:10]}",
        f"To:   {pnl['to_timestamp'][:10]}",
        "",
        f"Start Value: ${pnl['start_value_usd']:.2f}",
        f"End Value:   ${pnl['end_value_usd']:.2f}",
        f"{sign} P&L: ${pnl['pnl_usd']:+.2f} ({pnl['pnl_pct']:+.2f}%)",
    ]
    np = pnl.get("near_price_change", {})
    if np.get("from") and np.get("to"):
        lines.append(f"NEAR Price: ${np['from']:.4f} → ${np['to']:.4f}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point for NEAR portfolio tracker skill."""
    parser = argparse.ArgumentParser(
        description="NEAR Portfolio Tracker with analytics and P&L tracking",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Track accounts with JSON output
  python3 tracker.py --accounts alice.near bob.near --json

  # Load config (recommended for multi-account setups)
  python3 tracker.py --config config.json

  # Save snapshot for P&L tracking
  python3 tracker.py --config config.json --save-snapshot

  # Show P&L from history
  python3 tracker.py --pnl

  # Disable USD price fetch (offline mode)
  python3 tracker.py --accounts alice.near --no-usd
""",
    )
    parser.add_argument("--config", "-c", default="config.json")
    parser.add_argument("--accounts", "-a", nargs="+", help="Account IDs to track")
    parser.add_argument("--tokens", "-t", nargs="*", default=[], help="FT contract IDs")
    parser.add_argument("--rpc", default=DEFAULT_RPC, help="NEAR RPC endpoint")
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument("--save-snapshot", action="store_true", help="Save snapshot to history")
    parser.add_argument("--history-file", default=DEFAULT_HISTORY_FILE)
    parser.add_argument("--pnl", action="store_true", help="Show P&L from history")
    parser.add_argument("--no-usd", action="store_true", help="Skip USD price fetch")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # P&L only mode
    if args.pnl:
        pnl = compute_pnl(args.history_file)
        if args.json:
            print(json.dumps(pnl, indent=2))
        else:
            print(format_pnl(pnl))
        return

    # Load config
    config: dict = {}
    config_path = Path(args.config)
    if config_path.exists():
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            logger.error("Config parse error: %s", exc)
            sys.exit(1)

    if args.accounts:
        config["accounts"] = args.accounts
    if args.tokens:
        config["tokens"] = [{"contract": t, "symbol": t[:6], "decimals": 24} for t in args.tokens]

    if not config.get("accounts"):
        print("Error: No accounts specified. Use --accounts or config file.", file=sys.stderr)
        sys.exit(1)

    snapshot = build_portfolio(config, args.rpc, fetch_usd=not args.no_usd)

    if args.save_snapshot:
        save_snapshot(snapshot, args.history_file)
        logger.warning("Snapshot saved to %s", args.history_file)

    if args.json:
        # Convert dataclasses to dicts for JSON serialisation
        def _serial(obj):
            if hasattr(obj, "__dataclass_fields__"):
                return asdict(obj)
            raise TypeError(f"Not serialisable: {type(obj)}")
        print(json.dumps(asdict(snapshot), indent=2))
    else:
        print(format_display(snapshot))


if __name__ == "__main__":
    main()
