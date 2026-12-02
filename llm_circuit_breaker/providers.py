"""Built-in tier constructors for common providers. Each returns a Tier whose
`call(system, user, max_tokens)` returns `(text, cost_usd)`. Writing your own
is about 5 lines — see README for the pattern.
"""
from __future__ import annotations

import warnings

from .breaker import Tier
from .pricing import estimate_cost


def anthropic_tier(api_key: str, model: str = "claude-sonnet-4-5", name: str = None) -> Tier:
    import anthropic
    client = anthropic.Anthropic(api_key=api_key)

    def _call(system: str, user: str, max_tokens: int):
        resp = client.messages.create(
            model=model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": user}],
        )
        text = resp.content[0].text
        cost = estimate_cost(model, resp.usage.input_tokens, resp.usage.output_tokens)
        return text, cost

    def _stream(system: str, user: str, max_tokens: int):
        with client.messages.stream(
            model=model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": user}],
        ) as stream:
            for piece in stream.text_stream:
                yield piece

    def _estimate(prompt: str, output: str):  # streaming omits token usage → approximate
        return estimate_cost(model, len(prompt) // 4, len(output) // 4)

    return Tier(name=name or f"anthropic:{model}", call=_call,
                stream_call=_stream, estimate=_estimate)


def openai_tier(
    api_key: str,
    model: str = "gpt-4o-mini",
    name: str = None,
    base_url: str = "https://api.openai.com/v1/chat/completions",
) -> Tier:
    import requests

    def _call(system: str, user: str, max_tokens: int):
        r = requests.post(
            base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            timeout=60,
        )
        r.raise_for_status()
        body = r.json()
        text = body["choices"][0]["message"]["content"]
        usage = body.get("usage", {})
        cost = estimate_cost(model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        return text, cost

    def _stream(system: str, user: str, max_tokens: int):
        import json
        with requests.post(
            base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model, "max_tokens": max_tokens, "stream": True,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            timeout=60, stream=True,
        ) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                s = line.decode("utf-8")
                if not s.startswith("data: "):
                    continue
                payload = s[6:].strip()
                if payload == "[DONE]":
                    break
                try:
                    delta = json.loads(payload)["choices"][0]["delta"].get("content")
                except Exception:
                    continue
                if delta:
                    yield delta

    def _estimate(prompt: str, output: str):
        return estimate_cost(model, len(prompt) // 4, len(output) // 4)

    return Tier(name=name or f"openai:{model}", call=_call,
                stream_call=_stream, estimate=_estimate)


def openrouter_tier(api_key: str, model: str = "google/gemini-3.5-flash-lite", name: str = None) -> Tier:
    import requests

    def _call(system: str, user: str, max_tokens: int):
        r = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            },
            timeout=60,
        )
        r.raise_for_status()
        body = r.json()
        if "error" in body:
            raise RuntimeError(body["error"].get("message", "OpenRouter error"))
        text = body["choices"][0]["message"]["content"]
        usage = body.get("usage", {})
        cost = estimate_cost(model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        return text, cost

    return Tier(name=name or f"openrouter:{model}", call=_call)


THINKING_LEVELS = ("minimal", "low", "medium", "high")


def is_gemini3(model: str) -> bool:
    """Gemini 3.x 이상인가 — thinking 제어가 thinkingBudget → thinkingLevel로 바뀐 경계."""
    return model.startswith("gemini-3")


def budget_to_thinking_level(budget: int) -> str:
    """구 thinking_budget 값(토큰)을 3.x thinkingLevel 로 옮긴다.

    0 → minimal(사고 거의 없음), 작은 예산 → low, 중간 → medium, 큰 예산 → high.
    """
    if budget <= 0:
        return "minimal"
    if budget <= 2048:
        return "low"
    if budget <= 8192:
        return "medium"
    return "high"


def gemini_tier(
    api_key: str,
    model: str = "gemini-3.5-flash-lite",
    name: str = None,
    thinking_budget: int | None = None,
    thinking_level: str | None = None,
) -> Tier:
    """Gemini tier.

    Gemini 2.5 models spend "thinking" tokens from the same budget as
    maxOutputTokens by default, which can silently eat the whole
    max_tokens allowance and truncate or empty out the visible answer. So this
    tier always pins the thinking setting instead of leaving it to the default.

    Gemini 3.x (the default model `gemini-3.5-flash-lite`):
        thinking is controlled with `thinking_level` (`minimal` / `low` /
        `medium` / `high`). Defaults to `minimal` — 3.5 Flash-Lite's own default —
        so max_tokens still means what callers of a budget-enforcing circuit
        breaker expect it to mean.

    Gemini 2.5 and older:
        legacy `thinking_budget` (tokens), default 0 = thinking disabled.

    `thinking_budget` stays accepted for backward compatibility, but on 3.x it is
    only a *deprecated alias*: the value is translated to a thinking level and a
    DeprecationWarning is emitted (the API itself deprecates thinkingBudget and
    mixing it with thinkingLevel returns 400).
    """
    import requests

    gemini3 = is_gemini3(model)
    if thinking_level is not None and thinking_level not in THINKING_LEVELS:
        raise ValueError(
            f"thinking_level must be one of {THINKING_LEVELS}, got {thinking_level!r}"
        )
    if gemini3 and thinking_budget is not None:
        warnings.warn(
            "thinking_budget is deprecated for Gemini 3.x — it is translated to "
            "thinkingLevel. Pass thinking_level='minimal'|'low'|'medium'|'high' instead.",
            DeprecationWarning,
            stacklevel=2,
        )

    import requests

    def _call(system: str, user: str, max_tokens: int):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        r = requests.post(
            url,
            json={
                "contents": [{"parts": [{"text": user}]}],
                "systemInstruction": {"parts": [{"text": system}]},
                "generationConfig": gemini_generation_config(
                    model, max_tokens, thinking_budget, thinking_level
                ),
            },
            timeout=60,
        )
        r.raise_for_status()
        body = r.json()
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        usage = body.get("usageMetadata", {})
        cost = estimate_cost(model, usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))
        return text, cost

    return Tier(name=name or f"gemini:{model}", call=_call)


def gemini_generation_config(model: str, max_tokens: int, thinking_budget=None, thinking_level=None) -> dict:
    """모델 세대에 맞는 generationConfig. (요청에 싣는 값이니 노출해 두면 검증이 쉽다.)"""
    config: dict = {"maxOutputTokens": max_tokens}
    if is_gemini3(model):
        level = thinking_level
        if level is None:
            level = "minimal" if thinking_budget is None else budget_to_thinking_level(thinking_budget)
        config["thinkingConfig"] = {"thinkingLevel": level}
    else:
        config["thinkingConfig"] = {
            "thinkingBudget": 0 if thinking_budget is None else int(thinking_budget)
        }
    return config


def ollama_tier(model: str = "gemma:2b", base_url: str = "http://localhost:11434", name: str = None) -> Tier:
    """Local, free, always-on fallback via https://ollama.com — the tier a
    circuit breaker should route to once the budget runs out."""
    import requests

    def _call(system: str, user: str, max_tokens: int):
        r = requests.post(
            f"{base_url}/api/chat",
            json={
                "model": model, "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"num_predict": max_tokens},
            },
            timeout=180,
        )
        r.raise_for_status()
        text = (r.json().get("message") or {}).get("content", "").strip()
        if not text:
            raise RuntimeError("Empty response from Ollama")
        return text, 0.0

    def _stream(system: str, user: str, max_tokens: int):
        import json
        with requests.post(
            f"{base_url}/api/chat",
            json={
                "model": model, "stream": True,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"num_predict": max_tokens},
            },
            timeout=180, stream=True,
        ) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                try:
                    chunk = (json.loads(line.decode("utf-8")).get("message") or {}).get("content", "")
                except Exception:
                    continue
                if chunk:
                    yield chunk

    return Tier(name=name or f"ollama:{model}", call=_call, is_local=True, stream_call=_stream)
