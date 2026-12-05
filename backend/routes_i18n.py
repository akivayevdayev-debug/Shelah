"""GET /api/i18n/names?lang=<code>&v=<names_version>: one language's own
spellings of proper names (books, parashot, holidays, prayers), keyed by the
English name (backend/i18n.py ``names_for``).

The browser (static/js/i18n.js ``loadNames``) asks for the language on screen
only; English needs no table. ``v`` is the page's ``names_version``: it only
makes a new deploy's table a new URL, so the answer can sit in the CDN.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from backend import i18n

routes_i18n = Blueprint("i18n", __name__)


@routes_i18n.route("/api/i18n/names", methods=["GET"])
def get_names():
    code = i18n.CATALOGS.normalize(request.args.get("lang"))
    return jsonify({
        "lang": code,
        "version": i18n.CATALOGS.names_version,
        "names": {} if code == i18n.CATALOGS.default else i18n.CATALOGS.names_for(code),
    })
