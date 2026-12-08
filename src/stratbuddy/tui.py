"""Split-screen Textual TUI for StratBuddy."""

from __future__ import annotations

import asyncio
import calendar
import subprocess
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    Markdown,
    OptionList,
    Static,
    TextArea,
    Tree,
)
from textual.widgets.option_list import Option

from stratbuddy.config import StratBuddyConfig
from stratbuddy.llm import (
    AgyError,
    build_qa_prompt,
    build_review_prompt,
    list_agy_models,
    split_qa_output,
    split_review_output,
    stream_agy,
    visible_stream_text,
)
from stratbuddy.store import (
    MAX_IMAGES,
    MIN_IMAGES,
    VALID_IMAGE_EXTS,
    TradeEntry,
    TradeStore,
)


def parse_entry_date(date_str: str) -> date:
    """Parse YYYY-MM-DD safely, falling back to today."""
    try:
        parts = [int(p) for p in date_str.split("-")]
        if len(parts) == 3:
            return date(parts[0], parts[1], parts[2])
    except ValueError:
        pass
    return date.today()


def group_entries_by_date(
    entries: list[TradeEntry],
) -> dict[int, dict[int, dict[int, list[TradeEntry]]]]:
    """Group entries into Year -> Month -> ISO Week -> [TradeEntry], preserving order."""
    grouped: dict[int, dict[int, dict[int, list[TradeEntry]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for entry in entries:
        d = parse_entry_date(entry.date)
        iso_week = d.isocalendar().week
        grouped[d.year][d.month][iso_week].append(entry)
    return grouped


def filter_entries(entries: list[TradeEntry], query: str) -> list[TradeEntry]:
    """Filter entries by case-insensitive substring across ticker, setups, outcome, grade, tags, date, note."""
    q = query.strip().lower()
    if not q:
        return list(entries)
    tokens = q.split()
    matched: list[TradeEntry] = []
    for e in entries:
        haystack = " ".join(
            [
                e.entry_id,
                e.date,
                e.ticker,
                e.direction,
                e.outcome,
                e.grade,
                e.pnl,
                " ".join(e.strat_setups),
                " ".join(e.timeframes),
                " ".join(e.tags),
                e.journal_note,
            ]
        ).lower()
        if all(tok in haystack for tok in tokens):
            matched.append(e)
    return matched


def list_recent_screenshots(screenshots_dir: Path, limit: int = 15) -> list[Path]:
    """Return the most recently modified image files in screenshots_dir."""
    if not screenshots_dir.exists() or not screenshots_dir.is_dir():
        return []
    imgs = [
        p
        for p in screenshots_dir.iterdir()
        if p.is_file() and p.suffix.lower() in VALID_IMAGE_EXTS
    ]
    imgs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return imgs[:limit]


def render_right_pane_markdown(
    entry: TradeEntry | None,
    *,
    streaming_review: str | None = None,
    pending_question: str | None = None,
    streaming_answer: str | None = None,
) -> str:
    """Build the Markdown string shown in the right-hand trade detail pane."""
    if entry is None:
        return (
            "### No Trade Selected\n\n"
            "Press **`n`** to log a new trade with 1-4 screenshots and a journal note, "
            "or run `stratbuddy add img1.png --note \"...\"` from the terminal."
        )

    meta_bits = [
        f"**Date**: {entry.date}",
        f"**Ticker**: {entry.display_ticker}",
    ]
    if entry.direction:
        meta_bits.append(f"**Direction**: {entry.direction}")
    if entry.outcome:
        meta_bits.append(f"**Outcome**: {entry.outcome}")
    if entry.pnl:
        meta_bits.append(f"**P&L**: {entry.pnl}")
    if entry.grade:
        meta_bits.append(f"**Grade**: {entry.grade}")
    if entry.timeframes:
        meta_bits.append(f"**TF**: {', '.join(entry.timeframes)}")
    if entry.strat_setups:
        meta_bits.append(f"**Setup**: {', '.join(entry.strat_setups)}")

    sections: list[str] = [" | ".join(meta_bits)]

    img_list = ", ".join(f"`{img}`" for img in entry.images) if entry.images else "_None_"
    sections.append(f"**Screenshots ({len(entry.images)})**: {img_list} *(press `i` to open)*")

    sections.append(f"---\n### Journal Entry\n\n{entry.journal_note.strip()}")

    if streaming_review is not None:
        sections.append("---\n" + (streaming_review or "_Analyzing screenshots and Strat Bible..._"))
    elif entry.review.strip():
        sections.append("---\n" + entry.review.strip())
    else:
        sections.append("---\n_No StratBuddy review yet. Press `r` to generate._")

    if entry.qa_pairs or pending_question is not None:
        sections.append("\n---\n### Follow-up Q&A")
        for qa in entry.qa_pairs:
            sections.append(f"**Q: {qa.question}**\n\n{qa.answer}")
        if pending_question is not None:
            ans_text = streaming_answer if streaming_answer else "_Thinking..._"
            sections.append(f"**Q: {pending_question}**\n\n{ans_text}")

    return "\n\n".join(sections)


class EntryListItem(ListItem):
    """A single trade entry row in the flat chronological list."""

    def __init__(self, entry: TradeEntry) -> None:
        super().__init__()
        self.entry = entry
        if entry.review.strip():
            self.add_class("reviewed")

    def compose(self) -> ComposeResult:
        badge = "* " if self.entry.review.strip() else "  "
        yield Static(f"{badge}{self.entry.list_label}", classes="entry-row")


class NewTradeModal(ModalScreen[dict | None]):
    """Modal form to log a new trade with 1-4 screenshots and a journal entry."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("ctrl+s", "submit", "Submit"),
    ]

    def __init__(self, screenshots_dir: Path) -> None:
        super().__init__()
        self.screenshots_dir = screenshots_dir
        self._recent = list_recent_screenshots(screenshots_dir)

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-box new-trade-modal"):
            yield Label("New Trade Entry (Ctrl+S to submit, Esc to cancel)", classes="modal-title")
            yield Static("", id="new-trade-error", classes="error-text")
            with Horizontal(classes="meta-row"):
                yield Input(placeholder="Ticker (optional, e.g. NVDA)", id="nt-ticker")
                yield Input(placeholder="Outcome (optional: WIN/LOSS/BE)", id="nt-outcome")
            yield Label(
                f"Screenshots ({MIN_IMAGES}-{MAX_IMAGES} file paths, comma-separated; click below to append recent):",
                classes="field-label",
            )
            yield Input(placeholder="/path/to/chart1.png, /path/to/execution.png", id="nt-images")
            if self._recent:
                options = [Option(f"{p.name}  ({p.parent})", id=str(p)) for p in self._recent]
                yield OptionList(*options, id="nt-recent")
            yield Label("Journal Entry:", classes="field-label")
            yield TextArea(id="nt-note")
            with Horizontal(classes="modal-buttons"):
                yield Button("Save & Analyze (Ctrl+S)", variant="primary", id="nt-submit")
                yield Button("Cancel (Esc)", id="nt-cancel")

    def on_mount(self) -> None:
        self.query_one("#nt-images", Input).focus()

    @on(OptionList.OptionSelected, "#nt-recent")
    def _on_recent_picked(self, event: OptionList.OptionSelected) -> None:
        if not event.option.id:
            return
        inp = self.query_one("#nt-images", Input)
        existing = [p.strip() for p in inp.value.split(",") if p.strip()]
        if event.option.id not in existing:
            if len(existing) >= MAX_IMAGES:
                self.query_one("#new-trade-error", Static).update(
                    f"Maximum {MAX_IMAGES} screenshots allowed."
                )
                return
            existing.append(event.option.id)
            inp.value = ", ".join(existing)
            self.query_one("#new-trade-error", Static).update("")

    @on(Button.Pressed, "#nt-cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#nt-submit")
    def action_submit(self) -> None:
        raw_imgs = self.query_one("#nt-images", Input).value
        img_paths = [p.strip() for p in raw_imgs.replace("\n", ",").split(",") if p.strip()]
        note = self.query_one("#nt-note", TextArea).text.strip()
        ticker = self.query_one("#nt-ticker", Input).value.strip().upper()
        outcome = self.query_one("#nt-outcome", Input).value.strip().upper()

        err = self.query_one("#new-trade-error", Static)
        if not (MIN_IMAGES <= len(img_paths) <= MAX_IMAGES):
            err.update(f"Provide between {MIN_IMAGES} and {MAX_IMAGES} screenshot paths.")
            return
        for raw in img_paths:
            p = Path(raw).expanduser()
            if not p.exists() or not p.is_file():
                err.update(f"File not found: {p}")
                return
            if p.suffix.lower() not in VALID_IMAGE_EXTS:
                err.update(f"Unsupported image extension: {p.name}")
                return
        if not note:
            err.update("Journal entry cannot be empty.")
            return

        self.dismiss(
            {
                "images": img_paths,
                "note": note,
                "ticker": ticker,
                "outcome": outcome,
            }
        )


class FilterModal(ModalScreen[str | None]):
    """Modal to filter left-pane trade entries by ticker, setup, outcome, grade, or text."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, current_filter: str) -> None:
        super().__init__()
        self.current_filter = current_filter

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-box compact-modal"):
            yield Label("Filter Trades (Enter to apply, blank to clear, Esc to cancel)", classes="modal-title")
            yield Input(
                value=self.current_filter,
                placeholder="e.g. NVDA, 2-1-2, WIN, LOSS, A, FTFC...",
                id="filter-input",
            )

    def on_mount(self) -> None:
        inp = self.query_one("#filter-input", Input)
        inp.focus()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Input.Submitted, "#filter-input")
    def _on_submit(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip())


class BibleBrowserModal(ModalScreen[None]):
    """Modal browser for reading local Strat Bible Markdown concept files."""

    BINDINGS = [
        Binding("escape", "close", "Close"),
        Binding("b", "close", "Close"),
        Binding("q", "close", "Close"),
    ]

    def __init__(self, store: TradeStore) -> None:
        super().__init__()
        self.store = store
        self._files = store.list_bible_files()

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-box bible-modal"):
            yield Label(
                f"Local Strat Bible ({len(self._files)} concept files) — Esc to close",
                classes="modal-title",
            )
            with Horizontal(classes="bible-split"):
                options = [Option(p.stem.replace("-", " ").title(), id=str(p)) for p in self._files]
                yield OptionList(*options, id="bible-list")
                with VerticalScroll(classes="bible-scroll"):
                    yield Markdown(
                        "_Select a concept on the left to read._"
                        if self._files
                        else "_No local Strat Bible files yet. Run `stratbuddy sync-bible` to download._",
                        id="bible-md",
                    )

    def on_mount(self) -> None:
        ol = self.query_one("#bible-list", OptionList)
        if self._files:
            ol.highlighted = 0
            self._show_file(self._files[0])
        ol.focus()

    def _show_file(self, path: Path) -> None:
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            content = f"Error reading {path}: {exc}"
        self.query_one("#bible-md", Markdown).update(content)

    @on(OptionList.OptionHighlighted, "#bible-list")
    def _on_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option and event.option.id:
            self._show_file(Path(event.option.id))

    @on(OptionList.OptionSelected, "#bible-list")
    def _on_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option and event.option.id:
            self._show_file(Path(event.option.id))

    def action_close(self) -> None:
        self.dismiss(None)


class MemoryModal(ModalScreen[None]):
    """Modal viewer for the live rolling trading memory (memory.md)."""

    BINDINGS = [
        Binding("escape", "close", "Close"),
        Binding("s", "close", "Close"),
        Binding("q", "close", "Close"),
    ]

    def __init__(self, memory_md: str, memory_path: Path) -> None:
        super().__init__()
        self.memory_md = memory_md
        self.memory_path = memory_path

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-box"):
            yield Label(f"Rolling Trading Memory — {self.memory_path}", classes="modal-title")
            with VerticalScroll(classes="memory-scroll"):
                yield Markdown(
                    self.memory_md
                    or "_No rolling trading memory yet. Log your first trade to start tracking patterns._"
                )

    def action_close(self) -> None:
        self.dismiss(None)


class ModelPickerModal(ModalScreen[str | None]):
    """Modal model selector populated live from `agy models`."""

    BINDINGS = [Binding("escape", "dismiss_none", "Close")]

    def __init__(self, current_model: str) -> None:
        super().__init__()
        self.current_model = current_model

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal-box"):
            yield Label(f"Select Model (current: {self.current_model})", classes="modal-title")
            yield Static("Loading models from agy...", id="model-status")
            yield OptionList(id="model-list")

    def on_mount(self) -> None:
        self.run_worker(self._load_models(), exclusive=True)

    async def _load_models(self) -> None:
        models = await list_agy_models()
        if not models:
            models = [
                ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
                ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
                ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
                ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
                ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
            ]
        self.query_one("#model-status", Static).display = False
        ol = self.query_one("#model-list", OptionList)
        ol.clear_options()
        highlight_idx = 0
        for idx, (mid, display) in enumerate(models):
            marker = "* " if mid == self.current_model else "  "
            ol.add_option(Option(f"{marker}{display}  [{mid}]", id=mid))
            if mid == self.current_model:
                highlight_idx = idx
        ol.highlighted = highlight_idx
        ol.focus()

    def action_dismiss_none(self) -> None:
        self.dismiss(None)

    @on(OptionList.OptionSelected, "#model-list")
    def _on_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)


class StratBuddyApp(App[None]):
    """Split-screen terminal trade journal powered by agy with local Strat Bible."""

    CSS = """
    Screen {
        layout: vertical;
    }

    #main-split {
        height: 1fr;
    }

    #left-pane {
        width: 38%;
        min-width: 36;
        border-right: solid $primary-darken-2;
        padding: 0 1;
    }

    #right-pane {
        width: 1fr;
        padding: 0 1;
    }

    .pane-header {
        height: 1;
        background: $surface-lighten-1;
        color: $text;
        padding: 0 1;
        text-style: bold;
    }

    #filter-banner {
        height: auto;
        color: $warning;
        padding: 0 1;
        display: none;
    }

    #filter-banner.visible {
        display: block;
    }

    #entry-tree, #entry-list {
        height: 1fr;
        background: $background;
    }

    EntryListItem {
        padding: 0 1;
        height: auto;
        border-left: thick $surface-lighten-1;
    }

    EntryListItem.reviewed {
        border-left: thick $success-darken-1;
    }

    EntryListItem.--highlight {
        background: $primary-darken-3;
        border-left: thick $accent;
    }

    #status-bar {
        height: 1;
        color: $text-muted;
        padding: 0 1;
    }

    #detail-scroll {
        height: 1fr;
        padding: 1 1;
    }

    #qa-bar {
        height: auto;
        dock: bottom;
        display: none;
        padding: 1 0 0 0;
    }

    #qa-bar.visible {
        display: block;
    }

    .modal-box {
        width: 84%;
        height: 84%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
        margin: 2 4;
    }

    .compact-modal {
        height: 10;
    }

    .modal-title {
        text-style: bold;
        color: $accent;
        padding-bottom: 1;
    }

    .field-label {
        padding-top: 1;
        color: $text-muted;
    }

    .error-text {
        color: $error;
        height: auto;
    }

    .meta-row {
        height: auto;
    }

    #nt-recent {
        height: 6;
        margin-top: 1;
    }

    #nt-note {
        height: 1fr;
        min-height: 6;
    }

    .modal-buttons {
        height: auto;
        padding-top: 1;
    }

    .bible-split {
        height: 1fr;
    }

    #bible-list {
        width: 34%;
        border-right: solid $primary-darken-2;
    }

    .bible-scroll, .memory-scroll {
        height: 1fr;
        padding: 0 1;
    }
    """

    BINDINGS = [
        Binding("n", "new_trade", "New Trade"),
        Binding("a", "ask_question", "Ask"),
        Binding("slash", "ask_question", "Ask", show=False),
        Binding("v", "toggle_view", "Tree/Flat"),
        Binding("f", "open_filter", "Filter"),
        Binding("b", "open_bible", "Bible"),
        Binding("s", "open_memory", "Memory"),
        Binding("m", "open_models", "Model"),
        Binding("r", "regenerate", "Regen"),
        Binding("i", "open_images", "Images"),
        Binding("o", "open_notes", "VS Code"),
        Binding("ctrl+d", "scroll_right_down", "Scroll Down", show=False),
        Binding("ctrl+u", "scroll_right_up", "Scroll Up", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        store: TradeStore,
        config: StratBuddyConfig,
        *,
        initial_entry_id: str | None = None,
        auto_review_entry_id: str | None = None,
    ) -> None:
        super().__init__()
        self.store = store
        self.config = config

        state = self.store.load_state()
        self.view_mode: str = state.view_mode
        self.filter_query: str = ""
        self.all_entries: list[TradeEntry] = self.store.list_entries()
        self.visible_entries: list[TradeEntry] = list(self.all_entries)

        self.selected_entry_id: str | None = initial_entry_id or (
            state.last_entry_id if any(e.entry_id == state.last_entry_id for e in self.all_entries) else None
        )
        if self.selected_entry_id is None and self.all_entries:
            self.selected_entry_id = self.all_entries[0].entry_id

        self._auto_review_entry_id = auto_review_entry_id
        self._active_gen_task: asyncio.Task[None] | None = None
        self._active_gen_id: str | None = None
        self._qa_busy: bool = False

    @property
    def current_entry(self) -> TradeEntry | None:
        if not self.selected_entry_id:
            return None
        for e in self.all_entries:
            if e.entry_id == self.selected_entry_id:
                return e
        return None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Horizontal(id="main-split"):
            with Vertical(id="left-pane"):
                yield Static("", id="left-header", classes="pane-header")
                yield Static("", id="filter-banner")
                yield Tree("Trades", id="entry-tree")
                yield ListView(id="entry-list")
            with Vertical(id="right-pane"):
                yield Static("", id="right-header", classes="pane-header")
                yield Static("", id="status-bar")
                with VerticalScroll(id="detail-scroll"):
                    yield Markdown("", id="detail-md")
                with Vertical(id="qa-bar"):
                    yield Input(
                        placeholder="Ask a follow-up question about this trade (Enter to send, Esc to cancel)...",
                        id="qa-input",
                    )
        yield Footer()

    def on_mount(self) -> None:
        self.title = "StratBuddy"
        self._rebuild_left_pane()
        self._render_current_entry()
        if self._auto_review_entry_id:
            self._start_review(self._auto_review_entry_id)

    def _update_headers(self) -> None:
        mode_label = "Tree" if self.view_mode == "tree" else "Flat"
        self.query_one("#left-header", Static).update(
            f"Journal Entries ({len(self.visible_entries)}) [{mode_label}]"
        )
        self.query_one("#right-header", Static).update(
            f"StratBuddy Review • {self.config.model}"
        )
        entry = self.current_entry
        if entry:
            self.sub_title = f"{entry.date} {entry.display_ticker} ({entry.display_grade}) • {self.config.model}"
        else:
            self.sub_title = f"{self.config.model}"

    def _set_status(self, text: str) -> None:
        self.query_one("#status-bar", Static).update(text)

    def _set_right_markdown(self, md_text: str) -> None:
        self.query_one("#detail-md", Markdown).update(md_text)

    def _rebuild_left_pane(self) -> None:
        self.visible_entries = filter_entries(self.all_entries, self.filter_query)
        banner = self.query_one("#filter-banner", Static)
        if self.filter_query:
            banner.update(f"Filter: '{self.filter_query}' (press 'f' to edit/clear)")
            banner.add_class("visible")
        else:
            banner.remove_class("visible")

        tree = self.query_one("#entry-tree", Tree)
        lv = self.query_one("#entry-list", ListView)

        tree.display = self.view_mode == "tree"
        lv.display = self.view_mode == "flat"

        # Populate Tree (Year -> Month -> ISO Week -> Entry)
        tree.clear()
        tree.show_root = False
        grouped = group_entries_by_date(self.visible_entries)
        for year in sorted(grouped.keys(), reverse=True):
            year_node = tree.root.add(f"{year}", expand=True)
            for month in sorted(grouped[year].keys(), reverse=True):
                month_name = calendar.month_name[month]
                month_node = year_node.add(f"{year}-{month:02d} ({month_name})", expand=True)
                for week in sorted(grouped[year][month].keys(), reverse=True):
                    week_entries = grouped[year][month][week]
                    week_node = month_node.add(f"Week {week:02d} ({len(week_entries)})", expand=True)
                    for entry in week_entries:
                        badge = "* " if entry.review.strip() else "  "
                        week_node.add_leaf(f"{badge}{entry.list_label}", data=entry.entry_id)

        # Populate Flat ListView
        lv.clear()
        selected_idx = 0
        for idx, entry in enumerate(self.visible_entries):
            lv.append(EntryListItem(entry))
            if entry.entry_id == self.selected_entry_id:
                selected_idx = idx

        if self.view_mode == "flat":
            if self.visible_entries:
                lv.index = selected_idx
            lv.focus()
        else:
            tree.focus()

        self._update_headers()

    def _select_entry(self, entry_id: str) -> None:
        if entry_id == self.selected_entry_id and self.current_entry is not None:
            return
        self.selected_entry_id = entry_id
        self.store.save_state(entry_id, self.view_mode)
        self.query_one("#detail-scroll", VerticalScroll).scroll_home(animate=False)
        self._render_current_entry()

    def _render_current_entry(self) -> None:
        self._update_headers()
        entry = self.current_entry
        self._set_right_markdown(render_right_pane_markdown(entry))
        if entry is None:
            self._set_status("Press 'n' to log a new trade, or 'b' to browse the local Strat Bible")
        elif entry.review.strip():
            model_info = f" ({entry.model})" if entry.model else ""
            qa_info = f" • {len(entry.qa_pairs)} Q&A" if entry.qa_pairs else ""
            self._set_status(f"Saved review{model_info}{qa_info} — press 'a' to ask a follow-up question")
        else:
            self._set_status("Pending review — press 'r' to run agy analysis")

    @on(Tree.NodeSelected, "#entry-tree")
    def _on_tree_selected(self, event: Tree.NodeSelected) -> None:
        if isinstance(event.node.data, str):
            self._select_entry(event.node.data)

    @on(Tree.NodeHighlighted, "#entry-tree")
    def _on_tree_highlighted(self, event: Tree.NodeHighlighted) -> None:
        if isinstance(event.node.data, str):
            self._select_entry(event.node.data)

    @on(ListView.Highlighted, "#entry-list")
    def _on_list_highlighted(self, event: ListView.Highlighted) -> None:
        if isinstance(event.item, EntryListItem):
            self._select_entry(event.item.entry.entry_id)

    # --- Review Generation ---

    def _cancel_active_gen(self) -> None:
        if self._active_gen_task and not self._active_gen_task.done():
            self._active_gen_task.cancel()
        self._active_gen_task = None
        self._active_gen_id = None

    def _start_review(self, entry_id: str) -> None:
        self._cancel_active_gen()
        self._active_gen_id = entry_id
        self._active_gen_task = asyncio.create_task(self._run_review(entry_id))

    async def _run_review(self, entry_id: str) -> None:
        entry = self.store.load_entry(entry_id)
        if entry is None:
            return
        model = self.config.model
        rel_images = [f"entries/{entry.entry_id}/images/{img}" for img in entry.images]
        prompt = build_review_prompt(
            config=self.config,
            entry=entry,
            image_rel_paths=rel_images,
            rolling_memory=self.store.load_memory(),
            bible_index=self.store.read_bible_index(),
        )

        is_current = lambda: self.selected_entry_id == entry_id
        if is_current():
            self._set_status(f"Analyzing trade with {model}...")
            self._set_right_markdown(render_right_pane_markdown(entry, streaming_review=""))

        accumulated = ""
        last_render = 0.0

        def on_status(msg: str) -> None:
            if is_current():
                self._set_status(msg)

        def on_delta(delta: str) -> None:
            nonlocal accumulated, last_render
            accumulated += delta
            now = time.monotonic()
            if is_current() and (now - last_render >= 0.08):
                last_render = now
                visible = visible_stream_text(accumulated)
                self._set_right_markdown(
                    render_right_pane_markdown(entry, streaming_review=visible)
                )

        try:
            raw = await stream_agy(
                prompt,
                model=model,
                cwd=self.store.data_dir,
                timeout_seconds=self.config.timeout_seconds,
                on_delta=on_delta,
                on_status=on_status,
            )
        except asyncio.CancelledError:
            return
        except AgyError as exc:
            if is_current():
                self._set_status(f"Error ({model}) — press 'r' to retry or 'm' to switch model")
                self._set_right_markdown(
                    f"### Error generating review\n\n`{exc}`\n\nPress **`r`** to retry or **`m`** to switch models."
                )
            return

        review_text, metadata, new_memory = split_review_output(raw)
        entry.review = review_text
        entry.model = model
        self.store.apply_metadata(entry, metadata)
        self.store.save_entry(entry)
        if new_memory:
            self.store.save_memory(new_memory)
        # Rebuild bible index in case agy created/updated any cross-reference file in bible/
        if self.store.list_bible_files():
            self.store.rebuild_bible_index()

        self.all_entries = self.store.list_entries()
        self._rebuild_left_pane()
        if is_current():
            self._render_current_entry()

    # --- Keybinding Actions ---

    def _is_qa_input_focused(self) -> bool:
        return self.query_one("#qa-input", Input).has_focus

    def action_toggle_view(self) -> None:
        if self._is_qa_input_focused():
            return
        self.view_mode = "flat" if self.view_mode == "tree" else "tree"
        self.store.save_state(self.selected_entry_id or "", self.view_mode)
        self._rebuild_left_pane()
        self._set_status(f"Switched left pane to {self.view_mode} view")

    def action_new_trade(self) -> None:
        if self._is_qa_input_focused():
            return

        def _after_new(result: dict | None) -> None:
            if not result:
                return
            try:
                entry = self.store.create_entry(
                    result["images"],
                    result["note"],
                    ticker=result.get("ticker", ""),
                    outcome=result.get("outcome", ""),
                )
            except Exception as exc:
                self._set_status(f"Failed to create entry: {exc}")
                return
            self.all_entries = self.store.list_entries()
            self.selected_entry_id = entry.entry_id
            self.store.save_state(entry.entry_id, self.view_mode)
            self._rebuild_left_pane()
            self._render_current_entry()
            self._start_review(entry.entry_id)

        self.push_screen(NewTradeModal(self.config.screenshots_dir), _after_new)

    def action_open_filter(self) -> None:
        if self._is_qa_input_focused():
            return

        def _after_filter(query: str | None) -> None:
            if query is not None:
                self.filter_query = query
                self._rebuild_left_pane()

        self.push_screen(FilterModal(self.filter_query), _after_filter)

    def action_open_bible(self) -> None:
        if self._is_qa_input_focused():
            return
        self.push_screen(BibleBrowserModal(self.store))

    def action_open_memory(self) -> None:
        if self._is_qa_input_focused():
            return
        self.push_screen(MemoryModal(self.store.load_memory(), self.store.memory_path))

    def action_open_models(self) -> None:
        if self._is_qa_input_focused():
            return

        def _after_model(selected: str | None) -> None:
            if selected:
                self.config.model = selected
                self._update_headers()
                self._set_status(f"Switched session model to {selected}")

        self.push_screen(ModelPickerModal(self.config.model), _after_model)

    def action_regenerate(self) -> None:
        if self._is_qa_input_focused():
            return
        if self.selected_entry_id:
            self._start_review(self.selected_entry_id)

    def action_open_images(self) -> None:
        if self._is_qa_input_focused():
            return
        entry = self.current_entry
        if entry is None:
            return
        img_paths = [p for p in self.store.entry_image_paths(entry) if p.exists()]
        if not img_paths:
            self._set_status("No screenshot files found for this entry")
            return
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        opened = 0
        for p in img_paths:
            try:
                subprocess.Popen(
                    [opener, str(p)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                opened += 1
            except FileNotFoundError:
                self._set_status(f"Screenshots located at: {self.store.entry_images_dir(entry.entry_id)}")
                return
        self._set_status(f"Opened {opened} screenshot(s)")

    def action_open_notes(self) -> None:
        if self._is_qa_input_focused():
            return
        entry = self.current_entry
        target = self.store.entry_file(entry.entry_id) if entry else self.store.data_dir
        try:
            subprocess.Popen(
                ["code", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._set_status(f"Opened {target} in VS Code")
        except FileNotFoundError:
            self._set_status(f"Saved at: {target}")

    def action_scroll_right_down(self) -> None:
        self.query_one("#detail-scroll", VerticalScroll).scroll_page_down()

    def action_scroll_right_up(self) -> None:
        self.query_one("#detail-scroll", VerticalScroll).scroll_page_up()

    # --- Follow-up Q&A ---

    def action_ask_question(self) -> None:
        if self._qa_busy or self.current_entry is None:
            return
        qa_bar = self.query_one("#qa-bar", Vertical)
        qa_bar.add_class("visible")
        inp = self.query_one("#qa-input", Input)
        inp.value = ""
        inp.focus()

    def on_key(self, event) -> None:
        if event.key == "escape" and self._is_qa_input_focused():
            self._hide_qa_bar()
            event.stop()

    def _hide_qa_bar(self) -> None:
        self.query_one("#qa-bar", Vertical).remove_class("visible")
        if self.view_mode == "tree":
            self.query_one("#entry-tree", Tree).focus()
        else:
            self.query_one("#entry-list", ListView).focus()

    @on(Input.Submitted, "#qa-input")
    def _on_qa_submitted(self, event: Input.Submitted) -> None:
        question = event.value.strip()
        self._hide_qa_bar()
        if not question or self._qa_busy or not self.selected_entry_id:
            return
        asyncio.create_task(self._run_qa(self.selected_entry_id, question))

    async def _run_qa(self, entry_id: str, question: str) -> None:
        self._qa_busy = True
        entry = self.store.load_entry(entry_id)
        if entry is None:
            self._qa_busy = False
            return

        model = self.config.model
        rel_images = [f"entries/{entry.entry_id}/images/{img}" for img in entry.images]
        prompt = build_qa_prompt(
            config=self.config,
            entry=entry,
            image_rel_paths=rel_images,
            rolling_memory=self.store.load_memory(),
            bible_index=self.store.read_bible_index(),
            question=question,
        )

        is_current = lambda: self.selected_entry_id == entry_id
        scroll = self.query_one("#detail-scroll", VerticalScroll)

        if is_current():
            self._set_status(f"Answering follow-up question with {model}...")
            self._set_right_markdown(
                render_right_pane_markdown(entry, pending_question=question, streaming_answer="")
            )
            scroll.scroll_end(animate=False)

        accumulated = ""
        last_render = 0.0

        def on_status(msg: str) -> None:
            if is_current():
                self._set_status(msg)

        def on_delta(delta: str) -> None:
            nonlocal accumulated, last_render
            accumulated += delta
            now = time.monotonic()
            if is_current() and (now - last_render >= 0.08):
                last_render = now
                visible = visible_stream_text(accumulated)
                self._set_right_markdown(
                    render_right_pane_markdown(
                        entry, pending_question=question, streaming_answer=visible
                    )
                )
                scroll.scroll_end(animate=False)

        try:
            raw = await stream_agy(
                prompt,
                model=model,
                cwd=self.store.data_dir,
                timeout_seconds=self.config.timeout_seconds,
                on_delta=on_delta,
                on_status=on_status,
            )
        except AgyError as exc:
            if is_current():
                self._set_status(f"Q&A error ({model}): {exc}")
                self._set_right_markdown(render_right_pane_markdown(entry))
            self._qa_busy = False
            return
        finally:
            self._qa_busy = False

        answer, new_memory = split_qa_output(raw)
        self.store.add_qa(entry, question, answer)
        if new_memory:
            self.store.save_memory(new_memory)
        if self.store.list_bible_files():
            self.store.rebuild_bible_index()

        self.all_entries = self.store.list_entries()
        if is_current():
            self._render_current_entry()
            scroll.scroll_end(animate=False)
