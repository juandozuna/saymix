from __future__ import annotations

import struct
import time

import pytest
from simulator import Simulator

from x32_mcp.osc import OscLink, X32Error, X32Timeout, decode, encode


def test_encode_known_bytes() -> None:
    assert encode("/ch/01/mix/fader", 0.75) == b"/ch/01/mix/fader\0\0\0\0,f\0\0" + struct.pack(">f", 0.75)
    assert encode("/xinfo") == b"/xinfo\0\0"
    assert encode("/", "ab") == b"/\0\0\0,s\0\0ab\0\0"
    assert encode("/", "abcd") == b"/\0\0\0,s\0\0abcd\0\0\0\0"  # a string that fills the word still needs a null
    assert encode("/x", True, -2) == b"/x\0\0,ii\0\0\0\0\x01\xff\xff\xff\xfe"
    assert encode("/b", b"abc") == b"/b\0\0,b\0\0\0\0\0\x03abc\0"


def test_round_trip() -> None:
    address, args = decode(encode("/some/path", 7, -5, 2.5, "héllo", "", b"\0\1\2\3\4", "x" * 11))
    assert address == "/some/path"
    assert args[:2] == [7, -5]
    assert args[2] == pytest.approx(2.5)
    assert args[3:] == ["héllo", "", b"\0\1\2\3\4", "x" * 11]


def test_decode_message_without_arguments() -> None:
    assert decode(encode("/xinfo")) == ("/xinfo", [])


def test_encode_rejects_unsupported_types() -> None:
    with pytest.raises(TypeError):
        encode("/x", None)


def test_decode_rejects_unsupported_tags() -> None:
    with pytest.raises(X32Error):
        decode(b"/x\0\0,T\0\0")


def link_for(sim: Simulator, timeout: float = 0.1, retries: int = 3) -> OscLink:
    return OscLink(sim.host, sim.port, timeout=timeout, retries=retries)


def test_query_and_typed_set(sim: Simulator) -> None:
    link = link_for(sim)
    assert link.query("/ch/01/mix/on") == [0]
    link.send("/ch/01/mix/fader", 0.75)
    assert link.query("/ch/01/mix/fader") == [pytest.approx(0.75, abs=0.001)]
    assert sim.line("/ch/01/mix/fader") == "/ch/01/mix/fader 0.0"
    link.close()


def test_node_reads_nodes_and_leaves(sim: Simulator) -> None:
    link = link_for(sim)
    assert link.node("ch/24/mix") == "/ch/24/mix OFF   -oo ON +0 OFF   -oo"
    assert link.node("/ch/24/mix/fader") == "/ch/24/mix/fader -oo"
    assert link.node("config/chlink/1-2") == "/config/chlink/1-2 OFF"
    assert link.node("main/st/mix/on") == "/main/st/mix/on ON"
    link.close()


def test_node_of_unknown_path_is_none_while_console_answers(sim: Simulator) -> None:
    link = link_for(sim, retries=2)
    assert link.node("ch/99/nothing") is None
    link.close()


def test_write_line_waits_for_echo_and_echoes_invalid_lines(sim: Simulator) -> None:
    link = link_for(sim)
    link.write_line("/ch/01/mix/fader -5.0")
    link.write_line("/ch/01/nonsense 1 2 3")
    link.write_line("/ch/01/config \"A\" 99 ZZ")
    assert sim.writes == ["/ch/01/mix/fader -5.0", "/ch/01/nonsense 1 2 3", '/ch/01/config "A" 99 ZZ']
    assert sim.line("/ch/01/mix/fader") == "/ch/01/mix/fader -5.0"
    link.close()


def test_nodes_reads_many_and_skips_unknown(sim: Simulator) -> None:
    link = link_for(sim)
    paths = [f"/ch/{i:02d}/mix" for i in range(1, 33)] + ["/ch/40/mix"]
    found = link.nodes(paths, window=8)
    assert set(found) == set(paths[:-1])
    assert found["/ch/05/mix"].startswith("/ch/05/mix ")
    link.close()


def test_retries_when_packets_are_dropped(sim: Simulator) -> None:
    link = link_for(sim, timeout=0.08)
    link.query("/xinfo")  # packet 1 goes through, packet 2 is lost, 3 arrives
    sim.drop_every = 2
    assert link.node("ch/01/mix") is not None
    link.write_line("/ch/01/mix/fader -3.0")
    assert sim.counters.dropped >= 1
    assert sim.line("/ch/01/mix/fader") == "/ch/01/mix/fader -3.0"
    link.close()


def test_nodes_leaves_out_what_got_no_reply(sim: Simulator) -> None:
    link = link_for(sim, timeout=0.05)
    sim.drop_every = 3
    paths = [f"/ch/{i:02d}/mix" for i in range(1, 17)]
    found = link.nodes(paths)
    assert 0 < len(found) < len(paths)
    assert set(found) <= set(paths)
    link.close()


def test_times_out_when_the_console_is_silent(sim: Simulator) -> None:
    link = link_for(sim, timeout=0.05, retries=2)
    sim.silent = True
    start = time.monotonic()
    for call in (lambda: link.query("/xinfo"), lambda: link.node("ch/01/mix"),
                 lambda: link.write_line("/ch/01/mix/fader 0")):
        with pytest.raises(X32Timeout):
            call()
    assert time.monotonic() - start < 3
    assert sim.writes == []
    link.close()


def test_gives_up_after_all_retries_are_dropped(sim: Simulator) -> None:
    link = link_for(sim, timeout=0.05, retries=3)
    sim.drop_every = 1
    with pytest.raises(X32Timeout, match="No reply"):
        link.query("/xinfo")
    assert sim.counters.dropped == 3
    link.close()


def test_stale_replies_are_ignored(sim: Simulator) -> None:
    link = link_for(sim)
    sim.noise = [("node", ("/ch/02/mix/fader -1.0\n",)), ("/ch/01/mix/on", (1,)), ("/", ("some other line",))]
    assert link.node("ch/01/mix/fader") == "/ch/01/mix/fader -oo"
    assert link.query("/ch/01/mix/on") == [0]
    link.write_line("/ch/01/mix/fader -4.0")
    assert link.nodes(["/ch/01/mix/fader", "/ch/03/mix/fader"]) == {
        "/ch/01/mix/fader": "/ch/01/mix/fader -4.0", "/ch/03/mix/fader": "/ch/03/mix/fader -oo"}
    link.close()


def test_replies_that_arrived_late_are_drained_before_the_next_request(sim: Simulator) -> None:
    link = link_for(sim)
    link.query("/xinfo")
    sim.inject("/ch/01/mix/on", 1)
    sim.inject("node", "/ch/01/mix/on ON\n")
    time.sleep(0.05)
    assert link.query("/ch/01/mix/on") == [0]
    assert link.node("ch/01/mix/on") == "/ch/01/mix/on OFF"
    link.close()


def test_meters_reply_arrives_on_the_requested_address(sim: Simulator) -> None:
    link = link_for(sim)
    (blob,) = link.query("/meters", "/meters/6", 16, reply="/meters/6")
    count = struct.unpack_from("<i", blob)[0]
    assert len(blob) == 4 + 4 * count
    link.close()


def test_unreachable_console_raises_timeout() -> None:
    link = OscLink("127.0.0.1", 9, timeout=0.05, retries=2)
    with pytest.raises(X32Timeout):
        link.query("/xinfo")
    link.close()
