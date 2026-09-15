# Statusline — wiring `llm-cb statusline` into your shell

## Why a prompt segment instead of an app

Screen-edge overlay apps (there's a good one for macOS/Windows —
[Codenotch](https://github.com/vinzdg/codenotch)) show usage for *every*
coding tool by reading whatever session or credential file each one already
has. That's the right shape for "watch everything" — but it's a background
process, an OS permission, and (on the Windows side, as of this writing) a
port you build from source with no signed release yet.

`llm-cb statusline` solves a narrower problem a different way: it reads only
the ledger *this* breaker already writes — no other app's credentials, no
background process, no window. You call it, it prints one line, it exits.
That makes it a natural fit for the thing developers already have open all
day: the shell prompt.

## PowerShell

Add to your profile (`notepad $PROFILE`):

```powershell
function Prompt {
    $llm = llm-cb statusline --daily-limit 5 --ledger "$HOME\llm_spend.jsonl" 2>$null
    if ($llm) { Write-Host "[$llm] " -NoNewline -ForegroundColor DarkGray }
    "PS $($executionContext.SessionState.Path.CurrentLocation)$('>' * ($nestedPromptLevel + 1)) "
}
```

`2>$null` matters: if the ledger doesn't exist yet (no calls made today),
the command still exits 0 with a plain "$0.00 today" line rather than an
error, but this keeps the prompt silent instead of ugly on any future
failure mode too.

## bash / zsh

```bash
# ~/.bashrc or ~/.zshrc
llm_statusline() {
    local line
    line=$(llm-cb statusline --daily-limit 5 --ledger "$HOME/llm_spend.jsonl" 2>/dev/null) || return
    printf '[%s] ' "$line"
}
PS1='$(llm_statusline)'"$PS1"
```

## Starship

[Starship](https://starship.rs) has no built-in LLM-spend module, so this
uses its generic `custom` command — the same mechanism its git/battery/etc.
modules are built from, just pointed at `llm-cb` instead:

```toml
# ~/.config/starship.toml
[custom.llm_spend]
command = "llm-cb statusline --daily-limit 5 --ledger $HOME/llm_spend.jsonl"
when = true
format = "[$output]($style) "
style = "bold yellow"
```

Starship doesn't re-color per output, so `WARN`/`OVER` won't turn the
segment red on their own — `--json` plus a small wrapper script that maps
`state` to a style is the way to do that; not built in yet (see below).

## What's deliberately not here yet

- **No color-by-state.** `format_statusline()` is plain text so it can't
  break a console that doesn't understand ANSI (or a prompt framework that
  wraps it). Piping `--json` into a wrapper that colors by `state` is
  straightforward if you want it — not built in because it's a per-shell
  choice, not a per-ledger one.
- **No multi-ledger aggregation.** One `--ledger` per call, same as `cost`.
  If you run breakers with separate ledgers per project, point the prompt
  at whichever one matters most where you're standing, or write a two-line
  wrapper that calls it twice.
