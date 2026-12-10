"""A "not helpful" vote withdraws a shared common answer only when it is
linked to an answer the caller was served, or enough distinct askers agree."""

import pytest

from backend import common_answers as ca
from backend import routes_feedback

Q = "can i cook on shabbos"
ENTRY = "0b6a3f58-2f5e-4c1d-9a7e-3d2b1c0a9f88"


class _Client:
    def table(self, *_):
        return self

    def insert(self, *_):
        return self

    def execute(self):
        return None


@pytest.fixture(autouse=True)
def _db(monkeypatch):
    monkeypatch.setattr(routes_feedback, "_get_supabase_client", lambda: _Client())
    monkeypatch.setattr(routes_feedback, "_linked_answer", lambda *a: {})


def _vote(client, ip, **extra):
    return client.post("/api/feedback", json={"verdict": "not_helpful", "question": Q, **extra},
                       environ_base={"REMOTE_ADDR": ip})


def test_an_unlinked_anonymous_vote_does_not_block(test_client):
    assert _vote(test_client, "203.0.113.1").status_code == 200
    assert ca.is_blocked(Q) is False


def test_a_linked_vote_blocks(test_client, monkeypatch):
    monkeypatch.setattr(routes_feedback, "_linked_answer", lambda *a: {"history_id": ENTRY})
    _vote(test_client, "203.0.113.2", history_id=ENTRY)
    assert ca.is_blocked(Q) is True


def test_a_shared_link_visitor_vote_does_not_block(test_client, monkeypatch):
    monkeypatch.setattr(routes_feedback, "_linked_answer",
                        lambda *a: {"history_id": ENTRY, "shared_view": True})
    _vote(test_client, "203.0.113.3")
    assert ca.is_blocked(Q) is False


def test_three_distinct_askers_block(test_client):
    assert ca.BLOCK_AFTER_DISTINCT_DOWNVOTES == 3
    for i in range(1, 3):
        _vote(test_client, f"203.0.113.{10 + i}")
        assert ca.is_blocked(Q) is False
    _vote(test_client, "203.0.113.13")
    assert ca.is_blocked(Q) is True


def test_the_same_asker_three_times_does_not_block(test_client):
    for _ in range(3):
        _vote(test_client, "203.0.113.20")
    assert ca.is_blocked(Q) is False
