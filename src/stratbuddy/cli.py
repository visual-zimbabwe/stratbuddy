"""CLI entry point for StratBuddy."""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from stratbuddy import __version__
from stratbuddy.bible_sync import sync_strat_bible
from stratbuddy.config import (
    GLOBAL_CONFIG_PATH,
    ensure_global_config,
    load_config,
    load_credentials,
    save_credentials,
)
from stratbuddy.llm import AgyError, build_review_prompt, split_review_output, stream_agy
from stratbuddy.store import MAX_IMAGES, MIN_IMAGES, TradeStore
from stratbuddy.tui import StratBuddyApp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stratbuddy",
        description="Split-screen terminal trade journal powered by agy with local TheStrat Bible and rolling memory.",
    )
    parser.add_argument("-m", "--model", help="Override agy model for this session (default: gemini-4-neon-medium)")
    parser.add_argument("--data-dir", help="Override local StratBuddy data directory (default: ~/Trading/stratbuddy)")
    parser.add_argument("--show-config", action="store_true", help="Create (if missing) and print the global config path")
    parser.add_argument("-v", "--version", action="version", version=f"stratbuddy {__version__}")

    subparsers = parser.add_subparsers(dest="command")

    # `stratbuddy add`
    add_p = subparsers.add_parser("add", help="Add a new trade entry with 1-4 screenshots and a journal note")
    add_p.add_argument(
        "images",
        nargs="+",
        help=f"Paths to {MIN_IMAGES}-{MAX_IMAGES} trade screenshot images",
    )
    add_p.add_argument("--note", help="Journal entry text (opens $EDITOR if omitted)")
    add_p.add_argument("--note-file", help="Path to a text/Markdown file containing the journal entry")
    add_p.add_argument("--ticker", default="", help="Optional ticker override (e.g. NVDA)")
    add_p.add_argument("--outcome", default="", help="Optional outcome override (WIN/LOSS/BREAKEVEN/OPEN)")
    add_p.add_argument("--date", default=None, help="Optional trade date override (YYYY-MM-DD)")
    add_p.add_argument(
        "--no-open",
        action="store_true",
        help="Run agy analysis in the terminal and exit instead of launching the TUI",
    )

    # `stratbuddy sync-bible`
    sync_p = subparsers.add_parser(
        "sync-bible",
        help="Sync https://thestrat.ai/docs/ into local per-concept Markdown files",
    )
    sync_p.add_argument("--headed", action="store_true", help="Open a visible browser window for interactive login")
    sync_p.add_argument("--email", help="Login email for thestrat.ai (overrides credentials.toml)")
    sync_p.add_argument("--password", help="Login password for thestrat.ai (overrides credentials.toml)")
    sync_p.add_argument("--save-credentials", action="store_true", help="Save --email/--password to ~/.config/stratbuddy/credentials.toml")
    sync_p.add_argument("--max-pages", type=int, default=200, help="Maximum documentation pages to crawl (default: 200)")

    return parser


def _read_note_from_editor() -> str:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    with tempfile.NamedTemporaryFile("w+", suffix=".md", delete=False, encoding="utf-8") as tmp:
        tmp.write("# Write your trade journal entry below (lines starting with # are ignored)\n\n")
        tmp_path = Path(tmp.name)
    try:
        subprocess.run([editor, str(tmp_path)], check=False)
        lines = [
            line
            for line in tmp_path.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        ]
        return "\n".join(lines).strip()
    finally:
        tmp_path.unlink(missing_ok=True)


async def _run_cli_review(store: TradeStore, config, entry_id: str) -> int:
    entry = store.load_entry(entry_id)
    if entry is None:
        print(f"Error: Entry not found: {entry_id}", file=sys.stderr)
        return 1

    rel_images = [f"entries/{entry.entry_id}/images/{img}" for img in entry.images]
    prompt = build_review_prompt(
        config=config,
        entry=entry,
        image_rel_paths=rel_images,
        rolling_memory=store.load_memory(),
        bible_index=store.read_bible_index(),
    )

    print(f"Analyzing {entry.entry_id} with {config.model}...", file=sys.stderr)
    try:
        raw = await stream_agy(
            prompt,
            model=config.model,
            cwd=store.data_dir,
            timeout_seconds=config.timeout_seconds,
            on_status=lambda msg: print(f"  {msg}", file=sys.stderr),
        )
    except AgyError as exc:
        print(f"Error running agy: {exc}", file=sys.stderr)
        return 1

    review_text, metadata, new_memory = split_review_output(raw)
    entry.review = review_text
    entry.model = config.model
    store.apply_metadata(entry, metadata)
    out_path = store.save_entry(entry)
    if new_memory:
        store.save_memory(new_memory)
    if store.list_bible_files():
        store.rebuild_bible_index()

    print(review_text)
    print(f"\nSaved trade review to: {out_path}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.show_config:
        cfg_path = ensure_global_config(GLOBAL_CONFIG_PATH)
        print(cfg_path)
        return 0

    cli_overrides: dict = {}
    if args.model:
        cli_overrides["model"] = args.model
    if args.data_dir:
        cli_overrides["data_dir"] = args.data_dir

    config = load_config(cli_overrides=cli_overrides)
    store = TradeStore(config.data_dir)

    if args.command == "sync-bible":
        if args.save_credentials:
            if not args.email or not args.password:
                print("Error: --save-credentials requires both --email and --password.", file=sys.stderr)
                return 1
            cred_path = save_credentials(args.email, args.password, bible_url=config.bible_url)
            print(f"Saved credentials to {cred_path} (permissions 0600).")

        creds = load_credentials(
            email_override=args.email,
            password_override=args.password,
            url_override=config.bible_url,
        )
        try:
            result = asyncio.run(
                sync_strat_bible(
                    store,
                    creds,
                    headed=args.headed,
                    max_pages=args.max_pages,
                )
            )
        except Exception as exc:
            print(f"Error syncing Strat Bible: {exc}", file=sys.stderr)
            return 1
        print(
            f"Sync complete: {result.pages_visited} page(s) visited, "
            f"{result.files_written} concept file(s) written."
        )
        return 0

    if args.command == "add":
        if args.note_file:
            note_path = Path(args.note_file).expanduser()
            if not note_path.exists():
                print(f"Error: Note file not found: {note_path}", file=sys.stderr)
                return 1
            journal_note = note_path.read_text(encoding="utf-8").strip()
        elif args.note:
            journal_note = args.note.strip()
        else:
            journal_note = _read_note_from_editor()

        try:
            entry = store.create_entry(
                args.images,
                journal_note,
                ticker=args.ticker,
                outcome=args.outcome,
                date_str=args.date,
            )
        except Exception as exc:
            print(f"Error creating trade entry: {exc}", file=sys.stderr)
            return 1

        if args.no_open:
            return asyncio.run(_run_cli_review(store, config, entry.entry_id))

        app = StratBuddyApp(
            store,
            config,
            initial_entry_id=entry.entry_id,
            auto_review_entry_id=entry.entry_id,
        )
        app.run()
        return 0

    # Default: launch split-screen TUI
    app = StratBuddyApp(store, config)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
