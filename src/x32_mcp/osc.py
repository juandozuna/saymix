"""Minimal OSC codec and a synchronous, thread-safe UDP link to the console."""

from __future__ import annotations

import socket
import struct
import threading
import time
from pathlib import Path
from typing import IO, Any

try:  # Mac and Linux
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

from mcp.server.mcpserver.exceptions import ToolError

PORT = 10023


class X32Error(ToolError):
    """Base class for errors shown to the agent. The SDK hides the text of anything that is not a ToolError."""


class X32Timeout(X32Error):
    """The console did not answer."""


def _pad(raw: bytes) -> bytes:
    return raw + b"\0" * (4 - len(raw) % 4)


def encode(address: str, *args: Any) -> bytes:
    """Encode an OSC message. bool/int -> i, float -> f, str -> s, bytes -> b."""
    tags, payload = ",", b""
    for arg in args:
        if isinstance(arg, (bool, int)):
            tags += "i"
            payload += struct.pack(">i", int(arg))
        elif isinstance(arg, float):
            tags += "f"
            payload += struct.pack(">f", arg)
        elif isinstance(arg, str):
            tags += "s"
            payload += _pad(arg.encode("utf-8", "surrogateescape"))
        elif isinstance(arg, bytes):
            tags += "b"
            payload += struct.pack(">i", len(arg)) + arg + b"\0" * (-len(arg) % 4)
        else:
            raise TypeError(f"unsupported OSC argument type: {type(arg).__name__}")
    head = _pad(address.encode())
    return head + _pad(tags.encode()) + payload if args else head


def _read_str(data: bytes, pos: int) -> tuple[str, int]:
    end = data.index(b"\0", pos)
    return data[pos:end].decode("utf-8", "surrogateescape"), pos + (end - pos) + 4 - (end - pos) % 4


def decode(data: bytes) -> tuple[str, list[Any]]:
    """Decode an OSC message into (address, args)."""
    address, pos = _read_str(data, 0)
    if pos >= len(data):
        return address, []
    tags, pos = _read_str(data, pos)
    args: list[Any] = []
    for tag in tags[1:]:
        if tag == "i":
            args.append(struct.unpack_from(">i", data, pos)[0])
            pos += 4
        elif tag == "f":
            args.append(struct.unpack_from(">f", data, pos)[0])
            pos += 4
        elif tag == "s":
            text, pos = _read_str(data, pos)
            args.append(text)
        elif tag == "b":
            size = struct.unpack_from(">i", data, pos)[0]
            args.append(data[pos + 4 : pos + 4 + size])
            pos += 4 + size + (-size % 4)
        else:
            raise X32Error(f"unsupported OSC type tag {tag!r} from console")
    return address, args


def _lock_file(handle: IO[str]) -> None:
    """Wait for an exclusive lock on the open file (any other process holding it is waited for)."""
    if fcntl is not None:
        fcntl.flock(handle, fcntl.LOCK_EX)
        return
    while True:  # Windows: msvcrt.locking gives up after 10 s, so try again until it works
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            time.sleep(0.05)


def _unlock_file(handle: IO[str]) -> None:
    if fcntl is not None:
        fcntl.flock(handle, fcntl.LOCK_UN)
    else:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


class DeskLock:
    """Re-entrant lock across threads and, with a lock file, across server processes.

    Every AI client starts its own server process, and two of them must not rewrite strips at the same time.
    """

    def __init__(self, file: Path | None = None) -> None:
        self._lock, self._file, self._depth = threading.RLock(), file, 0
        self._handle: IO[str] | None = None

    def __enter__(self) -> None:
        self._lock.acquire()
        try:
            if self._depth == 0 and self._file is not None:
                self._handle = self._handle or self._file.open("w")
                _lock_file(self._handle)
        except BaseException:
            self._lock.release()
            raise
        self._depth += 1

    def __exit__(self, *_: object) -> None:
        self._depth -= 1
        if self._depth == 0 and self._handle is not None:
            _unlock_file(self._handle)
        self._lock.release()


class OscLink:
    """One UDP socket to the console. Every exchange is serialised by a re-entrant lock."""

    def __init__(self, host: str, port: int = PORT, timeout: float = 0.4, retries: int = 4,
                 lock_file: Path | None = None) -> None:
        self.host, self.port, self.timeout, self.retries = host, port, timeout, retries
        self.lock = DeskLock(lock_file)
        self._sock: socket.socket | None = None

    def _socket(self) -> socket.socket:
        if self._sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            sock.connect((self.host, self.port))
            self._sock = sock
        return self._sock

    def close(self) -> None:
        with self.lock:
            if self._sock is not None:
                self._sock.close()
                self._sock = None

    def _drain(self, sock: socket.socket) -> None:
        sock.setblocking(False)
        try:
            while True:
                sock.recv(65535)
        except (BlockingIOError, ConnectionError):
            pass

    def _exchange(self, packet: bytes, accept: Any, retries: int | None = None, timeout: float | None = None) -> Any:
        """Send packet and return accept(address, args) for the first reply where it is not None."""
        with self.lock:
            sock = self._socket()
            for _ in range(retries if retries is not None else self.retries):
                self._drain(sock)
                try:
                    sock.send(packet)
                    deadline = time.monotonic() + (timeout or self.timeout)
                    while (left := deadline - time.monotonic()) > 0:
                        sock.settimeout(left)
                        found = accept(*decode(sock.recv(65535)))
                        if found is not None:
                            return found
                except (TimeoutError, ConnectionError):
                    continue
                except OSError as exc:
                    self.close()
                    raise X32Timeout(f"Cannot reach the X32 at {self.host}:{self.port}: {exc}") from exc
        raise X32Timeout(f"No reply from the X32 at {self.host}:{self.port} for {packet[:60]!r}")

    def send(self, address: str, *args: Any) -> None:
        """Fire and forget (typed OSC). Use for fades and triggers."""
        with self.lock:
            try:
                self._socket().send(encode(address, *args))
            except OSError as exc:
                self.close()
                raise X32Timeout(f"Cannot reach the X32 at {self.host}:{self.port}: {exc}") from exc

    def query(self, address: str, *args: Any, reply: str | None = None, retries: int | None = None,
              timeout: float | None = None) -> list[Any]:
        """Send a message and return the args of the reply whose address matches (default: same address)."""
        want = reply or address
        return self._exchange(encode(address, *args), lambda a, v: v if a == want else None, retries, timeout)

    def node(self, path: str) -> str | None:
        """Read one X32 node (or leaf) as its text line, or None if the console does not know it."""
        path = path.strip("/")
        prefix = f"/{path} "

        def accept(address: str, args: list[Any]) -> str | None:
            if address in ("node", "/node") and args and (str(args[0]).rstrip("\n") + " ").startswith(prefix):
                return str(args[0]).rstrip("\n")
            return None

        try:
            return self._exchange(encode("/node", path), accept)
        except X32Timeout:
            if self.query("/xinfo", retries=2):  # raises when the console itself is gone
                return None
            raise

    def nodes(self, paths: list[str], window: int = 16) -> dict[str, str]:
        """Read many nodes with overlapping requests. Paths that got no reply are simply left out."""
        found: dict[str, str] = {}
        with self.lock:
            sock = self._socket()
            self._drain(sock)
            for start in range(0, len(paths), window):
                waiting = {p.strip("/") for p in paths[start : start + window]}
                try:
                    for path in waiting:
                        sock.send(encode("/node", path))
                    deadline = time.monotonic() + self.timeout
                    while waiting and (left := deadline - time.monotonic()) > 0:
                        sock.settimeout(left)
                        address, args = decode(sock.recv(65535))
                        if address in ("node", "/node") and args:
                            line = str(args[0]).rstrip("\n")
                            path = line.split(" ", 1)[0].strip("/")
                            if path in waiting:
                                waiting.discard(path)
                                found["/" + path] = line
                except (TimeoutError, ConnectionError):
                    continue
        return found

    def write_line(self, line: str) -> None:
        """Send one node-format line with the '/' command and wait for the console's echo."""
        self._exchange(encode("/", line), lambda a, v: True if a == "/" and v and v[0] == line else None)
