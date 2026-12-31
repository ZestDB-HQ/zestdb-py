"""connect(), Client, Admin, Pipeline and Transaction."""

import builtins
import datetime
import json
import math
import os
import re
import select
import socket
import ssl
import threading
import warnings
from collections import deque
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any, Self, TypeVar, cast

from . import _errors as errors
from ._protocol import (
    build_frame,
    decode_row,
    decode_value,
    encode_value,
    parse_event,
    parse_replies,
    parse_results,
    quote,
    token,
)
from ._types import (
    DEFAULT_PORT,
    DEFAULT_TIMEOUT,
    MAX_REQUEST_SIZE,
    MAX_USERNAME_LENGTH,
    OBSERVE_TIMEOUT,
    ClientInfo,
    ClientKind,
    ConfigParam,
    Duration,
    Event,
    EventType,
    Info,
    Match,
    Position,
    ReloadResult,
    Reply,
    Role,
    ScriptList,
    SlowCommand,
    Timestamp,
    User,
    Value,
    parse_info,
)

Convert = Callable[[Reply], Any]
T = TypeVar("T")

_SCRIPT_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_FORBIDDEN_IN_USERNAME = set('." \\')


# --- argument checks -------------------------------------------------------------------------------


def _word(value: Any, what: str) -> str:
    """A non-empty str without whitespace: the server splits commands on whitespace."""
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a str, not {type(value).__name__}")
    if value.split() != [value]:  # far cheaper than isspace() on each character
        raise ValueError(f"{what} must be non-empty and hold no whitespace: {value!r}")
    return value


def _positive_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{what} must be an int, not {type(value).__name__}")
    if value <= 0:
        raise ValueError(f"{what} must be positive: {value}")
    return value


def _seconds(duration: Duration) -> int:
    if isinstance(duration, datetime.timedelta):
        duration = math.ceil(duration.total_seconds())
    return _positive_int(duration, "duration")


def _millis(when: Timestamp) -> int:
    if isinstance(when, datetime.datetime):
        if when.tzinfo is None:
            raise ValueError("the datetime needs a timezone")
        when = int(when.timestamp() * 1000)
    return _positive_int(when, "timestamp")


def _username(name: Any) -> str:
    if not isinstance(name, str):
        raise TypeError(f"username must be a str, not {type(name).__name__}")
    if not 1 <= len(name) <= MAX_USERNAME_LENGTH or any(
        c in _FORBIDDEN_IN_USERNAME or c.isspace() for c in name
    ):
        raise ValueError(
            f"invalid username {name!r}: 1 to 64 characters, no '.', whitespace, quote or backslash"
        )
    return name


def _pattern(
    match: Match | str | None, pattern: str | None, *, optional: bool = False
) -> str:
    if optional and match is None and pattern is None:
        return ""
    if match is None or pattern is None:
        raise ValueError("match and pattern go together")
    return f" {Match(match)} {_word(pattern, 'pattern')}"


def _observe_command(
    match: Match | str,
    pattern: str,
    on: EventType | str | Iterable[EventType | str] | None,
    resume: Position | None,
) -> str:
    command = f"observe{_pattern(match, pattern)}"
    if on is not None:
        kinds = [on] if isinstance(on, str) else on
        command += " on " + " ".join(EventType(kind) for kind in kinds)
    if resume is not None:
        command += f" from {_word(resume.history_id, 'history_id')} {resume.seq}"
    return command


def _limit(limit: int | None) -> str:
    return "" if limit is None else f" lim {_positive_int(limit, 'limit')}"


def _page(
    between: tuple[str, str] | None,
    limit: int | None,
    after: str | None,
    reverse: bool,
) -> str:
    text = ""
    if between is not None:
        first, last = between
        text = f" between {_word(first, 'between')} {_word(last, 'between')}"
    text += _limit(limit)
    if after is not None:
        text += f" after {_word(after, 'after')}"
    return text + " rev" if reverse else text


def _expected(value: Any) -> str:
    if not isinstance(value, (str, bytes)):
        raise TypeError(
            "expected must be a str or bytes: the server compares the stored text byte for byte"
        )
    return quote(encode_value(value))


def _json(value: Any) -> str:
    """Any value as quoted JSON, a str included."""
    return quote(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _amount(amount: int) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise TypeError(f"amount must be an int, not {type(amount).__name__}")
    return amount


# --- reply conversions -----------------------------------------------------------------------------


def _value(reply: Reply) -> Value:
    response = reply.response
    return cast(Value, decode_value(response) if isinstance(response, str) else response)


def _value_or(default: Value, raw: bool) -> Callable[[Reply], Value]:
    """The value of the reply, or `default` for the codes that the command accepts."""

    def convert(r: Reply) -> Value:
        if r.code != 0:
            return default
        return r.raw_response if raw and not isinstance(r.response, bytes) else _value(r)

    return convert


def _int(reply: Reply) -> int:
    response = reply.response
    if isinstance(response, int) and not isinstance(response, bool):
        return response
    if isinstance(response, str) and response.strip():
        return int(response)
    return reply.affected_rows


def _none(reply: Reply) -> None:
    return None


def _found(reply: Reply) -> bool:
    return reply.code == 0


def _list(reply: Reply) -> list[Any]:
    return reply.response if isinstance(reply.response, list) else []


def _dict(reply: Reply) -> dict[str, Any]:
    return reply.response if isinstance(reply.response, dict) else {}


def _entries(reply: Reply) -> dict[str, Value]:
    out: dict[str, Value] = {}
    for item in _list(reply):
        for key, value in item.items():
            out[key] = decode_row(value)
    return out


def _error(reply: Reply, command: str | None) -> errors.ZestError:
    code = int(reply.code)
    message = (
        reply.response
        if code in errors._MESSAGE_CODES and isinstance(reply.response, str)
        else ""
    )
    return errors.error_for_code(code)(
        message,
        code=code,
        response=reply.response,
        affected_rows=reply.affected_rows,
        command=command,
    )


def _finish(
    reply: Reply, command: str, convert: Callable[[Reply], T], accept: tuple[int, ...]
) -> T:
    if reply.code != 0 and reply.code not in accept:
        raise _error(reply, command)
    return convert(reply)


# --- commands --------------------------------------------------------------------------------------


class _Commands:
    """The regular commands. Client runs each one at once; Pipeline queues it and returns itself."""

    def _run(
        self, command: str, convert: Callable[[Reply], T], accept: tuple[int, ...] = ()
    ) -> T:
        raise NotImplementedError

    # Reads

    def get(self, key: str, default: Value = None, *, raw: bool = False) -> Value:
        """Return the value of `key`.

        Stored text that is valid JSON comes back decoded (`"42"` gives 42, an object gives a dict);
        any other text comes back as a str, and a value that is not UTF-8 as bytes.

        Args:
            key: The key.
            default: Returned when the key does not exist or has expired. A stored `null` also gives None.
            raw: Return the stored text exactly, without JSON decoding.
        """
        return self._run(f"get {_word(key, 'key')}", _value_or(default, raw), (200,))

    def exists(self, key: str) -> bool:
        """Return True if `key` exists and has not expired."""
        return self._run(
            f"exists {_word(key, 'key')}",
            lambda r: bool(r.response is True or r.response == "true"),
        )

    def check(self, key: str, expected: str | bytes | None) -> bool:
        """Return True if the value of `key` equals `expected`. Changes nothing.

        Args:
            key: The key.
            expected: The stored text, compared byte for byte, or None to check that the key does not exist.

        Raises:
            TypeError: `expected` is not a str, bytes or None.
        """
        what = "absent" if expected is None else _expected(expected)
        return self._run(f"check {_word(key, 'key')} {what}", _found, (200, 207, 208))

    def ttl(self, key: str) -> int:
        """Return the seconds left before `key` expires, rounded up.

        Returns TTL_PERSISTENT (-1) for a key without a TTL and TTL_MISSING (-2) for a missing key.
        """
        return self._run(f"ttl {_word(key, 'key')}", _int)

    def count(
        self, match: Match | str | None = None, pattern: str | None = None
    ) -> int:
        """Return the number of live keys, or of the keys matching `pattern`. Values are not read.

        Args:
            match: How `pattern` selects keys. Give both `match` and `pattern`, or neither.
            pattern: The pattern, without whitespace.
        """
        return self._run(f"count{_pattern(match, pattern, optional=True)}", _int)

    def keys(
        self,
        match: Match | str | None = None,
        pattern: str | None = None,
        *,
        limit: int | None = None,
        after: str | None = None,
        between: tuple[str, str] | None = None,
        reverse: bool = False,
    ) -> list[str]:
        """Return the live keys, sorted, or the keys matching `pattern`. Values are not read.

        Args:
            match: How `pattern` selects keys. Give both `match` and `pattern`, or neither.
            pattern: The pattern, without whitespace.
            limit: Return only the `limit` smallest keys.
            after: Return only the keys that sort after this one, or before it with `reverse`: the last key of the previous page.
            between: Return only the keys from the first one to the second one, both included.
            reverse: Return the last keys first; with `limit`, the `limit` largest ones.

        Raises:
            PayloadTooLargeError: The reply would exceed 64 MiB: read it page by page, with `limit` and `after`.
        """
        return self._run(
            f"keys{_pattern(match, pattern, optional=True)}{_page(between, limit, after, reverse)}",
            _list,
        )

    def get_by(
        self,
        match: Match | str | None = None,
        pattern: str | None = None,
        *,
        limit: int | None = None,
        after: str | None = None,
        between: tuple[str, str] | None = None,
        reverse: bool = False,
    ) -> dict[str, Value]:
        """Return the entries whose key matches `pattern`, values decoded like `get()`.

        Args:
            match: How `pattern` selects keys. Without `match` and `pattern`, give one of the other options.
            pattern: The pattern, without whitespace.
            limit: Return only the entries of the `limit` smallest keys, sorted.
            after: Return only the keys that sort after this one, or before it with `reverse`: the last key of the previous page.
            between: Return only the keys from the first one to the second one, both included.
            reverse: Return the last keys first; with `limit`, the `limit` largest ones.

        Raises:
            PayloadTooLargeError: The reply would exceed 64 MiB: read it page by page, with `limit` and `after`.
        """
        return self._run(
            f"getby{_pattern(match, pattern, optional=True)}{_page(between, limit, after, reverse)}",
            _entries,
        )

    def jget(
        self, key: str, pointer: str, default: Value = None, *, raw: bool = False
    ) -> Value:
        """Return a part of the JSON value of `key`, without receiving the rest.

        Args:
            key: The key.
            pointer: A JSON Pointer, such as `/address/city` or `/tags/0`; `""` is the whole document.
            default: Returned when the key or that part does not exist. A JSON `null` also gives None.
            raw: Return the JSON text exactly, without decoding (a string keeps its quotes).

        Raises:
            InvalidPointerError: `pointer` does not start with `/`, or has a `~` not followed by `0` or `1`.
            NotJsonError: The value of `key` is not JSON.
        """
        return self._run(
            f"jget {_word(key, 'key')} {quote(pointer)}",
            _value_or(default, raw),
            (200, 213),
        )

    def jfind(
        self,
        prefix: str,
        pointer: str,
        value: Value,
        *,
        limit: int | None = None,
        after: str | None = None,
        between: tuple[str, str] | None = None,
        reverse: bool = False,
    ) -> dict[str, Value]:
        """Return the entries whose JSON holds `value` at `pointer`, sorted by key, without reading the others.

        The server needs an index: an entry of its `JsonIndexes` with this `prefix` and this `pointer`.

        Args:
            prefix: The prefix of the index: only the keys that start with it are found.
            pointer: The JSON Pointer of the index, such as `/address/city`.
            value: A str, a number, a bool or None. Like in `jset()`, `"42"` is a text; 1 and 1.0 are different numbers.
            limit: Return only the entries of the `limit` smallest keys.
            after: Return only the keys that sort after this one, or before it with `reverse`.
            between: Return only the keys from the first one to the second one, both included.
            reverse: Return the last keys first.

        Raises:
            IndexNotFoundError: The server has no such index.
            PayloadTooLargeError: The reply would exceed 64 MiB: read it page by page, with `limit` and `after`.
        """
        return self._run(
            f"jfind {_word(prefix, 'prefix')} {quote(pointer)} {_json(value)}"
            f"{_page(between, limit, after, reverse)}",
            _entries,
        )

    def info(self) -> Info:
        """Return the database summary. Allowed to the read role."""
        return self._run("info", lambda r: parse_info(_dict(r)))

    def help(self) -> str:
        """Return the server's help text."""
        return self._run("help", lambda r: str(r.response))

    # Writes

    def set(
        self,
        key: str,
        value: Value,
        *,
        ttl: Duration | None = None,
        expire_at: Timestamp | None = None,
    ) -> None:
        """Store `value` under `key`, replacing any previous value and TTL.

        A str is stored as is, and bytes too; any other value as JSON.

        Args:
            key: The key.
            value: The value.
            ttl: Expire the key after this duration (`setex`).
            expire_at: Expire the key at this date (`setexat`).

        Raises:
            ValueError: Both `ttl` and `expire_at` are given.
        """
        key = _word(key, "key")
        data = quote(encode_value(value))
        if ttl is not None and expire_at is not None:
            raise ValueError("give ttl or expire_at, not both")
        if ttl is not None:
            return self._run(f"setex {key} {_seconds(ttl)} {data}", _none)
        if expire_at is not None:
            return self._run(f"setexat {key} {_millis(expire_at)} {data}", _none)
        return self._run(f"set {key} {data}", _none)

    def setnx(self, key: str, value: Value, *, ttl: Duration | None = None) -> bool:
        """Store `value` under `key` only if the key does not exist; an expired key counts as absent.

        Args:
            key: The key.
            value: The value, converted like in `set()`.
            ttl: Expire the key after this duration, set along with the value.

        Returns:
            True if the key was created, False if it already existed.
        """
        ex = "" if ttl is None else f" ex {_seconds(ttl)}"
        return self._run(
            f"setnx {_word(key, 'key')} {quote(encode_value(value))}{ex}",
            _found,
            (207,),
        )

    def cas(self, key: str, expected: str | bytes, new: Value) -> bool:
        """Replace the value of `key` with `new` only if it currently equals `expected`.

        The TTL is kept.

        Args:
            key: The key.
            expected: The stored text, compared byte for byte.
            new: The new value, converted like in `set()`.

        Returns:
            True if the value was replaced, False if it differed.

        Raises:
            TypeError: `expected` is neither a str nor bytes.
        """
        command = (
            f"cas {_word(key, 'key')} {_expected(expected)} {quote(encode_value(new))}"
        )
        return self._run(command, _found, (208,))

    def incr(self, key: str, amount: int = 1) -> int:
        """Atomically add `amount` to the integer stored at `key` and return the result.

        A missing key counts as 0; the TTL is kept.

        Raises:
            NotAnIntegerError: The stored value is not a 64-bit integer.
            IntegerOverflowError: The result would leave the 64-bit integer range.
        """
        return self._run(f"incr {_word(key, 'key')} {_amount(amount)}", _int)

    def decr(self, key: str, amount: int = 1) -> int:
        """Atomically subtract `amount` from the integer stored at `key` and return the result.

        A missing key counts as 0; the TTL is kept.

        Raises:
            NotAnIntegerError: The stored value is not a 64-bit integer.
            IntegerOverflowError: The result would leave the 64-bit integer range.
        """
        return self._run(f"decr {_word(key, 'key')} {_amount(amount)}", _int)

    def delete(self, key: str) -> bool:
        """Delete `key`. Return True if it existed."""
        return self._run(f"del {_word(key, 'key')}", _found, (200,))

    def delete_if(self, key: str, expected: str | bytes) -> bool:
        """Delete `key` only if its value currently equals `expected`.

        Args:
            key: The key.
            expected: The stored text, compared byte for byte.

        Returns:
            True if the key was deleted, False if its value differed or it did not exist.

        Raises:
            TypeError: `expected` is neither a str nor bytes.
        """
        return self._run(
            f"delif {_word(key, 'key')} {_expected(expected)}", _found, (200, 208)
        )

    def getdel(self, key: str, default: Value = None, *, raw: bool = False) -> Value:
        """Delete `key` and return the value it had: only one client gets it.

        Args:
            key: The key.
            default: Returned when the key does not exist or has expired. A stored `null` also gives None.
            raw: Return the stored text exactly, without JSON decoding.
        """
        return self._run(f"getdel {_word(key, 'key')}", _value_or(default, raw), (200,))

    def getex(
        self, key: str, seconds: Duration, default: Value = None, *, raw: bool = False
    ) -> Value:
        """Return the value of `key` and make it expire after `seconds`: a session that lasts as long as it is used.

        Needs the write role.

        Args:
            key: The key.
            seconds: The new TTL, which replaces the current one.
            default: Returned when the key does not exist or has expired. A stored `null` also gives None.
            raw: Return the stored text exactly, without JSON decoding.
        """
        return self._run(
            f"getex {_word(key, 'key')} {_seconds(seconds)}",
            _value_or(default, raw),
            (200,),
        )

    def take(
        self,
        match: Match | str | None = None,
        pattern: str | None = None,
        *,
        limit: int = 1,
        after: str | None = None,
        between: tuple[str, str] | None = None,
        reverse: bool = False,
    ) -> dict[str, Value]:
        """Delete the first keys matching `pattern` and return their entries, sorted: two clients never get the same key.

        An empty dict means that no key is left. The entries are lost if the reply never arrives.

        Args:
            match: How `pattern` selects keys. Without `match` and `pattern`, give one of the other options.
            pattern: The pattern, without whitespace.
            limit: Take up to `limit` keys, together.
            after: Take only the keys that sort after this one, or before it with `reverse`.
            between: Take only the keys from the first one to the second one, both included.
            reverse: Take the last keys, the last one first.

        Raises:
            ReadFailedError: A value is damaged on the server's disk: nothing was deleted, and `response` holds its key.
            ScriptingError: An `after` trigger failed: the keys are deleted, and `response` holds their entries.
            PayloadTooLargeError: The reply would exceed 64 MiB: nothing was deleted.
        """
        return self._run(
            f"take{_pattern(match, pattern, optional=True)}"
            f"{_page(between, _positive_int(limit, 'limit'), after, reverse)}",
            _entries,
        )

    def getset(
        self, key: str, value: Value, default: Value = None, *, raw: bool = False
    ) -> Value:
        """Store `value` under `key` like `set()`, removing any TTL, and return the value it replaced.

        Args:
            key: The key.
            value: The new value, converted like in `set()`.
            default: Returned when the key did not exist, or held an empty value. A stored `null` also gives None.
            raw: Return the replaced text exactly, without JSON decoding.
        """
        convert = _value_or(default, raw)
        return self._run(
            f"getset {_word(key, 'key')} {quote(encode_value(value))}",
            lambda r: convert(r) if r.raw_response else default,
        )

    def jset(self, key: str, pointer: str, value: Value) -> bool:
        """Replace or add a part of the JSON value of `key`. The rest and the TTL are kept.

        Args:
            key: The key.
            pointer: A JSON Pointer; `/tags/-` appends to the array `tags`.
            value: The new part. Unlike in `set()`, a str is a JSON string too: `"42"` stays a text.

        Returns:
            True if it was written, False if the key, or the parent of that part, does not exist.

        Raises:
            InvalidPointerError: `pointer` does not start with `/`, or has a `~` not followed by `0` or `1`.
            NotJsonError: The value of `key` is not JSON.
        """
        return self._run(
            f"jset {_word(key, 'key')} {quote(pointer)} {_json(value)}",
            _found,
            (200, 213),
        )

    def jdel(self, key: str, pointer: str) -> bool:
        """Delete a part of the JSON value of `key`. The rest and the TTL are kept.

        Args:
            key: The key.
            pointer: A JSON Pointer, other than `""`: use `delete()` for the whole value.

        Returns:
            True if it was deleted, False if the key or that part does not exist.

        Raises:
            InvalidPointerError: `pointer` is empty, does not start with `/`, or has a `~` not followed by `0` or `1`.
            NotJsonError: The value of `key` is not JSON.
        """
        return self._run(
            f"jdel {_word(key, 'key')} {quote(pointer)}", _found, (200, 213)
        )

    def jincr(self, key: str, pointer: str, amount: int = 1) -> int:
        """Atomically add `amount` to an integer of the JSON value of `key` and return the result.

        A missing field counts as 0. The rest and the TTL are kept.

        Args:
            key: The key.
            pointer: A JSON Pointer, such as `/visits`.
            amount: The increment, which may be negative.

        Raises:
            KeyNotFoundError: The key does not exist.
            PathNotFoundError: The parent of that field does not exist.
            NotAnIntegerError: The field is not a 64-bit integer.
            IntegerOverflowError: The result would leave the 64-bit integer range.
            NotJsonError: The value of `key` is not JSON.
        """
        return self._run(
            f"jincr {_word(key, 'key')} {quote(pointer)} {_amount(amount)}", _int
        )

    def expire(self, key: str, seconds: Duration) -> bool:
        """Make `key` expire after `seconds`. Return False if the key does not exist."""
        return self._run(
            f"expire {_word(key, 'key')} {_seconds(seconds)}", _found, (200,)
        )

    def expireat(self, key: str, when: Timestamp) -> bool:
        """Make `key` expire at `when`. Return False if the key does not exist."""
        return self._run(
            f"expireat {_word(key, 'key')} {_millis(when)}", _found, (200,)
        )

    def persist(self, key: str) -> bool:
        """Remove the TTL of `key`. Return False if the key does not exist."""
        return self._run(f"persist {_word(key, 'key')}", _found, (200,))

    def set_by(
        self,
        match: Match | str,
        pattern: str,
        value: Value,
        *,
        limit: int | None = None,
    ) -> int:
        """Store `value` in every key matching `pattern` and return how many keys changed.

        Each key keeps its TTL.

        Args:
            match: How `pattern` selects keys.
            pattern: The pattern, without whitespace.
            value: The value, converted like in `set()`.
            limit: Change only the `limit` smallest matching keys.
        """
        command = f"setby{_pattern(match, pattern)} {quote(encode_value(value))}{_limit(limit)}"
        return self._run(command, lambda r: r.affected_rows)

    def delete_by(
        self, match: Match | str, pattern: str, *, limit: int | None = None
    ) -> int:
        """Delete every key matching `pattern` and return how many were deleted.

        Args:
            match: How `pattern` selects keys.
            pattern: The pattern, without whitespace.
            limit: Delete only the `limit` smallest matching keys.
        """
        return self._run(
            f"delby{_pattern(match, pattern)}{_limit(limit)}", lambda r: r.affected_rows
        )

    # Lua

    def call(self, function: str, *args: Value) -> Value:
        """Run a Lua function registered by a script and return its result, decoded like `get()`.

        Each argument is sent as a str; a non-str argument is converted to JSON first.
        Needs the write role.

        Raises:
            FunctionNotFoundError: No registered function has this name.
            ScriptError: The function raised an error; `message` holds it.
            TriggerRejectedError: A trigger rejected a write of the function.
            ScriptLimitExceededError: The function exceeded its instruction, memory or nesting limit.
        """
        quoted = "".join(" " + quote(encode_value(a)) for a in args)
        return self._run(f"call {_word(function, 'function')}{quoted}", _value)


class _AdminCommands:
    """Commands that need the admin role. Runs through the client or pipeline that owns it."""

    def __init__(self, owner: "Client", client: "Client") -> None:
        self._owner = owner
        self._client = client

    def _run(
        self, command: str, convert: Callable[[Reply], T], accept: tuple[int, ...] = ()
    ) -> T:
        return self._owner._run(command, convert, accept)

    def _warn_password(self) -> None:
        if not self._client.tls:
            warnings.warn(
                "a password is sent without TLS",
                errors.InsecureConnectionWarning,
                stacklevel=3,
            )

    # Users

    def user_add(
        self,
        name: str,
        password: str,
        role: Role | str = Role.WRITE,
        *,
        key_prefix: str | None = None,
    ) -> None:
        """Create a user.

        Args:
            name: 1 to 64 printable ASCII characters, without `.`, space, quote or backslash.
            password: The password. It travels in the command: without TLS, this warns.
            role: The user's role.
            key_prefix: Limit the user to the keys that start with it, such as `app1:`; None for every key.

        Raises:
            UserExistsError: A user of that name already exists.
            InvalidRoleError: The role is unknown, or cannot have a `key_prefix` (`admin`, `replica`).
        """
        command = (
            f"user add {_username(name)} {quote(password)} {_word(str(role), 'role')}"
        )
        if key_prefix is not None:
            command += f" {_word(key_prefix, 'key_prefix')}"
        self._warn_password()
        return self._run(command, _none)

    def user_passwd(self, name: str, password: str) -> None:
        """Change a user's password and close its open connections.

        The password travels in the command: without TLS, this warns.

        Raises:
            UserNotFoundError: No user of that name.
        """
        command = f"user passwd {_username(name)} {quote(password)}"
        self._warn_password()
        return self._run(command, _none)

    def user_role(self, name: str, role: Role | str) -> None:
        """Change a user's role; its open connections get it from their next command.

        Raises:
            UserNotFoundError: No user of that name.
            InvalidRoleError: The role is unknown, or the user has a key prefix and it is `admin` or `replica`.
            LastAdminError: The change would leave no admin.
        """
        return self._run(
            f"user role {_username(name)} {_word(str(role), 'role')}", _none
        )

    def user_prefix(self, name: str, key_prefix: str | None) -> None:
        """Limit a `read` or `write` user to some keys, and close its open connections.

        Args:
            name: The user.
            key_prefix: The user only reaches the keys that start with it, such as `app1:`; None for every key.

        Raises:
            UserNotFoundError: No user of that name.
            InvalidRoleError: The user is an `admin` or a `replica`.
        """
        prefix = "" if key_prefix is None else f" {_word(key_prefix, 'key_prefix')}"
        return self._run(f"user prefix {_username(name)}{prefix}", _none)

    def user_del(self, name: str) -> None:
        """Delete a user and close its open connections.

        Raises:
            UserNotFoundError: No user of that name.
            LastAdminError: The change would leave no admin.
        """
        return self._run(f"user del {_username(name)}", _none)

    def users(self) -> list[User]:
        """Return the users and their roles, sorted by name."""
        return self._run(
            "user ls",
            lambda r: [
                User(u["user"], Role(u["role"]), u.get("keyPrefix")) for u in _list(r)
            ],
        )

    # Connections

    def clients(self) -> list[ClientInfo]:
        """Return the open connections to the server, the oldest first."""
        return self._run(
            "clients",
            lambda r: [
                ClientInfo(
                    c["id"],
                    c["user"],
                    c["ip"],
                    c["port"],
                    ClientKind(c["kind"]),
                    c["age"],
                )
                for c in _list(r)
            ],
        )

    def clients_kill(self, id: int) -> bool:
        """Close a connection at once, whatever it is doing. The client may connect again.

        Args:
            id: The `id` of a `ClientInfo`.

        Returns:
            True if it was closed, False if no open connection has this id.
        """
        return self._run(f"clients kill {_positive_int(id, 'id')}", _found, (313,))

    # Slow commands

    def slowlog(self) -> list[SlowCommand]:
        """Return the latest commands slower than the server's `SlowLogThreshold`, the newest first."""
        return self._run(
            "slowlog",
            lambda r: [
                SlowCommand(
                    datetime.datetime.fromisoformat(c["time"]),
                    c["user"],
                    c["ip"],
                    c["command"],
                    c["code"],
                    c["ms"],
                )
                for c in _list(r)
            ],
        )

    def slowlog_clear(self) -> int:
        """Forget the slow commands. Return how many there were."""
        return self._run("slowlog clear", lambda r: r.affected_rows)

    # Scripts

    @staticmethod
    def _script_name(name: str) -> str:
        if not isinstance(name, str) or not _SCRIPT_NAME.fullmatch(name):
            raise ValueError(
                f"invalid script name {name!r}: 1 to 64 letters, digits, '_' or '-'"
            )
        return name

    def script_load(self, name: str, code: str) -> None:
        """Save a Lua script as `<DbPath>/scripts/<name>.lua` and register what it defines.

        A script of the same name is replaced; if the new one fails to load, the old one stays.

        Args:
            name: 1 to 64 letters, digits, `_` or `-`.
            code: The Lua source.

        Raises:
            ScriptError: The script could not be loaded; `message` says why.
        """
        return self._run(f"script load {self._script_name(name)} {quote(code)}", _none)

    def script_reload(self, name: str | None = None) -> ReloadResult:
        """Reload `<DbPath>/scripts/<name>.lua` after editing it on disk, or the whole folder.

        Args:
            name: The script to reload; None reloads every script of the folder.

        Raises:
            ScriptNotFoundError: The script file does not exist.
            ScriptError: The script could not be loaded.
        """
        command = (
            "script reload"
            if name is None
            else f"script reload {self._script_name(name)}"
        )

        def convert(r: Reply) -> ReloadResult:
            data = _dict(r)
            return ReloadResult(
                list(data.get("loaded", [])), list(data.get("failed", []))
            )

        return self._run(command, convert)

    def script_del(self, name: str) -> None:
        """Delete a script with its functions and triggers.

        Raises:
            ScriptNotFoundError: No script of that name.
        """
        return self._run(f"script del {self._script_name(name)}", _none)

    def scripts(self) -> ScriptList:
        """Return the loaded scripts, functions and triggers."""

        def convert(r: Reply) -> ScriptList:
            data = _dict(r)
            return ScriptList(
                list(data.get("scripts", [])),
                list(data.get("functions", [])),
                list(data.get("triggers", [])),
            )

        return self._run("script ls", convert)

    # Configuration

    def get_config(self) -> dict[str, Any]:
        """Return the active configuration, as the server sends it."""
        return self._run("gcfg", _dict)

    def set_config(self, param: ConfigParam | str, value: str | float | bool) -> None:
        """Change a configuration parameter at once; the server also writes it to `config.yaml`.

        Args:
            param: The parameter, named as the server names it.
            value: A bool is sent as `true` / `false`, anything else with `str()`; no whitespace.

        Raises:
            UnknownConfigParamError: The parameter does not exist.
            InvalidConfigValueError: The value is invalid or out of range.
            ConfigNotReloadableError: The parameter only changes in `config.yaml`, after a restart.
            WriteFailedError: `config.yaml` could not be written: the change only lasts until the next restart.
        """
        text = ("true" if value else "false") if isinstance(value, bool) else str(value)
        return self._run(
            f"scfg {_word(str(param), 'param')} {_word(text, 'value')}", _none
        )

    def reload(self) -> None:
        """Reload the configuration from `config.yaml`.

        Raises:
            ReloadFailedError: The file could not be read; the current configuration is kept.
            ConfigNotReloadableError: It changes a setting that needs a restart; the current configuration is kept.
        """
        return self._run("reload", _none)

    def flush(self) -> None:
        """Force in-memory data to disk and clear the WAL."""
        return self._run("flush", _none)

    # Archives

    def save(self) -> None:
        """Create a zip archive of the database.

        The server does not return its name: use `list_saves()[-1]` or `info().last_archive`.

        Raises:
            ArchiveFailedError: The archive could not be created, or another one is in progress.
        """
        return self._run("save", _none)

    def list_saves(self) -> list[str]:
        """Return the archive file names, oldest first."""
        return self._run("lsaves", _list)

    def restore(self, archive: str) -> None:
        """Replace the whole database with an archive. Everything written since it is lost.

        Args:
            archive: A file name from `list_saves()`, not a path.

        Raises:
            ArchiveNotFoundError: No such archive.
            InvalidArchiveError: The archive is unreadable; the database is left unchanged.
            RestoreFailedError: The restore failed; the database keeps its data.
            ReplicaReadOnlyError: The server is a replica.
        """
        return self._run(f"restore {_word(archive, 'archive')}", _none)


class Admin(_AdminCommands):
    """The admin commands, reached as `client.admin`; they share the client's connection.

    They need the admin role: a user without it gets PermissionDeniedError on the first call.
    If the server cannot write its `config.yaml`, the `user_*` commands change nothing and raise WriteFailedError.
    """


if TYPE_CHECKING:

    class _QueuedCommands:
        """What type checkers see of Pipeline's commands: each one returns the pipeline."""

        def get(self, key: str, default: Value = None, *, raw: bool = False) -> Self: ...
        def exists(self, key: str) -> Self: ...
        def check(self, key: str, expected: str | bytes | None) -> Self: ...
        def ttl(self, key: str) -> Self: ...
        def count(self, match: Match | str | None = None, pattern: str | None = None) -> Self: ...
        def keys(
            self,
            match: Match | str | None = None,
            pattern: str | None = None,
            *,
            limit: int | None = None,
            after: str | None = None,
            between: tuple[str, str] | None = None,
            reverse: bool = False,
        ) -> Self: ...
        def get_by(
            self,
            match: Match | str | None = None,
            pattern: str | None = None,
            *,
            limit: int | None = None,
            after: str | None = None,
            between: tuple[str, str] | None = None,
            reverse: bool = False,
        ) -> Self: ...
        def jfind(
            self,
            prefix: str,
            pointer: str,
            value: Value,
            *,
            limit: int | None = None,
            after: str | None = None,
            between: tuple[str, str] | None = None,
            reverse: bool = False,
        ) -> Self: ...
        def jget(self, key: str, pointer: str, default: Value = None, *, raw: bool = False) -> Self: ...
        def info(self) -> Self: ...
        def help(self) -> Self: ...
        def set(
            self, key: str, value: Value, *, ttl: Duration | None = None, expire_at: Timestamp | None = None
        ) -> Self: ...
        def setnx(self, key: str, value: Value, *, ttl: Duration | None = None) -> Self: ...
        def cas(self, key: str, expected: str | bytes, new: Value) -> Self: ...
        def incr(self, key: str, amount: int = 1) -> Self: ...
        def decr(self, key: str, amount: int = 1) -> Self: ...
        def delete(self, key: str) -> Self: ...
        def delete_if(self, key: str, expected: str | bytes) -> Self: ...
        def getdel(self, key: str, default: Value = None, *, raw: bool = False) -> Self: ...
        def getex(
            self, key: str, seconds: Duration, default: Value = None, *, raw: bool = False
        ) -> Self: ...
        def take(
            self,
            match: Match | str | None = None,
            pattern: str | None = None,
            *,
            limit: int = 1,
            after: str | None = None,
            between: tuple[str, str] | None = None,
            reverse: bool = False,
        ) -> Self: ...
        def getset(self, key: str, value: Value, default: Value = None, *, raw: bool = False) -> Self: ...
        def jset(self, key: str, pointer: str, value: Value) -> Self: ...
        def jdel(self, key: str, pointer: str) -> Self: ...
        def jincr(self, key: str, pointer: str, amount: int = 1) -> Self: ...
        def expire(self, key: str, seconds: Duration) -> Self: ...
        def expireat(self, key: str, when: Timestamp) -> Self: ...
        def persist(self, key: str) -> Self: ...
        def set_by(
            self, match: Match | str, pattern: str, value: Value, *, limit: int | None = None
        ) -> Self: ...
        def delete_by(self, match: Match | str, pattern: str, *, limit: int | None = None) -> Self: ...
        def call(self, function: str, *args: Value) -> Self: ...

    class _QueuedAdminCommands:
        """What type checkers see of PipelineAdmin's commands: each one returns the pipeline."""

        def __init__(self, owner: "Pipeline", client: "Client") -> None: ...
        def user_add(
            self, name: str, password: str, role: Role | str = Role.WRITE, *, key_prefix: str | None = None
        ) -> "Pipeline": ...
        def user_passwd(self, name: str, password: str) -> "Pipeline": ...
        def user_role(self, name: str, role: Role | str) -> "Pipeline": ...
        def user_prefix(self, name: str, key_prefix: str | None) -> "Pipeline": ...
        def user_del(self, name: str) -> "Pipeline": ...
        def users(self) -> "Pipeline": ...
        def clients(self) -> "Pipeline": ...
        def clients_kill(self, id: int) -> "Pipeline": ...
        def slowlog(self) -> "Pipeline": ...
        def slowlog_clear(self) -> "Pipeline": ...
        def script_load(self, name: str, code: str) -> "Pipeline": ...
        def script_reload(self, name: str | None = None) -> "Pipeline": ...
        def script_del(self, name: str) -> "Pipeline": ...
        def scripts(self) -> "Pipeline": ...
        def get_config(self) -> "Pipeline": ...
        def set_config(self, param: ConfigParam | str, value: str | float | bool) -> "Pipeline": ...
        def reload(self) -> "Pipeline": ...
        def flush(self) -> "Pipeline": ...
        def save(self) -> "Pipeline": ...
        def list_saves(self) -> "Pipeline": ...
        def restore(self, archive: str) -> "Pipeline": ...

else:
    # At runtime the queued commands are the same methods; Pipeline._run queues instead of running
    _QueuedCommands = _Commands
    _QueuedAdminCommands = _AdminCommands


class PipelineAdmin(_QueuedAdminCommands):
    """The admin commands of a pipeline, reached as `pipeline.admin`.

    Each method queues its command in the pipeline and returns the pipeline, like Pipeline's own methods.
    """


# --- client ----------------------------------------------------------------------------------------


class Client(_Commands):
    """An authenticated connection to a ZestDB server. Create it with `zestdb.connect()`.

    Each command runs at once; a non-zero return code raises the matching ZestError subclass.
    One TCP connection guarded by a lock: a client can be shared between threads.
    Use it as a context manager to close the connection on exit.
    """

    def __init__(
        self,
        host: str,
        *,
        port: int,
        username: str,
        password: str,
        tls: bool,
        cert: str | os.PathLike[str] | None,
        timeout: float | None,
        connect_timeout: float | None,
        retry_on_disconnect: bool,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._token = token(username, password)
        self._tls = tls
        self._cert = cert
        self._timeout = timeout
        self._connect_timeout = connect_timeout
        self._retry = retry_on_disconnect
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._address: tuple[str, int] = ("", 0)
        self._closed = False
        self._admin = Admin(self, self)
        self._open()

    # Public API

    @property
    def admin(self) -> Admin:
        """The admin commands, run on this client's connection."""
        return self._admin

    @property
    def host(self) -> str:
        """The host name or address given to `connect()`."""
        return self._host

    @property
    def port(self) -> int:
        """The server port."""
        return self._port

    @property
    def username(self) -> str:
        """The authenticated user."""
        return self._username

    @property
    def tls(self) -> bool:
        """True if the connection uses TLS."""
        return self._tls

    @property
    def address(self) -> tuple[str, int]:
        """The IP address and port actually used after DNS resolution."""
        return self._address

    @property
    def closed(self) -> bool:
        """True once `close()` was called."""
        return self._closed

    def pipeline(self, *, raise_on_error: bool = True) -> "Pipeline":
        """Return a new Pipeline that sends its commands in one frame through this client.

        Args:
            raise_on_error: If True, `execute()` raises the first error; otherwise errors are
                returned in the result list.
        """
        return Pipeline(self, raise_on_error=raise_on_error)

    def transaction(self) -> "Transaction":
        """Return a new Transaction, whose writes are applied together or not at all."""
        return Transaction(self)

    def observe(
        self,
        match: Match | str,
        pattern: str,
        *,
        on: EventType | str | Iterable[EventType | str] | None = None,
        resume: Position | None = None,
        raw: bool = False,
    ) -> "Observer":
        """Follow the changes of the keys matching `pattern`, as they happen.

        Opens a connection of its own, with this client's credentials: the client stays usable, and
        closing it does not close the observer. Every change made after this method returns is received.

        Args:
            match: How `pattern` selects keys.
            pattern: The pattern, without whitespace.
            on: What to receive, one or several of `"set"`, `"del"` and `"expire"`; None for the writes
                and the deletions.
            resume: The `position` of an earlier observer, to also receive the changes made since. The
                last one it gave comes again.
            raw: Give the stored text exactly, without JSON decoding.

        Raises:
            InvalidRegexError: The server refused the regex, or does not know this `match`.
            HistoryLostError: The server no longer has every change since `resume`: observe without
                it, then read the keys again.
            InvalidModeError: `on` is empty, or the server is too old for `"expire"`, several events or
                `resume`.
            UnknownCommandError: The server is too old for `observe`.
        """
        command = _observe_command(match, pattern, on, resume)
        if self._closed:
            raise errors.ConnectionError("the client is closed")
        return Observer(self._dial()[0], command, resume, raw=raw)

    def execute_command(self, command: str) -> Reply:
        """Send a raw command, written as the server reads it, and return its reply.

        A non-zero return code does not raise; a lost connection still raises ConnectionError.
        Use it for commands this client does not cover yet, but never for `observe`: the connection
        would turn into a stream of events. Use `observe()`.
        """
        return self._execute([command])[0]

    def close(self) -> None:
        """Close the connection. Calling it again does nothing; the client cannot be reused."""
        with self._lock:
            self._closed = True
            self._drop()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        state = "closed" if self._closed else f"{self._address[0]}:{self._address[1]}"
        return f"<zestdb.Client {self._username}@{self._host}:{self._port} ({state})>"

    # Internals

    def _run(
        self, command: str, convert: Callable[[Reply], T], accept: tuple[int, ...] = ()
    ) -> T:
        return _finish(self._execute([command])[0], command, convert, accept)

    def _execute(self, commands: list[str]) -> list[Reply]:
        frame = build_frame(commands)
        if len(frame) - 4 > MAX_REQUEST_SIZE:
            raise errors.PayloadTooLargeError(
                "the request exceeds 64 MiB and was not sent", code=111
            )
        with self._lock:
            sock = self._ensure_connected()
            try:
                return self._roundtrip(sock, frame, len(commands))
            except OSError as exc:
                self._drop()  # the connection state is unknown after a failed exchange: never reuse it
                raise _wrap_io_error(exc, "request failed") from exc
            except BaseException:
                self._drop()
                raise

    def _ensure_connected(self) -> socket.socket:
        if self._closed:
            raise errors.ConnectionError("the client is closed")
        if self._sock is not None and _peer_closed(self._sock):
            self._drop()
        if self._sock is None:
            if not self._retry:
                raise errors.ConnectionError(
                    "the connection was lost and retry_on_disconnect is False"
                )
            self._open()
        assert self._sock is not None
        return self._sock

    @staticmethod
    def _roundtrip(sock: socket.socket, frame: bytes, count: int) -> list[Reply]:
        sock.sendall(frame)
        buf = bytearray()
        while True:
            chunk = sock.recv(1 << 16)
            if not chunk:
                raise errors.ConnectionError("the server closed the connection")
            buf += chunk
            # The last reply ends with a newline, the separator between two replies with "\r\n":
            # a chunk that stops between two of them must not decode all those before it again
            if buf.endswith(b"\n") and not buf.endswith(b"\r\n"):
                replies = parse_replies(bytes(buf), count)
                if replies is not None:
                    return replies

    def _open(self) -> None:
        self._sock, self._address = self._dial()

    def _dial(self) -> tuple[socket.socket, tuple[str, int]]:
        """Open an authenticated connection; return it with the address it reached."""
        sock, address = self._connect_socket()
        try:
            if self._tls:
                sock = self._ssl_context().wrap_socket(sock, server_hostname=self._host)
            reply = self._roundtrip(
                sock, build_frame([f"Authorization: {self._username}.{self._token}"]), 1
            )[0]
        except OSError as exc:
            sock.close()
            raise _wrap_io_error(exc, "authentication failed") from exc
        except BaseException:
            sock.close()
            raise
        if reply.code != 0:
            sock.close()
            raise _error(reply, None)
        sock.settimeout(self._timeout)
        return sock, address

    def _connect_socket(self) -> tuple[socket.socket, tuple[str, int]]:
        try:
            infos = socket.getaddrinfo(self._host, self._port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise errors.ConnectionError(
                f"cannot resolve {self._host!r}: {exc}"
            ) from exc
        last: OSError | None = None
        for family, kind, proto, _, addr in infos:
            sock = socket.socket(family, kind, proto)
            sock.settimeout(self._connect_timeout)
            try:
                sock.connect(addr)
            except OSError as exc:
                sock.close()
                last = exc
                continue
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return sock, (str(addr[0]), int(addr[1]))
        raise _wrap_io_error(
            last or OSError("no address"),
            f"cannot connect to {self._host}:{self._port}",
        ) from last

    def _ssl_context(self) -> ssl.SSLContext:
        if self._cert is not None:
            return ssl.create_default_context(cafile=os.fspath(self._cert))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _drop(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None


def _peer_closed(sock: socket.socket) -> bool:
    """True if the server closed this idle connection.

    The server never speaks first, so an idle socket that turns readable holds only a FIN or a TLS
    close_notify. Checking before sending lets the client reconnect without replaying anything.
    """
    try:
        readable, _, _ = select.select([sock], [], [], 0)
    except (OSError, ValueError):
        return True
    return bool(readable)


def _wrap_io_error(exc: OSError, context: str) -> errors.ConnectionError:
    """Map a socket or TLS error to a zestdb exception."""
    if isinstance(exc, ssl.SSLError):
        return errors.TLSError(f"{context}: {exc}")
    if isinstance(exc, builtins.TimeoutError):
        return errors.TimeoutError(f"{context}: timed out")
    return errors.ConnectionError(f"{context}: {exc}")


# --- observer --------------------------------------------------------------------------------------


class Observer:
    """The changes of some keys, on a connection of its own. Create it with `client.observe()`.

    Iterating waits for the next change and gives an `Event`. Use it as a context manager to close
    the connection on exit, and read it from one thread only.

    A lost connection raises ConnectionError (TimeoutError if the server went silent) and ends the
    observer. It never reconnects by itself: observe again with `resume=observer.position` to get the
    changes made meanwhile or, if the server no longer has them, observe then read the keys again. The server also closes the connection after a
    `restore`, when the user is deleted or changes password, and when the events are read too slowly.
    """

    def __init__(
        self, sock: socket.socket, command: str, resume: Position | None, *, raw: bool
    ) -> None:
        self._sock = sock
        self._raw = raw
        self._buf = bytearray()  # received and not read yet
        # Read by observe() and not given yet, each with the number to resume from once it is given
        self._ahead: deque[tuple[Event, int]] = deque()
        self._position: Position | None = None
        self._closed = False
        try:
            sock.sendall(build_frame([command]))
            # The first events may come with the reply: they stay in the buffer
            replies = parse_replies(self._read_line(), 1)
            if replies is None:
                raise errors.ProtocolError("incomplete reply to observe")
            if replies[0].code != 0:
                raise _error(replies[0], command)
            answer = replies[0].response
            if isinstance(answer, dict):  # an older server answers nothing
                self._position = resume or Position(answer["historyId"], answer["nextSeq"])
            sock.settimeout(OBSERVE_TIMEOUT)
        except OSError as exc:
            self.close()
            raise _wrap_io_error(exc, "observe failed") from exc
        except BaseException:
            self.close()
            raise

    @property
    def position(self) -> Position | None:
        """Where to `resume` from after a lost connection: the last change given by the iteration.

        It stays readable once the observer is closed. None if the server is too old to resume.
        """
        return self._position

    def observe(
        self,
        match: Match | str,
        pattern: str,
        *,
        on: EventType | str | Iterable[EventType | str] | None = None,
        resume: Position | None = None,
    ) -> None:
        """Also follow the keys matching `pattern`, on the same connection (64 patterns at most).

        A change that several patterns select is received once. The arguments and the exceptions are
        those of `client.observe()`. A refusal by the server leaves the observer as it was. To resume
        an observer of several patterns, give its `position` to each of them.

        Raises:
            PayloadTooLargeError: The observer already has 64 patterns.
            ConnectionError: The observer is closed, or the server is too old and closed the connection.
        """
        command = _observe_command(match, pattern, on, resume)
        if self._closed:
            raise errors.ConnectionError("the observer is closed")
        try:
            self._sock.sendall(build_frame([command]))
            while not (line := self._read_line()) or line.startswith(b'{"event"'):
                if line:
                    event = parse_event(line, raw=self._raw)
                    self._ahead.append((event, event.seq))
            replies = parse_replies(line, 1)
            if replies is None:
                raise errors.ProtocolError("incomplete reply to observe")
        except OSError as exc:
            self.close()
            raise _wrap_io_error(exc, "observe failed") from exc
        except BaseException:
            self.close()
            raise
        if replies[0].code != 0:
            raise _error(replies[0], command)
        if resume and self._position:
            # The changes of the new pattern go back to `resume`: until they come, a cut must not lose them
            first = resume.seq
            self._ahead = deque((event, min(seq, first)) for event, seq in self._ahead)
            self._position = Position(
                self._position.history_id, min(self._position.seq, first)
            )

    def close(self) -> None:
        """Close the connection. From another thread, it ends the iteration in progress."""
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)  # wakes a thread blocked in recv()
        except OSError:
            pass
        self._sock.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __iter__(self) -> Self:
        return self

    def __next__(self) -> Event:
        while not self._closed:
            if self._ahead:
                return self._give(*self._ahead.popleft())
            try:
                line = self._read_line()
            # ValueError: a TLS socket closed meanwhile
            except (OSError, ValueError) as exc:
                if self._closed:
                    break
                self.close()
                if isinstance(exc, OSError):
                    raise _wrap_io_error(exc, "observe failed") from exc
                raise
            if line:  # an empty line is a heartbeat
                event = parse_event(line, raw=self._raw)
                return self._give(event, event.seq)
        raise StopIteration

    def _give(self, event: Event, seq: int) -> Event:
        if self._position:
            self._position = Position(self._position.history_id, seq)
        return event

    def _read_line(self) -> bytes:
        searched = 0
        while (end := self._buf.find(b"\n", searched)) == -1:
            searched = len(self._buf)
            chunk = self._sock.recv(1 << 16)
            if not chunk:
                raise errors.ConnectionError("the server closed the connection")
            self._buf += chunk
        line = bytes(self._buf[:end])
        del self._buf[: end + 1]
        return line


# --- pipeline --------------------------------------------------------------------------------------


class Pipeline(_QueuedCommands):
    """Commands queued and sent in one frame: one round trip and one WAL write on the server.

    Create it with `client.pipeline()`. Every command method of Client (and of `pipeline.admin`)
    checks its arguments, queues the command and returns the pipeline, so calls chain.
    `execute()` sends the queue. It is not a transaction: each command succeeds or fails alone.
    Used as a context manager, a queue left unexecuted is discarded.

    Attributes:
        admin: The admin commands, queued in this pipeline.
        raise_on_error: If True, `execute()` raises the first error; otherwise errors are
            returned in the result list.
    """

    def __init__(self, client: Client, *, raise_on_error: bool = True) -> None:
        self._client = client
        self.raise_on_error = raise_on_error
        self._queue: list[tuple[str, Convert, tuple[int, ...]]] = []
        self.admin: PipelineAdmin = PipelineAdmin(self, client)

    def _run(
        self, command: str, convert: Convert, accept: tuple[int, ...] = ()
    ) -> "Pipeline":
        self._queue.append((command, convert, accept))
        return self

    def execute(self) -> list[Any]:
        """Send the queue in one frame and return one result per command, in order.

        Each result is converted as the matching Client method converts it. The queue is
        emptied, even when an exception is raised.

        Raises:
            ZestError: With `raise_on_error`, the first failed command's error; its `results`
                attribute holds every result, failed commands as exceptions.
            PayloadTooLargeError: The frame would exceed 64 MiB; nothing is sent. It is also the error of the
                commands that follow 64 MiB of replies: the server does not run them.
            ConnectionError: The connection failed; the commands are not replayed.
        """
        queue, self._queue = self._queue, []
        if not queue:
            return []
        replies = self._client._execute([command for command, _, _ in queue])
        results: list[Any] = []
        first: errors.ZestError | None = None
        for (command, convert, accept), reply in zip(queue, replies, strict=True):
            try:
                results.append(_finish(reply, command, convert, accept))
            except errors.ZestError as exc:
                results.append(exc)
                first = first or exc
        if first is not None and self.raise_on_error:
            first.results = results
            raise first
        return results

    def reset(self) -> None:
        """Empty the queue without sending anything."""
        self._queue.clear()

    def __len__(self) -> int:
        return len(self._queue)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self._queue.clear()  # a queue left unexecuted is discarded, never sent


# --- transaction -----------------------------------------------------------------------------------


class Transaction:
    """Writes applied together, or not at all. Create it with `client.transaction()`.

    Each method checks its arguments, queues the command and returns the transaction, so calls
    chain. Nothing is sent, and nothing is locked on the server, before `execute()`.
    Used as a context manager, a queue left unexecuted is discarded.
    """

    def __init__(self, client: Client) -> None:
        self._client = client
        self._commands = Pipeline(client)

    def check(self, key: str, expected: str | bytes | None) -> Self:
        """Apply the transaction only if the value of `key` equals `expected`.

        Args:
            key: The key.
            expected: The stored text, compared byte for byte, or None to require that the key does not exist.
        """
        self._commands.check(key, expected)
        return self

    def set(
        self,
        key: str,
        value: Value,
        *,
        ttl: Duration | None = None,
        expire_at: Timestamp | None = None,
    ) -> Self:
        """Queue a `set()`."""
        self._commands.set(key, value, ttl=ttl, expire_at=expire_at)
        return self

    def getset(
        self, key: str, value: Value, default: Value = None, *, raw: bool = False
    ) -> Self:
        """Queue a `getset()`."""
        self._commands.getset(key, value, default, raw=raw)
        return self

    def delete(self, key: str) -> Self:
        """Queue a `delete()`. A missing key does not stop the transaction."""
        self._commands.delete(key)
        return self

    def getdel(self, key: str, default: Value = None, *, raw: bool = False) -> Self:
        """Queue a `getdel()`. A missing key does not stop the transaction."""
        self._commands.getdel(key, default, raw=raw)
        return self

    def setnx(self, key: str, value: Value, *, ttl: Duration | None = None) -> Self:
        """Queue a `setnx()`. An existing key stops the transaction."""
        self._commands.setnx(key, value, ttl=ttl)
        return self

    def cas(self, key: str, expected: str | bytes, new: Value) -> Self:
        """Queue a `cas()`. Another value stops the transaction."""
        self._commands.cas(key, expected, new)
        return self

    def delete_if(self, key: str, expected: str | bytes) -> Self:
        """Queue a `delete_if()`. A missing key or another value stops the transaction."""
        self._commands.delete_if(key, expected)
        return self

    def incr(self, key: str, amount: int = 1) -> Self:
        """Queue an `incr()`."""
        self._commands.incr(key, amount)
        return self

    def decr(self, key: str, amount: int = 1) -> Self:
        """Queue a `decr()`."""
        self._commands.decr(key, amount)
        return self

    def jset(self, key: str, pointer: str, value: Value) -> Self:
        """Queue a `jset()`. A missing key or parent stops the transaction."""
        self._commands.jset(key, pointer, value)
        return self

    def jdel(self, key: str, pointer: str) -> Self:
        """Queue a `jdel()`. A missing key or part stops the transaction."""
        self._commands.jdel(key, pointer)
        return self

    def jincr(self, key: str, pointer: str, amount: int = 1) -> Self:
        """Queue a `jincr()`. A missing key or parent stops the transaction."""
        self._commands.jincr(key, pointer, amount)
        return self

    def getex(
        self, key: str, seconds: Duration, default: Value = None, *, raw: bool = False
    ) -> Self:
        """Queue a `getex()`. A missing key does not stop the transaction."""
        self._commands.getex(key, seconds, default, raw=raw)
        return self

    def expire(self, key: str, seconds: Duration) -> Self:
        """Queue an `expire()`. A missing key does not stop the transaction."""
        self._commands.expire(key, seconds)
        return self

    def expireat(self, key: str, when: Timestamp) -> Self:
        """Queue an `expireat()`. A missing key does not stop the transaction."""
        self._commands.expireat(key, when)
        return self

    def persist(self, key: str) -> Self:
        """Queue a `persist()`. A missing key does not stop the transaction."""
        self._commands.persist(key)
        return self

    def execute(self) -> list[Any]:
        """Send the transaction and return one result per command, in order, once it is applied.

        Each result is converted as the matching Client method converts it. The queue is
        emptied, even when an exception is raised. If an `after` trigger of the server fails, its
        error is in the list, as an exception: the transaction stays applied.

        Raises:
            TransactionConflictError: A `check`, `setnx`, `cas` or `delete_if` failed, and nothing was applied: read the values again and retry.
            WalWriteFailedError: The transaction was applied but may be lost if the server crashes.
            ZestError: The server refused a command, the error's `command`, and nothing was applied.
            ConnectionError: The connection failed: the transaction was applied entirely, or not at all.
        """
        queue, self._commands._queue = self._commands._queue, []
        if not queue:
            return []
        reply = self._client._execute(["\n".join(["multi", *(c for c, _, _ in queue)])])[0]
        if not isinstance(reply.response, list):
            raise self._refusal(reply, [command for command, _, _ in queue])
        results: list[Any] = []
        for (command, convert, accept), result in zip(
            queue, parse_results(reply.raw_response, len(queue)), strict=True
        ):
            try:
                results.append(_finish(result, command, convert, accept))
            except errors.ZestError as exc:
                results.append(exc)
        if reply.code != 0:
            error = _error(reply, "multi")
            error.results = results
            raise error
        return results

    @staticmethod
    def _refusal(reply: Reply, commands: list[str]) -> errors.ZestError:
        where = _dict(reply)
        error = _error(reply, commands[where["index"]] if where else "multi")
        error.message = where.get("message", "")
        return error

    def reset(self) -> None:
        """Empty the queue without sending anything."""
        self._commands.reset()

    def __len__(self) -> int:
        return len(self._commands)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.reset()  # a queue left unexecuted is discarded, never sent


# --- module functions ------------------------------------------------------------------------------


def connect(
    host: str = "localhost",
    *,
    port: int = DEFAULT_PORT,
    username: str,
    password: str,
    tls: bool = False,
    cert: str | os.PathLike[str] | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    connect_timeout: float | None = DEFAULT_TIMEOUT,
    retry_on_disconnect: bool = True,
) -> Client:
    """Open a connection, run the TLS handshake if asked, authenticate, and return the Client.

    Args:
        host: Host name, IPv4 or IPv6 address. Every address it resolves to is tried in turn.
        port: The server's `DBPort`.
        username: 1 to 64 characters, without `.`, whitespace, quote or backslash.
        password: Never sent as is: the client sends sha256(username + password).
        tls: Encrypt the connection (server started with `useSSL: true`). Without it, the
            authentication token travels in clear and InsecureConnectionWarning is emitted.
        cert: PEM file of the CA (or self-signed certificate) that checks the server, host name
            included. With `tls` and no `cert`, the certificate is not checked and
            InsecureConnectionWarning is emitted. Ignored without `tls`.
        timeout: Seconds to wait for each reply; None waits forever.
        connect_timeout: Seconds for the TCP connection, the TLS handshake and authentication.
        retry_on_disconnect: Reconnect when the server closed an idle connection. A request is
            only sent again if it never left; it is never replayed after being sent.

    Raises:
        ConnectionError: The host cannot be resolved or reached, or the connection closed.
        TimeoutError: The server did not answer in time.
        TLSError: The TLS handshake failed or the certificate was refused.
        AuthenticationError: Wrong credentials, or the user is locked out from this address for 60 s.
        ValueError: Invalid username or port.
    """
    _username(username)
    if not isinstance(password, str):
        raise TypeError("password must be a str")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        raise ValueError(f"invalid port: {port!r}")
    if not tls:
        warnings.warn(
            "connection without TLS: the authentication token travels in clear and can be replayed",
            errors.InsecureConnectionWarning,
            stacklevel=2,
        )
    elif cert is None:
        warnings.warn(
            "TLS without cert: the server certificate is not checked",
            errors.InsecureConnectionWarning,
            stacklevel=2,
        )
    return Client(
        host,
        port=port,
        username=username,
        password=password,
        tls=tls,
        cert=cert,
        timeout=timeout,
        connect_timeout=connect_timeout,
        retry_on_disconnect=retry_on_disconnect,
    )


def replication_lag(primary: Client, replica: Client) -> int:
    """Writes the replica still has to apply: the primary's next_seq minus the replica's."""
    p, r = primary.info().replication, replica.info().replication
    if p is None or r is None:
        raise ValueError("both servers must have replication enabled")
    return p.next_seq - r.next_seq
