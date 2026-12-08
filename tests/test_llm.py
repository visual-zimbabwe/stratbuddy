"""Tests for LLM prompt builders, delimiter hiding, metadata/memory splitting, and tool status."""

from stratbuddy.llm import (
    format_tool_status,
    parse_agy_models_output,
    split_qa_output,
    split_review_output,
    visible_stream_text,
)


def test_visible_stream_text_hides_metadata_and_memory_delimiters() -> None:
    assert visible_stream_text("### Trade Summary\nGood entry.\n---META") == "### Trade Summary\nGood entry."
    assert visible_stream_text("### Trade Summary\nGood entry.\n---ROLL") == "### Trade Summary\nGood entry."
    full = "### Trade Summary\nGood entry.\n\n---METADATA---\nticker: NVDA\n---ROLLING_MEMORY---\nEdge notes"
    assert visible_stream_text(full) == "### Trade Summary\nGood entry."


def test_split_review_output_parses_metadata_and_memory() -> None:
    raw = """\
### Trade Summary
Solid 2-1-2u long on NVDA.

---METADATA---
ticker: NVDA
date: 2026-12-08
direction: LONG
outcome: WIN
pnl: +2.4R
timeframes: 5m, 15m, 60m
strat_setups: 2-1-2u, FTFC
grade: A+
tags: momentum, clean-entry

---ROLLING_MEMORY---
- **Winning Setups & Edge**: 2-1-2u with FTFC continues to outperform.
"""
    review, meta, memory = split_review_output(raw)
    assert review == "### Trade Summary\nSolid 2-1-2u long on NVDA."
    assert meta["ticker"] == "NVDA"
    assert meta["grade"] == "A+"
    assert meta["outcome"] == "WIN"
    assert memory is not None
    assert "Winning Setups & Edge" in memory


def test_split_qa_output() -> None:
    ans, mem = split_qa_output("Short direct answer.")
    assert ans == "Short direct answer."
    assert mem is None

    ans2, mem2 = split_qa_output("Wait for the 15m close.\n---ROLLING_MEMORY---\nUpdated memory.")
    assert ans2 == "Wait for the 15m close."
    assert mem2 == "Updated memory."


def test_format_tool_status() -> None:
    assert format_tool_status({"step_type": "tool_call", "tool_name": "read_file", "arguments": {"Path": "entries/x/images/01.png"}}) == "Reading 01.png..."
    assert format_tool_status({"step_type": "tool_call", "tool_name": "read_file", "arguments": {"Path": "bible/ftfc.md"}}) == "Reading bible/ftfc.md..."
    assert format_tool_status({"step_type": "tool_call", "tool_name": "write_file", "arguments": {"Path": "bible/2-1-2.md"}}) == "Updating bible/2-1-2.md..."


def test_parse_agy_models_output() -> None:
    sample = "\r\x1b[2KFetching...\ngemini-4-neon-medium    Gemini 4 Neon (Medium)\nclaude-sonnet-5-5-medium  Claude Sonnet 5.5 (Medium)\n"
    models = parse_agy_models_output(sample)
    assert models == [
        ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
        ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ]
