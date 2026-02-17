#!/usr/bin/env python3
"""NEAR portfolio tracker — multi-account balance + FT tokens via RPC."""

import argparse
import json
import sys
import urllib.request

DEFAULT_RPC = "https://rpc.mainnet.near.org"

def rpc_call(rpc_url, method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": "1", "method": method, "params": params}).encode()
    req = urllib.request.Request(rpc_url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())

def get_account_balance(rpc_url, account_id):
    """Get native NEAR balance for an account."""
    try:
        result = rpc_call(rpc_url, "query", {"request_type": "view_account", "finality": "final", "account_id": account_id})
        if "result" in result:
            amount_yocto = int(result["result"]["amount"])
            return amount_yocto / 1e24
        return None
    except Exception as e:
        return {"error": str(e)}

def get_ft_balance(rpc_url, token_contract, account_id):
    """Get FT balance for an account on a specific token contract."""
    try:
        import base64
        args = base64.b64encode(json.dumps({"account_id": account_id}).encode()).decode()
        result = rpc_call(rpc_url, "query", {
            "request_type": "call_function", "finality": "final",
            "account_id": token_contract, "method_name": "ft_balance_of", "args_base64": args
        })
        if "result" in result and "result" in result["result"]:
            raw = bytes(result["result"]["result"]).decode()
            return json.loads(raw)
        return "0"
    except Exception as e:
        return {"error": str(e)}

def track_portfolio(config, rpc_url):
    """Track full portfolio across accounts and tokens."""
    portfolio = {"accounts": [], "total_near": 0}
    for acc in config.get("accounts", []):
        account_id = acc if isinstance(acc, str) else acc.get("account_id", acc)
        entry = {"account_id": account_id, "near_balance": None, "tokens": {}}

        balance = get_account_balance(rpc_url, account_id)
        entry["near_balance"] = balance
        if isinstance(balance, (int, float)):
            portfolio["total_near"] += balance

        for token in config.get("tokens", []):
            contract = token if isinstance(token, str) else token.get("contract")
            ft_bal = get_ft_balance(rpc_url, contract, account_id)
            entry["tokens"][contract] = ft_bal

        portfolio["accounts"].append(entry)
    return portfolio

def format_display(portfolio):
    """Human-readable output."""
    lines = ["📊 *NEAR Portfolio Summary*", ""]
    for acc in portfolio["accounts"]:
        bal = acc["near_balance"]
        bal_str = f"{bal:.4f} Ⓝ" if isinstance(bal, (int, float)) else str(bal)
        lines.append(f"👤 `{acc['account_id']}`")
        lines.append(f"   NEAR: {bal_str}")
        for token, amount in acc.get("tokens", {}).items():
            lines.append(f"   {token}: {amount}")
        lines.append("")
    lines.append(f"💰 Total NEAR: {portfolio['total_near']:.4f} Ⓝ")
    return "\n".join(lines)

def main():
    parser = argparse.ArgumentParser(description="NEAR portfolio tracker for OpenClaw")
    parser.add_argument("--config", "-c", default="config.json", help="Config file path")
    parser.add_argument("--accounts", "-a", nargs="+", help="Account IDs to track")
    parser.add_argument("--tokens", "-t", nargs="*", default=[], help="FT contract IDs to check")
    parser.add_argument("--rpc", default=DEFAULT_RPC, help="NEAR RPC endpoint")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    from pathlib import Path
    config = {}
    if Path(args.config).exists():
        config = json.loads(Path(args.config).read_text())
    if args.accounts:
        config["accounts"] = args.accounts
    if args.tokens:
        config["tokens"] = args.tokens

    if not config.get("accounts"):
        print("Error: No accounts specified. Use --accounts or config file.", file=sys.stderr)
        sys.exit(1)

    portfolio = track_portfolio(config, args.rpc)
    if args.json:
        print(json.dumps(portfolio, indent=2))
    else:
        print(format_display(portfolio))

if __name__ == "__main__":
    main()
