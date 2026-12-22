"""Pure tests of the reorder logic on a synthetic desk state (same line formats as a real X32)."""

from __future__ import annotations

import random
import re

import pytest

from x32_mcp import nodes, reorder
from x32_mcp.osc import X32Error
from x32_mcp.values import parse_line

KINDS = ["ch", "auxin", "bus", "mtx", "dca"]
LINKED = {"ch": {1, 3}, "auxin": {1}, "bus": {1, 2}, "mtx": {1}}  # pair numbers that are stereo linked
_LINK_NODE = {"ch": "chlink", "auxin": "auxlink", "fxrtn": "fxlink", "bus": "buslink", "mtx": "mtxlink"}
_PANS = ["+0", "-100", "+100", "+12"]
_TYPES = ["POST", "PRE", "EQ->"]

ENC = {"A": '"F02" "P08" "S0203" "X001"', "B": '"S0004" "F50" "S5204" "F64"', "C": '"F72" "-" "F00" "P05"'}
BTN = {"A": '"O02" "O80" "I08" "P0200" "P0051" "P0210" "S901" "-"',
       "B": '"O52" "I52" "P5200" "O64" "O72" "O75" "-" "-"', "C": '"-" "-" "-" "-" "-" "-" "-" "-"'}
SAFES = '"SHOW" 0 {mxsends} 0 0 {chan16} {chan32} {ret} {buses} {lrmtxdca} 0 "X32-Edit 3.00"'


def _tok(state: dict[str, str], path: str) -> list[str]:
    return parse_line(state[path])[1]


def make_state(pans: str = "equal", types: str = "same", seed: int = 0) -> dict[str, str]:
    """Every node of a desk, each with distinct content: strips carry 'T<index>' so their travel can be followed."""
    rng = random.Random(seed)
    state: dict[str, str] = {}
    sends: dict[tuple[str, int], tuple[str, str]] = {}
    for path in nodes.snapshot_nodes():
        state[path] = _line(path, rng, pans, types, sends)
    return state


def _line(path: str, rng: random.Random, pans: str, types: str, sends: dict) -> str:
    link = re.fullmatch(r"/config/(\w+)link", path)
    if link:
        kind = next(k for k, n in _LINK_NODE.items() if n == link[1] + "link")
        count = nodes.STRIP_COUNT[kind] // 2
        return f"{path} " + " ".join("ON" if q in LINKED.get(kind, ()) else "OFF" for q in range(1, count + 1))
    ctrl = re.fullmatch(r"/config/userctrl/([ABC])/(enc|btn)", path)
    if ctrl:
        return f"{path} {(ENC if ctrl[2] == 'enc' else BTN)[ctrl[1]]}"
    special = {
        "/config/osc": f"{path} -14.5 84.3 67.0 F1 PINK 4",
        "/config/talk/A": f"{path} -10.0 OFF OFF %010000000010010001",
        "/config/talk/B": f"{path} -5.0 OFF OFF %110000000000000011",
        "/fx/1/source": f"{path} MIX5 MIX7", "/fx/2/source": f"{path} INS INS", "/fx/3/source": f"{path} M/C MIX16",
        "/outputs/main/01": f"{path} 32 POST OFF", "/outputs/main/02": f"{path} 62 POST OFF",
        "/outputs/main/03": f"{path} 8 POST OFF", "/outputs/main/04": f"{path} 22 POST OFF",
        "/outputs/main/05": f"{path} 2 POST OFF", "/outputs/p16/01": f"{path} 4 POST OFF",
        "/outputs/rec/01": f"{path} 60 IN/LC", "/outputs/rec/02": f"{path} 19 IN/LC",
        nodes.SAFES_NODE: f"{path} " + SAFES.format(
            mxsends=0b1000, chan16=0b101, chan32=1, ret=0b10000010 | 0xF00, buses=0b110,
            lrmtxdca=0b101 | 0xC0 | 1 << 9 | 1 << 15),
    }
    if path in special:
        return special[path]
    if re.fullmatch(r"/outputs/(main|aux|p16|aes|rec)/\d\d", path):
        return f"{path} 0 POST OFF"
    if path.startswith("/headamp/"):
        return f"{path} {rng.choice(['+12.0', '+34.5', '-3.0'])} OFF"
    m = re.fullmatch(r"/(ch|auxin|fxrtn|bus|mtx|main|dca)/(\d+|st|m)(?:/(.*))?", path)
    if not m:
        return f"{path} T0"
    kind, idx, node = m[1], {"st": 1, "m": 2}.get(m[2]) or int(m[2]), m[3] or ""
    name = f'"{kind}{idx}"'
    if node == "config":
        source = {("ch", 3): 53, ("auxin", 2): 55}.get((kind, idx), idx)
        return f"{path} {name} 1 RD" + (f" {source}" if kind in ("ch", "auxin") else "")
    if node == "gate":
        return f"{path} OFF GATE -36.5 41.0 1 0.40  95 {7 if (kind, idx) == ('ch', 9) else 0}"
    if node == "dyn" and kind in ("ch", "bus"):
        key = {("ch", 10): 53, ("bus", 2): 3, ("ch", 20): 35, ("ch", 11): 3}.get((kind, idx), 0)
        return f"{path} OFF COMP PEAK LOG -37.5 3.0 0 7.50 60 4.48  40 POST {key} 100 OFF"
    if node == "dyn":
        return f"{path} OFF COMP PEAK LIN -11.5 3.0 3 1.50 35 0.02   5 PRE 100 ON"
    if node.startswith("mix/"):
        j = int(node[4:])
        level = f"{-(idx * 3 + j) / 2:5.1f}"
        if j % 2 == 0:
            return f"{path} ON {level}"
        pan = rng.choice(_PANS) if pans == "varied" else "+0"
        kind_of_send = rng.choice(_TYPES) if types == "varied" else "POST"
        return f"{path} ON {level} {pan} {kind_of_send} 0"
    if node == "grp":
        return f"{path} %{(idx * 37) % 256:08b} %000{idx % 8:03b}"
    if node == "automix":
        return f"{path} {'X' if (kind, idx) == ('ch', 3) else 'OFF'} -12.0"
    return f"{path} T{idx}"


def identity(kind: str) -> list[int]:
    return list(range(1, nodes.STRIP_COUNT[kind] + 1))


def swapped(kind: str, a: int, b: int) -> list[int]:
    order = identity(kind)
    order[a - 1], order[b - 1] = b, a
    return order


def random_order(rng: random.Random, kind: str, state: dict[str, str], whole_pairs: bool = False) -> list[int]:
    """A legal order: linked pairs stay together on odd positions, everything else is shuffled."""
    n = nodes.STRIP_COUNT[kind]
    if whole_pairs and kind in nodes.LINK_NODE:
        pairs = [(a, a + 1) for a in range(1, n, 2)]
        rng.shuffle(pairs)
        return [x for pair in pairs for x in pair]
    linked = [a for a in range(1, n, 2) if reorder._partner(state, kind, a)] if kind in nodes.LINK_NODE else []
    order = [0] * n
    for a, slot in zip(linked, rng.sample(range(1, n, 2), len(linked))):
        order[slot - 1], order[slot] = a, a + 1
    rest = [i for i in identity(kind) if i not in order]
    rng.shuffle(rest)
    return [x or rest.pop() for x in order]


def expected_subset(state: dict[str, str], kind: str) -> dict[str, str]:
    return {p: state[p] for p in reorder.needed_nodes(kind)}


# ---- basics --------------------------------------------------------------------------------------


@pytest.fixture
def state() -> dict[str, str]:
    return make_state()


@pytest.mark.parametrize("kind", KINDS)
def test_identity_changes_nothing(state, kind):
    assert reorder.remap(state, kind, identity(kind)) == expected_subset(state, kind)
    assert reorder.check(state, kind, identity(kind)) == []


@pytest.mark.parametrize("kind", KINDS)
def test_remap_does_not_modify_input(state, kind):
    before = dict(state)
    reorder.remap(state, kind, random_order(random.Random(1), kind, state))
    assert state == before


@pytest.mark.parametrize("kind", KINDS)
def test_inverse_property_over_random_orders(kind):
    rng = random.Random(7)
    for round_ in range(40):
        # sends share pan per odd/even pair, so with varied pans only whole-pair moves are reversible
        varied = kind in ("bus", "mtx") and round_ % 2 == 0
        s = make_state(pans="varied" if varied else "equal", seed=round_)
        order = random_order(rng, kind, s, whole_pairs=varied)
        moved = reorder.remap(s, kind, order)
        assert reorder.remap(moved, kind, reorder.inverse(order)) == expected_subset(s, kind)


def test_needed_nodes(state):
    assert "/headamp/127" in reorder.needed_nodes("ch")
    assert "/headamp/000" not in reorder.needed_nodes("bus")
    assert "/mtx/01/dyn" not in reorder.needed_nodes("ch")  # matrix and main dynamics have no key source
    for kind in KINDS:
        assert set(reorder.needed_nodes(kind)) <= set(state)


def test_headamp_is_left_as_it_was(state):
    new = reorder.remap(state, "ch", swapped("ch", 3, 7))
    assert all(new[p] == state[p] for p in new if p.startswith("/headamp/"))


@pytest.mark.parametrize("kind", ["fxrtn", "main", "nonsense"])
def test_unsupported_kinds_are_refused(state, kind):
    with pytest.raises(X32Error):
        reorder.needed_nodes(kind)
    with pytest.raises(X32Error):
        reorder.move(state, kind, [1], 2)


def test_fxrtn_refusal_explains_why(state):
    with pytest.raises(X32Error, match="hard-wired"):
        reorder.swap(state, "fxrtn", 1, 2)


def test_order_must_be_a_full_permutation(state):
    with pytest.raises(X32Error):
        reorder.remap(state, "dca", [1, 2, 3])
    with pytest.raises(X32Error):
        reorder.remap(state, "dca", [1, 1, 3, 4, 5, 6, 7, 8])


# ---- the strips and what refers to them ------------------------------------------------------------


def test_strip_nodes_travel_with_the_strip(state):
    new = reorder.remap(state, "ch", swapped("ch", 3, 7))
    assert new["/ch/03/preamp"] == "/ch/03/preamp T7"
    assert new["/ch/07/eq/2"] == "/ch/07/eq/2 T3"
    assert new["/ch/07/config"] == '/ch/07/config "ch3" 1 RD 53'  # name and input source travel: audio follows
    assert new["/ch/05/preamp"] == state["/ch/05/preamp"]


def test_dca_nodes_travel(state):
    new = reorder.remap(state, "dca", swapped("dca", 1, 3))
    assert new["/dca/1/config"] == '/dca/1/config "dca3" 1 RD'
    assert new["/dca/3"] == "/dca/3 T1"


def test_key_source_in_gate_and_dyn_follows_channels(state):
    new = reorder.remap(state, "ch", swapped("ch", 7, 12))
    assert _tok(new, "/ch/09/gate")[7] == "12"
    new = reorder.remap(state, "ch", swapped("ch", 3, 12))
    assert _tok(new, "/ch/11/dyn")[12] == "12"
    assert _tok(new, "/bus/02/dyn")[12] == "12"  # bus dynamics key from channels too
    assert _tok(new, "/ch/09/gate")[7] == "7"
    assert _tok(new, "/ch/10/dyn")[12] == "53"  # a bus reference is not a channel


def test_key_source_of_a_moved_strip_is_rewritten_too(state):
    new = reorder.remap(state, "ch", swapped("ch", 9, 12))
    assert _tok(new, "/ch/12/gate")[7] == "7"
    new = reorder.remap(state, "ch", swapped("ch", 7, 9))
    assert _tok(new, "/ch/07/gate")[7] == "9"  # ch 9 keyed from ch 7; now both have changed places


def test_key_source_for_aux_and_bus_ranges(state):
    new = reorder.remap(state, "auxin", swapped("auxin", 3, 4))
    assert _tok(new, "/ch/20/dyn")[12] == "36"
    new = reorder.remap(state, "bus", swapped("bus", 5, 7))
    assert _tok(new, "/ch/10/dyn")[12] == "55"
    assert _tok(new, "/ch/09/gate")[7] == "7"


def test_direct_out_sources(state):
    new = reorder.remap(state, "ch", swapped("ch", 7, 9))
    assert _tok(new, "/outputs/main/01")[0] == "34"
    assert _tok(new, "/outputs/main/02")[0] == "62"
    new = reorder.remap(state, "auxin", swapped("auxin", 5, 6))
    assert _tok(new, "/outputs/main/02")[0] == "63"
    new = reorder.remap(state, "bus", swapped("bus", 5, 7))
    assert _tok(new, "/outputs/main/03")[0] == "10"
    assert _tok(new, "/outputs/p16/01")[0] == "4"
    assert _tok(new, "/outputs/rec/02")[0] == "19"
    new = reorder.remap(state, "mtx", swapped("mtx", 3, 5))
    assert _tok(new, "/outputs/main/04")[0] == "24"
    assert _tok(new, "/outputs/main/05")[0] == "2"  # main R is not a matrix


def test_other_output_fields_are_untouched(state):
    new = reorder.remap(state, "ch", swapped("ch", 7, 9))
    assert new["/outputs/main/01"] == "/outputs/main/01 34 POST OFF"


def test_user_control_encoders_and_buttons_in_flat_numbering(state):
    new = reorder.remap(state, "ch", swapped("ch", 3, 9))
    assert new["/config/userctrl/A/enc"] == '/config/userctrl/A/enc "F08" "P02" "S0803" "X001"'
    # O80 is a mute group; P with y=0 is a channel page; P0051 (FX page) and P0210 (meter page) are not strips
    assert new["/config/userctrl/A/btn"] == (
        '/config/userctrl/A/btn "O08" "O80" "I02" "P0800" "P0051" "P0210" "S901" "-"')
    assert new["/config/userctrl/C/enc"] == state["/config/userctrl/C/enc"]


def test_user_control_page_button_exception_and_send_encoders(state):
    new = reorder.remap(state, "bus", swapped("bus", 5, 7))
    assert new["/config/userctrl/B/enc"] == '/config/userctrl/B/enc "S0006" "F50" "S5404" "F64"'
    assert new["/config/userctrl/B/btn"] == '/config/userctrl/B/btn "O54" "I54" "P5400" "O64" "O72" "O75" "-" "-"'
    assert new["/config/userctrl/A/btn"] == state["/config/userctrl/A/btn"]
    assert any("S5204" in w for w in reorder.check(state, "bus", swapped("bus", 5, 7)))  # bus send encoder: warned


def test_user_controls_for_matrices_and_dcas(state):
    new = reorder.remap(state, "mtx", [3, 4, 1, 2, 5, 6])
    assert _tok(new, "/config/userctrl/B/enc")[3] == '"F66"'
    new = reorder.remap(state, "dca", swapped("dca", 1, 4))
    assert _tok(new, "/config/userctrl/C/enc")[0] == '"F75"'
    assert _tok(new, "/config/userctrl/B/btn")[4:6] == ['"O75"', '"O72"']


def _safes(state: dict[str, str]) -> dict[str, int]:
    names = ["name", "inputs", "mxsends", "mxbuses", "console", "chan16", "chan32", "return", "buses", "lrmtxdca"]
    return {n: int(t) for n, t in zip(names[1:], _tok(state, nodes.SAFES_NODE)[1:10])}


def test_safes_channels(state):
    new = _safes(reorder.remap(state, "ch", swapped("ch", 3, 18)))
    assert (new["chan16"], new["chan32"]) == (0b001, 0b11)


def test_safes_aux_return_keeps_fx_bits(state):
    assert _safes(reorder.remap(state, "auxin", swapped("auxin", 3, 8)))["return"] == 0xF06


def test_safes_buses_and_sends(state):
    new = _safes(reorder.remap(state, "bus", [3, 4, 1, 2, *range(5, 17)]))
    assert (new["buses"], new["mxsends"]) == (0b1001, 0b0010)


def test_safes_matrices_and_dcas(state):
    new = _safes(reorder.remap(state, "mtx", [3, 4, 5, 6, 1, 2]))
    assert new["lrmtxdca"] == 0b10001 | 0xC0 | 1 << 9 | 1 << 15
    new = _safes(reorder.remap(state, "dca", swapped("dca", 2, 5)))
    assert new["lrmtxdca"] == 0b101 | 0xC0 | 1 << 12 | 1 << 15


def test_safes_other_fields_and_text_are_kept(state):
    line = reorder.remap(state, "ch", swapped("ch", 3, 18))[nodes.SAFES_NODE]
    assert line.startswith(f'{nodes.SAFES_NODE} "SHOW" 0 8 0 0 ') and line.endswith('"X32-Edit 3.00"')


# ---- stereo links ----------------------------------------------------------------------------------


def test_link_flags_follow_the_pair(state):
    plan = reorder.move(state, "ch", [1], 9)  # ch 2 is linked to ch 1 and comes along
    assert plan.brought == [2] and plan.order[8:10] == [1, 2]
    new = reorder.remap(state, "ch", plan.order)
    flags = _tok(new, "/config/chlink")
    assert [q for q, f in enumerate(flags, 1) if f == "ON"] == [2, 5]
    assert new["/ch/09/config"].startswith('/ch/09/config "ch1"')


def test_linked_pair_cannot_be_split(state):
    with pytest.raises(X32Error) as err:
        reorder.check(state, "ch", [1, 3, 2, *range(4, 33)])
    assert "ch 1 'ch1'" in str(err.value) and "ch 2 'ch2'" in str(err.value)


def test_linked_pair_cannot_flip_or_start_on_even_position(state):
    with pytest.raises(X32Error, match="same order"):
        reorder.check(state, "ch", [2, 1, *range(3, 33)])
    with pytest.raises(X32Error):
        reorder.check(state, "ch", [3, 1, 2, *range(4, 33)])


def test_move_suggests_the_nearest_legal_target(state):
    with pytest.raises(X32Error, match=r"nearest legal target position is \d+"):
        reorder.move(state, "ch", [3], 2)


def test_move_brings_partner_in_the_right_order(state):
    plan = reorder.move(state, "ch", [6], 1)
    assert plan.order[:3] == [5, 6, 1] and plan.brought == [5]


def test_swap_two_pairs_and_report_partners(state):
    plan = reorder.swap(state, "bus", 2, 3)
    assert plan.order[:4] == [3, 4, 1, 2] and plan.brought == [1, 4]


def test_swap_rejects_mixed_or_self_pairs(state):
    with pytest.raises(X32Error, match="linked"):
        reorder.swap(state, "ch", 1, 3)
    with pytest.raises(X32Error, match="flip"):
        reorder.swap(state, "ch", 1, 2)
    with pytest.raises(X32Error):
        reorder.swap(state, "ch", 4, 4)


def test_move_arrange_helpers(state):
    assert reorder.move(state, "dca", [5, 6], 2).order == [1, 5, 6, 2, 3, 4, 7, 8]
    assert reorder.swap(state, "dca", 1, 3).order == [3, 2, 1, 4, 5, 6, 7, 8]
    assert reorder.arrange(state, "dca", [8, 2]).order == [8, 2, 1, 3, 4, 5, 6, 7]
    for bad in (lambda: reorder.move(state, "dca", [1], 9), lambda: reorder.move(state, "dca", [9], 1),
                lambda: reorder.arrange(state, "dca", [1, 1])):
        with pytest.raises(X32Error):
            bad()


# ---- bus and matrix sends ---------------------------------------------------------------------------


def _send(state: dict[str, str], owner: str, j: int) -> list[str]:
    return _tok(state, f"{owner}/mix/{j:02d}")


def test_whole_pair_moves_keep_every_send_value():
    s = make_state(pans="varied", types="varied")
    order = [1, 2, 3, 4, 7, 8, 5, 6, *range(9, 17)]
    new = reorder.remap(s, "bus", order)
    assert not [w for w in reorder.check(s, "bus", order) if "pan" in w]
    for owner in ("/ch/01", "/auxin/03", "/fxrtn/02"):
        for j, old in ((5, 7), (6, 8), (7, 5), (8, 6)):
            assert _send(new, owner, j) == _send(s, owner, old)


def test_odd_even_send_formats_survive_single_bus_swap(state):
    new = reorder.remap(state, "bus", swapped("bus", 5, 8))
    old = {j: _send(state, "/ch/01", j) for j in range(5, 9)}
    assert _send(new, "/ch/01", 5) == [*old[8][:2], *old[7][2:]]  # bus 8's on/level, the pair data of its old pair
    assert _send(new, "/ch/01", 8) == old[5][:2]  # even sends carry only on/level
    assert len(_send(new, "/ch/01", 6)) == 2


def test_send_level_spacing_is_preserved(state):
    new = reorder.remap(state, "bus", swapped("bus", 5, 7))
    assert new["/ch/01/mix/05"] == "/ch/01/mix/05" + state["/ch/01/mix/07"][len("/ch/01/mix/07"):]


def test_pair_mixing_with_different_send_type_is_refused():
    s = make_state()
    s["/ch/01/mix/07"] = "/ch/01/mix/07 ON -3.0 +0 PRE 0"
    with pytest.raises(X32Error, match="whole pairs") as err:
        reorder.check(s, "bus", swapped("bus", 5, 7))
    assert "bus 7" in str(err.value) and "ch 1" in str(err.value)
    reorder.check(s, "bus", [1, 2, 3, 4, 7, 8, 5, 6, *range(9, 17)])  # as whole pairs it is fine


def test_pair_mixing_with_different_pan_warns_about_the_loss():
    s = make_state()
    s["/ch/01/mix/05"] = "/ch/01/mix/05 ON -3.0 -100 POST 0"
    s["/ch/01/mix/07"] = "/ch/01/mix/07 ON -3.0 +100 POST 0"
    warnings = reorder.check(s, "bus", swapped("bus", 5, 7))
    assert any("pan" in w for w in warnings)
    new = reorder.remap(s, "bus", swapped("bus", 5, 7))
    assert _send(new, "/ch/01", 5)[2:] == ["+100", "POST", "0"]  # pan follows the odd bus of the new pair


def test_matrix_sends_of_buses_and_main(state):
    new = reorder.remap(state, "mtx", [3, 4, 1, 2, 5, 6])
    for owner in ("/bus/04", "/main/st", "/main/m"):
        assert _send(new, owner, 1) == _send(state, owner, 3)
        assert _send(new, owner, 3) == _send(state, owner, 1)
    s = make_state()
    s["/bus/01/mix/03"] = "/bus/01/mix/03 ON -3.0 +0 PRE 0"
    with pytest.raises(X32Error, match="whole pairs"):
        reorder.check(s, "mtx", swapped("mtx", 3, 5))


def test_bus_references_elsewhere(state):
    new = reorder.remap(state, "bus", swapped("bus", 5, 7))
    assert _tok(new, "/fx/1/source") == ["MIX7", "MIX5"]
    assert new["/fx/2/source"] == state["/fx/2/source"] and new["/fx/3/source"] == state["/fx/3/source"]
    assert _tok(new, "/config/osc")[5] == "6"
    assert _tok(new, "/config/talk/A")[3] == "%010000000011000001"  # bits above 15 (main) stay
    assert _tok(new, "/config/talk/B")[3] == "%110000000000000011"
    assert _tok(new, "/ch/03/config")[3] == "55" and _tok(new, "/auxin/02/config")[3] == "53"  # bus as input source


def test_input_sources_are_not_touched_when_channels_move(state):
    new = reorder.remap(state, "ch", swapped("ch", 3, 9))
    assert _tok(new, "/ch/09/config")[3] == "53"
    assert _tok(new, "/ch/03/config")[3] == "9"  # physical input 9 travelled with ch 9


def test_matrix_references_elsewhere(state):
    state["/config/osc"] = "/config/osc -14.5 84.3 67.0 F1 PINK 22"
    new = reorder.remap(state, "mtx", swapped("mtx", 3, 5))
    assert _tok(new, "/config/osc")[5] == "24"
    new = reorder.remap(state, "bus", swapped("bus", 5, 7))
    assert _tok(new, "/config/osc")[5] == "22"  # a matrix target is not a bus


# ---- DCA groups, automix ----------------------------------------------------------------------------


def _swap_bits(bits: str, a: int, b: int) -> str:
    chars = list(bits)
    ia, ib = len(bits) - a, len(bits) - b
    chars[ia], chars[ib] = chars[ib], chars[ia]
    return "".join(chars)


def test_dca_bitmaps_in_every_group_node(state):
    new = reorder.remap(state, "dca", swapped("dca", 1, 3))
    for kind in ("ch", "auxin", "fxrtn", "bus"):
        for i in range(1, nodes.STRIP_COUNT[kind] + 1):
            path = f"/{kind}/{i:02d}/grp"
            old, now = _tok(state, path), _tok(new, path)
            assert now[0] == "%" + _swap_bits(old[0][1:], 1, 3)
            assert now[1] == old[1]  # mute groups are not DCAs


def test_automix_warning_when_leaving_channels_1_to_8(state):
    assert any("automix" in w.lower() and "ch 3" in w for w in reorder.check(state, "ch", swapped("ch", 3, 12)))
    assert reorder.check(state, "ch", swapped("ch", 3, 7)) == []



def _only_linked(state: dict[str, str], *pairs: int) -> dict[str, str]:
    flags = ["ON" if p in pairs else "OFF" for p in range(1, 17)]
    return {**state, "/config/chlink": f"/config/chlink {' '.join(flags)}"}


def test_move_singles_shifts_only_unlinked_strips(state):
    linked = _only_linked(state, 2, 3)  # ch 3-4 and 5-6
    plan = reorder.move_singles(linked, "ch", [9], 1)
    assert plan.order[:10] == [9, 1, 3, 4, 5, 6, 2, 7, 8, 10]
    assert plan.order[10:] == list(range(11, 33))


def test_move_singles_refuses_linked_strips_and_positions(state):
    linked = _only_linked(state, 2)
    for strips, to in (([3], 1), ([1], 4)):
        with pytest.raises(X32Error, match="linked pair"):
            reorder.move_singles(linked, "ch", strips, to)


def test_refused_move_of_a_single_strip_suggests_moving_around_pairs(state):
    with pytest.raises(X32Error, match="around_pairs"):
        reorder.move(_only_linked(state, 2, 3), "ch", [9], 1)
