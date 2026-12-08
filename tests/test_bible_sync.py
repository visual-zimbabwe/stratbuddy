"""Tests for Strat Bible HTML extraction, URL filtering, and long-page section splitting."""

from stratbuddy.bible_sync import (
    extract_doc_content,
    normalize_doc_url,
    split_into_concept_sections,
)


def test_normalize_doc_url() -> None:
    base = "https://thestrat.ai/docs/"
    assert normalize_doc_url(base, "/docs/scenarios#intro") == "https://thestrat.ai/docs/scenarios"
    assert normalize_doc_url(base, "https://thestrat.ai/docs/ftfc/") == "https://thestrat.ai/docs/ftfc"
    assert normalize_doc_url(base, "https://external.example.com/docs/x") is None
    assert normalize_doc_url(base, "/pricing") is None
    assert normalize_doc_url(base, "/docs/diagram.png") is None


def test_extract_doc_content_and_links() -> None:
    html = """
    <html><body>
      <nav><a href="/docs/ftfc">FTFC</a><a href="/pricing">Pricing</a></nav>
      <article>
        <h1>The 3 Scenarios</h1>
        <p>Every candle is a 1 (inside), 2 (directional), or 3 (outside).</p>
        <a href="/docs/combos">Actionable Combos</a>
      </article>
    </body></html>
    """
    title, md, links = extract_doc_content(html, "https://thestrat.ai/docs/scenarios")
    assert title == "The 3 Scenarios"
    assert "Every candle is a 1" in md
    assert links == [
        "https://thestrat.ai/docs/ftfc",
        "https://thestrat.ai/docs/combos",
    ]


def test_split_into_concept_sections() -> None:
    short = split_into_concept_sections("ftfc", "FTFC", "Short explanation.", max_words=50)
    assert len(short) == 1
    assert short[0][0] == "ftfc"

    long_body = (
        "Intro text " * 20
        + "\n\n## Inside Bar\n\n"
        + ("Inside bar rules. " * 40)
        + "\n\n## Outside Bar\n\n"
        + ("Outside bar rules. " * 40)
    )
    sections = split_into_concept_sections("scenarios", "Scenarios", long_body, max_words=50)
    assert len(sections) == 3
    slugs = [s[0] for s in sections]
    assert "scenarios-inside-bar" in slugs
    assert "scenarios-outside-bar" in slugs
