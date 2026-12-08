"""Tests for TradeStore persistence, image copying, frontmatter, Q&A, memory, and Bible index."""

from pathlib import Path

import pytest

from stratbuddy.store import TradeStore


def _make_dummy_png(path: Path) -> Path:
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    return path


def test_create_entry_copies_images_and_validates_bounds(tmp_path: Path) -> None:
    store = TradeStore(tmp_path / "data")
    imgs = [_make_dummy_png(tmp_path / f"shot_{i}.png") for i in range(5)]

    with pytest.raises(ValueError, match="between 1 and 4"):
        store.create_entry([], "Empty images")

    with pytest.raises(ValueError, match="between 1 and 4"):
        store.create_entry(imgs, "Too many images")

    entry = store.create_entry(
        imgs[:2],
        "Took 2-1-2u on NVDA 15m with FTFC green.",
        ticker="nvda",
        outcome="win",
        date_str="2026-12-08",
    )
    assert entry.entry_id == "2026-12-08-NVDA-01"
    assert entry.images == ["01.png", "02.png"]
    for copied in store.entry_image_paths(entry):
        assert copied.exists()

    # Roundtrip load with review, metadata, and Q&A
    entry.review = "### Trade Summary\nClean 2-1-2u continuation."
    entry.model = "gemini-4-neon-medium"
    store.apply_metadata(
        entry,
        {
            "direction": "LONG",
            "pnl": "+$350",
            "timeframes": "5m, 15m, 60m",
            "strat_setups": "2-1-2u, FTFC",
            "grade": "A",
            "tags": ["continuation", "momentum"],
        },
    )
    store.save_entry(entry)
    store.add_qa(entry, "Was my stop too tight?", "Your stop below the inside bar was textbook.")

    loaded = store.load_entry(entry.entry_id)
    assert loaded is not None
    assert loaded.ticker == "NVDA"
    assert loaded.direction == "LONG"
    assert loaded.outcome == "WIN"
    assert loaded.pnl == "+$350"
    assert loaded.grade == "A"
    assert loaded.strat_setups == ["2-1-2u", "FTFC"]
    assert loaded.timeframes == ["5m", "15m", "60m"]
    assert loaded.model == "gemini-4-neon-medium"
    assert "Clean 2-1-2u" in loaded.review
    assert len(loaded.qa_pairs) == 1
    assert loaded.qa_pairs[0].question == "Was my stop too tight?"


def test_memory_and_bible_index(tmp_path: Path) -> None:
    store = TradeStore(tmp_path / "data")
    store.save_memory("- **Winning Setups & Edge**: 2-1-2u with FTFC.")
    assert "Rolling Trading Memory" in store.load_memory()
    assert "2-1-2u with FTFC" in store.load_memory()

    store.write_bible_page(
        "full-timeframe-continuity",
        "Full Timeframe Continuity (FTFC)",
        "FTFC occurs when multiple timeframes align in the same directional color.",
        source_url="https://thestrat.ai/docs/ftfc",
    )
    index_path = store.rebuild_bible_index()
    assert index_path.exists()
    index_text = store.read_bible_index()
    assert "bible/full-timeframe-continuity.md" in index_text
    assert "Full Timeframe Continuity (FTFC)" in index_text
