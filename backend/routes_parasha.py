"""
The daily pasuk pages: /parasha lists the parashot, /parasha/<slug> is one
parasha's introduction and its seven days. Plain server-rendered HTML from
checked-in text (backend/parasha_daily.py); no outbound call.
"""

from flask import Blueprint, abort, render_template

from app import CLERK_ENFORCE_AUTH, CLERK_PUBLISHABLE_KEY
from backend import page_meta, parasha_daily

routes_parasha = Blueprint("parasha_pages", __name__)


def _page(template, **values):
    return render_template(
        template,
        daily=parasha_daily,
        clerk_publishable_key=CLERK_PUBLISHABLE_KEY,
        clerk_enforce_auth=CLERK_ENFORCE_AUTH,
        **values,
    )


@routes_parasha.route(parasha_daily.HUB_PATH, methods=["GET"])
def parasha_hub():
    return _page("parasha_index.html", books=parasha_daily.by_book())


@routes_parasha.route(f"{parasha_daily.HUB_PATH}/<slug>", methods=["GET"])
def parasha_page(slug):
    entry = parasha_daily.find(slug)
    if entry is None:
        abort(404)
    before, after = parasha_daily.neighbours(slug)
    return _page(
        "parasha.html",
        entry=entry,
        before=before,
        after=after,
        canonical=page_meta.SITE_BASE_URL + parasha_daily.path(slug),
        text_path=page_meta.text_path,
    )
