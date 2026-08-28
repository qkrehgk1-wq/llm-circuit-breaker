"""Regression test for the Gemini thinking-token truncation bug found via
real-world dogfooding (2026-08-28): gemini_tier() didn't set thinkingConfig,
so Gemini 2.5's default "thinking" mode could consume the whole max_tokens
budget on invisible reasoning tokens and truncate/empty the visible answer.
"""
from unittest.mock import patch, MagicMock

from llm_circuit_breaker import gemini_tier


def _mock_response(text="ok"):
    resp = MagicMock()
    resp.raise_for_status = lambda: None
    resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": text}]}}],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
    }
    return resp


def test_gemini_tier_disables_thinking_by_default():
    tier = gemini_tier(api_key="key")
    with patch("requests.post", return_value=_mock_response()) as mock_post:
        tier.call("sys", "hi", 100)
    payload = mock_post.call_args.kwargs["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    assert payload["generationConfig"]["maxOutputTokens"] == 100


def test_gemini_tier_thinking_budget_is_configurable():
    tier = gemini_tier(api_key="key", thinking_budget=256)
    with patch("requests.post", return_value=_mock_response()) as mock_post:
        tier.call("sys", "hi", 100)
    payload = mock_post.call_args.kwargs["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 256}
