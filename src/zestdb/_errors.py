"""Exceptions raised by the client, one per server return code."""

import builtins
from typing import Any


class InsecureConnectionWarning(UserWarning):
    """The connection or a password travels without TLS, or the server certificate is not checked."""


class ZestError(Exception):
    """Base class of every error raised by zestdb.

    Attributes:
        code: The server return code, or None for an error raised by the client itself.
        message: The Lua error message for codes 600, 603 and 604; empty otherwise.
        response: The `response` field of the server reply.
        affected_rows: The `affectedRows` field of the server reply.
        command: The command that failed, or None.
        results: Set by `Pipeline.execute()`: one result or exception per queued command.
            None for a transaction that was not applied.
    """

    def __init__(
        self,
        message: str = "",
        *,
        code: int | None = None,
        response: Any = None,
        affected_rows: int = 0,
        command: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.response = response
        self.affected_rows = affected_rows
        self.command = command
        self.results: list[Any] | None = None  # set by Pipeline.execute()

    @property
    def retryable(self) -> bool:
        """True if retrying the same command later may succeed (rate limit or lost connection)."""
        return isinstance(self, (RateLimitedError, ConnectionError))

    def __str__(self) -> str:
        parts = [f"code {self.code}"] if self.code is not None else []
        if self.message:
            parts.append(self.message)
        if self.command:
            parts.append(f"command: {_shorten(self.command)}")
        return ", ".join(parts) or type(self).__name__


def _shorten(command: str, limit: int = 80) -> str:
    return command if len(command) <= limit else command[: limit - 3] + "..."


class ConnectionError(ZestError, builtins.ConnectionError):
    """The connection could not be opened, or was lost."""


class TLSError(ConnectionError):
    """The TLS handshake failed or the server certificate was refused."""


class TimeoutError(ConnectionError, builtins.TimeoutError):
    """The server did not answer in time."""


class ProtocolError(ZestError):
    """The server sent a reply the client cannot read."""


# Families, by hundreds of the return code
class RequestError(ZestError):
    """1xx: malformed command or request."""


class DataError(ZestError):
    """2xx: key or value."""


class AccessError(ZestError):
    """3xx: authentication and permissions."""


class ConfigError(ZestError):
    """4xx: configuration."""


class ServerError(ZestError):
    """5xx: server-side failure."""


class ScriptingError(ZestError):
    """6xx: scripts."""


class NoCommandError(RequestError):
    """100: the command is empty or only whitespace."""


class UnknownCommandError(RequestError):
    """101: the command, or its sub-command, does not exist."""


class MissingKeyError(RequestError):
    """102: the command needs a key."""


class MissingValueError(RequestError):
    """103: the command needs a value, or `script load` needs the code."""


class MissingPatternError(RequestError):
    """104: a mode was given without a pattern."""


class MissingArgumentsError(RequestError):
    """105: not enough arguments."""


class InvalidModeError(RequestError):
    """106: `delby` with an invalid mode, or a regex that is invalid, too complex or uses back-references.

    Also `observe` when what it should report is not `set` or `del`.
    """


class InvalidRegexError(RequestError):
    """107: invalid mode, or a regex that is invalid, too complex, too slow or uses back-references."""


class InvalidLimitError(RequestError):
    """108: `lim` is not followed by a whole number, or an option of `keys`, `getby`, `take` or `jfind` is unknown."""


class InvalidTtlError(RequestError):
    """109: the TTL is not a positive integer."""


class MalformedBatchError(RequestError):
    """110: a command length in the request frame does not match its content."""


class PayloadTooLargeError(RequestError):
    """111: the request exceeds 64 MiB (1 MiB before authentication), or its reply would.

    The client raises it before sending a request that is too large; the server would close the connection.
    For a reply, read `keys()`, `get_by()` and `jfind()` page by page. In a pipeline, the commands that follow 64 MiB
    of replies are not run, and get it too.
    """


class InvalidIncrementError(RequestError):
    """112: the `incr` / `decr` / `jincr` increment is not an integer."""


class InvalidValueFormatError(RequestError):
    """113: a value is not between double quotes, something follows it, or the command has too many words."""


class InvalidPointerError(RequestError):
    """114: `jget`, `jset`, `jdel` or `jincr` with an invalid JSON Pointer, or `jdel` on the whole document."""


class KeyNotFoundError(DataError):
    """200: the key does not exist, was deleted or has expired."""


class InvalidKeyError(DataError):
    """201: the key is longer than `MaxKeySize`."""


class ValueTooLargeError(DataError):
    """202: the value is longer than `MaxValueSize`."""


class EmptyValueError(DataError):
    """203: `user add` or `user passwd` with an empty password. A server that does not have `take` also refuses an empty value."""


class JsonOnlyError(DataError):
    """204: `jsonOnly` is enabled, or the command is `jset` or `jfind`, and the value is not valid JSON."""


class NotAnIntegerError(DataError):
    """205: `incr` / `decr` / `jincr` on a value, or a field, that is not a 64-bit integer; it is left unchanged."""


class IntegerOverflowError(DataError):
    """206: `incr` / `decr` / `jincr` would leave the 64-bit integer range; the value is left unchanged."""


class KeyExistsError(DataError):
    """207: `setnx` or `check` on an existing key. `setnx()` and `check()` return False instead; seen via `execute_command`."""


class ValueMismatchError(DataError):
    """208: `cas`, `delif` or `check` found another value. `cas()`, `delete_if()` and `check()` return False instead; seen via `execute_command`."""


class ArchiveNotFoundError(DataError):
    """209: `restore`: no such archive in `ArchiveStoragePath`."""


class InvalidArchiveError(DataError):
    """210: `restore`: the archive is unreadable or unsafe; the database is left unchanged."""


class TransactionConflictError(DataError):
    """211: a `check`, `setnx`, `cas` or `delete_if` of a transaction failed, and nothing was applied. Read the values again and retry."""

    @property
    def index(self) -> int:
        """The position of the command that failed in the transaction, from 0."""
        return int(self.response["index"])


class NotJsonError(DataError):
    """212: `jget`, `jset`, `jdel` or `jincr` on a value that is not JSON."""


class PathNotFoundError(DataError):
    """213: the pointer leads nowhere. `jget()` returns its default instead, `jset()` and `jdel()` False; `jincr()` raises it."""


class HistoryLostError(DataError):
    """214: `observe()` cannot resume, the server no longer has every change since that position: observe without `resume`, then read the keys again."""


class IndexNotFoundError(DataError):
    """215: `jfind` with a prefix and a pointer that the server's `JsonIndexes` does not have."""


class AuthenticationError(AccessError):
    """300: wrong user or password, or the user is locked out for 60 s after 5 failures from this address."""


class PermissionDeniedError(AccessError):
    """301: the user's role does not allow this command, or the key is outside the user's `keyPrefix`."""


class SessionRevokedError(AccessError):
    """302: the user was deleted or its password changed; the connection is closed."""


class ReadOnlyError(AccessError):
    """303: `readOnly` is enabled and the command writes."""


class RateLimitedError(AccessError):
    """304: the user's rate or bandwidth limit is exceeded; the command was not run. Retry later."""


class UserExistsError(AccessError):
    """305: `user add`: a user of that name already exists."""


class UserNotFoundError(AccessError):
    """306: no user of that name."""


class InvalidUserNameError(AccessError):
    """307: the user name is empty, too long, or holds a `.`, whitespace, a quote, a backslash or a non-ASCII character."""


class InvalidRoleError(AccessError):
    """308: the role is not `read`, `write`, `admin` or `replica`, or one of the last two for a user with a key prefix."""


class LastAdminError(AccessError):
    """309: the change would leave no admin."""


class ReplicaNotAllowedError(AccessError):
    """310: `replicate`: the replica's address is not in `allowedReplicas`."""


class NotPrimaryError(AccessError):
    """311: `replicate`: this instance is itself a replica."""


class ReplicaReadOnlyError(AccessError):
    """312: a write, `call` or `restore` sent to a replica."""


class ClientNotFoundError(AccessError):
    """313: `clients kill`: no open connection has this id. `clients_kill()` returns False instead."""


class UnknownConfigParamError(ConfigError):
    """400: unknown `scfg` parameter."""


class InvalidConfigValueError(ConfigError):
    """401: the `scfg` value is invalid or out of range."""


class ConfigNotReloadableError(ConfigError):
    """402: the setting cannot change at runtime: edit `config.yaml` and restart."""


class ReloadFailedError(ConfigError):
    """403: `config.yaml` could not be read; the current configuration is kept."""


class InternalError(ServerError):
    """500: the command raised an unexpected exception on the server."""


class ReadFailedError(ServerError):
    """501: the value could not be read, failed its checksum, or could not be decompressed."""


class WriteFailedError(ServerError):
    """502: the value, a script file or `config.yaml` could not be written."""


class WalWriteFailedError(ServerError):
    """503: the write was applied but could not be logged in the WAL."""


class ArchiveFailedError(ServerError):
    """504: `save` could not create the archive, or an archive or restore is in progress."""


class RestoreFailedError(ServerError):
    """505: `restore` failed; the database keeps its previous data."""


class ScriptError(ScriptingError):
    """600: a script failed to load or raised an error; `message` holds the Lua error."""


class ScriptNotFoundError(ScriptingError):
    """601: no script of that name."""


class FunctionNotFoundError(ScriptingError):
    """602: `call`: no registered function of that name."""


class TriggerRejectedError(ScriptingError):
    """603: a `before` trigger rejected the write; `message` holds the Lua error."""


class ScriptLimitExceededError(ScriptingError):
    """604: a script exceeded its instruction, memory or nesting limit; see `message`."""


_BY_CODE: dict[int, type[ZestError]] = {
    100: NoCommandError,
    101: UnknownCommandError,
    102: MissingKeyError,
    103: MissingValueError,
    104: MissingPatternError,
    105: MissingArgumentsError,
    106: InvalidModeError,
    107: InvalidRegexError,
    108: InvalidLimitError,
    109: InvalidTtlError,
    110: MalformedBatchError,
    111: PayloadTooLargeError,
    112: InvalidIncrementError,
    113: InvalidValueFormatError,
    114: InvalidPointerError,
    200: KeyNotFoundError,
    201: InvalidKeyError,
    202: ValueTooLargeError,
    203: EmptyValueError,
    204: JsonOnlyError,
    205: NotAnIntegerError,
    206: IntegerOverflowError,
    207: KeyExistsError,
    208: ValueMismatchError,
    209: ArchiveNotFoundError,
    210: InvalidArchiveError,
    211: TransactionConflictError,
    212: NotJsonError,
    213: PathNotFoundError,
    214: HistoryLostError,
    215: IndexNotFoundError,
    300: AuthenticationError,
    301: PermissionDeniedError,
    302: SessionRevokedError,
    303: ReadOnlyError,
    304: RateLimitedError,
    305: UserExistsError,
    306: UserNotFoundError,
    307: InvalidUserNameError,
    308: InvalidRoleError,
    309: LastAdminError,
    310: ReplicaNotAllowedError,
    311: NotPrimaryError,
    312: ReplicaReadOnlyError,
    313: ClientNotFoundError,
    400: UnknownConfigParamError,
    401: InvalidConfigValueError,
    402: ConfigNotReloadableError,
    403: ReloadFailedError,
    500: InternalError,
    501: ReadFailedError,
    502: WriteFailedError,
    503: WalWriteFailedError,
    504: ArchiveFailedError,
    505: RestoreFailedError,
    600: ScriptError,
    601: ScriptNotFoundError,
    602: FunctionNotFoundError,
    603: TriggerRejectedError,
    604: ScriptLimitExceededError,
}

_BY_FAMILY: dict[int, type[ZestError]] = {
    1: RequestError,
    2: DataError,
    3: AccessError,
    4: ConfigError,
    5: ServerError,
    6: ScriptingError,
}

# Codes whose `response` holds the Lua error message
_MESSAGE_CODES = {600, 603, 604}


def error_for_code(code: int) -> type[ZestError]:
    """Return the exception class for a return code; an unknown code maps to its family, else ZestError."""
    return _BY_CODE.get(code) or _BY_FAMILY.get(code // 100, ZestError)
