"""Playwright-based crawler to sync https://thestrat.ai/docs/ into local per-concept Markdown files."""

from __future__ import annotations

import asyncio
import re
from collections import deque
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urljoin, urlparse, urldefrag

from bs4 import BeautifulSoup
from markdownify import markdownify as html_to_md

from stratbuddy.config import StratCredentials
from stratbuddy.store import TradeStore, slugify

MAX_WORDS_BEFORE_SPLIT = 900


@dataclass(frozen=True)
class SyncResult:
    pages_visited: int
    files_written: int
    index_path: str


def normalize_doc_url(base_url: str, href: str, *, docs_prefix: str = "/docs") -> str | None:
    """Resolve an href against base_url and return a normalized URL if it is inside /docs."""
    if not href or href.startswith(("mailto:", "javascript:", "tel:", "#")):
        return None
    joined = urljoin(base_url, href)
    clean, _frag = urldefrag(joined)
    parsed_base = urlparse(base_url)
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https"):
        return None
    if parsed.netloc != parsed_base.netloc:
        return None
    path = parsed.path.rstrip("/") or "/"
    if not (path == docs_prefix.rstrip("/") or path.startswith(docs_prefix.rstrip("/") + "/")):
        return None
    # Skip static asset links
    if re.search(r"\.(png|jpe?g|gif|svg|webp|pdf|css|js|ico|woff2?)$", path, re.IGNORECASE):
        return None
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def extract_doc_content(html: str, url: str) -> tuple[str, str, list[str]]:
    """Extract (title, markdown_body, discovered_doc_links) from a documentation HTML page."""
    soup = BeautifulSoup(html, "html.parser")

    # Discover all internal /docs links before removing nav/sidebar
    links: list[str] = []
    seen_links: set[str] = set()
    for a in soup.find_all("a", href=True):
        norm = normalize_doc_url(url, str(a["href"]))
        if norm and norm not in seen_links:
            seen_links.add(norm)
            links.append(norm)

    # Locate primary content container
    main = (
        soup.find("article")
        or soup.find("main")
        or soup.find(attrs={"role": "main"})
        or soup.body
        or soup
    )

    # Remove chrome inside main
    for tag in main.find_all(["script", "style", "nav", "footer", "aside", "button", "svg"]):
        tag.decompose()

    h1 = main.find("h1")
    if h1 is not None:
        title = re.sub(r"\s+", " ", h1.get_text(" ", strip=True)).strip()
        h1.decompose()
    elif soup.title and soup.title.string:
        title = re.sub(r"\s+", " ", soup.title.string).strip()
    else:
        slug_part = urlparse(url).path.rstrip("/").split("/")[-1] or "overview"
        title = slug_part.replace("-", " ").title()

    md = html_to_md(str(main), heading_style="ATX", bullets="-")
    # Collapse excessive blank lines
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return title, md, links


def split_into_concept_sections(
    base_slug: str,
    title: str,
    markdown_body: str,
    *,
    max_words: int = MAX_WORDS_BEFORE_SPLIT,
) -> list[tuple[str, str, str]]:
    """Split an overly long doc page by `## ` headings into short per-concept Markdown files.

    Returns list of (slug, section_title, body). Short pages stay as a single file.
    """
    words = markdown_body.split()
    if len(words) <= max_words:
        return [(base_slug, title, markdown_body)]

    parts = re.split(r"(?m)^##\s+(.+?)\s*$", markdown_body)
    if len(parts) < 3:
        return [(base_slug, title, markdown_body)]

    results: list[tuple[str, str, str]] = []
    intro = parts[0].strip()
    if intro and len(intro.split()) >= 25:
        results.append((base_slug, title, intro))

    for i in range(1, len(parts), 2):
        sec_heading = parts[i].strip()
        sec_body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if not sec_body:
            continue
        sec_slug = slugify(f"{base_slug}-{sec_heading}", fallback=f"{base_slug}-{i}")
        results.append((sec_slug, f"{title}: {sec_heading}", sec_body))

    return results or [(base_slug, title, markdown_body)]


async def _attempt_login(
    page,
    creds: StratCredentials,
    *,
    headed: bool,
    log: Callable[[str], None],
) -> None:
    """Detect a login form on the current page and authenticate using provided credentials."""
    password_input = page.locator("input[type='password']").first
    try:
        has_pw = await password_input.is_visible(timeout=2500)
    except Exception:
        has_pw = False

    if not has_pw:
        return

    if not creds.email or not creds.password:
        if headed:
            log("Login required. Please complete sign-in in the browser window...")
            await _wait_for_docs_navigation(page, creds.bible_url, timeout_seconds=180)
            return
        raise RuntimeError(
            "thestrat.ai requires login, but no credentials were found. "
            "Pass --email/--password or save them in ~/.config/stratbuddy/credentials.toml."
        )

    log(f"Signing in to {urlparse(creds.bible_url).netloc}...")
    email_input = page.locator(
        "input[type='email'], input[name*='email' i], input[name*='user' i], input[type='text']"
    ).first
    await email_input.fill(creds.email)
    await password_input.fill(creds.password)

    submit_btn = page.locator(
        "button[type='submit'], input[type='submit'], button:has-text('Sign in'), button:has-text('Log in'), button:has-text('Login')"
    ).first
    try:
        if await submit_btn.is_visible(timeout=2000):
            await submit_btn.click()
        else:
            await password_input.press("Enter")
    except Exception:
        await password_input.press("Enter")

    await page.wait_for_load_state("networkidle", timeout=15000)

    # If still on a login or verification screen
    try:
        still_pw = await page.locator("input[type='password']").first.is_visible(timeout=1500)
    except Exception:
        still_pw = False

    if still_pw:
        if headed:
            log("Additional sign-in step detected. Complete login in the browser window to continue...")
            await _wait_for_docs_navigation(page, creds.bible_url, timeout_seconds=180)
        else:
            raise RuntimeError(
                "Login did not complete automatically (possible MFA, verification, or wrong credentials). "
                "Re-run with `stratbuddy sync-bible --headed` to sign in interactively."
            )


async def _wait_for_docs_navigation(page, bible_url: str, *, timeout_seconds: int = 180) -> None:
    """Wait until the user completes interactive sign-in and leaves the login form."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_seconds
    while loop.time() < deadline:
        try:
            has_pw = await page.locator("input[type='password']").first.is_visible(timeout=500)
        except Exception:
            has_pw = False
        if not has_pw and "/docs" in page.url:
            return
        await asyncio.sleep(1.0)
    raise RuntimeError(f"Timed out waiting for interactive login to reach {bible_url}.")


async def sync_strat_bible(
    store: TradeStore,
    creds: StratCredentials,
    *,
    headed: bool = False,
    max_pages: int = 200,
    log: Callable[[str], None] = print,
) -> SyncResult:
    """Crawl https://thestrat.ai/docs/ via Playwright and write short per-concept Markdown files."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run `uv sync` and `uv run playwright install chromium`."
        ) from exc

    start_url = normalize_doc_url(creds.bible_url, creds.bible_url) or creds.bible_url.rstrip("/")
    visited: set[str] = set()
    queue: deque[str] = deque([start_url])
    files_written = 0

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=not headed)
        context = await browser.new_context()
        page = await context.new_page()

        try:
            log(f"Opening {start_url}...")
            await page.goto(start_url, wait_until="networkidle", timeout=30000)
            await _attempt_login(page, creds, headed=headed, log=log)

            # Navigate back to docs root after login if redirected elsewhere
            if "/docs" not in page.url:
                await page.goto(start_url, wait_until="networkidle", timeout=30000)

            while queue and len(visited) < max_pages:
                current_url = queue.popleft()
                if current_url in visited:
                    continue
                visited.add(current_url)

                if page.url.rstrip("/") != current_url.rstrip("/"):
                    try:
                        await page.goto(current_url, wait_until="networkidle", timeout=25000)
                    except Exception as exc:
                        log(f"Skipping {current_url}: {exc}")
                        continue

                html = await page.content()
                title, md_body, found_links = extract_doc_content(html, current_url)

                for link in found_links:
                    if link not in visited:
                        queue.append(link)

                if not md_body.strip():
                    continue

                path_slug = urlparse(current_url).path.rstrip("/").replace("/docs", "").strip("/")
                base_slug = slugify(path_slug or title, fallback="overview")

                sections = split_into_concept_sections(base_slug, title, md_body)
                for sec_slug, sec_title, sec_body in sections:
                    store.write_bible_page(sec_slug, sec_title, sec_body, source_url=current_url)
                    files_written += 1

                log(f"Synced [{len(visited)}] {title} ({len(sections)} file(s))")
        finally:
            await browser.close()

    index_path = store.rebuild_bible_index()
    log(f"Rebuilt Strat Bible index: {index_path} ({files_written} concept files)")
    return SyncResult(
        pages_visited=len(visited),
        files_written=files_written,
        index_path=str(index_path),
    )
