"""Configuration and credential management for StratBuddy."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomli_w

DEFAULT_MODEL = "gemini-4-neon-medium"
DEFAULT_DATA_DIR = Path.home() / "Trading" / "stratbuddy"
DEFAULT_SCREENSHOTS_DIR = Path.home() / "Pictures" / "Screenshots"
GLOBAL_CONFIG_PATH = Path.home() / ".config" / "stratbuddy" / "config.toml"
CREDENTIALS_PATH = Path.home() / ".config" / "stratbuddy" / "credentials.toml"
DEFAULT_TIMEOUT_SECONDS = 180
DEFAULT_BIBLE_URL = "https://thestrat.ai/docs/"

DEFAULT_REVIEW_PROMPT = """\
You are StratBuddy, a sharp, disciplined trading coach grounded in TheStrat methodology (Rob Smith's TheStrat).
You are running inside the StratBuddy data directory.

TOOL RULES:
- Use your file-reading tool to inspect ALL attached trade screenshot images listed below.
- Read `bible/index.md` first, then read ONLY the relevant short concept files in `bible/` that apply to this trade.
- If you discover a useful cross-reference, nuance, or recurring setup pattern worth capturing in the local Strat Bible, you may create or update a short focused `.md` file inside `bible/` ONLY. Do NOT edit or delete any files outside `bible/` (never modify `entries/`, `memory.md`, or `state.json`), and do NOT run shell commands.

OUTPUT FORMAT (Markdown text only):
Write these exact 5 sections:
1. `### Trade Summary`
   Concise synthesis of the ticker, timeframe(s), entry/exit, direction, outcome, and trader's thesis from the screenshots and journal note.
2. `### Chart & Execution Breakdown`
   Analyze what the screenshots actually show: Strat scenario numbers (1, 2u, 2d, 3), Full Timeframe Continuity (FTFC), broadening formations, actionable signals (2-1-2, 3-1-2, 2-2, rev strat, etc.), magnitude/targets, stop placement, and execution timing.
3. `### TheStrat Bible Notes`
   Connect the trade directly to TheStrat rules and cite the exact local Bible files you referenced (e.g., `bible/full-timeframe-continuity.md`).
4. `### Pattern & Edge Check`
   Compare this trade against the Rolling Trading Memory below. Explicitly call out any repeating mistakes/leaks OR setups/habits where the trader is consistently building an edge.
5. `### Key Takeaway & Next-Time Rule`
   One concrete, actionable rule to carry into the next trading session.

After section 5, output a line containing ONLY:
---METADATA---
followed by a YAML block (no code fences) with the extracted fields:
ticker: <SYMBOL or UNKNOWN>
date: <YYYY-MM-DD>
direction: <LONG | SHORT | UNKNOWN>
outcome: <WIN | LOSS | BREAKEVEN | OPEN | UNKNOWN>
pnl: <e.g. +$420 or +2.1R or empty>
timeframes: <comma-separated, e.g. 5m, 15m, 60m, D>
strat_setups: <comma-separated, e.g. 2-1-2u, FTFC>
grade: <A+ | A | B | C | D | F>
tags: <comma-separated short tags>

After the metadata block, output a line containing ONLY:
---ROLLING_MEMORY---
Then write an updated, concise rolling trading memory (target 300-500 words max) using these exact sections:
- **Winning Setups & Edge**: Setups, timeframes, and behaviors consistently producing good trades.
- **Repeating Mistakes & Leaks**: Recurring errors, rule breaks, or setups that keep losing.
- **Discipline & Psychology Patterns**: Emotional triggers, sizing, patience, and execution habits.
- **Ticker & Timeframe Tendencies**: Notable performance patterns by symbol or timeframe.
- **Recent Trade Lead-in**: 1-2 sentences summarizing this trade so the next review connects seamlessly.
"""

DEFAULT_QA_PROMPT = """\
You are StratBuddy, a sharp, disciplined trading coach grounded in TheStrat methodology answering the trader's follow-up question about a journaled trade.

TOOL RULES:
- You may read the attached screenshot images and any relevant local `bible/*.md` files if needed to answer accurately.
- If this Q&A uncovers a lasting Strat concept note worth adding to `bible/`, you may create/update a short focused `.md` file inside `bible/` ONLY. Do NOT edit files outside `bible/` and do NOT run shell commands.

Answer the trader's question directly, concisely, and concretely with TheStrat terminology and local `bible/<file>.md` citations where relevant.

If (and only if) this Q&A reveals a new recurring habit, psychological insight, or edge refinement worth remembering for future trades, end your response with a line containing ONLY:
---ROLLING_MEMORY---
followed by the updated concise rolling trading memory (300-500 words max). Otherwise, do NOT include that marker.
"""


@dataclass
class StratBuddyConfig:
    model: str = DEFAULT_MODEL
    data_dir: Path = field(default_factory=lambda: DEFAULT_DATA_DIR)
    screenshots_dir: Path = field(default_factory=lambda: DEFAULT_SCREENSHOTS_DIR)
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    bible_url: str = DEFAULT_BIBLE_URL
    review_prompt: str = DEFAULT_REVIEW_PROMPT
    qa_prompt: str = DEFAULT_QA_PROMPT


@dataclass
class StratCredentials:
    email: str = ""
    password: str = ""
    bible_url: str = DEFAULT_BIBLE_URL


def ensure_global_config(config_path: Path = GLOBAL_CONFIG_PATH) -> Path:
    """Create ~/.config/stratbuddy/config.toml with defaults if missing."""
    if not config_path.exists():
        config_path.parent.mkdir(parents=True, exist_ok=True)
        defaults = StratBuddyConfig()
        data = {
            "model": defaults.model,
            "data_dir": str(defaults.data_dir),
            "screenshots_dir": str(defaults.screenshots_dir),
            "timeout_seconds": defaults.timeout_seconds,
            "bible_url": defaults.bible_url,
        }
        header = (
            "# StratBuddy global configuration\n"
            "# Optional prompt overrides:\n"
            '#   review_prompt = """..."""\n'
            '#   qa_prompt = """..."""\n\n'
        )
        config_path.write_text(header + tomli_w.dumps(data), encoding="utf-8")
    return config_path


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def _apply_dict(cfg: StratBuddyConfig, data: dict[str, Any]) -> None:
    if "model" in data and data["model"]:
        cfg.model = str(data["model"])
    if "data_dir" in data and data["data_dir"]:
        cfg.data_dir = Path(str(data["data_dir"])).expanduser()
    if "screenshots_dir" in data and data["screenshots_dir"]:
        cfg.screenshots_dir = Path(str(data["screenshots_dir"])).expanduser()
    if "timeout_seconds" in data and data["timeout_seconds"] is not None:
        cfg.timeout_seconds = max(15, int(data["timeout_seconds"]))
    if "bible_url" in data and data["bible_url"]:
        cfg.bible_url = str(data["bible_url"])
    if "review_prompt" in data and data["review_prompt"]:
        cfg.review_prompt = str(data["review_prompt"])
    if "qa_prompt" in data and data["qa_prompt"]:
        cfg.qa_prompt = str(data["qa_prompt"])


def load_config(
    *,
    global_config_path: Path = GLOBAL_CONFIG_PATH,
    cli_overrides: dict[str, Any] | None = None,
    create_if_missing: bool = True,
) -> StratBuddyConfig:
    """Load merged config: defaults -> global config -> CLI overrides."""
    if create_if_missing:
        ensure_global_config(global_config_path)
    cfg = StratBuddyConfig()
    _apply_dict(cfg, _read_toml(global_config_path))
    if cli_overrides:
        _apply_dict(cfg, cli_overrides)
    return cfg


def save_credentials(
    email: str,
    password: str,
    *,
    bible_url: str = DEFAULT_BIBLE_URL,
    credentials_path: Path = CREDENTIALS_PATH,
) -> Path:
    """Save thestrat.ai login credentials outside git with 0600 permissions."""
    credentials_path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "email": email,
        "password": password,
        "bible_url": bible_url,
    }
    credentials_path.write_text(
        "# StratBuddy credentials for thestrat.ai/docs (never commit this file)\n"
        + tomli_w.dumps(data),
        encoding="utf-8",
    )
    os.chmod(credentials_path, 0o600)
    return credentials_path


def load_credentials(
    *,
    credentials_path: Path = CREDENTIALS_PATH,
    email_override: str | None = None,
    password_override: str | None = None,
    url_override: str | None = None,
) -> StratCredentials:
    """Load credentials from file, env vars (STRATBUDDY_EMAIL/PASSWORD), and CLI overrides."""
    data = _read_toml(credentials_path)
    email = (
        email_override
        or os.environ.get("STRATBUDDY_EMAIL")
        or str(data.get("email", ""))
    )
    password = (
        password_override
        or os.environ.get("STRATBUDDY_PASSWORD")
        or str(data.get("password", ""))
    )
    bible_url = (
        url_override
        or os.environ.get("STRATBUDDY_BIBLE_URL")
        or str(data.get("bible_url", DEFAULT_BIBLE_URL))
    )
    return StratCredentials(email=email, password=password, bible_url=bible_url)
