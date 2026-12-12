#!/usr/bin/env python3
"""Write static/data/sitemap_leaves.json: the Mishnah, Talmud Bavli and
Mishneh Torah pages /sitemap.xml lists (backend/routes_pages.py).

Titles come from the Sefaria table of contents already cached in the repo's
.sefaria_cache; the section counts need one small request per work to Sefaria's
raw index (about 180 requests, network required). Run it when the library
changes, review the diff, commit the JSON:

    .venv/bin/python scripts/generate_sitemap_leaves.py

Output: {"mishnah": [[title, chapters]], "talmud": [[title, [first_daf, last_amud]]],
"rambam": [[title, chapters]]}. Talmud entries hold the tractate's section count
(``amudim``); the pages are 2a, 2b, ... in order, with the last page trimmed to
the count.
"""

from __future__ import annotations

import glob
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "static" / "data" / "sitemap_leaves.json"
RAW_INDEX = "https://www.sefaria.org/api/v2/raw/index/"


def load_toc() -> list:
    for path in glob.glob(str(ROOT / ".sefaria_cache" / "*.json")):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))["data"]
        except Exception:
            continue
        if isinstance(data, list) and data and isinstance(data[0], dict) and data[0].get("category") == "Tanakh":
            return data
    raise SystemExit("no cached Sefaria table of contents in .sefaria_cache")


def leaves(node, path, out):
    if "contents" not in node:
        if "title" in node:
            out.append((path, node["title"]))
        return
    for child in node["contents"]:
        leaves(child, path + [node.get("category") or node.get("title")], out)


def wanted(toc):
    found = []
    for top in toc:
        leaves(top, [], found)
    mishnah, talmud, rambam = [], [], []
    for path, title in found:
        if path[:1] == ["Mishnah"] and len(path) == 2 and path[1].startswith("Seder "):
            mishnah.append(title)
        elif path[:2] == ["Talmud", "Bavli"] and len(path) == 3 and path[2].startswith("Seder "):
            talmud.append(title)
        elif path[:3][:2] == ["Halakhah", "Mishneh Torah"] and len(path) == 3 and path[2].startswith("Sefer "):
            rambam.append(title)
    return mishnah, talmud, rambam


def first_length(title: str, session: requests.Session) -> int:
    response = session.get(RAW_INDEX + quote(title.replace(" ", "_"), safe="_,"), timeout=20)
    response.raise_for_status()
    lengths = (response.json().get("schema") or {}).get("lengths") or []
    if not lengths or not isinstance(lengths[0], int):
        raise ValueError(f"{title}: no section count")
    return lengths[0]


def main() -> int:
    mishnah, talmud, rambam = wanted(load_toc())
    session = requests.Session()
    result = {"mishnah": [], "talmud": [], "rambam": []}
    for key, titles in (("mishnah", mishnah), ("talmud", talmud), ("rambam", rambam)):
        for title in titles:
            result[key].append([title, first_length(title, session)])
            time.sleep(0.05)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    print({k: len(v) for k, v in result.items()}, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
