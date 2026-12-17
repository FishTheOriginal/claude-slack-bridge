"""Shared test setup."""
import pytest

import claude_handler

# Effort fallbacks the tests reason about. Pinned here rather than read from
# model_context.json so retuning the live defaults doesn't break tests that
# need two families with different defaults (e.g. a model switch re-resolving
# the effort fallback).
TEST_MODEL_EFFORT = {"fable": "high", "opus": "xhigh", "sonnet": "high", "haiku": "medium", "default": "high"}


@pytest.fixture(autouse=True)
def _pin_model_effort(monkeypatch):
    monkeypatch.setattr(claude_handler, "_MODEL_EFFORT", dict(TEST_MODEL_EFFORT))
