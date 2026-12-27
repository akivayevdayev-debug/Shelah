"""
Vercel's build command (vercel.json "buildCommand"): hand the CDN the files
that would otherwise run the function, and pay origin transfer, after every
deploy.

It writes into .vercel/output/static, the build's CDN folder, not public/:
Vercel lists public/ before the build command runs, so a file created there by
a build is never published (checked with `vercel build`, CLI 69.6.1). Should
Vercel stop keeping these files, every path below still has its Flask route, so
the site falls back to the function.

The headers app.py would add are repeated in vercel.json
(tests/test_vercel_cdn.py compares the two).
"""

from __future__ import annotations

import shutil
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / ".vercel" / "output" / "static"
# Served at the site's root by a Flask route that sends the file unchanged.
ROOT_COPIES = {"favicon.ico": "favicon.svg", "manifest.webmanifest": "manifest.webmanifest"}


def _write_decoy_pages(folder: Path) -> None:
    """The CDN pages of backend/decoys.py; none unless DECOYS_ENABLED."""
    from backend import decoy_pages

    if decoy_pages.enabled():
        decoy_pages.write(folder)


def _sitemap_files():
    """{file name: XML}, exactly what the routes would answer."""
    import app  # noqa: F401  -- first: backend.routes_pages imports from it
    from backend.routes_pages import sitemap_files

    return sitemap_files()


def main(output: Path = OUTPUT) -> None:
    sys.path.insert(0, str(ROOT))
    shutil.copytree(ROOT / "static", output / "static", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.md", ".*", "* [0-9].*"))
    for name, source in ROOT_COPIES.items():
        shutil.copyfile(ROOT / "static" / source, output / name)
    try:
        _write_decoy_pages(output / "static" / "r")
    except Exception:  # those addresses then 404; never fail a deploy
        traceback.print_exc()
        print("warning: extra pages not written")
    try:
        for name, body in _sitemap_files().items():
            (output / name).write_text(body, encoding="utf-8")
    except Exception:  # the route still serves it, so never fail a deploy
        traceback.print_exc()
        print("warning: sitemap not prebuilt; the function will serve it")


if __name__ == "__main__":
    main()
