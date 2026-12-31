import ast
import datetime
import hashlib
import threading
import time
import warnings
from pathlib import Path
from unittest.mock import Mock

import pytest
from conftest import PASSWORD, USER, reply

import zestdb
from zestdb._protocol import build_frame, decode_value, parse_event, parse_replies

# --- protocol ----------------------------------------------------------------------------------------


def test_frame_layout():
    assert build_frame(["get a"]) == b"\x00\x00\x00\x09\x00\x00\x00\x05get a"


def test_quote_escapes_backslash_and_quote():
    assert zestdb.quote('a "b" \\c') == '"a \\"b\\" \\\\c"'


def test_token_is_sha256_of_username_and_password():
    assert zestdb.token("bob", "bob") == hashlib.sha256(b"bobbob").hexdigest()


def test_parse_replies_waits_for_every_reply():
    first = reply(0, "a", 1).encode()
    assert parse_replies(first + b"\r\n\r\n", 2) is None
    replies = parse_replies(first + b"\r\n\r\n" + reply(200).encode() + b"\n", 2)
    assert [r.code for r in replies] == [0, 200]


def test_parse_replies_does_not_split_inside_embedded_json():
    # An embedded JSON value may hold "}\n" and "\r\n\r\n"; splitting on separators would break it
    tricky = '{"a": "x",\r\n\r\n "b": {}\n}'
    data = (
        reply(0, tricky, 1).encode() + b"\r\n\r\n" + reply(0, "ok", 1).encode() + b"\n"
    )
    replies = parse_replies(data, 2)
    assert replies[0].response == {"a": "x", "b": {}}
    assert replies[0].raw_response == tricky
    assert replies[1].response == "ok"


def test_parse_replies_rejects_extra_replies():
    with pytest.raises(zestdb.ProtocolError):
        parse_replies((reply() + "\n" + reply() + "\n").encode(), 1)


def test_a_reply_is_decoded_once_wherever_it_is_cut(monkeypatch):
    parts = [reply(0, "a", 1), reply(200), reply(0, "b", 1)]
    data = ("\r\n\r\n".join(parts) + "\n").encode()
    decoded = []

    def record(received, count):
        decoded.append(received)
        return parse_replies(received, count)

    monkeypatch.setattr("zestdb._client.parse_replies", record)
    for cut in range(1, len(data)):
        sock = Mock()
        sock.recv.side_effect = [data[:cut], data[cut:]]
        replies = zestdb.Client._roundtrip(sock, b"", 3)
        assert [r.response for r in replies] == ["a", "", "b"]
    assert decoded == [data] * (len(data) - 1)


def test_decode_value_decodes_valid_json_only():
    decoded = {
        "42": 42,
        " -1.5e3\n": -1500.0,
        "true": True,
        "null": None,
        '"a"': "a",
        '\t{"a": [1]}': {"a": [1]},
    }
    for text, value in decoded.items():
        got = decode_value(text)
        assert got == value and type(got) is type(value), text
    # Dates, ids and words that start like JSON, malformed JSON, and what only Python takes for JSON
    kept = "v_1|2026-12-22|3f2a|01|1.|-|1 2|true story|{a}|[1|NaN|-Infinity|[NaN]"
    for text in [*kept.split("|"), "", " ", "\ufeff1", "\u0661"]:
        assert decode_value(text) == text


# --- errors ------------------------------------------------------------------------------------------


def test_error_classes():
    assert zestdb.error_for_code(207) is zestdb.KeyExistsError
    assert zestdb.error_for_code(299) is zestdb.DataError  # unknown code: its family
    assert zestdb.error_for_code(999) is zestdb.ZestError
    timeout = zestdb.TimeoutError("x")
    assert isinstance(timeout, TimeoutError) and isinstance(timeout, ConnectionError)
    assert timeout.retryable and not zestdb.KeyExistsError().retryable
    assert (
        "ConnectionError" not in zestdb.__all__ and "TimeoutError" not in zestdb.__all__
    )


# --- client against the fake server ------------------------------------------------------------------


def test_connect_warns_without_tls(server):
    with pytest.warns(zestdb.InsecureConnectionWarning):
        zestdb.connect(
            "127.0.0.1", port=server.port, username=USER, password=PASSWORD
        ).close()


def test_wrong_password_raises_authentication_error(server):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", zestdb.InsecureConnectionWarning)
        with pytest.raises(zestdb.AuthenticationError) as info:
            zestdb.connect(
                "127.0.0.1", port=server.port, username=USER, password="wrong"
            )
    assert info.value.code == 300


def test_connection_refused_raises_connection_error():
    with pytest.raises(zestdb.ConnectionError), warnings.catch_warnings():
        warnings.simplefilter("ignore", zestdb.InsecureConnectionWarning)
        zestdb.connect(
            "127.0.0.1", port=1, username=USER, password=PASSWORD, connect_timeout=1
        )


def test_values_round_trip(client):
    text = 'a "quoted" \\ value with spaces'
    client.set("k", text)
    assert client.get("k") == text
    client.set("user:1", {"name": "Bob", "tags": [1, 2]})
    assert client.get("user:1") == {"name": "Bob", "tags": [1, 2]}
    client.set("n", "42")
    assert client.get("n") == 42  # stored text that is JSON comes back decoded
    assert client.get("n", raw=True) == "42"


def test_raw_returns_the_exact_stored_text(client):
    client.set("doc", '{ "a" :  1 }')
    assert client.get("doc") == {"a": 1}
    assert client.get("doc", raw=True) == '{ "a" :  1 }'


def test_missing_key(client):
    assert client.get("absent") is None
    assert client.get("absent", default="?") == "?"
    assert client.delete("absent") is False
    assert client.exists("absent") is False


def test_atomic_commands(client):
    assert client.setnx("lock", "me") is True
    assert client.setnx("lock", "you") is False
    client.set("balance", "100")
    assert client.cas("balance", "100", "80") is True
    assert client.cas("balance", "100", "60") is False
    assert client.incr("visits") == 1
    assert client.incr("visits", 5) == 6
    assert client.decr("visits") == 5
    with pytest.raises(TypeError):
        client.cas("balance", 80, "1")


def test_delete_if(client):
    client.set("lock", 'me "1"')
    assert client.delete_if("lock", "you") is False
    assert client.delete_if("lock", 'me "1"') is True
    assert client.delete_if("lock", 'me "1"') is False
    with pytest.raises(TypeError):
        client.delete_if("lock", 1)


def test_admin_key_prefix(client, server):
    assert client.admin.users() == [
        zestdb.User("a", zestdb.Role.ADMIN),
        zestdb.User("b", zestdb.Role.READ, "p:"),
    ]
    with pytest.warns(zestdb.InsecureConnectionWarning):
        client.admin.user_add("c", "pw", key_prefix="p:")
    client.admin.user_prefix("c", "q:")
    client.admin.user_prefix("c", None)
    assert server.commands[-3:] == [
        'user add c "pw" write p:',
        "user prefix c q:",
        "user prefix c",
    ]
    with pytest.raises(ValueError):
        client.admin.user_prefix("c", "")


def test_admin_clients(client):
    bob, unknown = client.admin.clients()
    assert bob == zestdb.ClientInfo(
        3, "bob", "10.0.0.8", 4242, zestdb.ClientKind.CLIENT, 7
    )
    assert unknown.user is None and unknown.kind is zestdb.ClientKind.OBSERVER
    assert client.admin.clients_kill(bob.id) is True
    assert client.admin.clients_kill(5) is False
    with pytest.raises(TypeError):
        client.admin.clients_kill("3")


def test_admin_slowlog(client):
    first, second = client.admin.slowlog()
    assert first == zestdb.SlowCommand(
        datetime.datetime(2026, 12, 21, 9, 20, 11, 904000, tzinfo=datetime.UTC),
        "bob",
        "10.0.0.9",
        "keys",
        0,
        412.7,
    )
    assert second.ip is None and second.code == zestdb.ReturnCode.ARCHIVE_FAILED
    assert client.admin.slowlog_clear() == 2


def test_check(client, server):
    assert client.check("k", None) is True
    assert client.check("k", "v") is False
    client.set("k", "absent")
    assert client.check("k", "absent") is True
    assert client.check("k", "v") is False
    assert client.check("k", None) is False
    assert server.commands[0] == "check k absent"
    assert client.pipeline().check("k", "absent").check("k", None).execute() == [
        True,
        False,
    ]
    with pytest.raises(TypeError):
        client.check("k", 1)


def test_json_fields(client, server):
    assert client.jget("u", "/a", "?") == "?"
    assert client.jset("u", "/a", 1) is False and client.jdel("u", "/a") is False
    client.set("u", {"n": 1, "o": {"x": [1]}})
    assert client.jget("u", "/n") == 1
    assert client.jget("u", "/o") == {"x": [1]}
    assert client.jget("u", "/none") is None
    assert client.jset("u", "/first name", 'B"ob') is True
    assert server.commands[-1] == 'jset u "/first name" "\\"B\\\\\\"ob\\""'
    assert client.jget("u", "/first name") == 'B"ob'
    assert client.jget("u", "/first name", raw=True) == '"B\\"ob"'
    assert client.jset("u", "/n", "42") is True and client.jget("u", "/n") == "42"
    assert client.jdel("u", "/n") is True and client.jdel("u", "/n") is False
    p = client.pipeline().jset("u", "/b", None).jget("u", "/b", raw=True)
    assert p.jdel("u", "/b").execute() == [True, "null", True]
    with pytest.raises(zestdb.InvalidPointerError):
        client.jget("u", "n")


def test_getdel_and_getset(client):
    assert client.getset("k", {"a": 1}) is None
    assert client.getset("k", {"a": 2}, "?") == {"a": 1}
    assert client.getset("k", 3, raw=True) == '{"a":2}'
    assert client.getdel("k") == 3
    assert client.getdel("k") is None
    assert client.getdel("k", "?") == "?"
    assert client.getset("k", "v", "?") == "?"
    assert client.pipeline().getset("k", "7").getdel("k", raw=True).getdel(
        "k"
    ).execute() == ["v", "7", None]


def test_page_and_lock_options_build_the_right_command(client, server):
    prefix = zestdb.Match.PREFIX
    client.setnx("lock", "me", ttl=datetime.timedelta(seconds=1.2))
    client.get_by(prefix, "user:", limit=2, after="user:1")
    p = client.pipeline(raise_on_error=False)
    p.keys(limit=2, after="b").keys(prefix, "a", after="b").execute()
    assert server.commands == [
        'setnx lock "me" ex 2',
        "getby sw user: lim 2 after user:1",
        "keys lim 2 after b",
        "keys sw a after b",
    ]
    for after in ("", "a b"):
        with pytest.raises(ValueError):
            client.keys(after=after)
    with pytest.raises(ValueError):
        client.setnx("lock", "me", ttl=0)


def test_take_and_jfind(client, server):
    rows = '[{"job:2":"b"},{"job:1":"{\\"n\\":1}"},{"job:0":{"base64":"/wA="}}]'
    server.handle = lambda command: reply(0, rows, 3)
    entries = {"job:2": "b", "job:1": {"n": 1}, "job:0": b"\xff\x00"}
    prefix = zestdb.Match.PREFIX
    assert list(client.take(prefix, "job:").items()) == list(entries.items())
    assert client.jfind("job:", "/first name", 'B"ob') == entries
    client.take(limit=3, after="c", between=("a", "z"), reverse=True)
    client.jfind("job:", "/n", 1, limit=2, after="job:1", reverse=True)
    client.get_by(between=("a", "b"))
    client.keys(prefix, "a", between=("a", "b"), reverse=True)
    assert server.commands == [
        "take sw job: lim 1",
        'jfind job: "/first name" "\\"B\\\\\\"ob\\""',
        "take between a z lim 3 after c rev",
        'jfind job: "/n" "1" lim 2 after job:1 rev',
        "getby between a b",
        "keys sw a between a b rev",
    ]
    with pytest.raises(ValueError):
        client.keys(between=("a", "b c"))
    with pytest.raises(ValueError):
        client.take(prefix, "job:", limit=0)


def test_take_gives_the_entries_when_a_trigger_fails(client, server):
    server.handle = lambda command: reply(600, '[{"job:1":"a"}]', 1)
    with pytest.raises(zestdb.ScriptError) as info:
        client.take(zestdb.Match.PREFIX, "job:")
    assert info.value.response == [{"job:1": "a"}]


def test_getex_and_jincr(client, server):
    answers = iter([reply(0, "7", 1), reply(200), reply(0, "3", 1), reply(213)])
    server.handle = lambda command: next(answers)
    assert client.getex("s", datetime.timedelta(minutes=1), raw=True) == "7"
    assert client.getex("s", 60, "?") == "?"
    assert client.jincr("u", "/visits") == 3
    with pytest.raises(zestdb.PathNotFoundError):
        client.jincr("u", "/a/b", -5)
    assert server.commands == [
        "getex s 60",
        "getex s 60",
        'jincr u "/visits" 1',
        'jincr u "/a/b" -5',
    ]
    assert zestdb.error_for_code(215) is zestdb.IndexNotFoundError


def test_values_that_are_not_utf8(client, server):
    server.handle = lambda command: '{"affectedRows":1,"code":0,"response":"/yJh","encoding":"base64"}'
    assert client.get("k") == client.get("k", raw=True) == b'\xff"a'
    assert client.getset("k", b"") == b'\xff"a'
    line = b'{"event":"set","key":"k","value":{"base64":"/yJh"},"seq":1}'
    assert parse_event(line, raw=False).value == parse_event(line, raw=True).value == b'\xff"a'
    p = client.pipeline().set("k", b'\xff"a').cas("k", b"\xff", "\u00e9").set("k", "\u00e9".encode())
    sent = [command for command, _, _ in p._queue]
    assert build_frame(sent[:1])[8:] == b'set k "\xff\\"a"'
    assert build_frame(sent[1:2])[8:] == b'cas k "\xff" "\xc3\xa9"'
    assert sent[2] == 'set k "\u00e9"'


def test_ttl_forms_build_the_right_command(client, server):
    client.set("a", "1", ttl=datetime.timedelta(seconds=1.2))
    when = datetime.datetime(2030, 1, 1, tzinfo=datetime.UTC)
    client.set("b", "1", expire_at=when)
    assert server.commands[-2:] == [
        'setex a 2 "1"',
        f'setexat b {int(when.timestamp() * 1000)} "1"',
    ]
    with pytest.raises(ValueError):
        client.set("c", "1", ttl=5, expire_at=when)


def test_get_by_returns_a_dict(client):
    client.set("user:1", "a")
    client.set("user:2", "b")
    client.set("other", "c")
    assert client.get_by(zestdb.Match.PREFIX, "user:") == {"user:1": "a", "user:2": "b"}


def test_errors_are_typed(client):
    client.set("text", "hello")
    with pytest.raises(zestdb.NotAnIntegerError) as info:
        client.incr("text")
    assert info.value.code == 205 and info.value.command == "incr text 1"
    with pytest.raises(zestdb.ScriptError) as info:
        client.call("f", True, {"a": 1})
    assert info.value.message == "lib.lua:3: JSON expected"


def test_call_arguments_are_converted_like_values(client, server):
    with pytest.raises(zestdb.ScriptError):
        client.call("transfer", "alice", 20, True)
    assert server.commands[-1] == 'call transfer "alice" "20" "true"'


def test_arguments_are_checked_before_sending(client, server):
    for key in ("", "a key", " a", "a\n", "a\u00a0b", "a\x1cb"):
        with pytest.raises(ValueError):
            client.get(key)
    with pytest.raises(ValueError):
        client.count(zestdb.Match.PREFIX)
    with pytest.raises(ValueError):
        client.keys("xx", "a")
    with pytest.raises(ValueError):
        client.admin.user_add("bad.name", "pw")
    assert server.commands == []


def test_execute_command_never_raises_on_a_code(client):
    r = client.execute_command("get absent")
    assert r.code == zestdb.ReturnCode.KEY_NOT_FOUND and not r.ok


# --- transaction -------------------------------------------------------------------------------------


def test_transaction_is_applied_together(client, server):
    client.set("alice", "100")
    client.set("job", '{"id":  1}')
    with client.transaction() as t:
        t.check("alice", "100").check("bob", None)
        t.set("alice", 80).set("bob", {"a": 1}, ttl=60).getset("alice", "70")
        t.getdel("job", raw=True).getdel("job", "?").delete("nothing")
        assert len(t) == 8
        assert t.execute() == [True, True, None, None, 80, '{"id":  1}', "?", False]
        assert len(t) == 0 and t.execute() == []
    assert server.commands[-1].split("\n") == [
        "multi",
        'check alice "100"',
        "check bob absent",
        'set alice "80"',
        'setex bob 60 "{\\"a\\":1}"',
        'getset alice "70"',
        "getdel job",
        "getdel job",
        "del nothing",
    ]


def test_transaction_conflict(client):
    client.set("alice", "50")
    t = client.transaction().set("bob", "1").check("alice", "100")
    with pytest.raises(zestdb.TransactionConflictError) as info:
        t.execute()
    assert info.value.code == zestdb.ReturnCode.TRANSACTION_CONFLICT
    assert info.value.index == 1 and info.value.command == 'check alice "100"'
    assert info.value.results is None and len(t) == 0
    assert client.get("bob") is None


def test_transaction_refused_by_the_server(client):
    t = client.transaction().set("a", "1").set("b", "")
    with pytest.raises(zestdb.EmptyValueError) as info:
        t.execute()
    assert info.value.command == 'set b ""'
    assert client.get("a") is None


def test_transaction_accepts_every_write_of_one_key(client):
    transaction, pipeline = client.transaction(), client.pipeline()
    for queue in (transaction, pipeline):
        queue.setnx("a", "1", ttl=5).cas("a", "1", "2").delete_if("a", "2")
        queue.incr("n", 2).decr("n").getex("n", 9, raw=True)
        queue.jset("j", "/a", 1).jincr("j", "/a", -1).jdel("j", "/a")
        queue.expire("n", 5).expireat("n", 1).persist("n")
    commands = [command for command, _, _ in transaction._commands._queue]
    assert commands == [command for command, _, _ in pipeline._queue]
    assert len(transaction) == 12


def test_transaction_left_unexecuted_is_discarded(client, server):
    with client.transaction() as t:
        t.set("a", "1")
    assert len(t) == 0 and server.commands == []
    with pytest.raises(ValueError):
        client.transaction().set("a key", "1")


# --- pipeline ----------------------------------------------------------------------------------------


def test_pipeline_runs_in_one_frame(client, server):
    with client.pipeline() as p:
        p.set("a", "1").incr("a").get("a").get("absent").setnx("a", "x")
        assert len(p) == 5
        assert p.execute() == [None, 2, 2, None, False]
        assert len(p) == 0
    assert server.commands[-5:] == [
        'set a "1"',
        "incr a 1",
        "get a",
        "get absent",
        'setnx a "x"',
    ]


def test_pipeline_errors(client):
    client.set("text", "hello")
    p = client.pipeline()
    p.incr("text").get("text")
    with pytest.raises(zestdb.NotAnIntegerError) as info:
        p.execute()
    assert isinstance(info.value.results[0], zestdb.NotAnIntegerError)
    assert info.value.results[1] == "hello"

    p = client.pipeline(raise_on_error=False)
    results = p.incr("text").get("text").execute()
    assert isinstance(results[0], zestdb.NotAnIntegerError) and results[1] == "hello"


def test_pipeline_left_unexecuted_is_discarded(client, server):
    with client.pipeline() as p:
        p.set("a", "1")
    assert server.commands == []


# --- connection --------------------------------------------------------------------------------------


def test_reconnects_when_the_server_closed_an_idle_connection(client, server):
    client.set("a", "1")
    server.drop_connections()
    time.sleep(0.2)  # let the FIN reach the client
    assert client.get("a") == 1
    assert server.connections == 2


def test_no_reconnect_when_disabled(server):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", zestdb.InsecureConnectionWarning)
        c = zestdb.connect(
            "127.0.0.1",
            port=server.port,
            username=USER,
            password=PASSWORD,
            retry_on_disconnect=False,
        )
    server.drop_connections()
    time.sleep(0.2)
    with pytest.raises(zestdb.ConnectionError):
        c.get("a")
    c.close()


# --- observe -----------------------------------------------------------------------------------------

SET = b'{"event":"set","key":"s:1","seq":7,"value":"{\\"n\\": 1}"}\n'
DEL = b'{"event":"del","key":"s:1","seq":9}\n'


def test_observe_gives_the_events(client, server):
    server.events_with_reply = SET + b"\n" + DEL[:10]
    with client.observe(zestdb.Match.PREFIX, "s:") as stream:
        assert next(stream) == zestdb.Event(zestdb.EventType.SET, "s:1", {"n": 1}, 7)
        server.observers[0].sendall(DEL[10:])
        assert next(stream) == zestdb.Event(zestdb.EventType.DELETE, "s:1", None, 9)
        client.set("a", "1")  # the client has its own connection
    assert list(stream) == []
    assert server.commands == ["observe sw s:", 'set a "1"']


def test_observe_options(client, server):
    server.events_with_reply = SET
    with client.observe("eq", "s:1", on="set", raw=True) as stream:
        assert next(stream).value == '{"n": 1}'
    client.observe(zestdb.Match.REGEX, "a+", on=zestdb.EventType.DELETE).close()
    assert server.commands == ["observe eq s:1 on set", "observe re a+ on del"]


def test_observe_errors(client, server):
    with pytest.raises(ValueError):
        client.observe("sw", "a b")
    with pytest.raises(ValueError):
        client.observe("sw", "a", on="get")
    with pytest.raises(ValueError):
        client.observe("sw", "a", resume=zestdb.Position("a b", 1))
    assert server.commands == []
    with pytest.raises(zestdb.InvalidRegexError):
        client.observe("re", "(")
    server.events_with_reply = b'{"event":"?"}\n'
    with client.observe("sw", "a") as stream, pytest.raises(zestdb.ProtocolError):
        next(stream)
    client.close()
    with pytest.raises(zestdb.ConnectionError):
        client.observe("sw", "a")


def test_observe_expiries(client, server):
    server.events_with_reply = b'{"event":"expire","key":"s:1","seq":9}\n'
    with client.observe("sw", "s:", on=[zestdb.EventType.SET, "expire"]) as stream:
        assert next(stream) == zestdb.Event(zestdb.EventType.EXPIRE, "s:1", None, 9)
    assert server.commands == ["observe sw s: on set expire"]


def test_observe_resumes_from_a_position(client, server):
    server.events_with_reply = SET + DEL
    with client.observe("sw", "s:") as stream:
        assert stream.position == zestdb.Position("h1", 5)
        next(stream)
        assert stream.position == zestdb.Position("h1", 7)  # DEL is received, not given
    server.events_with_reply = b""
    with client.observe("sw", "s:", on="del", resume=stream.position) as again:
        assert again.position == zestdb.Position("h1", 7)  # not 5: the changes since 7 are still to come
    assert server.commands[-1] == "observe sw s: on del from h1 7"
    with pytest.raises(zestdb.HistoryLostError):
        client.observe("sw", "s:", resume=zestdb.Position("lost", 1))

    server.observe_response = ""  # an older server
    server.events_with_reply = SET
    with client.observe("sw", "s:") as stream:
        next(stream)
        assert stream.position is None


def test_observe_several_patterns(client, server):
    with client.observe("sw", "s:") as stream:
        server.observers[0].sendall(SET + b"\n" + DEL)  # before the reply to the next observe
        server.events_with_reply = b'{"event":"set","key":"t","seq":3,"value":"x"}\n'
        stream.observe("eq", "t", on="set", resume=zestdb.Position("h1", 2))
        assert [next(stream).seq, stream.position.seq] == [7, 2]
        assert [next(stream).seq, stream.position.seq] == [9, 2]
        assert [next(stream).seq, stream.position.seq] == [3, 3]
        server.events_with_reply = b""
        with pytest.raises(zestdb.InvalidRegexError):
            stream.observe("re", "(")
        server.observers[0].sendall(DEL)
        assert next(stream).seq == 9  # still open after a refusal
    with pytest.raises(zestdb.ConnectionError):
        stream.observe("sw", "a")
    assert server.commands == ["observe sw s:", "observe eq t on set from h1 2", "observe re ("]


def test_observe_raises_when_the_connection_is_lost(client, server):
    with client.observe("sw", "s:") as stream:
        server.drop_connections()
        with pytest.raises(zestdb.ConnectionError):
            next(stream)
        assert list(stream) == []


def test_observe_raises_when_the_server_goes_silent(client, monkeypatch):
    monkeypatch.setattr("zestdb._client.OBSERVE_TIMEOUT", 0.1)
    with client.observe("sw", "s:") as stream, pytest.raises(zestdb.TimeoutError):
        next(stream)


def test_observe_closed_from_another_thread_ends_the_iteration(client):
    stream = client.observe("sw", "s:")
    timer = threading.Timer(0.2, stream.close)
    timer.start()
    start = time.monotonic()
    assert list(stream) == []
    assert time.monotonic() - start < 3
    timer.join()



def test_close_is_idempotent(client):
    client.close()
    client.close()
    assert client.closed
    with pytest.raises(zestdb.ConnectionError):
        client.get("a")


# --- typing ------------------------------------------------------------------------------------------


def _signatures(tree: ast.Module, class_name: str) -> dict[str, str]:
    """Each public method of a class, as its parameter list without annotations."""
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
    out = {}
    for fn in cls.body:
        if isinstance(fn, ast.FunctionDef) and not fn.name.startswith("_"):
            args = fn.args
            names = [a.arg for a in args.args + args.kwonlyargs]
            vararg = args.vararg.arg if args.vararg else None
            out[fn.name] = f"{names} *{vararg} defaults={len(args.defaults)}+{len(args.kw_defaults)}"
    return out


def test_pipeline_typing_stubs_match_the_commands():
    # The pipeline's type-checking stubs repeat the command signatures: they must not drift apart
    tree = ast.parse(Path(zestdb._client.__file__).read_text(encoding="utf-8"))
    stubs = next(n for n in tree.body if isinstance(n, ast.If))  # the `if TYPE_CHECKING:` block
    stub_tree = ast.Module(body=stubs.body, type_ignores=[])
    assert _signatures(stub_tree, "_QueuedCommands") == _signatures(tree, "_Commands")
    assert _signatures(stub_tree, "_QueuedAdminCommands") == _signatures(tree, "_AdminCommands")
