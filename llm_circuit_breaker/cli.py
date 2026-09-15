"""Command line: `llm-cb cost` / `llm-cb statusline` — see the spend ledger.

A budget circuit breaker that you can't easily inspect is half a tool, so v0.2
shipped a one-command view of where the money went (`cost`). v0.3 adds
`statusline`: the same numbers as one line meant for a shell prompt, not a
dashboard — see it every time you open a terminal instead of a screen-edge
app you have to keep running. See docs/statusline.md for shell setup.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path


def _load(ledger: Path) -> list:
    rows = []
    if not ledger.exists():
        return rows
    for line in ledger.open(encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def cost_report(ledger_path: str = "llm_spend.jsonl") -> dict:
    """Aggregate the JSONL spend ledger into today / total / per-tier numbers."""
    ledger = Path(ledger_path)
    rows = _load(ledger)
    day_ago = time.time() - 86400
    total = sum(r.get("cost_usd", 0.0) for r in rows)
    today = sum(r.get("cost_usd", 0.0) for r in rows if r.get("ts", 0) >= day_ago)
    by_tier: dict = defaultdict(lambda: [0, 0.0])  # tier -> [calls, cost]
    for r in rows:
        slot = by_tier[r.get("tier", "?")]
        slot[0] += 1
        slot[1] += r.get("cost_usd", 0.0)
    return {
        "ledger": str(ledger),
        "calls": len(rows),
        "today_usd": round(today, 6),
        "total_usd": round(total, 6),
        "by_tier": {k: {"calls": v[0], "usd": round(v[1], 6)} for k, v in by_tier.items()},
    }


def statusline_report(ledger_path: str = "llm_spend.jsonl",
                       daily_limit: float = None, total_limit: float = None) -> dict:
    """Same ledger as `cost`, reduced to what a prompt segment needs.

    Percent/state track whichever limit is set (daily wins if both are), so
    the line answers one question — "how close am I?" — rather than dumping
    every number `cost` shows. No limit set means no percent and no state:
    a bare spend line isn't a false "OK".
    """
    rep = cost_report(ledger_path)
    # Default to "daily" with nothing set too: for a line you glance at all day,
    # today's number is the actionable one — lifetime total isn't what changed.
    daily = daily_limit is not None or total_limit is None
    limit = daily_limit if daily_limit is not None else total_limit
    spent = rep["today_usd"] if daily else rep["total_usd"]
    percent = state = None
    if limit is not None and limit > 0:
        percent = round(min(spent / limit, 1.0) * 100, 1)
        state = "OVER" if spent >= limit else "WARN" if percent >= 80 else "OK"
    elif limit is not None:  # limit == 0: already exhausted, any spend or not
        percent, state = 100.0, "OVER"
    return {**rep, "limit_usd": limit, "spent_usd": round(spent, 6),
            "scope": "daily" if daily else "total",
            "percent": percent, "state": state}


def _bar(percent: float, width: int = 10) -> str:
    filled = round(width * percent / 100)
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def format_statusline(rep: dict, width: int = 10) -> str:
    """One ASCII-only line — safe for a Windows cp949 console or a prompt
    that pipes through other tools. No colour: state is spelled out instead,
    since a prompt segment can't assume the terminal renders ANSI."""
    spent = f"${rep['spent_usd']:.2f}"
    if rep["limit_usd"] is None:
        return f"LLM {spent} {'today' if rep['scope'] == 'daily' else 'total'}"
    line = f"LLM {spent}/${rep['limit_usd']:.2f} {_bar(rep['percent'], width)} {rep['percent']:g}%"
    return f"{line} {rep['state']}" if rep["state"] != "OK" else line


def _print(rep: dict) -> None:
    # ASCII only — CLI output must not crash on non-UTF8 consoles (e.g. Windows cp949).
    print(f"LLM spend  ({rep['ledger']})")
    print(f"   today : ${rep['today_usd']:.4f}")
    print(f"   total : ${rep['total_usd']:.4f}   ({rep['calls']} calls)")
    if rep["by_tier"]:
        print("   by tier:")
        for name, v in sorted(rep["by_tier"].items(), key=lambda x: -x[1]["usd"]):
            print(f"     {name:30} {v['calls']:>4} calls   ${v['usd']:.4f}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="llm-cb", description="llm-circuit-breaker CLI")
    sub = parser.add_subparsers(dest="cmd")
    c = sub.add_parser("cost", help="show LLM spend from the ledger")
    c.add_argument("--ledger", default="llm_spend.jsonl",
                   help="ledger path (default: llm_spend.jsonl)")
    c.add_argument("--json", action="store_true", help="print raw JSON instead of a table")

    s = sub.add_parser("statusline",
                        help="print one line for a shell prompt (see docs/statusline.md)")
    s.add_argument("--ledger", default="llm_spend.jsonl",
                   help="ledger path (default: llm_spend.jsonl)")
    s.add_argument("--daily-limit", type=float, default=None,
                   help="show percent of this daily budget (USD)")
    s.add_argument("--total-limit", type=float, default=None,
                   help="show percent of this all-time budget (USD); ignored if --daily-limit is set")
    s.add_argument("--width", type=int, default=10, help="bar width in characters (default: 10)")
    s.add_argument("--json", action="store_true", help="print raw JSON instead of the line")
    args = parser.parse_args(argv)

    if args.cmd == "cost":
        rep = cost_report(args.ledger)
        if args.json:
            print(json.dumps(rep, indent=2))
        else:
            _print(rep)
        return 0
    if args.cmd == "statusline":
        rep = statusline_report(args.ledger, args.daily_limit, args.total_limit)
        print(json.dumps(rep) if args.json else format_statusline(rep, args.width))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
