"""B2 · cross-site polish layer contract (native HEALTH shell)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "dashboard" / "polish.css").read_text()
HTML = (ROOT / "dashboard" / "index.html").read_text()


def test_polish_linked_after_tokens():
    assert "./brand-tokens.css?v=__BUILD_HASH__" in HTML
    assert HTML.index("./polish.css") > HTML.index("./brand-tokens.css")


def test_polish_is_token_driven():
    for token in ("--accent", "--text", "--bg", "--font-display", "--font-mono",
                  "--radius-xs", "--radius-pill", "--active-fast", "--active-ease",
                  "--active-accent-health", "--active-surface-hover"):
        assert token in CSS, token
    assert ":where(" in CSS
    assert not re.search(r"#[0-9a-fA-F]{6}", CSS)


def test_polish_accessibility_contract():
    assert ":focus-visible" in CSS
    assert "min-height: 44px" in CSS
    assert "prefers-reduced-motion: reduce" in CSS
    assert "font-variant-numeric: tabular-nums" in CSS
    assert "scroll-margin-top" in CSS



def test_b3_surface_elevation():
    assert "B3 · surface elevation" in CSS
    assert "[class*='card']" in CSS
    assert "box-shadow" in CSS
    assert ":where(" in CSS



def test_b4_navigation_and_headings():
    assert "B4 · navigation" in CSS
    assert "navActive" in CSS
    assert "--active-wordmark-tracking" in CSS
    assert "aria-current='page'" in CSS



def test_b5_controls():
    assert "B5 · controls" in CSS
    assert "[aria-pressed='true']" in CSS
    assert "color-scheme: dark" in CSS
    assert "var(--active-radius-pill)" in CSS



def test_b6_tables():
    assert "B6 · tables" in CSS
    assert ":where(th)" in CSS
    assert "position: sticky" in CSS
    assert "font-variant-numeric: tabular-nums" in CSS
    assert "max-width: 700px" in CSS



def test_b7_chart_states():
    assert "B7 · charts" in CSS
    assert "@keyframes active-shimmer" in CSS
    assert "font-variant-numeric: tabular-nums" in CSS
    assert "border: 1px dashed var(--border)" in CSS



def test_b9_accessibility_guard():
    assert "B9 · final accessibility guard" in CSS
    assert "text-size-adjust: 100%" in CSS
    assert ".hmonth" in CSS and "min-width: 0" in CSS
    assert ".baseline-grid { grid-template-columns: minmax(0, 1fr); }" in CSS
    assert "max-width: 767px" in CSS
    html = (ROOT / "dashboard" / "index.html").read_text()
    assert 'id="range-start" aria-label="起始日期"' in html
    assert 'id="range-end" aria-label="结束日期"' in html
