"""A minimal in-process ZestDB server speaking the real wire format, for tests."""

import hashlib
import json
import socket
import struct
import threading
import warnings

import pytest

import zestdb

USER, PASSWORD = "bob", "s3cret"


def reply(code: int = 0, response: str = "", rows: int = 0) -> str:
    """Same output as the server's ZestDB::responseToJson: only {...} / [...] JSON is embedded verbatim."""
    out = f'{{"affectedRows":{rows},"code":{code},"response":'
    if response[:1] in ("{", "[") and _is_json(response):
        return out + response + "}"
    return out + json.dumps(response) + "}"


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
        return True
    except ValueError:
        return False


def unquote_all(text: str) -> list[str]:
    """Read the quoted values of a command tail, as the server does."""
    values, i = [], 0
    while i < len(text):
        if text[i] != '"':
            i += 1
            continue
        i += 1
        out = []
        while text[i] != '"':
            if text[i] == "\\" and text[i + 1] in '"\\':
                i += 1
            out.append(text[i])
            i += 1
        values.append("".join(out))
        i += 1
    return values


class FakeServer:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.connections = 0
        self.commands: list[str] = []
        self.observers: list[socket.socket] = []
        self.events_with_reply = b""  # sent along with the reply to `observe`
        self.observe_response = '{"historyId":"h1","nextSeq":5}'
        self._clients: list[socket.socket] = []
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def drop_connections(self) -> None:
        for c in self._clients:
            # shutdown() sends the FIN at once; on Linux, close() alone does not while another
            # thread is blocked in recv() on the socket, and the client then gets a reset
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()
        self._clients.clear()

    def close(self) -> None:
        self.drop_connections()
        self._listener.close()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return
            self.connections += 1
            self._clients.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        authed = False
        try:
            while True:
                commands = self._read_frame(conn)
                if commands is None:
                    return
                if not authed:
                    expected = (
                        f"Authorization: {USER}."
                        + hashlib.sha256((USER + PASSWORD).encode()).hexdigest()
                    )
                    if commands != [expected]:
                        conn.sendall((reply(300) + "\n").encode())
                        return
                    authed = True
                    conn.sendall((reply() + "\n").encode())
                    continue
                self.commands += commands
                if commands[0].startswith("observe "):
                    if " ( " in commands[0] + " ":
                        conn.sendall((reply(107) + "\n").encode())
                        continue
                    if " from lost " in commands[0]:
                        conn.sendall((reply(214) + "\n").encode())
                        continue
                    self.observers.append(conn)
                    conn.sendall(
                        (reply(0, self.observe_response) + "\n").encode()
                        + self.events_with_reply
                    )
                    continue
                conn.sendall(
                    ("\r\n\r\n".join(self.handle(c) for c in commands) + "\n").encode()
                )
        except OSError:
            return

    @staticmethod
    def _read_exact(conn: socket.socket, n: int) -> bytes | None:
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def _read_frame(self, conn: socket.socket) -> list[str] | None:
        head = self._read_exact(conn, 4)
        if head is None:
            return None
        body = self._read_exact(conn, struct.unpack("!I", head)[0]) or b""
        commands, pos = [], 0
        while pos < len(body):
            (size,) = struct.unpack_from("!I", body, pos)
            commands.append(body[pos + 4 : pos + 4 + size].decode())
            pos += 4 + size
        return commands

    def multi(self, commands: list[str]) -> str:
        """No value of the tests that use it holds a line break."""
        before = dict(self.store)
        results = []
        for index, command in enumerate(commands):
            result = self.handle(command)
            code = json.loads(result)["code"]
            if code not in (0, 200) or (code and command.startswith("check ")):
                self.store = before
                conflict = command.startswith("check ")
                where = json.dumps({"index": index, "code": code})
                return reply(211 if conflict else code, where)
            results.append(result.strip())
        # As the server does: the embedded values keep their own spacing
        return (
            '{"affectedRows":0,"code":0,"response":[' + ",".join(results) + "]}"
        )

    def handle(self, command: str) -> str:
        if command.startswith("multi\n"):
            return self.multi(command.split("\n")[1:])
        name, _, rest = command.partition(" ")
        key = rest.split(" ", 1)[0]
        values = unquote_all(rest)
        if name in ("set", "setex", "setexat"):
            if values == [""]:
                return reply(203)
            self.store[key] = values[0]
            return reply(rows=1)
        if name == "get":
            return reply(0, self.store[key], 1) if key in self.store else reply(200)
        if name == "del":
            return (
                reply(rows=1) if self.store.pop(key, None) is not None else reply(200)
            )
        if command == "user ls":
            users = (
                '[{"role":"admin","user":"a"},{"keyPrefix":"p:","role":"read","user":"b"}]'
            )
            return reply(0, users, 2)
        if name == "user":
            return reply(rows=1)
        if command == "slowlog":
            return reply(
                0,
                '[{"time":"2026-12-21T09:20:11.904Z","user":"bob","ip":"10.0.0.9","command":"keys","code":0,"ms":412.7},'
                '{"time":"2026-12-21T09:20:10.000Z","user":"ZestLocalAdmin","ip":null,"command":"save","code":504,"ms":120}]',
                2,
            )
        if command == "slowlog clear":
            return reply(rows=2)
        if command == "clients":
            return reply(
                0,
                '[{"age":7,"id":3,"ip":"10.0.0.8","kind":"client","port":4242,"user":"bob"},'
                '{"age":0,"id":9,"ip":"::1","kind":"observer","port":1,"user":null}]',
                2,
            )
        if name == "clients":
            return reply(rows=1) if rest == "kill 3" else reply(313)
        if name == "check":
            if rest == f"{key} absent":
                return reply(207 if key in self.store else 0)
            if key not in self.store:
                return reply(200)
            return reply(0 if self.store[key] == values[0] else 208)
        if name in ("jget", "jset", "jdel"):  # only the fields of the document itself
            if key not in self.store:
                return reply(200)
            if not values[0].startswith("/"):
                return reply(114)
            doc, field = json.loads(self.store[key]), values[0][1:]
            if name != "jset" and field not in doc:
                return reply(213)
            if name == "jget":
                return reply(0, json.dumps(doc[field]), 1)
            if name == "jset":
                doc[field] = json.loads(values[1])
            else:
                del doc[field]
            self.store[key] = json.dumps(doc)
            return reply(rows=1)
        if name == "getdel":
            return reply(0, self.store.pop(key), 1) if key in self.store else reply(200)
        if name == "getset":
            old, self.store[key] = self.store.get(key, ""), values[0]
            return reply(0, old, 1)
        if name == "delif":
            if key not in self.store:
                return reply(200)
            if self.store[key] != values[0]:
                return reply(208)
            del self.store[key]
            return reply(rows=1)
        if name == "setnx":
            if key in self.store:
                return reply(207)
            self.store[key] = values[0]
            return reply(rows=1)
        if name == "cas":
            if self.store.get(key) != values[0]:
                return reply(208)
            self.store[key] = values[1]
            return reply(rows=1)
        if name in ("incr", "decr"):
            try:
                current = int(self.store.get(key, "0"))
            except ValueError:
                return reply(205)
            delta = int(rest.split(" ")[1]) * (1 if name == "incr" else -1)
            self.store[key] = str(current + delta)
            return reply(0, self.store[key], 1)
        if name == "exists":
            found = key in self.store
            return reply(0, "true" if found else "false", int(found))
        if name == "getby":
            prefix = rest.split(" ")[1]
            items = [
                {k: v} for k, v in sorted(self.store.items()) if k.startswith(prefix)
            ]
            return reply(0, json.dumps(items), len(items))
        if name == "call":
            return reply(600, "lib.lua:3: JSON expected")
        return reply(101)


@pytest.fixture
def server():
    srv = FakeServer()
    yield srv
    srv.close()


@pytest.fixture
def client(server):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", zestdb.InsecureConnectionWarning)
        c = zestdb.connect(
            "127.0.0.1", port=server.port, username=USER, password=PASSWORD
        )
    yield c
    c.close()
