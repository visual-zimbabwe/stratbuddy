"""Tests for StratBuddy TUI: tree/flat toggle, filtering, review streaming, and Q&A."""

from pathlib import Path

from stratbuddy import tui
from stratbuddy.config import StratBuddyConfig
from stratbuddy.store import TradeStore
from stratbuddy.tui import StratBuddyApp, filter_entries, group_entries_by_date


def _make_dummy_png(path: Path) -> Path:
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    return path


def test_group_and_filter_entries(tmp_path: Path) -> None:
    store = TradeStore(tmp_path / "data")
    img = _make_dummy_png(tmp_path / "chart.png")
    e1 = store.create_entry([img], "NVDA 2-1-2u win", ticker="NVDA", outcome="WIN", date_str="2026-12-08")
    e2 = store.create_entry([img], "AAPL 3-1-2d loss", ticker="AAPL", outcome="LOSS", date_str="2026-11-15")

    grouped = group_entries_by_date([e1, e2])
    assert 2026 in grouped
    assert 12 in grouped[2026]
    assert 11 in grouped[2026]

    assert [e.ticker for e in filter_entries([e1, e2], "nvda win")] == ["NVDA"]
    assert [e.ticker for e in filter_entries([e1, e2], "aapl")] == ["AAPL"]
    assert len(filter_entries([e1, e2], "")) == 2


async def test_tui_tree_flat_toggle_review_and_qa(tmp_path: Path, monkeypatch) -> None:
    store = TradeStore(tmp_path / "data")
    img = _make_dummy_png(tmp_path / "chart.png")
    entry = store.create_entry(
        [img],
        "Entered NVDA 2-1-2u above 15m high with FTFC green.",
        ticker="NVDA",
        outcome="WIN",
        date_str="2026-12-08",
    )

    calls: list[str] = []

    async def fake_stream_agy(prompt: str, *, model: str, cwd: Path, timeout_seconds: int = 180, on_delta=None, on_status=None) -> str:
        calls.append(prompt)
        if on_status:
            on_status("Reading 01.png...")
        if "TRADER'S NEW QUESTION" in prompt:
            text = "Yes, trailing below the prior 5m low protects gains."
            if on_delta:
                on_delta(text)
            return text
        text = (
            "### Trade Summary\nClean NVDA 2-1-2u.\n\n"
            "---METADATA---\n"
            "ticker: NVDA\n"
            "direction: LONG\n"
            "outcome: WIN\n"
            "strat_setups: 2-1-2u, FTFC\n"
            "grade: A\n\n"
            "---ROLLING_MEMORY---\n"
            "- **Winning Setups & Edge**: 2-1-2u with FTFC."
        )
        if on_delta:
            on_delta(text)
        return text

    monkeypatch.setattr(tui, "stream_agy", fake_stream_agy)

    cfg = StratBuddyConfig(data_dir=tmp_path / "data", screenshots_dir=tmp_path)
    app = StratBuddyApp(
        store,
        cfg,
        initial_entry_id=entry.entry_id,
        auto_review_entry_id=entry.entry_id,
    )

    async with app.run_test() as pilot:
        await pilot.pause(0.2)

        # Auto-review ran and persisted metadata + memory
        reloaded = store.load_entry(entry.entry_id)
        assert reloaded is not None
        assert reloaded.grade == "A"
        assert "Clean NVDA 2-1-2u" in reloaded.review
        assert "2-1-2u with FTFC" in store.load_memory()

        # Toggle tree -> flat -> tree
        assert app.view_mode == "tree"
        await pilot.press("v")
        await pilot.pause(0.05)
        assert app.view_mode == "flat"
        await pilot.press("v")
        await pilot.pause(0.05)
        assert app.view_mode == "tree"

        # Submit a follow-up Q&A
        await pilot.press("a")
        await pilot.pause(0.05)
        qa_input = app.query_one("#qa-input")
        qa_input.value = "Should I trail my stop on the 5m?"
        await pilot.press("enter")
        await pilot.pause(0.2)

        reloaded2 = store.load_entry(entry.entry_id)
        assert reloaded2 is not None
        assert len(reloaded2.qa_pairs) == 1
        assert "prior 5m low" in reloaded2.qa_pairs[0].answer
        assert len(calls) == 2
