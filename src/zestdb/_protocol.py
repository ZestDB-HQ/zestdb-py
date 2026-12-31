"""Wire format: request framing, value quoting and reply parsing (see ZestDB docs/protocol.md)."""

import base64
import hashlib
import json
import re
import struct
from typing import Any

from ._errors import ProtocolError
from ._types import Event, EventType, Reply, ReturnCode

_LENGTH = struct.Struct("!I")
_DECODER = json.JSONDecoder()
_WHITESPACE = " \t\r\n"


def quote(value: str) -> str:
    """Put a value between double quotes, escaping `\\` and `"` the way the server reads them."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def token(username: str, password: str) -> str:
    """The sha256(username + password) token sent to authenticate."""
    return hashlib.sha256((username + password).encode()).hexdigest()


def encode_value(value: Any) -> str:
    """A str is sent as is, bytes too; anything else as JSON."""
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        # A command is a str: the bytes that are not UTF-8 go through it as lone surrogates
        return value.decode("utf-8", "surrogateescape")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _reject_constant(name: str) -> Any:
    raise ValueError(name)


_VALUE_DECODER = json.JSONDecoder(parse_constant=_reject_constant)
# Valid JSON starts an object, an array or a string, or is just a number, a boolean or null
_MAYBE_JSON = re.compile(
    r'[ \t\r\n]*(?:[{\["]|'
    r"(?:-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?|true|false|null)[ \t\r\n]*\Z)"
)


def decode_value(text: str) -> Any:
    """Decode a stored text that is valid JSON; return any other text unchanged."""
    if not _MAYBE_JSON.match(text):
        return text  # failing to decode it would cost more than reading its reply
    try:
        return _VALUE_DECODER.decode(text)
    except ValueError:
        return text


def decode_row(value: Any, *, raw: bool = False) -> Any:
    """Decode a value of a row or of an event: a text, or `{"base64": ...}` if it is not UTF-8."""
    if isinstance(value, dict):
        return base64.b64decode(value["base64"])
    return value if raw else decode_value(value)


def build_frame(commands: list[str]) -> bytes:
    """One request: a 4-byte length, then each command as a 4-byte length and its bytes."""
    body = b"".join(
        _LENGTH.pack(len(raw)) + raw for raw in (c.encode("utf-8", "surrogateescape") for c in commands)
    )
    return _LENGTH.pack(len(body)) + body


def parse_replies(data: bytes, count: int) -> list[Reply] | None:
    """Parse `count` replies from what was received so far, or return None if more bytes are needed.

    Replies carry no length: they are JSON objects separated by whitespace, and an embedded JSON value
    may itself hold newlines, so each object is decoded in turn rather than split on separators.
    """
    return _parse_replies(data.decode("utf-8", errors="replace"), count, _WHITESPACE)


def parse_results(array: str, count: int) -> list[Reply]:
    """Parse the JSON array of replies that a `multi` returns, keeping the text of each one."""
    replies = _parse_replies(array[1:-1], count, _WHITESPACE + ",")
    if replies is None:
        raise ProtocolError(f"unexpected transaction result: {array[:200]!r}")
    return replies


def _parse_replies(text: str, count: int, separators: str) -> list[Reply] | None:
    replies: list[Reply] = []
    pos = 0
    while len(replies) < count:
        while pos < len(text) and text[pos] in separators:
            pos += 1
        if pos == len(text):
            return None
        try:
            obj, end = _DECODER.raw_decode(text, pos)
        except json.JSONDecodeError:
            return None  # an incomplete object; a malformed one ends in a timeout
        if not isinstance(obj, dict) or "code" not in obj:
            raise ProtocolError(f"unexpected reply: {text[pos:end][:200]!r}")
        replies.append(_to_reply(obj, text[pos:end]))
        pos = end
    if text[pos:].strip(separators):
        raise ProtocolError("the server sent more replies than commands")
    return replies


def parse_event(line: bytes, *, raw: bool) -> Event:
    """Parse one line of an `observe` stream; with `raw`, the value is left as the stored text."""
    text = line.decode("utf-8", errors="replace")
    try:
        obj = json.loads(text)
        kind = EventType(obj["event"])
        value = decode_row(obj["value"], raw=raw) if kind is EventType.SET else None
        return Event(kind, obj["key"], value, obj["seq"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ProtocolError(f"unexpected event: {text[:200]!r}") from exc


def _to_reply(obj: dict[str, Any], source: str) -> Reply:
    code = obj["code"]
    try:
        code = ReturnCode(code)
    except ValueError:
        pass  # a code from a newer server
    response = obj.get("response", "")
    if obj.get("encoding") == "base64":  # a value that is not UTF-8
        response = base64.b64decode(response)
    return Reply(
        code,
        response,
        int(obj.get("affectedRows", 0)),
        _raw_response(obj, source),
    )


def _raw_response(obj: dict[str, Any], source: str) -> str:
    response = obj.get("response", "")
    if isinstance(response, str):
        return response
    # The server writes {"affectedRows":N,"code":N,"response":<value>} with the value last and verbatim
    marker = source.find('"response":')
    if marker == -1:
        return json.dumps(response, ensure_ascii=False)
    return source[marker + len('"response":') : -1]
