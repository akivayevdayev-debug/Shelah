import pytest

from backend.utils.env import env_bool, env_float, env_int


def test_env_int_parses_and_falls_back(monkeypatch):
    monkeypatch.delenv("X_INT", raising=False)
    assert env_int("X_INT", 7) == 7
    monkeypatch.setenv("X_INT", "")
    assert env_int("X_INT", 7) == 7
    monkeypatch.setenv("X_INT", " 42 ")
    assert env_int("X_INT", 7) == 42
    monkeypatch.setenv("X_INT", "nope")
    assert env_int("X_INT", "dflt") == "dflt"
    monkeypatch.setenv("X_INT", "-3")
    assert env_int("X_INT", 7) == -3


def test_env_int_minimum(monkeypatch):
    monkeypatch.setenv("X_INT", "0")
    assert env_int("X_INT", 5, minimum=1) == 5
    monkeypatch.setenv("X_INT", "-2")
    assert env_int("X_INT", 5, minimum=1) == 5
    monkeypatch.setenv("X_INT", "3")
    assert env_int("X_INT", 5, minimum=1) == 3


def test_env_float(monkeypatch):
    monkeypatch.delenv("X_F", raising=False)
    assert env_float("X_F", 1.5) == 1.5
    monkeypatch.setenv("X_F", "")
    assert env_float("X_F", 1.5) == 1.5
    monkeypatch.setenv("X_F", "2.25")
    assert env_float("X_F", 1.5) == 2.25
    monkeypatch.setenv("X_F", "abc")
    assert env_float("X_F", 1.5) == 1.5


@pytest.mark.parametrize("raw,default,expected", [
    (None, False, False), (None, True, True), ("", True, True), ("  ", False, False),
    ("true", False, True), (" TRUE ", False, True), ("false", True, False),
    ("1", False, False), ("yes", True, False),
])
def test_env_bool(monkeypatch, raw, default, expected):
    if raw is None:
        monkeypatch.delenv("X_B", raising=False)
    else:
        monkeypatch.setenv("X_B", raw)
    assert env_bool("X_B", default) is expected


def test_env_bool_custom_truthy(monkeypatch):
    monkeypatch.setenv("X_B", "1")
    assert env_bool("X_B", False, truthy=("1", "true")) is True
