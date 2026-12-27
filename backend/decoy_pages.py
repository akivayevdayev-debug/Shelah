"""
The decoy layer's static pages (backend/decoys.py answers the requests).

The build writes them to static/r/ on the CDN, each from a seed derived from a
server secret, so the text is not in the public repository. Their links are
relative and differ only in the query string, which a static file ignores: a
few dozen files give thousands of addresses without a function run. Everything in them is invented: names from
the short lists below, addresses only at example.* and .invalid, documentation
IP ranges, 555-01xx phone numbers, nothing shaped like a key or password.
Pure standard library: scripts/vercel_build.py imports it at build time.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import random
from pathlib import Path

from backend.utils.env import env_bool

LIST_KINDS = ("users", "orders", "exports", "backups")
KINDS = (*LIST_KINDS, "jobs", "welcome")
VARIANTS = 10

_FIRST = ("Amber", "Birch", "Cedar", "Delta", "Ellis", "Flint", "Gale", "Haven", "Iris", "Juniper",
          "Kestrel", "Linden", "Marlow", "Noor", "Onyx", "Perry", "Quill", "Rowan", "Sage", "Teal")
_LAST = ("Ashby", "Brookes", "Calder", "Denholm", "Everly", "Fairbank", "Greaves", "Holloway", "Ivers",
         "Jessop", "Kingsley", "Lockwood", "Merriman", "Norbury", "Oakden", "Pennock", "Ravenel",
         "Stanhope", "Thorne", "Whitlock")
_DOMAINS = ("example.com", "example.net", "example.org", "mail.invalid")
_NETS = ("192.0.2", "198.51.100", "203.0.113")
_ROLES = ("viewer", "editor", "billing", "support", "owner", "auditor", "staff")
_STATES = ("active", "pending", "archived", "locked", "review")
_ITEMS = ("Annual plan", "Folder set", "Seat renewal", "Archive storage", "Print order",
          "Training session", "Support block", "Migration service", "Label rolls", "Shipping pallet")
_PLACES = ("north office", "south office", "the warehouse", "the second floor", "the remote team",
           "the finance desk", "the front desk", "the records room")
_VERBS = ("reviewed", "approved", "deferred", "reassigned", "closed", "reopened", "flagged for follow-up",
          "confirmed", "escalated", "merged")
_SUBJECTS = ("the quarterly reconciliation", "a duplicate account", "an overdue invoice",
             "the retention schedule", "a delivery address change", "the nightly snapshot",
             "a permissions request", "the migration checklist", "a refund claim", "the audit sample")
_TITLES = {"users": "Customer records", "orders": "Orders", "exports": "Exports", "backups": "Backups",
           "jobs": "Job queue", "welcome": "Access code accepted", "login": "Access code"}
_ROWS = 62

_STYLE = ("body{font:14px/1.5 system-ui,sans-serif;margin:1rem;max-width:70rem}"
          "table{border-collapse:collapse;width:100%}td,th{border:1px solid #bbb;padding:.25rem .5rem;text-align:left}"
          "nav a{margin-right:1rem}input,button{font:inherit;padding:.4rem}")


def secret() -> bytes | None:
    """The key everything derives from, or None: without one the layer is off."""
    for name in ("DECOY_SECRET", "FLASK_SECRET_KEY"):
        value = (os.environ.get(name) or "").strip()
        if len(value) >= 16:
            return value.encode("utf-8")
    return None


def derive(label: str) -> bytes | None:
    key = secret()
    return None if key is None else hmac.new(key, label.encode("utf-8"), hashlib.sha256).digest()


def enabled() -> bool:
    return env_bool("DECOYS_ENABLED", False) and secret() is not None


def _date(r: random.Random) -> str:
    return f"2026-{r.randrange(1, 13):02}-{r.randrange(1, 29):02}"


def _person(r: random.Random) -> tuple[str, str]:
    first, last = r.choice(_FIRST), r.choice(_LAST)
    return f"{first} {last}", f"{first}.{last}{r.randrange(10, 99)}@{r.choice(_DOMAINS)}".lower()


def _ref(r: random.Random) -> str:
    return str(r.randrange(10 ** 5, 10 ** 6))


def _link(kind: str, number: str, label: str) -> str:
    return f'<a href="{kind}-{int(number) % VARIANTS}.html?n={number}">{label}</a>'


def _row(r: random.Random, kind: str) -> tuple[str, ...]:
    name, mail = _person(r)
    ref = _ref(r)
    if kind == "users":
        return (_link("users", ref, ref), name, mail, r.choice(_ROLES), r.choice(_STATES), _date(r),
                f"{r.choice(_NETS)}.{r.randrange(1, 255)}", f"+1 202 555-01{r.randrange(100):02}")
    if kind == "orders":
        return (_link("orders", ref, ref), _link("users", _ref(r), name), r.choice(_ITEMS),
                f"{r.randrange(10, 9999)}.{r.randrange(100):02}", r.choice(_STATES), _date(r), r.choice(_PLACES))
    if kind == "exports":
        what = r.choice(LIST_KINDS[:2])
        return (_link("exports", ref, f"{what}-{_date(r)}.csv"), f"{r.randrange(100, 90000):,} rows",
                _link("users", _ref(r), name), r.choice(("ready", "queued", "expired")),
                _link("jobs", _ref(r), "prepare download"))
    return (_link("backups", ref, f"snapshot-{_date(r)}.sql.gz"), f"{r.randrange(12, 4800)} MB",
            f"db-{r.randrange(1, 12):02}.example.invalid", r.choice(("complete", "verified", "partial")),
            _link("jobs", _ref(r), "restore preview"))


_HEADINGS = {
    "users": ("ID", "Name", "Email", "Role", "State", "Last sign-in", "Address", "Phone"),
    "orders": ("Order", "Customer", "Item", "Total", "State", "Date", "Ships from"),
    "exports": ("File", "Size", "Requested by", "State", "Action"),
    "backups": ("Snapshot", "Size", "Host", "State", "Action"),
}


def _notes(r: random.Random, count: int) -> str:
    items = []
    for _ in range(count):
        name, _mail = _person(r)
        items.append(f"<li>{_date(r)}: {name} {r.choice(_VERBS)} {r.choice(_SUBJECTS)} for {r.choice(_PLACES)}; "
                     f"see {_link(r.choice(LIST_KINDS), _ref(r), 'record ' + _ref(r))}.</li>")
    return f"<h2>Activity</h2><ul>{''.join(items)}</ul>"


def _document(title: str, body: str) -> str:
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex, nofollow">'
            f"<title>{title}</title><style>{_STYLE}</style></head><body>{body}</body></html>\n")


def login_page(action: str) -> bytes:
    """The one page the function serves. Unbranded, and no password field:
    nothing a browser or a search engine could take for a real sign-in page."""
    title = _TITLES["login"]
    return _document(title, (
        f'<h1>{title}</h1><p>Enter the access code to continue.</p>'
        f'<form method="post" action="{action}">'
        '<label for="code">Access code</label> '
        '<input type="text" id="code" name="code" autocomplete="off" maxlength="64" required> '
        '<button type="submit">Continue</button></form>')).encode()


def render(kind: str, variant: int) -> bytes:
    seed = derive("decoys-v1 pages")
    assert seed is not None, "render() needs a usable secret"
    r = random.Random(hmac.new(seed, f"{kind}-{variant}".encode(), hashlib.sha256).digest())
    title = _TITLES[kind]
    nav = "<nav>" + "".join(_link(k, _ref(r), _TITLES[k]) for k in LIST_KINDS) + "</nav>"
    parts = [nav, f"<h1>{title}</h1>"]
    if kind in LIST_KINDS:
        head = "".join(f"<th>{h}</th>" for h in _HEADINGS[kind])
        rows = "".join(
            "<tr><td>" + "</td><td>".join(_row(r, kind)) + "</td></tr>"
            for _ in range(_ROWS if kind == "users" else _ROWS + 8))
        parts.append(f"<p>1,284 pages of results.</p><table><tr>{head}</tr>{rows}</table>")
        parts.append(f"<p>{_link(kind, _ref(r), 'Next page')} {_link('exports', _ref(r), 'Export this view')}</p>")
        parts.append(_notes(r, 14))
    elif kind == "jobs":
        parts.append(f"<p>Your job is queued. {r.randrange(8, 93)}% complete. "
                     f"{_link('jobs', _ref(r), 'Check again')}</p>")
        parts.append(f"<p>{_link('exports', _ref(r), 'Finished files')} {_link('backups', _ref(r), 'Snapshots')}</p>")
        parts.append(_notes(r, 40))
    else:
        parts.append("<p>The code was accepted. Choose a section.</p><ul>" + "".join(
            f"<li>{_link(k, _ref(r), _TITLES[k])}</li>" for k in LIST_KINDS) + "</ul>")
        parts.append(_notes(r, 40))
    return _document(title, "".join(parts)).encode()


def write(folder: Path) -> None:
    """All pages as ``<kind>-<variant>.html``."""
    folder.mkdir(parents=True, exist_ok=True)
    for kind in KINDS:
        for variant in range(VARIANTS):
            (folder / f"{kind}-{variant}.html").write_bytes(render(kind, variant))
