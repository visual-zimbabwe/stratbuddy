"""Markdown-only persistence layer for StratBuddy trade entries, Strat Bible, memory, and state."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

VALID_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
MIN_IMAGES = 1
MAX_IMAGES = 4

FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?", re.DOTALL)
JOURNAL_RE = re.compile(
    r"<!--\s*stratbuddy:journal:start\s*-->(.*?)<!--\s*stratbuddy:journal:end\s*-->",
    re.DOTALL,
)
REVIEW_RE = re.compile(
    r"<!--\s*stratbuddy:review:start(?:\s+model=([^\s>]+))?\s*-->(.*?)<!--\s*stratbuddy:review:end\s*-->",
    re.DOTALL,
)
QA_RE = re.compile(
    r"<!--\s*stratbuddy:qa:start\s*-->\s*####\s*Q:\s*(.*?)\n(.*?)<!--\s*stratbuddy:qa:end\s*-->",
    re.DOTALL,
)


@dataclass
class QAPair:
    question: str
    answer: str


@dataclass
class TradeEntry:
    entry_id: str
    date: str
    created_at: str
    images: list[str]
    journal_note: str
    ticker: str = ""
    direction: str = ""
    outcome: str = ""
    pnl: str = ""
    timeframes: list[str] = field(default_factory=list)
    strat_setups: list[str] = field(default_factory=list)
    grade: str = ""
    tags: list[str] = field(default_factory=list)
    review: str = ""
    model: str | None = None
    qa_pairs: list[QAPair] = field(default_factory=list)

    @property
    def display_ticker(self) -> str:
        return self.ticker.upper() if self.ticker and self.ticker.upper() != "UNKNOWN" else "TRADE"

    @property
    def display_setup(self) -> str:
        return self.strat_setups[0] if self.strat_setups else "-"

    @property
    def display_outcome(self) -> str:
        return self.outcome.upper() if self.outcome and self.outcome.upper() != "UNKNOWN" else "-"

    @property
    def display_grade(self) -> str:
        return self.grade.upper() if self.grade and self.grade.upper() != "UNKNOWN" else "-"

    @property
    def list_label(self) -> str:
        short_date = self.date[5:] if len(self.date) == 10 else self.date
        return f"{short_date}  {self.display_ticker:<6}  {self.display_setup:<10}  {self.display_outcome:<4}  {self.display_grade}"


@dataclass
class JournalState:
    last_entry_id: str = ""
    view_mode: str = "tree"  # "tree" or "flat"
    updated_at: str = ""


def slugify(value: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^\w\s-]", "", value.lower())
    cleaned = re.sub(r"[-\s]+", "-", cleaned).strip("-_")
    return cleaned[:64] or fallback


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def _normalize_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(value).strip()]


def render_entry_markdown(entry: TradeEntry) -> str:
    """Render a TradeEntry to clean Markdown with YAML frontmatter and comment markers."""
    fm = {
        "entry_id": entry.entry_id,
        "date": entry.date,
        "created_at": entry.created_at,
        "ticker": entry.ticker,
        "direction": entry.direction,
        "outcome": entry.outcome,
        "pnl": entry.pnl,
        "timeframes": entry.timeframes,
        "strat_setups": entry.strat_setups,
        "grade": entry.grade,
        "tags": entry.tags,
        "images": entry.images,
    }
    yaml_str = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    lines: list[str] = [
        "---",
        yaml_str,
        "---",
        "",
        f"# {entry.date} — {entry.display_ticker}",
        "",
        "## Screenshots",
        "",
    ]
    for img in entry.images:
        lines.append(f"- [{img}](images/{img})")
    lines.extend(
        [
            "",
            "## Journal Entry",
            "",
            "<!-- stratbuddy:journal:start -->",
            entry.journal_note.strip(),
            "<!-- stratbuddy:journal:end -->",
            "",
        ]
    )

    if entry.review.strip():
        model_attr = f" model={entry.model}" if entry.model else ""
        lines.extend(
            [
                "## StratBuddy Review",
                "",
                f"<!-- stratbuddy:review:start{model_attr} -->",
                entry.review.strip(),
                "<!-- stratbuddy:review:end -->",
                "",
            ]
        )

    if entry.qa_pairs:
        lines.extend(["## Follow-up Q&A", ""])
        for qa in entry.qa_pairs:
            q_single = " ".join(qa.question.splitlines()).strip()
            lines.extend(
                [
                    "<!-- stratbuddy:qa:start -->",
                    f"#### Q: {q_single}",
                    "",
                    qa.answer.strip(),
                    "<!-- stratbuddy:qa:end -->",
                    "",
                ]
            )

    return "\n".join(lines).rstrip() + "\n"


def parse_entry_markdown(raw: str, fallback_entry_id: str) -> TradeEntry:
    """Parse an entry.md file back into a TradeEntry."""
    fm_data: dict[str, Any] = {}
    body = raw
    fm_match = FRONTMATTER_RE.match(raw)
    if fm_match:
        try:
            loaded = yaml.safe_load(fm_match.group(1))
            if isinstance(loaded, dict):
                fm_data = loaded
        except yaml.YAMLError:
            fm_data = {}
        body = raw[fm_match.end() :]

    journal_match = JOURNAL_RE.search(body)
    journal_note = journal_match.group(1).strip() if journal_match else ""

    review_match = REVIEW_RE.search(body)
    model = review_match.group(1) if review_match else None
    review = review_match.group(2).strip() if review_match else ""

    qa_pairs = [
        QAPair(question=m.group(1).strip(), answer=m.group(2).strip())
        for m in QA_RE.finditer(body)
    ]

    entry_id = str(fm_data.get("entry_id") or fallback_entry_id)
    date_str = str(fm_data.get("date") or fallback_entry_id[:10])
    created_at = str(fm_data.get("created_at") or "")

    return TradeEntry(
        entry_id=entry_id,
        date=date_str,
        created_at=created_at,
        images=_normalize_str_list(fm_data.get("images")),
        journal_note=journal_note,
        ticker=str(fm_data.get("ticker") or ""),
        direction=str(fm_data.get("direction") or ""),
        outcome=str(fm_data.get("outcome") or ""),
        pnl=str(fm_data.get("pnl") or ""),
        timeframes=_normalize_str_list(fm_data.get("timeframes")),
        strat_setups=_normalize_str_list(fm_data.get("strat_setups")),
        grade=str(fm_data.get("grade") or ""),
        tags=_normalize_str_list(fm_data.get("tags")),
        review=review,
        model=model,
        qa_pairs=qa_pairs,
    )


class TradeStore:
    """Manages trade entries, screenshots, rolling memory, Bible files, and UI state."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir.expanduser()
        self.entries_dir = self.data_dir / "entries"
        self.bible_dir = self.data_dir / "bible"
        self.memory_path = self.data_dir / "memory.md"
        self.state_path = self.data_dir / "state.json"
        self.bible_index_path = self.bible_dir / "index.md"
        self.entries_dir.mkdir(parents=True, exist_ok=True)
        self.bible_dir.mkdir(parents=True, exist_ok=True)

    # --- Entry Paths ---

    def entry_dir(self, entry_id: str) -> Path:
        return self.entries_dir / entry_id

    def entry_file(self, entry_id: str) -> Path:
        return self.entry_dir(entry_id) / "entry.md"

    def entry_images_dir(self, entry_id: str) -> Path:
        return self.entry_dir(entry_id) / "images"

    def entry_image_paths(self, entry: TradeEntry) -> list[Path]:
        img_dir = self.entry_images_dir(entry.entry_id)
        return [img_dir / name for name in entry.images]

    # --- Entry CRUD ---

    def _next_entry_id(self, date_str: str, ticker: str) -> str:
        slug = slugify(ticker, fallback="trade").upper()
        prefix = f"{date_str}-{slug}-"
        seq = 1
        while (self.entries_dir / f"{prefix}{seq:02d}").exists():
            seq += 1
        return f"{prefix}{seq:02d}"

    def create_entry(
        self,
        image_paths: list[Path | str],
        journal_note: str,
        *,
        ticker: str = "",
        outcome: str = "",
        date_str: str | None = None,
    ) -> TradeEntry:
        """Validate and copy 1-4 screenshots, then create a new TradeEntry on disk."""
        if not (MIN_IMAGES <= len(image_paths) <= MAX_IMAGES):
            raise ValueError(
                f"Each trade requires between {MIN_IMAGES} and {MAX_IMAGES} screenshots (got {len(image_paths)})."
            )
        if not journal_note.strip():
            raise ValueError("Journal note cannot be empty.")

        resolved_sources: list[Path] = []
        for raw_p in image_paths:
            p = Path(raw_p).expanduser().resolve()
            if not p.exists() or not p.is_file():
                raise FileNotFoundError(f"Screenshot file not found: {p}")
            if p.suffix.lower() not in VALID_IMAGE_EXTS:
                raise ValueError(
                    f"Unsupported image format '{p.suffix}' for {p.name}. "
                    f"Supported: {', '.join(sorted(VALID_IMAGE_EXTS))}"
                )
            resolved_sources.append(p)

        now = datetime.now(timezone.utc)
        entry_date = date_str or datetime.now().strftime("%Y-%m-%d")
        entry_id = self._next_entry_id(entry_date, ticker)

        img_dir = self.entry_images_dir(entry_id)
        img_dir.mkdir(parents=True, exist_ok=True)

        copied_names: list[str] = []
        for idx, src in enumerate(resolved_sources, start=1):
            dest_name = f"{idx:02d}{src.suffix.lower()}"
            shutil.copy2(src, img_dir / dest_name)
            copied_names.append(dest_name)

        entry = TradeEntry(
            entry_id=entry_id,
            date=entry_date,
            created_at=now.isoformat(),
            images=copied_names,
            journal_note=journal_note.strip(),
            ticker=ticker.strip().upper(),
            outcome=outcome.strip().upper(),
        )
        self.save_entry(entry)
        return entry

    def save_entry(self, entry: TradeEntry) -> Path:
        path = self.entry_file(entry.entry_id)
        _atomic_write(path, render_entry_markdown(entry))
        return path

    def load_entry(self, entry_id: str) -> TradeEntry | None:
        path = self.entry_file(entry_id)
        if not path.exists():
            return None
        return parse_entry_markdown(path.read_text(encoding="utf-8"), entry_id)

    def list_entries(self) -> list[TradeEntry]:
        """Return all trade entries sorted newest-first."""
        entries: list[TradeEntry] = []
        if not self.entries_dir.exists():
            return entries
        for child in self.entries_dir.iterdir():
            if not child.is_dir():
                continue
            md_path = child / "entry.md"
            if not md_path.exists():
                continue
            try:
                entries.append(parse_entry_markdown(md_path.read_text(encoding="utf-8"), child.name))
            except Exception:
                continue
        entries.sort(key=lambda e: (e.date, e.created_at, e.entry_id), reverse=True)
        return entries

    def apply_metadata(self, entry: TradeEntry, meta: dict[str, Any]) -> None:
        """Apply extracted metadata from agy to an entry without erasing explicit user overrides."""
        if not meta:
            return
        for field_name in ("ticker", "direction", "outcome", "pnl", "grade"):
            val = meta.get(field_name)
            if val is not None and str(val).strip() and str(val).strip().upper() != "UNKNOWN":
                cleaned = str(val).strip()
                if field_name in ("ticker", "direction", "outcome", "grade"):
                    cleaned = cleaned.upper()
                setattr(entry, field_name, cleaned)
        if meta.get("date") and re.match(r"^\d{4}-\d{2}-\d{2}$", str(meta["date"]).strip()):
            entry.date = str(meta["date"]).strip()
        if meta.get("timeframes"):
            entry.timeframes = _normalize_str_list(meta["timeframes"])
        if meta.get("strat_setups"):
            entry.strat_setups = _normalize_str_list(meta["strat_setups"])
        if meta.get("tags"):
            entry.tags = _normalize_str_list(meta["tags"])

    def add_qa(self, entry: TradeEntry, question: str, answer: str) -> TradeEntry:
        entry.qa_pairs.append(QAPair(question=question.strip(), answer=answer.strip()))
        self.save_entry(entry)
        return entry

    # --- Rolling Memory (memory.md) ---

    def load_memory(self) -> str:
        if self.memory_path.exists():
            return self.memory_path.read_text(encoding="utf-8").strip()
        return ""

    def save_memory(self, memory_text: str) -> None:
        cleaned = memory_text.strip()
        if not cleaned:
            return
        if cleaned.startswith("# "):
            content = cleaned + "\n"
        else:
            content = "# Rolling Trading Memory\n\n" + cleaned + "\n"
        _atomic_write(self.memory_path, content)

    # --- UI State (state.json) ---

    def load_state(self) -> JournalState:
        if self.state_path.exists():
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                view_mode = str(data.get("view_mode", "tree"))
                if view_mode not in ("tree", "flat"):
                    view_mode = "tree"
                return JournalState(
                    last_entry_id=str(data.get("last_entry_id", "")),
                    view_mode=view_mode,
                    updated_at=str(data.get("updated_at", "")),
                )
            except (ValueError, KeyError, json.JSONDecodeError):
                pass
        return JournalState()

    def save_state(self, last_entry_id: str, view_mode: str = "tree") -> None:
        state = {
            "last_entry_id": last_entry_id,
            "view_mode": view_mode if view_mode in ("tree", "flat") else "tree",
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _atomic_write(self.state_path, json.dumps(state, indent=2) + "\n")

    # --- Local Strat Bible (bible/*.md) ---

    def list_bible_files(self) -> list[Path]:
        if not self.bible_dir.exists():
            return []
        return sorted(
            p for p in self.bible_dir.glob("*.md") if p.name != "index.md"
        )

    def read_bible_index(self) -> str:
        if self.bible_index_path.exists():
            return self.bible_index_path.read_text(encoding="utf-8").strip()
        return ""

    def write_bible_page(
        self,
        slug: str,
        title: str,
        markdown_body: str,
        *,
        source_url: str = "",
    ) -> Path:
        safe_slug = slugify(slug, fallback="concept")
        path = self.bible_dir / f"{safe_slug}.md"
        lines = [f"# {title.strip()}", ""]
        if source_url:
            lines.extend([f"Source: {source_url}", ""])
        lines.append(markdown_body.strip())
        _atomic_write(path, "\n".join(lines).rstrip() + "\n")
        return path

    def rebuild_bible_index(self) -> Path:
        """Scan bible/*.md and write a concise catalog to bible/index.md."""
        files = self.list_bible_files()
        lines = [
            "# TheStrat Local Bible Index",
            "",
            "Use this catalog to select only the relevant concept files for a trade review.",
            "",
        ]
        if not files:
            lines.append("_No local Strat Bible files yet. Run `stratbuddy sync-bible` to download._")
        else:
            for path in files:
                title = path.stem.replace("-", " ").title()
                summary = ""
                for raw_line in path.read_text(encoding="utf-8").splitlines():
                    stripped = raw_line.strip()
                    if not stripped:
                        continue
                    if stripped.startswith("# "):
                        title = stripped[2:].strip()
                        continue
                    if stripped.startswith("Source:") or stripped.startswith("<!--"):
                        continue
                    summary = stripped[:140]
                    break
                desc = f" — {summary}" if summary else ""
                lines.append(f"- `bible/{path.name}`: **{title}**{desc}")
        _atomic_write(self.bible_index_path, "\n".join(lines).rstrip() + "\n")
        return self.bible_index_path
