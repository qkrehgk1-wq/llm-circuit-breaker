"""Regression test for the Gemini thinking-token truncation bug found via
real-world dogfooding (2026-08-28): gemini_tier() didn't set thinkingConfig,
so Gemini 2.5's default "thinking" mode could consume the whole max_tokens
budget on invisible reasoning tokens and truncate/empty the visible answer.

2026-12 update: the default model moved to `gemini-3.5-flash-lite`, where the
API deprecated `thinkingBudget` in favor of `thinkingLevel`. The tier now sends
`thinkingLevel: "minimal"` by default for 3.x, keeps the legacy `thinkingBudget`
path for 2.5 and older, and accepts `thinking_budget` only as a deprecated alias.
"""
import warnings
from unittest.mock import patch, MagicMock

import pytest

from llm_circuit_breaker import gemini_tier
from llm_circuit_breaker.providers import budget_to_thinking_level, is_gemini3


def _mock_response(text="ok"):
    resp = MagicMock()
    resp.raise_for_status = lambda: None
    resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": text}]}}],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
    }
    return resp


def test_default_model_is_gemini3():
    tier = gemini_tier(api_key="key")
    assert tier.name == "gemini:gemini-3.5-flash-lite"


def test_gemini3_default_thinking_level_is_minimal():
    tier = gemini_tier(api_key="key")
    with patch("requests.post", return_value=_mock_response()) as mock_post:
        tier.call("sys", "hi", 100)
    payload = mock_post.call_args.kwargs["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
    assert payload["generationConfig"]["maxOutputTokens"] == 100
    # 3.x는 thinkingBudget을 싣지 않는다(둘을 같이 보내면 400).
    assert "thinkingBudget" not in payload["generationConfig"]["thinkingConfig"]


def test_gemini3_thinking_level_is_configurable():
    tier = gemini_tier(api_key="key", thinking_level="high")
    with patch("requests.post", return_value=_mock_response()) as mock_post:
        tier.call("sys", "hi", 100)
    payload = mock_post.call_args.kwargs["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "high"}


def test_thinking_level_rejects_unknown_value():
    with pytest.raises(ValueError):
        gemini_tier(api_key="key", thinking_level="extreme")


def test_legacy_thinking_budget_still_works_for_25_models():
    tier = gemini_tier(api_key="key", model="gemini-2.5-flash")
    with patch("requests.post", return_value=_mock_response()) as mock_post:
        tier.call("sys", "hi", 100)
    payload = mock_post.call_args.kwargs["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}

    tier = gemini_tier(api_key="key", model="gemini-2.5-flash", thinking_budget=256)
    with patch("requests.post", return_value=_mock_response()) as mock_post:
        tier.call("sys", "hi", 100)
    payload = mock_post.call_args.kwargs["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 256}


def test_thinking_budget_on_gemini3_is_a_deprecated_alias():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        tier = gemini_tier(api_key="key", thinking_budget=256)
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)

    with patch("requests.post", return_value=_mock_response()) as mock_post:
        tier.call("sys", "hi", 100)
    payload = mock_post.call_args.kwargs["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}


def test_budget_to_thinking_level_mapping():
    assert budget_to_thinking_level(0) == "minimal"
    assert budget_to_thinking_level(1024) == "low"
    assert budget_to_thinking_level(4096) == "medium"
    assert budget_to_thinking_level(16384) == "high"


def test_is_gemini3():
    assert is_gemini3("gemini-3.5-flash-lite")
    assert is_gemini3("gemini-3.1-flash-lite")
    assert not is_gemini3("gemini-2.5-flash-lite")
    assert not is_gemini3("gemini-2.0-flash")


def test_new_default_model_has_pricing():
    from llm_circuit_breaker import estimate_cost

    cost = estimate_cost("gemini-3.5-flash-lite", 1_000_000, 1_000_000)
    assert cost == pytest.approx(0.30 + 2.50)
