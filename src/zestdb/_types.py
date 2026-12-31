"""Constants, enums and result objects."""

import datetime
import enum
from dataclasses import dataclass, field
from typing import Any, Final, TypeAlias

#: The server's default TCP port (`DBPort`).
DEFAULT_PORT: Final = 7321
#: Default timeout, in seconds, for connecting and for each reply.
DEFAULT_TIMEOUT: Final = 5.0
#: The server's internal key size limit, in UTF-8 bytes; the configured `MaxKeySize` may be lower.
MAX_KEY_SIZE: Final = 256
#: Seconds without anything from the server, which sends a heartbeat every second, before `observe()` gives up.
OBSERVE_TIMEOUT: Final = 5.0
#: Longest user name the server accepts.
MAX_USERNAME_LENGTH: Final = 64
#: Largest request payload after authentication, in bytes.
MAX_REQUEST_SIZE: Final = 64 * 1024 * 1024
#: Largest request payload before authentication, in bytes.
MAX_AUTH_REQUEST_SIZE: Final = 1024 * 1024
#: Deepest nesting of Lua `zest.call` calls and triggers.
MAX_SCRIPT_NESTING: Final = 16
#: `ttl()` result for a key without a TTL.
TTL_PERSISTENT: Final = -1
#: `ttl()` result for a key that does not exist.
TTL_MISSING: Final = -2

#: A value sent to or read from the server. A value that is neither a str nor bytes is stored as JSON.
Value: TypeAlias = str | bytes | int | float | bool | dict[str, Any] | list[Any] | None
#: A key: a non-empty str without whitespace.
Key: TypeAlias = str
#: A relative duration: whole seconds, or a timedelta rounded up to the next second.
Duration: TypeAlias = int | datetime.timedelta
#: An absolute date: milliseconds since the Unix epoch, or a timezone-aware datetime.
Timestamp: TypeAlias = int | datetime.datetime


class Match(enum.StrEnum):
    """How a pattern selects keys in `count`, `keys`, `get_by`, `take`, `set_by`, `delete_by` and `observe`."""

    EXACT = "eq"
    """The key equals the pattern."""
    PREFIX = "sw"
    """The key starts with the pattern."""
    SUFFIX = "ew"
    """The key ends with the pattern."""
    CONTAINS = "ct"
    """The key contains the pattern."""
    REGEX = "re"
    """The whole key matches an ECMAScript regex, without back-references."""


class EventType(enum.StrEnum):
    """What happened to a key, in an `Event`."""

    SET = "set"
    """A value was written, by any command: `set`, `setnx`, `cas`, `getset`, `jset`, `jdel`, `jincr`, `incr`, `set_by`, a transaction, a script..."""
    DELETE = "del"
    """The key was deleted, by `delete`, `delete_if`, `getdel`, `take`, `delete_by` or a transaction."""
    EXPIRE = "expire"
    """The key reached the end of its TTL. Only received when `on` asks for it."""


class Role(enum.StrEnum):
    """A user's role: what commands it may run."""

    READ = "read"
    """Read commands and `info`."""
    WRITE = "write"
    """Read and write commands, and `call`."""
    ADMIN = "admin"
    """Every command, including those of `client.admin`."""
    REPLICA = "replica"
    """Only the replication handshake, for a replica server."""


class ClientKind(enum.StrEnum):
    """What a connection is used for, in `ClientInfo.kind`."""

    CLIENT = "client"
    """An ordinary connection."""
    OBSERVER = "observer"
    """The link of an `observe`."""
    REPLICA = "replica"
    """The link of a replica server."""


class ReplicationRole(enum.StrEnum):
    """The replication role of a server, in `Info.replication`."""

    PRIMARY = "primary"
    REPLICA = "replica"


class ConfigParam(enum.StrEnum):
    """Parameters `client.admin.set_config()` can change at runtime; values are the server's names.

    It also takes `"CacheMemory"` and `"IndexMemory"`, in bytes, which this enum does not have.
    """

    SEG_SIZE = "SegSize"
    MAX_KEY_SIZE = "MaxKeySize"
    MAX_VALUE_SIZE = "MaxValueSize"
    CACHE_SIZE = "CacheSize"
    COMPACTING_INTERVAL = "CompactingInterval"
    FLUSH_INTERVAL = "FlushInterval"
    NETWORK_VALIDATION = "NetworkValidationStr"
    IS_DEBUG = "isDebug"
    JSON_ONLY = "jsonOnly"
    READ_ONLY = "readOnly"
    ARCHIVE_CREATION_DELAY = "ArchiveCreationDelay"
    AUTO_ARCHIVE_SAVING = "AutoArchiveSaving"


class ReturnCode(enum.IntEnum):
    """The server return codes this client knows, named after `ResultType::Code`; each non-zero one has its exception."""

    SUCCESS = 0
    NO_COMMAND = 100
    UNKNOWN_COMMAND = 101
    MISSING_KEY = 102
    MISSING_VALUE = 103
    MISSING_PATTERN = 104
    MISSING_ARGUMENTS = 105
    INVALID_MODE = 106
    INVALID_REGEX = 107
    INVALID_LIMIT = 108
    INVALID_TTL = 109
    MALFORMED_BATCH = 110
    PAYLOAD_TOO_LARGE = 111
    INVALID_INCREMENT = 112
    INVALID_VALUE_FORMAT = 113
    INVALID_POINTER = 114
    KEY_NOT_FOUND = 200
    INVALID_KEY = 201
    INVALID_VALUE = 202
    EMPTY_VALUE = 203
    JSON_ONLY = 204
    NOT_AN_INTEGER = 205
    INTEGER_OVERFLOW = 206
    KEY_EXISTS = 207
    VALUE_MISMATCH = 208
    ARCHIVE_NOT_FOUND = 209
    INVALID_ARCHIVE = 210
    TRANSACTION_CONFLICT = 211
    NOT_JSON = 212
    PATH_NOT_FOUND = 213
    HISTORY_LOST = 214
    INDEX_NOT_FOUND = 215
    AUTH_FAILED = 300
    PERMISSION_DENIED = 301
    SESSION_REVOKED = 302
    READ_ONLY = 303
    RATE_LIMITED = 304
    USER_EXISTS = 305
    USER_NOT_FOUND = 306
    INVALID_USER_NAME = 307
    INVALID_ROLE = 308
    LAST_ADMIN = 309
    REPLICA_NOT_ALLOWED = 310
    NOT_PRIMARY = 311
    REPLICA_READ_ONLY = 312
    CLIENT_NOT_FOUND = 313
    UNKNOWN_CONFIG_PARAM = 400
    INVALID_CONFIG_VALUE = 401
    CONFIG_NOT_RELOADABLE = 402
    RELOAD_FAILED = 403
    INTERNAL_ERROR = 500
    READ_FAILED = 501
    WRITE_FAILED = 502
    WAL_WRITE_FAILED = 503
    ARCHIVE_FAILED = 504
    RESTORE_FAILED = 505
    SCRIPT_ERROR = 600
    SCRIPT_NOT_FOUND = 601
    FUNCTION_NOT_FOUND = 602
    TRIGGER_REJECTED = 603
    SCRIPT_LIMIT_EXCEEDED = 604


@dataclass(frozen=True)
class Reply:
    """One server reply, as returned by `Client.execute_command()`.

    Attributes:
        code: The return code; a plain int when the server sends a code this client does not know.
        response: The decoded `response` field: a str, bytes for a value that is not UTF-8, or a list or dict for bulk commands.
        affected_rows: The number of entries read or modified.
        raw_response: The response exactly as the server sent it, in base64 for a value that is not UTF-8.
    """

    code: ReturnCode | int
    response: Any
    affected_rows: int
    raw_response: str = field(default="", repr=False)

    @property
    def ok(self) -> bool:
        """True if the command succeeded (code 0)."""
        return self.code == 0


@dataclass(frozen=True)
class Event:
    """A change of a key, received from `Client.observe()`.

    Attributes:
        type: Whether a value was written, or the key deleted or expired.
        key: The key.
        value: The new value, decoded like `get()`; None for a deletion or an expiry. A stored
            `null` also gives None: check `type`.
        seq: The sequence number of the change. It grows with gaps, the writes of one transaction share it, and it starts over when the server restarts.
    """

    type: EventType
    key: str
    value: Value
    seq: int


@dataclass(frozen=True)
class Position:
    """Where an `Observer` is in the changes of its server, to resume from there.

    Attributes:
        history_id: The history the number belongs to: the server draws a new one when it starts and after a `restore`.
        seq: The number of the first change to receive.
    """

    history_id: str
    seq: int


@dataclass(frozen=True)
class Archive:
    """A database archive created by `save`.

    Attributes:
        name: The archive file name, as `restore()` takes it.
        date: When the archive was created.
    """

    name: str
    date: datetime.datetime


@dataclass(frozen=True)
class ReplicationInfo:
    """The replication state of a server.

    Attributes:
        role: Whether the server is a primary or a replica.
        next_seq: On a primary, the sequence number of its next write; on a replica, the next one it expects.
        history_id: The primary's history id; None on a replica.
        replicas: On a primary, the number of replicas streaming from it; None on a replica.
        connected: On a replica, whether it is linked to its primary; None on a primary.
        primary: On a replica, the primary's address; None on a primary.
    """

    role: ReplicationRole
    next_seq: int
    history_id: str | None = None
    replicas: int | None = None
    connected: bool | None = None
    primary: str | None = None


@dataclass(frozen=True)
class Info:
    """The database summary returned by `Client.info()`.

    Attributes:
        keys: Number of keys, counting expired ones until the next compaction drops them.
        disk_bytes: Size of every file of the database folder.
        cache_hit_ratio: Share of `get` and `get_by` without a cache miss since startup, and only `get`
            records misses; None before the first read.
        last_archive: The latest archive, or None.
        replication: The replication state, or None when replication is off.
        raw: The server's JSON reply, for fields this client does not expose yet.
    """

    keys: int
    disk_bytes: int
    cache_hit_ratio: float | None
    last_archive: Archive | None
    replication: ReplicationInfo | None
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class User:
    """A server user, as listed by `client.admin.users()`.

    Attributes:
        name: The user name.
        role: The user's role.
        key_prefix: The user only reaches the keys that start with it; None for every key.
    """

    name: str
    role: Role
    key_prefix: str | None = None


@dataclass(frozen=True)
class ClientInfo:
    """An open connection to the server, as listed by `client.admin.clients()`.

    Attributes:
        id: Its number, for `client.admin.clients_kill()`; never reused while the server runs.
        user: The authenticated user, or None before the login.
        ip: The client's address.
        port: The client's port.
        kind: What the connection is used for.
        age: Seconds since it was opened.
    """

    id: int
    user: str | None
    ip: str
    port: int
    kind: ClientKind
    age: int


@dataclass(frozen=True)
class SlowCommand:
    """A slow command, as listed by `client.admin.slowlog()`.

    Attributes:
        time: When it ended.
        user: Who sent it; `ZestLocalAdmin` for the server's console.
        ip: The client's address, or None for the server's console.
        command: The command, up to 500 characters, with its passwords masked.
        code: Its return code.
        ms: How long it ran, in milliseconds.
    """

    time: datetime.datetime
    user: str | None
    ip: str | None
    command: str
    code: int
    ms: float


@dataclass(frozen=True)
class ScriptList:
    """The loaded Lua scripts, as listed by `client.admin.scripts()`; each list is sorted by name.

    Attributes:
        scripts: Script names.
        functions: Functions registered for `call`.
        triggers: Registered triggers.
    """

    scripts: list[str]
    functions: list[str]
    triggers: list[str]


@dataclass(frozen=True)
class ReloadResult:
    """The outcome of `client.admin.script_reload()`.

    Attributes:
        loaded: Scripts loaded or reloaded.
        failed: Scripts that failed to load; the server logs why.
    """

    loaded: list[str]
    failed: list[str]


def parse_info(data: dict[str, Any]) -> Info:
    """Build an Info from the JSON reply of `info`."""
    archive = data.get("lastArchive")
    repl = data.get("replication")
    return Info(
        keys=int(data.get("keys", 0)),
        disk_bytes=int(data.get("diskBytes", 0)),
        cache_hit_ratio=data.get("cacheHitRatio"),
        last_archive=Archive(archive["name"], datetime.datetime.fromisoformat(archive["date"]))
        if archive
        else None,
        replication=ReplicationInfo(
            role=ReplicationRole(repl["role"]),
            next_seq=int(repl.get("nextSeq", 0)),
            history_id=repl.get("historyId"),
            replicas=repl.get("replicas"),
            connected=repl.get("connected"),
            primary=repl.get("primary"),
        )
        if repl
        else None,
        raw=data,
    )
