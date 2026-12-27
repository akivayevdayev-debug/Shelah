"""/api/library/index sends only the fields the tree in static/js/shell.js reads."""

from backend import cache_policy, sefaria_library

_TREE = [{
    "category": "Tanakh", "heCategory": "תנ״ך", "order": 1, "enShortDesc": "long prose",
    "contents": [{
        "title": "Genesis", "heTitle": "בראשית", "categories": ["Tanakh"], "heShortDesc": "x",
        "firstSectionRef": "Genesis 1", "primary_category": "Tanakh", "corpus": "Tanakh",
    }, {"title": "Hidden", "hidden": True}],
}]


def test_only_the_fields_the_reader_uses_are_sent(test_client, monkeypatch):
    monkeypatch.setattr(sefaria_library, "get_library_index", lambda: _TREE)
    assert test_client.get("/api/library/index").get_json() == [{
        "category": "Tanakh", "heCategory": "תנ״ך",
        "contents": [
            {"title": "Genesis", "heTitle": "בראשית", "firstSectionRef": "Genesis 1"},
            {"title": "Hidden", "hidden": True},
        ],
    }]
    assert _TREE[0]["contents"][0]["categories"], "the cached tree must not be edited"


def test_an_empty_tree_is_not_cached(test_client, monkeypatch):
    """Sefaria unreachable answers [] with a 200: it must not stay at the edge."""
    monkeypatch.setattr(sefaria_library, "get_library_index", list)
    response = test_client.get("/api/library/index")
    assert response.headers["Cache-Control"] == cache_policy.CACHE_TIER_PRIVATE
