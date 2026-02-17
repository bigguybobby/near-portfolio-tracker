"""Tests for NEAR portfolio tracker skill."""
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import tracker as tr  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def simple_config():
    return {
        "accounts": ["alice.near"],
        "tokens": [],
    }


@pytest.fixture
def multi_config():
    return {
        "accounts": ["alice.near", "bob.near"],
        "tokens": [
            {"contract": "token.ref.near", "symbol": "REF", "decimals": 18, "coingecko_id": "ref-finance"},
        ],
    }


@pytest.fixture
def sample_snapshot():
    acc = tr.AccountSnapshot(
        account_id="alice.near",
        near_balance=100.0,
        near_locked=0.0,
        near_value_usd=500.0,
    )
    return tr.PortfolioSnapshot(
        timestamp="2025-01-01T00:00:00Z",
        accounts=[acc],
        total_near=100.0,
        total_value_usd=500.0,
        near_price_usd=5.0,
    )


@pytest.fixture
def history_file(tmp_path):
    return str(tmp_path / "history.json")


# ---------------------------------------------------------------------------
# rpc_call
# ---------------------------------------------------------------------------

class TestRpcCall:
    @patch("urllib.request.urlopen")
    def test_successful_call(self, mock_open):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"result": "ok"}).encode()
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_open.return_value = mock_resp

        result = tr.rpc_call("https://rpc.mainnet.near.org", "query", {})
        assert result == {"result": "ok"}

    @patch("urllib.request.urlopen", side_effect=Exception("connection refused"))
    def test_raises_on_error(self, mock_open):
        with pytest.raises(Exception):
            tr.rpc_call("https://rpc.mainnet.near.org", "query", {})


# ---------------------------------------------------------------------------
# get_account_info
# ---------------------------------------------------------------------------

class TestGetAccountInfo:
    @patch("tracker.rpc_call")
    def test_successful_balance_fetch(self, mock_rpc):
        mock_rpc.return_value = {
            "result": {
                "amount": str(100 * 10**24),
                "locked": str(5 * 10**24),
                "storage_usage": 1000,
            }
        }
        info = tr.get_account_info("https://rpc.test", "alice.near")
        assert info["near_balance"] == pytest.approx(100.0)
        assert info["near_locked"] == pytest.approx(5.0)
        assert info["storage_usage"] == 1000

    @patch("tracker.rpc_call")
    def test_rpc_error_returns_error_dict(self, mock_rpc):
        mock_rpc.return_value = {"error": {"name": "UNKNOWN_ACCOUNT"}}
        info = tr.get_account_info("https://rpc.test", "ghost.near")
        assert "error" in info

    @patch("tracker.rpc_call", side_effect=RuntimeError("timeout"))
    def test_exception_returns_error_dict(self, mock_rpc):
        info = tr.get_account_info("https://rpc.test", "broken.near")
        assert "error" in info


# ---------------------------------------------------------------------------
# get_ft_balance
# ---------------------------------------------------------------------------

class TestGetFtBalance:
    @patch("tracker.rpc_call")
    def test_successful_ft_balance(self, mock_rpc):
        mock_rpc.return_value = {
            "result": {
                "result": list(b'"1000000000000000000"'),
            }
        }
        balance = tr.get_ft_balance("https://rpc.test", "token.ref.near", "alice.near")
        assert balance == "1000000000000000000"

    @patch("tracker.rpc_call", side_effect=Exception("fail"))
    def test_exception_returns_zero(self, mock_rpc):
        balance = tr.get_ft_balance("https://rpc.test", "bad.near", "alice.near")
        assert balance == "0"


# ---------------------------------------------------------------------------
# fetch_prices
# ---------------------------------------------------------------------------

class TestFetchPrices:
    @patch("urllib.request.urlopen")
    def test_fetches_near_price(self, mock_open):
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({
            "near-protocol": {"usd": 5.5}
        }).encode()
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_open.return_value = mock_resp

        prices = tr.fetch_prices(["near-protocol"])
        assert prices["near-protocol"] == pytest.approx(5.5)

    @patch("urllib.request.urlopen", side_effect=Exception("fail"))
    def test_returns_empty_on_error(self, mock_open):
        prices = tr.fetch_prices(["near-protocol"])
        assert prices == {}

    def test_empty_ids_returns_empty(self):
        prices = tr.fetch_prices([])
        assert prices == {}


# ---------------------------------------------------------------------------
# compute_analytics
# ---------------------------------------------------------------------------

class TestComputeAnalytics:
    def test_basic_analytics(self, sample_snapshot):
        analytics = tr.compute_analytics(sample_snapshot)
        assert analytics["account_count"] == 1
        assert analytics["total_near"] == 100.0
        assert analytics["total_value_usd"] == 500.0

    def test_allocation_percentages(self):
        accs = [
            tr.AccountSnapshot("a.near", 50.0, 0.0, 250.0, total_value_usd=250.0),
            tr.AccountSnapshot("b.near", 50.0, 0.0, 250.0, total_value_usd=250.0),
        ]
        snap = tr.PortfolioSnapshot(
            timestamp="2025-01-01T00:00:00Z",
            accounts=accs,
            total_near=100.0,
            total_value_usd=500.0,
            near_price_usd=5.0,
        )
        analytics = tr.compute_analytics(snap)
        alloc = analytics["account_allocation"]
        assert alloc[0]["pct"] == pytest.approx(50.0)
        assert alloc[1]["pct"] == pytest.approx(50.0)

    def test_no_usd_no_allocation(self, sample_snapshot):
        sample_snapshot.total_value_usd = None
        analytics = tr.compute_analytics(sample_snapshot)
        assert "account_allocation" not in analytics


# ---------------------------------------------------------------------------
# save_snapshot & compute_pnl
# ---------------------------------------------------------------------------

class TestPnLTracking:
    def test_save_and_load(self, sample_snapshot, history_file):
        tr.save_snapshot(sample_snapshot, history_file)
        history = json.loads(Path(history_file).read_text())
        assert len(history) == 1
        assert history[0]["total_value_usd"] == 500.0

    def test_pnl_requires_two_snapshots(self, sample_snapshot, history_file):
        tr.save_snapshot(sample_snapshot, history_file)
        pnl = tr.compute_pnl(history_file)
        assert "error" in pnl

    def test_pnl_calculation(self, history_file):
        # Manually build a 2-entry history
        history = [
            {"timestamp": "2025-01-01T00:00:00Z", "total_value_usd": 1000.0,
             "total_near": 200.0, "near_price_usd": 5.0, "account_count": 1},
            {"timestamp": "2025-02-01T00:00:00Z", "total_value_usd": 1200.0,
             "total_near": 200.0, "near_price_usd": 6.0, "account_count": 1},
        ]
        Path(history_file).write_text(json.dumps(history))
        pnl = tr.compute_pnl(history_file)
        assert pnl["pnl_usd"] == pytest.approx(200.0)
        assert pnl["pnl_pct"] == pytest.approx(20.0)

    def test_pnl_negative(self, history_file):
        history = [
            {"timestamp": "2025-01-01T00:00:00Z", "total_value_usd": 1000.0,
             "total_near": 200.0, "near_price_usd": 5.0, "account_count": 1},
            {"timestamp": "2025-02-01T00:00:00Z", "total_value_usd": 800.0,
             "total_near": 200.0, "near_price_usd": 4.0, "account_count": 1},
        ]
        Path(history_file).write_text(json.dumps(history))
        pnl = tr.compute_pnl(history_file)
        assert pnl["pnl_usd"] == pytest.approx(-200.0)
        assert pnl["pnl_pct"] == pytest.approx(-20.0)

    def test_history_capped_at_365(self, sample_snapshot, history_file):
        # Seed 370 entries
        history = [
            {"timestamp": f"2025-01-{i:02d}T00:00:00Z", "total_value_usd": float(i),
             "total_near": 1.0, "near_price_usd": 5.0, "account_count": 1}
            for i in range(1, 371)
        ]
        Path(history_file).write_text(json.dumps(history))
        tr.save_snapshot(sample_snapshot, history_file)
        history_after = json.loads(Path(history_file).read_text())
        assert len(history_after) == 365

    def test_no_history_file(self, tmp_path):
        pnl = tr.compute_pnl(str(tmp_path / "nonexistent.json"))
        assert "error" in pnl


# ---------------------------------------------------------------------------
# format_display
# ---------------------------------------------------------------------------

class TestFormatDisplay:
    def test_shows_account(self, sample_snapshot):
        output = tr.format_display(sample_snapshot)
        assert "alice.near" in output

    def test_shows_near_balance(self, sample_snapshot):
        output = tr.format_display(sample_snapshot)
        assert "100" in output

    def test_shows_usd_value(self, sample_snapshot):
        output = tr.format_display(sample_snapshot)
        assert "$500" in output

    def test_shows_error_account(self):
        acc = tr.AccountSnapshot("bad.near", None, None, None, error="Not found")
        snap = tr.PortfolioSnapshot("2025-01-01T00:00:00Z", [acc])
        output = tr.format_display(snap)
        assert "bad.near" in output
        assert "Not found" in output
