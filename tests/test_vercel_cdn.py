"""
What Vercel serves from its CDN without running the function
(scripts/vercel_build.py and vercel.json's headers). A CDN file never passes
through app.py, so each header the app adds has to be repeated in vercel.json:
these tests compare the two, file by file.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from backend import module_versions
from backend.helpers import SECURITY_RESPONSE_HEADERS
from scripts import vercel_build

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))
HASH = "0123456789ab"


@pytest.fixture(scope="module")
def cdn(tmp_path_factory):
    out = tmp_path_factory.mktemp("cdn")
    vercel_build.main(out)
    return out


def _cdn_paths(out):
    return sorted("/" + p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())


def _matches(rule, path, query):
    """vercel.json's header matching, for the syntax this file uses."""
    if not re.fullmatch(rule["source"], path):
        return False
    for key, wanted in (("has", True), ("missing", False)):
        for condition in rule.get(key, []):
            assert condition["type"] == "query"
            found = condition["key"] in query and bool(re.search(condition["value"], query[condition["key"]]))
            if found is not wanted:
                return False
    return True


def _cdn_headers(path, query):
    headers: dict[str, str] = {}
    for rule in CONFIG["headers"]:
        if _matches(rule, path, query):
            for header in rule["headers"]:
                assert header["key"] not in headers, f"two rules set {header['key']} on {path}"
                headers[header["key"]] = header["value"]
    return headers


def test_every_static_file_is_published_byte_for_byte(cdn):
    for source in (REPO_ROOT / "static").rglob("*"):
        rel = source.relative_to(REPO_ROOT)
        if source.is_file() and source.suffix != ".md" and not re.search(r"(^|/)\.| \d\.", rel.as_posix()):
            assert (cdn / rel).read_bytes() == source.read_bytes(), rel


@pytest.mark.parametrize("query", [{}, {"v": HASH}, {"v": "20261003-t4"}])
def test_cdn_files_carry_the_headers_the_app_sends(cdn, test_client, query):
    paths = _cdn_paths(cdn)
    assert {"/favicon.ico", "/manifest.webmanifest", "/sitemap.xml"} <= set(paths)
    for path in paths:
        response = test_client.get(path, query_string=query)
        assert response.status_code == 200, path
        assert response.get_data() == (cdn / path[1:]).read_bytes(), path
        sent = _cdn_headers(path, query)
        for name in (*SECURITY_RESPONSE_HEADERS, "Cache-Control"):
            assert sent.get(name) == response.headers.get(name), (path, query, name)
        if path.endswith((".ico", ".webmanifest", ".xml")):
            assert sent["Content-Type"] == response.headers["Content-Type"], path


def test_a_real_module_url_is_immutable_at_the_cdn():
    url = module_versions.module_url("main.js")
    path, _, query = url.partition("?v=")
    assert "immutable" in _cdn_headers(path, {"v": query} if query else {})["Cache-Control"]


def test_the_service_worker_route_is_left_to_the_function(cdn):
    assert not (cdn / "service-worker.js").exists()
    assert _cdn_headers("/service-worker.js", {}) == {}


def test_the_build_command_runs_the_script():
    assert CONFIG["buildCommand"] == "python scripts/vercel_build.py"


def test_a_sitemap_that_cannot_be_built_does_not_fail_the_deploy(tmp_path, monkeypatch):
    monkeypatch.setattr(vercel_build, "_sitemap_files", lambda: 1 / 0)
    vercel_build.main(tmp_path)
    assert not (tmp_path / "sitemap.xml").exists()
    assert (tmp_path / "static" / "style.css").exists()


def test_the_function_bundle_leaves_out_only_what_it_never_reads():
    (function,) = CONFIG["functions"].values()
    excluded = function["excludeFiles"]
    assert "static/" not in excluded  # the function is the fallback for every CDN file
    for needed in ("static/js", "static/css", "static/min", "static/data", "reports/**", "reports/library", ",data/", "locales", "templates", "backend"):
        assert needed not in excluded


# ── ignoreCommand: exit 0 skips the deploy ──────────────────────────────────


def _deploy_is_skipped(tmp_path, changed):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    script = (REPO_ROOT / "scripts" / "vercel_ignore.sh").read_text(encoding="utf-8")
    (repo / "scripts" / "vercel_ignore.sh").write_text(script, encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.test", *args],
                       cwd=repo, env=env, check=True, capture_output=True)

    git("init", "-q")
    git("add", "scripts")
    git("commit", "-qm", "base")
    target = repo / changed
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n", encoding="utf-8")
    git("add", changed)
    git("commit", "-qm", "change")
    done = subprocess.run(CONFIG["ignoreCommand"].split(), cwd=repo, env=env, capture_output=True)
    return done.returncode == 0


@pytest.mark.parametrize("changed", [
    "README.md", "tests/test_x.py", ".pa11yci.json", "scripts/probe.mjs",
    "scripts/check_locale.py", "package.json", "sentry-discord-relay/src/index.js", "package-lock.json", ".github/workflows/x.yml",
])
def test_a_change_that_cannot_reach_production_skips_the_deploy(tmp_path, changed):
    assert _deploy_is_skipped(tmp_path, changed)


@pytest.mark.parametrize("changed", [
    "app.py", "static/style.css", "scripts/vercel_build.py", "uv.lock", "requirements.txt",
    "pyproject.toml", "vercel.json", ".python-version", "reports/library_leaf_reinstated.json",
])
def test_a_change_that_can_reach_production_is_deployed(tmp_path, changed):
    assert not _deploy_is_skipped(tmp_path, changed)


def test_decoy_pages_that_cannot_be_written_do_not_fail_the_deploy(tmp_path, monkeypatch, capsys):
    from backend import decoy_pages

    def broken(folder):
        raise OSError("disk full")

    monkeypatch.setattr(decoy_pages, "enabled", lambda: True)
    monkeypatch.setattr(decoy_pages, "write", broken)
    vercel_build.main(tmp_path)
    assert (tmp_path / "favicon.ico").is_file() and (tmp_path / "sitemap.xml").is_file()
    assert "extra pages not written" in capsys.readouterr().out
