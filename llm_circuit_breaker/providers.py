"""Built-in tier constructors for common providers. Each returns a Tier whose
`call(system, user, max_tokens)` returns `(text, cost_usd)`. Writing your own
is about 5 lines — see README for the pattern.
"""
from __future__ import annotations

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


def openrouter_tier(api_key: str, model: str = "google/gemini-2.5-flash", name: str = None) -> Tier:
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


def gemini_tier(
    api_key: str,
    model: str = "gemini-2.5-flash",
    name: str = None,
    thinking_budget: int = 0,
) -> Tier:
    """Gemini 2.5 models spend "thinking" tokens from the same budget as
    maxOutputTokens by default, which can silently eat the whole
    max_tokens allowance and truncate or empty out the visible answer.
    thinking_budget defaults to 0 (thinking disabled) so max_tokens means
    what callers of a budget-enforcing circuit breaker expect it to mean.
    Pass a positive value to allow the model to think (leaves less of
    max_tokens for the actual answer)."""
    import requests

    def _call(system: str, user: str, max_tokens: int):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        r = requests.post(
            url,
            json={
                "contents": [{"parts": [{"text": user}]}],
                "systemInstruction": {"parts": [{"text": system}]},
                "generationConfig": {
                    "maxOutputTokens": max_tokens,
                    "thinkingConfig": {"thinkingBudget": thinking_budget},
                },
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
