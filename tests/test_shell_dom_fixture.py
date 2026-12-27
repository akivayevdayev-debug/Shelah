"""tests_js/fixtures/index_page.txt is the markup the shell.js tests boot against.

It is a snapshot of ``GET /`` (scripts/build_shell_dom_fixture.py), so it has to
move with templates/index.html: a stale copy would keep the JavaScript tests
green against a page that no longer exists.
"""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "build_shell_dom_fixture", ROOT / "scripts" / "build_shell_dom_fixture.py"
)
build_shell_dom_fixture = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build_shell_dom_fixture)

normalize = build_shell_dom_fixture.normalize


def test_fixture_is_the_page_the_server_renders(test_client, monkeypatch):
    monkeypatch.setenv("SHELAH_INLINE_PAGE_DATA", "1")
    rendered = normalize(test_client.get("/").get_data(as_text=True))
    committed = build_shell_dom_fixture.FIXTURE_PATH.read_text(encoding="utf-8")
    # No assert message on the long strings: pytest would print both.
    assert committed == rendered, (
        "tests_js/fixtures/index_page.txt is stale -- run: python scripts/build_shell_dom_fixture.py"
    )


def test_normalize_drops_what_a_browser_would_run_or_fetch():
    html = (
        '<link rel="stylesheet" href="/a.css?v=0123456789ab">'
        "<style>p{color:red}</style>"
        '<script src="/a.js?v=0123456789ab"></script>'
        "<script>alert(1)</script>"
        '<script type="application/ld+json">{}</script>'
        "<noscript><p>enable js</p></noscript>"
        '<img src="/logo.png?v=0123456789ab">'
    )

    assert normalize(html) == '<img src="/logo.png">'


def test_normalize_keeps_the_json_data_blocks_shell_js_reads():
    block = '<script type="application/json" id="phosphorPaths">{"x":"M0"}</script>'

    assert normalize(f"<body>{block}<script>run()</script></body>") == f"<body>{block}</body>"


@pytest.fixture
def keep_process_state(monkeypatch):
    """render_home_page() sets an env var and extends sys.path."""
    monkeypatch.setenv("SHELAH_INLINE_PAGE_DATA", "")
    monkeypatch.setattr(sys, "path", list(sys.path))


def test_main_writes_the_rendered_page_to_the_fixture_path(tmp_path, monkeypatch, keep_process_state):
    target = tmp_path / "tests_js" / "fixtures" / "index_page.txt"
    monkeypatch.setattr(build_shell_dom_fixture, "render_home_page", lambda: "<body>page</body>")
    monkeypatch.setattr(build_shell_dom_fixture, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(build_shell_dom_fixture, "FIXTURE_PATH", target)
    build_shell_dom_fixture.main()
    assert target.read_text(encoding="utf-8") == "<body>page</body>"


def test_render_home_page_is_the_normalized_page(keep_process_state):
    markup = build_shell_dom_fixture.render_home_page()
    assert markup == build_shell_dom_fixture.FIXTURE_PATH.read_text(encoding="utf-8")


def test_a_home_page_that_errors_is_never_written(tmp_path, monkeypatch, keep_process_state):
    from app import app

    answer = SimpleNamespace(status_code=500)
    monkeypatch.setattr(app, "test_client", lambda: SimpleNamespace(get=lambda path: answer))
    monkeypatch.setattr(build_shell_dom_fixture, "FIXTURE_PATH", tmp_path / "index_page.txt")
    with pytest.raises(SystemExit, match="answered 500"):
        build_shell_dom_fixture.main()
    assert not (tmp_path / "index_page.txt").exists()
