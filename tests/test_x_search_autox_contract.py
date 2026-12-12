"""Static and hermetic contract checks for the dedicated X search boundary."""
from pathlib import Path
from unittest import mock

import android_control as ac
from autox import device_agent as da


def test_autox_search_operation_is_dedicated_not_general_url():
    assert "x_search" in da.ALLOWED_OPERATIONS
    assert "launch_url" not in da.ALLOWED_OPERATIONS
    source = Path(da.DEFAULT_SCRIPT_SOURCE).read_text(encoding="utf-8")
    assert 'operation === "x_search"' in source
    assert 'intent.setPackage("com.twitter.android")' in source
    assert 'operation === "launch_url"' not in source


def test_x_search_method_uses_operation():
    agent = da.AutoXDeviceAgent()
    with mock.patch.object(agent, "execute", return_value={"ok": True}) as execute:
        agent.x_search("AI model benchmark")
    execute.assert_called_once_with("x_search", {"query": "AI model benchmark"})


def test_intent_parser_rejects_non_x_host():
    assert ac._exact_x_search_intent(
        'am start -a android.intent.action.VIEW -d "https://example.com/search?q=AI" -p com.twitter.android'
    ) is None
