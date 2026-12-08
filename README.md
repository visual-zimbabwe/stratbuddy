# StratBuddy

StratBuddy is a split-screen terminal trade journal built with Textual and powered by the `agy` CLI. For each trade, you attach 1-4 chart or execution screenshots and a journal entry; `agy` analyzes the trade against your local copy of TheStrat methodology documentation (`https://thestrat.ai/docs/`), grades the setup/execution, saves everything as local Markdown, and maintains a rolling trading memory to catch repeating leaks and winning setups across trades.

## Technical Nuggets to Know Before Installing

- **Requires `agy` CLI on `PATH`**: StratBuddy invokes `agy --model gemini-4-neon-medium --dangerously-skip-permissions --disable-slash-commands --output-format stream-json -p <prompt>` with `cwd=~/Trading/stratbuddy`. Ensure `agy` is installed and authenticated before running StratBuddy.
- **Local Strat Bible (`sync-bible`)**: Run `stratbuddy sync-bible` once to crawl `https://thestrat.ai/docs/` using Playwright and archive it as short, per-concept Markdown files under `~/Trading/stratbuddy/bible/` with a `bible/index.md` catalog. After syncing, trade reviews run offline against your local Bible, and `agy` can create or update cross-reference notes directly inside `bible/`.
- **Credentials stay outside git**: Login credentials for `thestrat.ai` are stored in `~/.config/stratbuddy/credentials.toml` with `0600` file permissions (or supplied via `STRATBUDDY_EMAIL` and `STRATBUDDY_PASSWORD` environment variables). Never commit credentials to a repository.
- **Self-contained Markdown storage (no database)**: Every trade entry lives in `~/Trading/stratbuddy/entries/<YYYY-MM-DD>-<TICKER>-<NN>/` with an `entry.md` (YAML frontmatter + HTML comment markers `<!-- stratbuddy:... -->`) and copied screenshots in `images/01.png`..`04.png`. Moving or deleting original screenshots in `~/Downloads` or `~/Pictures/Screenshots` will not break your journal.
- **Zero-friction metadata extraction**: Only 1-4 screenshots and a journal note are required. `agy` extracts `ticker`, `date`, `direction`, `outcome`, `pnl`, `timeframes`, `strat_setups`, `grade` (`A+` to `F`), and `tags` via a hidden `---METADATA---` block stripped from the live stream.
- **Rolling trading memory**: After each trade (and after insightful follow-up Q&A), `agy` updates `~/Trading/stratbuddy/memory.md` via a hidden `---ROLLING_MEMORY---` block tracking winning setups, repeating mistakes/leaks, discipline patterns, and ticker/timeframe tendencies.
- **Stateless per-turn `agy` calls**: Each trade review and follow-up Q&A runs as a clean `agy -p` turn with full context (entry, screenshots, prior Q&As, and `memory.md`), so switching models mid-session with `m` or regenerating with `r` works reliably.
- **Subprocess timeout and live status**: Defaults to `timeout_seconds = 180` to accommodate multi-image inspection and Bible lookups, with live tool-activity updates in the status bar (`Reading 01.png...`, `Reading bible/ftfc.md...`, `Streaming response...`).

## Prerequisites

- Python `>=3.11`
- [`uv`](https://docs.astral.sh/uv/)
- `agy` CLI installed, authenticated, and on `PATH`
- Chromium for Playwright (required only for `stratbuddy sync-bible`)

## Setup on a New Machine

1. Clone the repository:

```bash
git clone https://github.com/visual-zimbabwe/stratbuddy.git
cd stratbuddy
```

2. Install `stratbuddy` globally with `uv`:

```bash
# Editable install (picks up local source edits immediately)
uv tool install -e .

# Or standard install
uv tool install .
```

3. Install Playwright's Chromium browser (for `sync-bible`):

```bash
uv run playwright install chromium
```

4. Sync the local Strat Methodology Bible (saves credentials to `~/.config/stratbuddy/credentials.toml` with `0600` permissions):

```bash
stratbuddy sync-bible --email "you@example.com" --password "your-password" --save-credentials
```

If `thestrat.ai` requires interactive sign-in or MFA, run with a visible browser window:

```bash
stratbuddy sync-bible --headed
```

## Usage Examples

Launch the split-screen TUI:

```bash
stratbuddy
```

Add a trade from the shell with 1-4 screenshots and open the TUI to stream the review:

```bash
stratbuddy add ~/Pictures/Screenshots/nvda-15m.png ~/Pictures/Screenshots/nvda-fill.png \
  --note "Took 2-1-2u long above 15m high with FTFC green on 5m/15m/60m. Exited at prior day high for +2.1R."
```

Add a trade and print the review in the terminal without opening the TUI:

```bash
stratbuddy add chart1.png --note-file trade.txt --ticker NVDA --outcome WIN --no-open
```

Override the `agy` model for a session:

```bash
stratbuddy -m gemini-4-neon-high
```

Print the global configuration file path:

```bash
stratbuddy --show-config
```

## Keyboard Shortcuts

| Key | Action |
| --- | --- |
| `n` | Log a new trade (1-4 screenshots + journal entry, with recent screenshot picker) |
| `a` or `/` | Ask a follow-up question about the selected trade (`Enter` to send, `Esc` to cancel) |
| `v` | Toggle left pane between Year/Month/Week Tree View and Flat Chronological List |
| `f` | Filter entries by ticker, setup, outcome, grade, tag, or text |
| `b` | Open the Local Strat Bible browser (`bible/*.md`) |
| `s` | View the Rolling Trading Memory (`memory.md`) |
| `m` | Open live model picker (`agy models`, session-only switch) |
| `r` | Regenerate `agy` review for the selected trade |
| `i` | Open the selected trade's screenshots in your system image viewer |
| `o` | Open the selected trade's `entry.md` in VS Code (`code`) |
| `Ctrl+d` / `Ctrl+u` | Scroll the right review pane down / up |
| `q` | Quit |

## Configuration

Running `stratbuddy` (or `stratbuddy --show-config`) creates `~/.config/stratbuddy/config.toml`:

```toml
model = "gemini-4-neon-medium"
data_dir = "/home/<user>/Trading/stratbuddy"
screenshots_dir = "/home/<user>/Pictures/Screenshots"
timeout_seconds = 180
bible_url = "https://thestrat.ai/docs/"
```

Optional `review_prompt` and `qa_prompt` keys can also be set in `config.toml` to customize `agy`'s coaching prompts.

## Local Data Layout

```text
~/Trading/stratbuddy/
├── memory.md                       # Rolling trading memory (edge, leaks, discipline patterns)
├── state.json                      # Last selected entry and view mode (tree/flat)
├── bible/
│   ├── index.md                    # Concise catalog of all Strat concept files
│   └── <concept-slug>.md           # Short, focused per-concept Strat Bible notes
└── entries/
    └── YYYY-MM-DD-<TICKER>-<NN>/
        ├── entry.md                # Frontmatter, journal note, agy review, Q&A thread
        └── images/                 # Self-contained copies of 1-4 attached screenshots
```

## Development and Testing

```bash
uv sync --extra dev
uv run pytest -v
```
