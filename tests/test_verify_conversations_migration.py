"""
scripts/verify_conversations_migration.py: it writes probe rows with the
service-role key, so what matters is that it fails when the schema is unsafe
and always removes what it wrote. The Supabase client is a fake.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import dotenv
import pytest
import supabase

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_conversations_migration.py"
CMDS = ("SELECT", "INSERT", "UPDATE", "DELETE")


@pytest.fixture
def verify(monkeypatch):
    saved_env = dict(os.environ)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(supabase, "create_client", lambda *a: pytest.fail("a real Supabase client was built"))
    spec = importlib.util.spec_from_file_location("_verify_conversations", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("SUPABASE_URL", "https://mock.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "test-secret")
    fake = _Fake()
    monkeypatch.setattr(module, "create_client", lambda url, key: fake)
    yield SimpleNamespace(main=module.main, module=module, db=fake)
    os.environ.clear()
    os.environ.update(saved_env)


class _Fake:
    def __init__(self):
        self.tables = [{"table_name": name, "rls_enabled": True, "rls_forced": True, "policies": [{"cmd": c} for c in CMDS]}
                       for name in ("conversations", "messages", "citations")]
        self.snapshot = {"tables": self.tables}
        self.rows, self.deleted = [], []
        self.empty_insert = set()
        self.raise_on = set()
        self.nested = True

    def rpc(self, name, args):
        def execute():
            if "rpc" in self.raise_on:
                raise RuntimeError("no function")
            return SimpleNamespace(data=self.snapshot)
        return SimpleNamespace(execute=execute)

    def table(self, name):
        return _Query(self, name)


class _Query:
    def __init__(self, db, name):
        self.db, self.name, self.op, self.row = db, name, "select", None

    def insert(self, row):
        self.op, self.row = "insert", row
        return self

    def delete(self):
        self.op = "delete"
        return self

    def select(self, *_):
        return self

    def eq(self, key, value):
        self.value = value
        return self

    def limit(self, *_):
        return self

    def execute(self):
        if f"{self.op}:{self.name}" in self.db.raise_on:
            raise RuntimeError("database says no")
        if self.op == "insert":
            if self.name in self.db.empty_insert:
                return SimpleNamespace(data=[])
            self.db.rows.append((self.name, self.row))
            return SimpleNamespace(data=[{"id": f"{self.name}-1", **self.row}])
        if self.op == "delete":
            self.db.deleted.append((self.name, self.value))
            return SimpleNamespace(data=[])
        embed = [{"citations": [{"ordinal": 0}]}] if self.db.nested else []
        return SimpleNamespace(data=[{"id": self.value, "messages": embed}])


CLEANED = [("conversations", "conversations-1")]


def test_a_sound_schema_passes_and_the_probe_is_removed(verify, capsys):
    assert verify.main() == 0
    assert [name for name, _ in verify.db.rows] == ["conversations", "messages", "citations"]
    assert verify.db.deleted == CLEANED
    assert "all checks passed" in capsys.readouterr().out


def test_row_level_security_off_fails(verify, capsys):
    verify.db.tables[1]["rls_enabled"] = False
    assert verify.main() == 1
    assert "messages.rls_enabled = false" in capsys.readouterr().out


def test_row_level_security_not_forced_fails(verify, capsys):
    verify.db.tables[2]["rls_forced"] = False
    assert verify.main() == 1
    assert "citations.rls_forced = false" in capsys.readouterr().out


def test_a_missing_policy_fails(verify, capsys):
    verify.db.tables[0]["policies"] = [{"cmd": c} for c in CMDS if c != "DELETE"]
    assert verify.main() == 1
    assert "conversations is missing a DELETE policy" in capsys.readouterr().out


def test_a_missing_table_fails(verify, capsys):
    del verify.db.tables[2]
    assert verify.main() == 1
    assert "public.citations not found" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["raises", "null"])
def test_a_structural_check_that_cannot_run_is_a_failure(verify, how):
    if how == "raises":
        verify.db.raise_on.add("rpc")
    else:
        verify.db.snapshot = None
    assert verify.main() == 1
    assert verify.db.deleted == CLEANED  # the end-to-end half still tidies up


def test_an_empty_snapshot_fails_every_table(verify):
    verify.db.snapshot = {}
    assert verify.main() == 1


@pytest.mark.parametrize("table", ["messages", "citations"])
def test_a_refused_insert_fails_and_still_cleans_up(verify, table):
    verify.db.empty_insert.add(table)
    if table == "citations":
        verify.db.nested = False
    assert verify.main() == 1
    assert verify.db.deleted == CLEANED


def test_nothing_to_delete_when_the_conversation_was_never_created(verify):
    verify.db.empty_insert.add("conversations")
    assert verify.main() == 1
    assert verify.db.rows == [] and verify.db.deleted == []


@pytest.mark.parametrize("step", ["insert:messages", "select:conversations"])
def test_an_error_part_way_still_cleans_up(verify, step):
    verify.db.raise_on.add(step)
    assert verify.main() == 1
    assert verify.db.deleted == CLEANED


@pytest.mark.parametrize("broken", ["empty", "no_embed"])
def test_a_nested_select_that_does_not_resolve_fails(verify, monkeypatch, broken):
    if broken == "no_embed":
        verify.db.nested = False
    else:
        real = _Query.execute
        monkeypatch.setattr(_Query, "execute", lambda self: SimpleNamespace(data=None)
                            if self.op == "select" else real(self))
    assert verify.main() == 1


def test_a_failed_cleanup_is_reported_but_does_not_fail_the_run(verify, capsys):
    verify.db.raise_on.add("delete:conversations")
    assert verify.main() == 0
    assert "cleanup delete failed" in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["SUPABASE_URL", "SUPABASE_SECRET_KEY"])
def test_without_credentials_nothing_is_touched(verify, monkeypatch, missing):
    monkeypatch.delenv(missing)
    monkeypatch.setattr(verify.module, "create_client", lambda *a: pytest.fail("client built"))
    assert verify.main() == 1
