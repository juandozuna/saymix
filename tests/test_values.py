from __future__ import annotations

import math

import pytest

from x32_mcp.osc import X32Error
from x32_mcp.values import (
    db_token,
    differences,
    fit_text,
    make_line,
    parse_line,
    quote,
    same_token,
    to_number,
    unquote,
)


def test_parse_line_keeps_quoted_strings_whole() -> None:
    assert parse_line('/ch/01/config "Kick Drum" 2 RD 1') == ("/ch/01/config", ['"Kick Drum"', "2", "RD", "1"])
    assert parse_line("ch/01//mix/fader   -5.0 ") == ("/ch/01//mix/fader", ["-5.0"])
    assert parse_line("/ch/01/config") == ("/ch/01/config", [])
    assert parse_line('/ch/01/config ""') == ("/ch/01/config", ['""'])


def test_make_line_round_trips() -> None:
    line = '/ch/01/config "Kick Drum" 2 RD 1'
    path, tokens = parse_line(line)
    assert make_line(path, tokens) == line
    assert make_line("ch/01/mix/fader/", ["-5.0"]) == "/ch/01/mix/fader -5.0"


@pytest.mark.parametrize(("text", "expected"), [
    ("Kick", '"Kick"'),
    ("A very long channel name", '"A very long "'),
    ('say "hi"', "\"say 'hi'\""),
    ("tab\tand\nnewline", '"tab and newl"'),
    ("", '""'),
])
def test_quote(text: str, expected: str) -> None:
    assert quote(text) == expected
    assert len(quote(text)) <= 14


def test_quote_limit_and_never_contains_inner_double_quotes() -> None:
    assert quote("abcdefghijklmnop") == '"abcdefghijkl"'
    assert quote("abcdefghijklmnop", limit=4) == '"abcd"'
    assert '"' not in quote('"""')[1:-1]


def test_unquote() -> None:
    assert unquote('"Kick"') == "Kick"
    assert unquote('""') == ""
    assert unquote("RD") == "RD"
    assert unquote('"') == '"'


@pytest.mark.parametrize(("token", "expected"), [
    ("-oo", -math.inf), ("1k97", 1970.0), ("20k00", 20000.0), ("-5.0", -5.0), ("+3.00", 3.0), ("12", 12.0),
    ("2k", 2000.0), ("ON", None), ("EQ->", None), ("%0101", None), ('"1"', None),
])
def test_to_number(token: str, expected: float | None) -> None:
    got = to_number(token)
    assert got == pytest.approx(expected) if expected is not None else got is None


@pytest.mark.parametrize(("db", "token"), [
    (-5.0, "-5.0"), (0, "0.0"), (-5.04, "-5.0"), (10, "10.0"), (-89.9, "-89.9"), (-90, "-oo"), (-120, "-oo"),
])
def test_db_token(db: float, token: str) -> None:
    assert db_token(db) == token


@pytest.mark.parametrize("db", [10.1, 40, math.nan])
def test_db_token_rejects_out_of_range(db: float) -> None:
    with pytest.raises(X32Error):
        db_token(db)


@pytest.mark.parametrize(("wanted", "actual", "same"), [
    ("ON", "ON", True), ("ON", "OFF", False), ('"Kick"', '"Kick"', True), ('"Kick"', '"Kic"', False),
    ("-5.0", "-5.1", True), ("-5.0", "-7.0", False), ("-oo", "-88.5", True), ("-oo", "-60.0", False),
    ("-oo", "-oo", True), ("2k00", "1k98", True), ("2k00", "2k90", False), ("100", "103", True),
    ("-5.0", "ON", False), ("RD", "GN", False), ("1k97", "1970", True),
])
def test_same_token(wanted: str, actual: str, same: bool) -> None:
    assert same_token(wanted, actual) is same


def test_differences() -> None:
    assert differences("/ch/01/mix/fader -5.0", "/ch/01/mix/fader  -5.1") == []
    assert differences("/ch/01/mix/fader -5.0", "/ch/01/mix/fader -oo") == ["value 1: asked -5.0, console has -oo"]
    assert differences('/ch/01/config "A" 2 ZZ', '/ch/01/config "A" 2 WH 1') == ["value 3: asked ZZ, console has WH"]
    assert differences("/ch/01/mix ON -5.0", "/ch/01/mix ON") == ["value 2: asked -5.0, console has (nothing)"]
    assert differences("/ch/01/mix ON", None) == ["the console does not know this parameter"]


def test_differences_exact_flags_rounding() -> None:
    assert differences("/ch/01/mix/fader -5.0", "/ch/01/mix/fader -5.1", exact=True) == [
        "value 1: asked -5.0, console has -5.1"]
    assert differences("/ch/01/mix/fader -5.0", "/ch/01/mix/fader -5.0", exact=True) == []


@pytest.mark.parametrize(("text", "limit", "fitted"), [
    ("Acustico Navidad", 16, "Acustico Navidad"),
    ("Año nuevo", 16, "Ano nuevo"),
    ('Say "hi"\n now', 16, "Say 'hi' now"),
    ("Acustico Miercoles", 16, "Acustico Miercol"),
    ("Navidad casa de altisimo", 14, "Navidad casa"),
])
def test_fit_text(text: str, limit: int, fitted: str) -> None:
    assert fit_text(text, limit) == fitted
