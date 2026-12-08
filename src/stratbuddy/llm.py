"""Async agy CLI streaming client, prompt builders, and output splitters for StratBuddy."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Callable

import yaml

from stratbuddy.config import StratBuddyConfig
from stratbuddy.store import TradeEntry

METADATA_DELIMITER = "---METADATA---"
MEMORY_DELIMITER = "---ROLLING_MEMORY---"
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class AgyError(RuntimeError):
    """Raised when an agy subprocess fails or times out."""


def visible_stream_text(accumulated: str) -> str:
    """Return streamed text before hidden metadata/memory delimiters without flickering."""
    cut_positions = [
        idx
        for delim in (METADATA_DELIMITER, MEMORY_DELIMITER)
        if (idx := accumulated.find(delim)) != -1
    ]
    if cut_positions:
        return accumulated[: min(cut_positions)].rstrip()

    # Hide any partial delimiter prefix at the tail (e.g., "---META" or "---ROLL")
    for delim in (METADATA_DELIMITER, MEMORY_DELIMITER):
        max_check = min(len(accumulated), len(delim) - 1)
        for prefix_len in range(max_check, 0, -1):
            if accumulated.endswith(delim[:prefix_len]):
                return accumulated[:-prefix_len].rstrip()
    return accumulated


def split_review_output(raw_text: str) -> tuple[str, dict[str, Any], str | None]:
    """Split raw agy review output into (visible_review, metadata_dict, rolling_memory_or_None)."""
    review_part = raw_text
    meta_part = ""
    memory_part: str | None = None

    if MEMORY_DELIMITER in review_part:
        before_mem, mem = review_part.split(MEMORY_DELIMITER, 1)
        review_part = before_mem
        memory_part = mem.strip() or None

    if METADATA_DELIMITER in review_part:
        before_meta, meta = review_part.split(METADATA_DELIMITER, 1)
        review_part = before_meta
        meta_part = meta.strip()

    metadata: dict[str, Any] = {}
    if meta_part:
        # Strip accidental code fences if the model wrapped YAML
        cleaned_meta = re.sub(r"^```(?:yaml)?\s*|\s*```$", "", meta_part.strip(), flags=re.IGNORECASE)
        try:
            parsed = yaml.safe_load(cleaned_meta)
            if isinstance(parsed, dict):
                metadata = parsed
        except yaml.YAMLError:
            metadata = {}

    return review_part.strip(), metadata, memory_part


def split_qa_output(raw_text: str) -> tuple[str, str | None]:
    """Split raw agy Q&A output into (visible_answer, rolling_memory_or_None)."""
    if MEMORY_DELIMITER not in raw_text:
        return raw_text.strip(), None
    answer, mem = raw_text.split(MEMORY_DELIMITER, 1)
    return answer.strip(), (mem.strip() or None)


def build_review_prompt(
    *,
    config: StratBuddyConfig,
    entry: TradeEntry,
    image_rel_paths: list[str],
    rolling_memory: str,
    bible_index: str,
) -> str:
    """Construct the full prompt for analyzing a trade entry with screenshots and local Strat Bible."""
    parts = [config.review_prompt.strip(), ""]
    parts.append(f"Entry ID: {entry.entry_id}")
    parts.append(f"Date: {entry.date}")
    if entry.ticker:
        parts.append(f"User-provided Ticker: {entry.ticker}")
    if entry.outcome:
        parts.append(f"User-provided Outcome: {entry.outcome}")
    parts.append("")

    parts.append("=== ATTACHED TRADE SCREENSHOTS (READ ALL OF THESE IMAGES) ===")
    for rel in image_rel_paths:
        parts.append(f"- {rel}")
    parts.append("")

    parts.append("=== LOCAL STRAT BIBLE INDEX (bible/index.md) ===")
    parts.append(
        bible_index.strip()
        if bible_index.strip()
        else "(No local Strat Bible synced yet. Rely on core TheStrat methodology and optionally create short concept files in bible/.)"
    )
    parts.append("")

    parts.append("=== ROLLING TRADING MEMORY SO FAR (memory.md) ===")
    parts.append(
        rolling_memory.strip()
        if rolling_memory.strip()
        else "(First journaled trade — no prior trading memory yet.)"
    )
    parts.append("")

    parts.append("=== TRADER'S JOURNAL ENTRY ===")
    parts.append(entry.journal_note.strip())
    return "\n".join(parts)


def build_qa_prompt(
    *,
    config: StratBuddyConfig,
    entry: TradeEntry,
    image_rel_paths: list[str],
    rolling_memory: str,
    bible_index: str,
    question: str,
) -> str:
    """Construct the full prompt for answering a follow-up question on a trade entry."""
    parts = [config.qa_prompt.strip(), ""]
    parts.append(f"Entry ID: {entry.entry_id} ({entry.date} — {entry.display_ticker})")
    parts.append("")

    parts.append("=== ATTACHED TRADE SCREENSHOTS (relative to workspace) ===")
    for rel in image_rel_paths:
        parts.append(f"- {rel}")
    parts.append("")

    if bible_index.strip():
        parts.append("=== LOCAL STRAT BIBLE INDEX ===")
        parts.append(bible_index.strip())
        parts.append("")

    if rolling_memory.strip():
        parts.append("=== ROLLING TRADING MEMORY SO FAR ===")
        parts.append(rolling_memory.strip())
        parts.append("")

    parts.append("=== TRADER'S JOURNAL ENTRY ===")
    parts.append(entry.journal_note.strip())
    parts.append("")

    if entry.review.strip():
        parts.append("=== STRATBUDDY REVIEW ALREADY SHOWN ===")
        parts.append(entry.review.strip())
        parts.append("")

    if entry.qa_pairs:
        parts.append("=== PRIOR FOLLOW-UP Q&A ON THIS TRADE ===")
        for qa in entry.qa_pairs:
            parts.append(f"Q: {qa.question}")
            parts.append(f"A: {qa.answer}")
            parts.append("")

    parts.append("=== TRADER'S NEW QUESTION ===")
    parts.append(question.strip())
    return "\n".join(parts)


def format_tool_status(step_update: dict[str, Any]) -> str | None:
    """Extract a human-friendly live progress message from an agy step_update event."""
    step_type = str(step_update.get("step_type") or "")
    if not step_type or step_type == "agent_response":
        return None

    tool_name = str(
        step_update.get("tool_name")
        or step_update.get("name")
        or step_update.get("tool")
        or ""
    ).lower()

    # Try to find a file path in common payload shapes
    target = ""
    for key in ("path", "file_path", "Path", "target"):
        if step_update.get(key):
            target = str(step_update[key])
            break
    if not target:
        args = step_update.get("arguments") or step_update.get("input") or step_update.get("args")
        if isinstance(args, dict):
            for key in ("Path", "path", "file_path", "FilePath"):
                if args.get(key):
                    target = str(args[key])
                    break
        elif isinstance(args, str):
            m = re.search(r'"(?:Path|path|file_path)"\s*:\s*"([^"]+)"', args)
            if m:
                target = m.group(1)

    short_target = Path(target).name if target else ""
    if target and "bible/" in target.replace("\\", "/"):
        short_target = "bible/" + Path(target).name

    if "read" in tool_name or "view" in tool_name or "read" in step_type:
        return f"Reading {short_target}..." if short_target else "Reading files..."
    if "write" in tool_name or "edit" in tool_name:
        return f"Updating {short_target}..." if short_target else "Updating local Bible..."
    if "thinking" in step_type or "thought" in step_type:
        return "Thinking..."
    if tool_name:
        return f"Using {tool_name}..."
    return None


async def stream_agy(
    prompt: str,
    *,
    model: str,
    cwd: Path,
    timeout_seconds: int = 180,
    on_delta: Callable[[str], None] | None = None,
    on_status: Callable[[str], None] | None = None,
) -> str:
    """Invoke `agy` in print stream-json mode scoped to cwd and stream deltas + tool status."""
    cmd = [
        "agy",
        "--model",
        model,
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--output-format",
        "stream-json",
        "-p",
        prompt,
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=10 * 1024 * 1024,
    )

    chunks: list[str] = []
    final_response: str | None = None
    error_message: str | None = None
    streaming_started = False

    async def _read_stdout() -> None:
        nonlocal final_response, error_message, streaming_started
        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = event.get("event")
            if ev_type == "step_update":
                su = event.get("step_update") or {}
                if su.get("step_type") == "agent_response":
                    delta = su.get("text_delta")
                    if delta:
                        if not streaming_started:
                            streaming_started = True
                            if on_status is not None:
                                on_status(f"Streaming response with {model}...")
                        chunks.append(delta)
                        if on_delta is not None:
                            on_delta(delta)
                else:
                    status_msg = format_tool_status(su)
                    if status_msg and on_status is not None:
                        on_status(status_msg)
            elif ev_type == "result":
                res = event.get("result") or {}
                status = res.get("status")
                if status == "SUCCESS":
                    resp = res.get("response")
                    if isinstance(resp, str) and resp:
                        final_response = resp
                else:
                    error_message = str(
                        res.get("error") or res.get("response") or f"agy status: {status}"
                    )

    try:
        await asyncio.wait_for(_read_stdout(), timeout=timeout_seconds)
        await asyncio.wait_for(proc.wait(), timeout=10)
    except asyncio.TimeoutError as exc:
        _terminate_process(proc)
        raise AgyError(f"agy timed out after {timeout_seconds}s (model={model})") from exc
    except asyncio.CancelledError:
        _terminate_process(proc)
        raise

    if error_message:
        raise AgyError(error_message)

    if proc.returncode != 0:
        stderr_text = ""
        if proc.stderr is not None:
            stderr_text = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()
        raise AgyError(stderr_text or f"agy exited with status {proc.returncode}")

    result = final_response if final_response is not None else "".join(chunks)
    if not result.strip():
        raise AgyError("agy returned an empty response.")
    return result


def _terminate_process(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            proc.terminate()
        except ProcessLookupError:
            pass


def parse_agy_models_output(output: str) -> list[tuple[str, str]]:
    """Parse `agy models` stdout into [(model_id, display_name), ...]."""
    models: list[tuple[str, str]] = []
    cleaned = ANSI_ESCAPE_RE.sub("", output)
    for raw_line in cleaned.splitlines():
        line = raw_line.split("\r")[-1].strip()
        if not line or line.startswith("Fetching") or " " not in line:
            continue
        parts = re.split(r"\s{2,}", line, maxsplit=1)
        if len(parts) == 2:
            model_id, display_name = parts[0].strip(), parts[1].strip()
            if model_id and re.match(r"^[a-z0-9][a-z0-9._-]*$", model_id):
                models.append((model_id, display_name))
    return models


async def list_agy_models(timeout_seconds: int = 15) -> list[tuple[str, str]]:
    """Query `agy models` and return available (model_id, display_name) pairs."""
    proc = await asyncio.create_subprocess_exec(
        "agy",
        "models",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        _terminate_process(proc)
        return []
    return parse_agy_models_output(stdout.decode("utf-8", errors="replace"))
