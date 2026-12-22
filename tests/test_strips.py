from __future__ import annotations

import pytest

from x32_mcp import nodes
from x32_mcp.osc import X32Error
from x32_mcp.strips import Strip, parse_strip


@pytest.mark.parametrize(("text", "kind", "index"), [
    ("ch 5", "ch", 5), ("Channel05", "ch", 5), ("/ch/05", "ch", 5), ("ch05", "ch", 5), ("CH5", "ch", 5),
    ("input 12", "ch", 12), ("ch_32", "ch", 32), ("ch-1", "ch", 1),
    ("aux 1", "auxin", 1), ("auxin8", "auxin", 8), ("/auxin/03", "auxin", 3),
    ("fx 2", "fxrtn", 2), ("fxrtn3", "fxrtn", 3), ("FX return 8", "fxrtn", 8),
    ("bus 3", "bus", 3), ("mixbus 16", "bus", 16), ("/bus/01", "bus", 1),
    ("mtx 1", "mtx", 1), ("matrix 6", "mtx", 6),
    ("dca 4", "dca", 4), ("/dca/8", "dca", 8),
    ("main", "main", 1), ("Main LR", "main", 1), ("lr", "main", 1), ("st", "main", 1), ("master", "main", 1),
    ("/main/st", "main", 1),
    ("mono", "main", 2), ("main m", "main", 2), ("mc", "main", 2), ("Main Mono", "main", 2), ("/main/m", "main", 2),
])
def test_parse_strip(text: str, kind: str, index: int) -> None:
    assert parse_strip(text) == Strip(kind, index)


@pytest.mark.parametrize("text", ["ch 33", "ch 0", "bus 17", "aux 9", "fx 9", "mtx 7", "dca 9", "ch", "main 3",
                                  "banana", "", "ch five", "5"])
def test_parse_strip_rejects(text: str) -> None:
    with pytest.raises(X32Error):
        parse_strip(text)


def test_parse_strip_limits_kinds() -> None:
    assert parse_strip("ch 1", "ch", "bus") == Strip("ch", 1)
    with pytest.raises(X32Error, match="accepts: ch, bus"):
        parse_strip("dca 1", "ch", "bus")
    with pytest.raises(X32Error):
        parse_strip("main", "ch")


@pytest.mark.parametrize(("strip", "path", "flat", "text"), [
    (Strip("ch", 1), "/ch/01", 0, "ch 1"), (Strip("ch", 32), "/ch/32", 31, "ch 32"),
    (Strip("auxin", 1), "/auxin/01", 32, "auxin 1"), (Strip("fxrtn", 8), "/fxrtn/08", 47, "fxrtn 8"),
    (Strip("bus", 1), "/bus/01", 48, "bus 1"), (Strip("bus", 16), "/bus/16", 63, "bus 16"),
    (Strip("mtx", 6), "/mtx/06", 69, "mtx 6"), (Strip("main", 1), "/main/st", 70, "main"),
    (Strip("main", 2), "/main/m", 71, "mono"), (Strip("dca", 1), "/dca/1", 72, "dca 1"),
    (Strip("dca", 8), "/dca/8", 79, "dca 8"),
])
def test_strip_path_flat_index_and_text(strip: Strip, path: str, flat: int, text: str) -> None:
    assert (strip.path, strip.flat, str(strip)) == (path, flat, text)


def test_flat_indexes_are_unique_and_cover_0_to_79() -> None:
    every = [Strip(kind, i) for kind, count in nodes.STRIP_COUNT.items() for i in range(1, count + 1)]
    every += [Strip("main", 1), Strip("main", 2)]
    assert sorted(s.flat for s in every) == list(range(80))


def test_strip_path_rejects_unknown_index() -> None:
    with pytest.raises(ValueError):
        nodes.strip_path("ch", 33)


def test_snapshot_nodes_are_unique_and_complete() -> None:
    paths = nodes.snapshot_nodes()
    assert len(paths) == len(set(paths)) == 2110
    assert "/ch/01/mix/32" not in paths  # sends go to 16 mixes
    assert {"/ch/32/mix/16", "/main/m/mix", "/dca/8", "/dca/8/config", "/config/chlink", "/headamp/127",
            nodes.SAFES_NODE} <= set(paths)
