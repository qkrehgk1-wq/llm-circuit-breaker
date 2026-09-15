import json
import tempfile
import time
from pathlib import Path

from llm_circuit_breaker.cli import cost_report, format_statusline, main, statusline_report


def _ledger(rows):
    path = Path(tempfile.mkdtemp()) / "spend.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return str(path)


def test_cost_report_splits_today_from_total():
    now = time.time()
    ledger = _ledger([
        {"ts": now, "tier": "anthropic:sonnet", "cost_usd": 0.10},
        {"ts": now - 2 * 86400, "tier": "anthropic:sonnet", "cost_usd": 0.50},  # 2 days old
        {"ts": now, "tier": "ollama:gemma:2b", "cost_usd": 0.0},
    ])
    rep = cost_report(ledger)
    assert rep["calls"] == 3
    assert rep["today_usd"] == 0.10          # old row excluded
    assert rep["total_usd"] == 0.60          # all rows included
    assert rep["by_tier"]["anthropic:sonnet"] == {"calls": 2, "usd": 0.60}


def test_cost_report_missing_ledger_is_empty_not_an_error():
    rep = cost_report(str(Path(tempfile.mkdtemp()) / "nope.jsonl"))
    assert rep == {"ledger": rep["ledger"], "calls": 0, "today_usd": 0.0,
                    "total_usd": 0.0, "by_tier": {}}


def test_statusline_no_limit_defaults_to_todays_spend():
    """No limit set → no verdict, but the number shown is still 'today',
    not lifetime total — that's the one that changes hour to hour."""
    now = time.time()
    ledger = _ledger([
        {"ts": now, "tier": "a", "cost_usd": 1.23},
        {"ts": now - 2 * 86400, "tier": "a", "cost_usd": 40.0},  # old, excluded
    ])
    rep = statusline_report(ledger)
    assert rep["percent"] is None and rep["state"] is None and rep["scope"] == "daily"
    assert format_statusline(rep) == "LLM $1.23 today"


def test_statusline_daily_limit_ok_warn_over():
    now = time.time()
    ledger = _ledger([{"ts": now, "tier": "a", "cost_usd": 1.0}])

    ok = statusline_report(ledger, daily_limit=5.0)
    assert ok["percent"] == 20.0 and ok["state"] == "OK"
    # OK is the expected steady state for a line seen all day — only WARN/OVER speak up.
    assert format_statusline(ok, width=10) == "LLM $1.00/$5.00 [##--------] 20%"

    warn = statusline_report(ledger, daily_limit=1.2)
    assert warn["state"] == "WARN"  # 1.0/1.2 = 83.3% >= 80

    over = statusline_report(ledger, daily_limit=0.5)
    assert over["state"] == "OVER"
    line = format_statusline(over)
    assert line.endswith("OVER") and "[##########]" in line, (
        "over-budget bar must show full, not overflow past the bracket")


def test_statusline_zero_limit_is_over_not_a_crash():
    ledger = _ledger([{"ts": time.time(), "tier": "a", "cost_usd": 0.0}])
    rep = statusline_report(ledger, daily_limit=0.0)
    assert rep["state"] == "OVER" and rep["percent"] == 100.0


def test_statusline_total_limit_ignored_when_daily_also_set():
    ledger = _ledger([
        {"ts": time.time(), "tier": "a", "cost_usd": 1.0},
        {"ts": time.time() - 2 * 86400, "tier": "a", "cost_usd": 9.0},
    ])
    rep = statusline_report(ledger, daily_limit=5.0, total_limit=1.0)
    assert rep["scope"] == "daily" and rep["spent_usd"] == 1.0  # today's $1, not the $10 total


def test_statusline_total_scope_when_only_total_limit_given():
    ledger = _ledger([
        {"ts": time.time(), "tier": "a", "cost_usd": 1.0},
        {"ts": time.time() - 2 * 86400, "tier": "a", "cost_usd": 9.0},
    ])
    rep = statusline_report(ledger, total_limit=20.0)
    assert rep["scope"] == "total" and rep["spent_usd"] == 10.0
    assert format_statusline(rep) == "LLM $10.00/$20.00 [#####-----] 50%"


def test_ascii_only_for_windows_consoles():
    """CLI output must not crash on cp949 — no box-drawing, no emoji, no colour codes."""
    ledger = _ledger([{"ts": time.time(), "tier": "a", "cost_usd": 4.2}])
    line = format_statusline(statusline_report(ledger, daily_limit=5.0))
    line.encode("ascii")  # raises UnicodeEncodeError if anything non-ASCII slipped in


def test_cli_statusline_json_roundtrips_through_main(capsys):
    ledger = _ledger([{"ts": time.time(), "tier": "a", "cost_usd": 2.5}])
    rc = main(["statusline", "--ledger", ledger, "--daily-limit", "5", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["state"] == "OK" and out["spent_usd"] == 2.5


def test_cli_statusline_plain_line(capsys):
    ledger = _ledger([{"ts": time.time(), "tier": "a", "cost_usd": 2.5}])
    rc = main(["statusline", "--ledger", ledger, "--daily-limit", "5"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "LLM $2.50/$5.00 [#####-----] 50%"
