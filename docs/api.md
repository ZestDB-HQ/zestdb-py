# API reference

Everything below is importable from the `zestdb` package. This page is generated from the docstrings of the source code; see the [guide](guide.md) for a walkthrough.

- [Connecting](#connecting)
- [Client](#client)
- [Admin](#admin)
- [Pipeline](#pipeline)
- [Transaction](#transaction)
- [Observer](#observer)
- [Module functions](#module-functions)
- [Enums](#enums)
- [Result objects](#result-objects)
- [Exceptions](#exceptions)
- [Constants and type aliases](#constants-and-type-aliases)

## Connecting

### `zestdb.connect()`

```python
zestdb.connect(host: str = 'localhost', *, port: int = 7321, username: str, password: str, tls: bool = False, cert: str | os.PathLike[str] | None = None, timeout: float | None = 5.0, connect_timeout: float | None = 5.0, retry_on_disconnect: bool = True) -> Client
```

Open a connection, run the TLS handshake if asked, authenticate, and return the Client.

**Args**

- `host`: Host name, IPv4 or IPv6 address. Every address it resolves to is tried in turn.
- `port`: The server's `DBPort`.
- `username`: 1 to 64 characters, without `.`, whitespace, quote or backslash.
- `password`: Never sent as is: the client sends sha256(username + password).
- `tls`: Encrypt the connection (server started with `useSSL: true`). Without it, the authentication token travels in clear and InsecureConnectionWarning is emitted.
- `cert`: PEM file of the CA (or self-signed certificate) that checks the server, host name included. With `tls` and no `cert`, the certificate is not checked and InsecureConnectionWarning is emitted. Ignored without `tls`.
- `timeout`: Seconds to wait for each reply; None waits forever.
- `connect_timeout`: Seconds for the TCP connection, the TLS handshake and authentication.
- `retry_on_disconnect`: Reconnect when the server closed an idle connection. A request is only sent again if it never left; it is never replayed after being sent.

**Raises**

- `ConnectionError`: The host cannot be resolved or reached, or the connection closed.
- `TimeoutError`: The server did not answer in time.
- `TLSError`: The TLS handshake failed or the certificate was refused.
- `AuthenticationError`: Wrong credentials, or the user is locked out from this address for 60 s.
- `ValueError`: Invalid username or port.

## Client

An authenticated connection to a ZestDB server. Create it with `zestdb.connect()`.

Each command runs at once; a non-zero return code raises the matching ZestError subclass.
One TCP connection guarded by a lock: a client can be shared between threads.
Use it as a context manager to close the connection on exit.

### Properties and connection methods

#### `client.admin`

*Property* → `Admin`

The admin commands, run on this client's connection.

#### `client.host`

*Property* → `str`

The host name or address given to `connect()`.

#### `client.port`

*Property* → `int`

The server port.

#### `client.username`

*Property* → `str`

The authenticated user.

#### `client.tls`

*Property* → `bool`

True if the connection uses TLS.

#### `client.address`

*Property* → `tuple[str, int]`

The IP address and port actually used after DNS resolution.

#### `client.closed`

*Property* → `bool`

True once `close()` was called.

#### `client.pipeline()`

```python
client.pipeline(*, raise_on_error: bool = True) -> Pipeline
```

Return a new Pipeline that sends its commands in one frame through this client.

**Args**

- `raise_on_error`: If True, `execute()` raises the first error; otherwise errors are returned in the result list.

#### `client.transaction()`

```python
client.transaction() -> Transaction
```

Return a new [Transaction](#transaction), whose writes are applied together or not at all.

#### `client.observe()`

```python
client.observe(match: Match | str, pattern: str, *, on: EventType | str | Iterable[EventType | str] | None = None, resume: Position | None = None, raw: bool = False) -> Observer
```

Follow the changes of the keys matching `pattern`, as they happen.

Opens a connection of its own, with this client's credentials: the client stays usable, and
closing it does not close the observer. Every change made after this method returns is received.

**Args**

- `match`: How `pattern` selects keys.
- `pattern`: The pattern, without whitespace.
- `on`: What to receive, one or several of `"set"`, `"del"` and `"expire"`; None for the writes and the deletions.
- `resume`: The [`position`](#observerposition) of an earlier observer, to also receive the changes made since. The last one it gave comes again.
- `raw`: Give the stored text exactly, without JSON decoding.

**Raises**

- `InvalidRegexError`: The server refused the regex, or does not know this `match`.
- `HistoryLostError`: The server no longer has every change since `resume`: observe without it, then read the keys again.
- `InvalidModeError`: `on` is empty, or the server is too old for `"expire"`, several events or `resume`.
- `UnknownCommandError`: The server is too old for `observe`.

#### `client.execute_command()`

```python
client.execute_command(command: str) -> Reply
```

Send a raw command, written as the server reads it, and return its reply.

A non-zero return code does not raise; a lost connection still raises ConnectionError.
Use it for commands this client does not cover yet, but never for `observe`: the connection
would turn into a stream of events. Use `observe()`.

#### `client.close()`

```python
client.close() -> None
```

Close the connection. Calling it again does nothing; the client cannot be reused.

### Commands

#### `client.get()`

```python
client.get(key: str, default: Value = None, *, raw: bool = False) -> Value
```

Return the value of `key`.

Stored text that is valid JSON comes back decoded (`"42"` gives 42, an object gives a dict);
any other text comes back as a str, and a value that is not UTF-8 as bytes.

**Args**

- `key`: The key.
- `default`: Returned when the key does not exist or has expired. A stored `null` also gives None.
- `raw`: Return the stored text exactly, without JSON decoding.

#### `client.exists()`

```python
client.exists(key: str) -> bool
```

Return True if `key` exists and has not expired.

#### `client.check()`

```python
client.check(key: str, expected: str | bytes | None) -> bool
```

Return True if the value of `key` equals `expected`. Changes nothing.

**Args**

- `key`: The key.
- `expected`: The stored text, compared byte for byte, or None to check that the key does not exist.

**Raises**

- `TypeError`: `expected` is not a str, bytes or None.

#### `client.ttl()`

```python
client.ttl(key: str) -> int
```

Return the seconds left before `key` expires, rounded up.

Returns TTL_PERSISTENT (-1) for a key without a TTL and TTL_MISSING (-2) for a missing key.

#### `client.count()`

```python
client.count(match: Match | str | None = None, pattern: str | None = None) -> int
```

Return the number of live keys, or of the keys matching `pattern`. Values are not read.

**Args**

- `match`: How `pattern` selects keys. Give both `match` and `pattern`, or neither.
- `pattern`: The pattern, without whitespace.

#### `client.keys()`

```python
client.keys(match: Match | str | None = None, pattern: str | None = None, *, limit: int | None = None, after: str | None = None, between: tuple[str, str] | None = None, reverse: bool = False) -> list[str]
```

Return the live keys, sorted, or the keys matching `pattern`. Values are not read.

**Args**

- `match`: How `pattern` selects keys. Give both `match` and `pattern`, or neither.
- `pattern`: The pattern, without whitespace.
- `limit`: Return only the `limit` smallest keys.
- `after`: Return only the keys that sort after this one, or before it with `reverse`: the last key of the previous page.
- `between`: Return only the keys from the first one to the second one, both included.
- `reverse`: Return the last keys first; with `limit`, the `limit` largest ones.

**Raises**

- `PayloadTooLargeError`: The reply would exceed 64 MiB: read it [page by page](guide.md#reading-page-by-page), with `limit` and `after`.

#### `client.get_by()`

```python
client.get_by(match: Match | str | None = None, pattern: str | None = None, *, limit: int | None = None, after: str | None = None, between: tuple[str, str] | None = None, reverse: bool = False) -> dict[str, Value]
```

Return the entries whose key matches `pattern`, values decoded like `get()`.

**Args**

- `match`: How `pattern` selects keys. Without `match` and `pattern`, give one of the other options.
- `pattern`: The pattern, without whitespace.
- `limit`: Return only the entries of the `limit` smallest keys, sorted.
- `after`: Return only the keys that sort after this one, or before it with `reverse`: the last key of the previous page.
- `between`: Return only the keys from the first one to the second one, both included.
- `reverse`: Return the last keys first; with `limit`, the `limit` largest ones.

**Raises**

- `PayloadTooLargeError`: The reply would exceed 64 MiB: read it [page by page](guide.md#reading-page-by-page), with `limit` and `after`.

#### `client.jget()`

```python
client.jget(key: str, pointer: str, default: Value = None, *, raw: bool = False) -> Value
```

Return a part of the JSON value of `key`, without receiving the rest.

**Args**

- `key`: The key.
- `pointer`: A JSON Pointer, such as `/address/city` or `/tags/0`; `""` is the whole document.
- `default`: Returned when the key or that part does not exist. A JSON `null` also gives None.
- `raw`: Return the JSON text exactly, without decoding (a string keeps its quotes).

**Raises**

- `InvalidPointerError`: `pointer` does not start with `/`, or has a `~` not followed by `0` or `1`.
- `NotJsonError`: The value of `key` is not JSON.

#### `client.jfind()`

```python
client.jfind(prefix: str, pointer: str, value: Value, *, limit: int | None = None, after: str | None = None, between: tuple[str, str] | None = None, reverse: bool = False) -> dict[str, Value]
```

Return the entries whose JSON holds `value` at `pointer`, sorted by key, without reading the others.

The server needs an index: an entry of its [`JsonIndexes`](https://github.com/ZestDB-HQ/ZestDB/blob/main/docs/configuration.md#json-indexes) with this `prefix` and this `pointer`.

**Args**

- `prefix`: The prefix of the index: only the keys that start with it are found.
- `pointer`: The JSON Pointer of the index, such as `/address/city`.
- `value`: A str, a number, a bool or None. Like in `jset()`, `"42"` is a text; 1 and 1.0 are different numbers.
- `limit`: Return only the entries of the `limit` smallest keys.
- `after`: Return only the keys that sort after this one, or before it with `reverse`.
- `between`: Return only the keys from the first one to the second one, both included.
- `reverse`: Return the last keys first.

**Raises**

- `IndexNotFoundError`: The server has no such index.
- `PayloadTooLargeError`: The reply would exceed 64 MiB: read it [page by page](guide.md#reading-page-by-page), with `limit` and `after`.

#### `client.info()`

```python
client.info() -> Info
```

Return the database summary. Allowed to the read role.

#### `client.help()`

```python
client.help() -> str
```

Return the server's help text.

#### `client.set()`

```python
client.set(key: str, value: Value, *, ttl: Duration | None = None, expire_at: Timestamp | None = None) -> None
```

Store `value` under `key`, replacing any previous value and TTL.

A str is stored as is, and bytes too; any other value as JSON.

**Args**

- `key`: The key.
- `value`: The value.
- `ttl`: Expire the key after this duration (`setex`).
- `expire_at`: Expire the key at this date (`setexat`).

**Raises**

- `ValueError`: Both `ttl` and `expire_at` are given.

#### `client.setnx()`

```python
client.setnx(key: str, value: Value, *, ttl: Duration | None = None) -> bool
```

Store `value` under `key` only if the key does not exist; an expired key counts as absent.

**Args**

- `key`: The key.
- `value`: The value, converted like in `set()`.
- `ttl`: Expire the key after this duration, set along with the value.

**Returns**

True if the key was created, False if it already existed.

#### `client.cas()`

```python
client.cas(key: str, expected: str | bytes, new: Value) -> bool
```

Replace the value of `key` with `new` only if it currently equals `expected`.

The TTL is kept.

**Args**

- `key`: The key.
- `expected`: The stored text, compared byte for byte.
- `new`: The new value, converted like in `set()`.

**Returns**

True if the value was replaced, False if it differed.

**Raises**

- `TypeError`: `expected` is neither a str nor bytes.

#### `client.incr()`

```python
client.incr(key: str, amount: int = 1) -> int
```

Atomically add `amount` to the integer stored at `key` and return the result.

A missing key counts as 0; the TTL is kept.

**Raises**

- `NotAnIntegerError`: The stored value is not a 64-bit integer.
- `IntegerOverflowError`: The result would leave the 64-bit integer range.

#### `client.decr()`

```python
client.decr(key: str, amount: int = 1) -> int
```

Atomically subtract `amount` from the integer stored at `key` and return the result.

A missing key counts as 0; the TTL is kept.

**Raises**

- `NotAnIntegerError`: The stored value is not a 64-bit integer.
- `IntegerOverflowError`: The result would leave the 64-bit integer range.

#### `client.delete()`

```python
client.delete(key: str) -> bool
```

Delete `key`. Return True if it existed.

#### `client.delete_if()`

```python
client.delete_if(key: str, expected: str | bytes) -> bool
```

Delete `key` only if its value currently equals `expected`.

**Args**

- `key`: The key.
- `expected`: The stored text, compared byte for byte.

**Returns**

True if the key was deleted, False if its value differed or it did not exist.

**Raises**

- `TypeError`: `expected` is neither a str nor bytes.

#### `client.getdel()`

```python
client.getdel(key: str, default: Value = None, *, raw: bool = False) -> Value
```

Delete `key` and return the value it had: only one client gets it.

**Args**

- `key`: The key.
- `default`: Returned when the key does not exist or has expired. A stored `null` also gives None.
- `raw`: Return the stored text exactly, without JSON decoding.

#### `client.getex()`

```python
client.getex(key: str, seconds: Duration, default: Value = None, *, raw: bool = False) -> Value
```

Return the value of `key` and make it expire after `seconds`: a session that lasts as long as it is used.

Needs the write role.

**Args**

- `key`: The key.
- `seconds`: The new TTL, which replaces the current one.
- `default`: Returned when the key does not exist or has expired. A stored `null` also gives None.
- `raw`: Return the stored text exactly, without JSON decoding.

#### `client.take()`

```python
client.take(match: Match | str | None = None, pattern: str | None = None, *, limit: int = 1, after: str | None = None, between: tuple[str, str] | None = None, reverse: bool = False) -> dict[str, Value]
```

Delete the first keys matching `pattern` and return their entries, sorted: two clients never get the same key.

An empty dict means that no key is left. The entries are lost if the reply never arrives.

**Args**

- `match`: How `pattern` selects keys. Without `match` and `pattern`, give one of the other options.
- `pattern`: The pattern, without whitespace.
- `limit`: Take up to `limit` keys, together.
- `after`: Take only the keys that sort after this one, or before it with `reverse`.
- `between`: Take only the keys from the first one to the second one, both included.
- `reverse`: Take the last keys, the last one first.

**Raises**

- `ReadFailedError`: A value is damaged on the server's disk: nothing was deleted, and `response` holds its key.
- `ScriptingError`: An `after` trigger failed: the keys are deleted, and `response` holds their entries.
- `PayloadTooLargeError`: The reply would exceed 64 MiB: nothing was deleted.

#### `client.getset()`

```python
client.getset(key: str, value: Value, default: Value = None, *, raw: bool = False) -> Value
```

Store `value` under `key` like `set()`, removing any TTL, and return the value it replaced.

**Args**

- `key`: The key.
- `value`: The new value, converted like in `set()`.
- `default`: Returned when the key did not exist, or held an empty value. A stored `null` also gives None.
- `raw`: Return the replaced text exactly, without JSON decoding.

#### `client.jset()`

```python
client.jset(key: str, pointer: str, value: Value) -> bool
```

Replace or add a part of the JSON value of `key`. The rest and the TTL are kept.

**Args**

- `key`: The key.
- `pointer`: A JSON Pointer; `/tags/-` appends to the array `tags`.
- `value`: The new part. Unlike in `set()`, a str is a JSON string too: `"42"` stays a text.

**Returns**

True if it was written, False if the key, or the parent of that part, does not exist.

**Raises**

- `InvalidPointerError`: `pointer` does not start with `/`, or has a `~` not followed by `0` or `1`.
- `NotJsonError`: The value of `key` is not JSON.

#### `client.jdel()`

```python
client.jdel(key: str, pointer: str) -> bool
```

Delete a part of the JSON value of `key`. The rest and the TTL are kept.

**Args**

- `key`: The key.
- `pointer`: A JSON Pointer, other than `""`: use `delete()` for the whole value.

**Returns**

True if it was deleted, False if the key or that part does not exist.

**Raises**

- `InvalidPointerError`: `pointer` is empty, does not start with `/`, or has a `~` not followed by `0` or `1`.
- `NotJsonError`: The value of `key` is not JSON.

#### `client.jincr()`

```python
client.jincr(key: str, pointer: str, amount: int = 1) -> int
```

Atomically add `amount` to an integer of the JSON value of `key` and return the result.

A missing field counts as 0. The rest and the TTL are kept.

**Args**

- `key`: The key.
- `pointer`: A JSON Pointer, such as `/visits`.
- `amount`: The increment, which may be negative.

**Raises**

- `KeyNotFoundError`: The key does not exist.
- `PathNotFoundError`: The parent of that field does not exist.
- `NotAnIntegerError`: The field is not a 64-bit integer.
- `IntegerOverflowError`: The result would leave the 64-bit integer range.
- `NotJsonError`: The value of `key` is not JSON.

#### `client.expire()`

```python
client.expire(key: str, seconds: Duration) -> bool
```

Make `key` expire after `seconds`. Return False if the key does not exist.

#### `client.expireat()`

```python
client.expireat(key: str, when: Timestamp) -> bool
```

Make `key` expire at `when`. Return False if the key does not exist.

#### `client.persist()`

```python
client.persist(key: str) -> bool
```

Remove the TTL of `key`. Return False if the key does not exist.

#### `client.set_by()`

```python
client.set_by(match: Match | str, pattern: str, value: Value, *, limit: int | None = None) -> int
```

Store `value` in every key matching `pattern` and return how many keys changed.

Each key keeps its TTL.

**Args**

- `match`: How `pattern` selects keys.
- `pattern`: The pattern, without whitespace.
- `value`: The value, converted like in `set()`.
- `limit`: Change only the `limit` smallest matching keys.

#### `client.delete_by()`

```python
client.delete_by(match: Match | str, pattern: str, *, limit: int | None = None) -> int
```

Delete every key matching `pattern` and return how many were deleted.

**Args**

- `match`: How `pattern` selects keys.
- `pattern`: The pattern, without whitespace.
- `limit`: Delete only the `limit` smallest matching keys.

#### `client.call()`

```python
client.call(function: str, *args: Value) -> Value
```

Run a Lua function registered by a script and return its result, decoded like `get()`.

Each argument is sent as a str; a non-str argument is converted to JSON first.
Needs the write role.

**Raises**

- `FunctionNotFoundError`: No registered function has this name.
- `ScriptError`: The function raised an error; `message` holds it.
- `TriggerRejectedError`: A trigger rejected a write of the function.
- `ScriptLimitExceededError`: The function exceeded its instruction, memory or nesting limit.

## Admin

The admin commands, reached as `client.admin`; they share the client's connection.

They need the admin role: a user without it gets PermissionDeniedError on the first call. If the server cannot write its `config.yaml`, the `user_*` commands change nothing and raise WriteFailedError.

#### `client.admin.user_add()`

```python
client.admin.user_add(name: str, password: str, role: Role | str = Role.WRITE, *, key_prefix: str | None = None) -> None
```

Create a user.

**Args**

- `name`: 1 to 64 printable ASCII characters, without `.`, space, quote or backslash.
- `password`: The password. It travels in the command: without TLS, this warns.
- `role`: The user's role.
- `key_prefix`: Limit the user to the keys that start with it, such as `app1:`; None for every key.

**Raises**

- `UserExistsError`: A user of that name already exists.
- `InvalidRoleError`: The role is unknown, or cannot have a `key_prefix` (`admin`, `replica`).

#### `client.admin.user_passwd()`

```python
client.admin.user_passwd(name: str, password: str) -> None
```

Change a user's password and close its open connections.

The password travels in the command: without TLS, this warns.

**Raises**

- `UserNotFoundError`: No user of that name.

#### `client.admin.user_role()`

```python
client.admin.user_role(name: str, role: Role | str) -> None
```

Change a user's role; its open connections get it from their next command.

**Raises**

- `UserNotFoundError`: No user of that name.
- `InvalidRoleError`: The role is unknown, or the user has a key prefix and it is `admin` or `replica`.
- `LastAdminError`: The change would leave no admin.

#### `client.admin.user_prefix()`

```python
client.admin.user_prefix(name: str, key_prefix: str | None) -> None
```

Limit a `read` or `write` user to some keys, and close its open connections.

**Args**

- `name`: The user.
- `key_prefix`: The user only reaches the keys that start with it, such as `app1:`; None for every key.

**Raises**

- `UserNotFoundError`: No user of that name.
- `InvalidRoleError`: The user is an `admin` or a `replica`.

#### `client.admin.user_del()`

```python
client.admin.user_del(name: str) -> None
```

Delete a user and close its open connections.

**Raises**

- `UserNotFoundError`: No user of that name.
- `LastAdminError`: The change would leave no admin.

#### `client.admin.users()`

```python
client.admin.users() -> list[User]
```

Return the users and their roles, sorted by name.

#### `client.admin.clients()`

```python
client.admin.clients() -> list[ClientInfo]
```

Return the open connections to the server, the oldest first.

#### `client.admin.clients_kill()`

```python
client.admin.clients_kill(id: int) -> bool
```

Close a connection at once, whatever it is doing. The client may connect again.

**Args**

- `id`: The `id` of a [`ClientInfo`](#zestdbclientinfo).

**Returns**

True if it was closed, False if no open connection has this id.

#### `client.admin.slowlog()`

```python
client.admin.slowlog() -> list[SlowCommand]
```

Return the latest commands slower than the server's `SlowLogThreshold`, the newest first.

#### `client.admin.slowlog_clear()`

```python
client.admin.slowlog_clear() -> int
```

Forget the slow commands. Return how many there were.

#### `client.admin.script_load()`

```python
client.admin.script_load(name: str, code: str) -> None
```

Save a Lua script as `<DbPath>/scripts/<name>.lua` and register what it defines.

A script of the same name is replaced; if the new one fails to load, the old one stays.

**Args**

- `name`: 1 to 64 letters, digits, `_` or `-`.
- `code`: The Lua source.

**Raises**

- `ScriptError`: The script could not be loaded; `message` says why.

#### `client.admin.script_reload()`

```python
client.admin.script_reload(name: str | None = None) -> ReloadResult
```

Reload `<DbPath>/scripts/<name>.lua` after editing it on disk, or the whole folder.

**Args**

- `name`: The script to reload; None reloads every script of the folder.

**Raises**

- `ScriptNotFoundError`: The script file does not exist.
- `ScriptError`: The script could not be loaded.

#### `client.admin.script_del()`

```python
client.admin.script_del(name: str) -> None
```

Delete a script with its functions and triggers.

**Raises**

- `ScriptNotFoundError`: No script of that name.

#### `client.admin.scripts()`

```python
client.admin.scripts() -> ScriptList
```

Return the loaded scripts, functions and triggers.

#### `client.admin.get_config()`

```python
client.admin.get_config() -> dict[str, Any]
```

Return the active configuration, as the server sends it.

#### `client.admin.set_config()`

```python
client.admin.set_config(param: ConfigParam | str, value: str | float | bool) -> None
```

Change a configuration parameter at once; the server also writes it to `config.yaml`.

**Args**

- `param`: The parameter, named as the server names it.
- `value`: A bool is sent as `true` / `false`, anything else with `str()`; no whitespace.

**Raises**

- `UnknownConfigParamError`: The parameter does not exist.
- `InvalidConfigValueError`: The value is invalid or out of range.
- `ConfigNotReloadableError`: The parameter only changes in `config.yaml`, after a restart.
- `WriteFailedError`: `config.yaml` could not be written: the change only lasts until the next restart.

#### `client.admin.reload()`

```python
client.admin.reload() -> None
```

Reload the configuration from `config.yaml`.

**Raises**

- `ReloadFailedError`: The file could not be read; the current configuration is kept.
- `ConfigNotReloadableError`: It changes a setting that needs a restart; the current configuration is kept.

#### `client.admin.flush()`

```python
client.admin.flush() -> None
```

Force in-memory data to disk and clear the WAL.

#### `client.admin.save()`

```python
client.admin.save() -> None
```

Create a zip archive of the database.

The server does not return its name: use `list_saves()[-1]` or `info().last_archive`.

**Raises**

- `ArchiveFailedError`: The archive could not be created, or another one is in progress.

#### `client.admin.list_saves()`

```python
client.admin.list_saves() -> list[str]
```

Return the archive file names, oldest first.

#### `client.admin.restore()`

```python
client.admin.restore(archive: str) -> None
```

Replace the whole database with an archive. Everything written since it is lost.

**Args**

- `archive`: A file name from `list_saves()`, not a path.

**Raises**

- `ArchiveNotFoundError`: No such archive.
- `InvalidArchiveError`: The archive is unreadable; the database is left unchanged.
- `RestoreFailedError`: The restore failed; the database keeps its data.
- `ReplicaReadOnlyError`: The server is a replica.

## Pipeline

Commands queued and sent in one frame: one round trip and one WAL write on the server.

Create it with `client.pipeline()`. Every command method of Client (and of `pipeline.admin`)
checks its arguments, queues the command and returns the pipeline, so calls chain.
`execute()` sends the queue. It is not a transaction: each command succeeds or fails alone.
Used as a context manager, a queue left unexecuted is discarded.

**Attributes**

- `admin`: The admin commands, queued in this pipeline.
- `raise_on_error`: If True, `execute()` raises the first error; otherwise errors are returned in the result list.

Every command method of [Client](#commands) and [Admin](#admin) is also available on a pipeline (admin ones as `pipeline.admin.*`): it queues the command and returns the pipeline.

#### `pipeline.execute()`

```python
pipeline.execute() -> list[Any]
```

Send the queue in one frame and return one result per command, in order.

Each result is converted as the matching Client method converts it. The queue is
emptied, even when an exception is raised.

**Raises**

- `ZestError`: With `raise_on_error`, the first failed command's error; its `results` attribute holds every result, failed commands as exceptions.
- `PayloadTooLargeError`: The frame would exceed 64 MiB; nothing is sent. It is also the error of the commands that follow 64 MiB of replies: the server does not run them.
- `ConnectionError`: The connection failed; the commands are not replayed.

#### `pipeline.reset()`

```python
pipeline.reset() -> None
```

Empty the queue without sending anything.

#### `zestdb.PipelineAdmin`

The admin commands of a pipeline, reached as `pipeline.admin`.

Each method queues its command in the pipeline and returns the pipeline, like Pipeline's own methods.

## Transaction

Writes applied together, or not at all. Create it with `client.transaction()`.

Each method checks its arguments, queues the command and returns the transaction, so calls chain.
Nothing is sent, and nothing is locked on the server, before `execute()`.
Used as a context manager, a queue left unexecuted is discarded.

| Method | Effect |
| --- | --- |
| `transaction.check(key: str, expected: str \| bytes \| None)` | Apply the transaction only if the stored text of `key` equals `expected`, or, with None, if the key does not exist. |
| `transaction.set(key, value, *, ttl=None, expire_at=None)` | Queue a [`set()`](#clientset). |
| `transaction.getset(key, value, default=None, *, raw=False)` | Queue a [`getset()`](#clientgetset). |
| `transaction.delete(key)` | Queue a [`delete()`](#clientdelete). A missing key does not stop the transaction. |
| `transaction.getdel(key, default=None, *, raw=False)` | Queue a [`getdel()`](#clientgetdel). A missing key does not stop the transaction. |
| `transaction.setnx(key, value, *, ttl=None)` | Queue a [`setnx()`](#clientsetnx). An existing key stops the transaction. |
| `transaction.cas(key, expected, new)` | Queue a [`cas()`](#clientcas). Another value stops the transaction. |
| `transaction.delete_if(key, expected)` | Queue a [`delete_if()`](#clientdelete_if). A missing key or another value stops the transaction. |
| `transaction.incr(key, amount=1)` | Queue an [`incr()`](#clientincr). |
| `transaction.decr(key, amount=1)` | Queue a [`decr()`](#clientdecr). |
| `transaction.jset(key, pointer, value)` | Queue a [`jset()`](#clientjset). A missing key or parent stops the transaction. |
| `transaction.jdel(key, pointer)` | Queue a [`jdel()`](#clientjdel). A missing key or part stops the transaction. |
| `transaction.jincr(key, pointer, amount=1)` | Queue a [`jincr()`](#clientjincr). A missing key or parent stops the transaction. |
| `transaction.getex(key, seconds, default=None, *, raw=False)` | Queue a [`getex()`](#clientgetex). A missing key does not stop the transaction. |
| `transaction.expire(key, seconds)` | Queue an [`expire()`](#clientexpire). A missing key does not stop the transaction. |
| `transaction.expireat(key, when)` | Queue an [`expireat()`](#clientexpireat). A missing key does not stop the transaction. |
| `transaction.persist(key)` | Queue a [`persist()`](#clientpersist). A missing key does not stop the transaction. |
| `transaction.reset()` | Empty the queue without sending anything. |

`len(transaction)` is the number of queued commands.

#### `transaction.execute()`

```python
transaction.execute() -> list[Any]
```

Send the transaction and return one result per command, in order, once it is applied.

Each result is converted as the matching Client method converts it. The queue is
emptied, even when an exception is raised. If an `after` trigger of the server fails, its
error is in the list, as an exception: the transaction stays applied.

**Raises**

- `TransactionConflictError`: A `check`, `setnx`, `cas` or `delete_if` failed, and nothing was applied: read the values again and retry. Its `index` attribute is the position of that command, from 0.
- `WalWriteFailedError`: The transaction was applied but may be lost if the server crashes.
- `ZestError`: The server refused a command, the error's `command`, and nothing was applied.
- `ConnectionError`: The connection failed: the transaction was applied entirely, or not at all.

## Observer

The changes of some keys, on a connection of its own. Create it with `client.observe()`.

Iterating waits for the next change and gives an [`Event`](#zestdbevent). Use it as a context manager to close
the connection on exit, and read it from one thread only.

A lost connection raises ConnectionError (TimeoutError if the server went silent) and ends the
observer. It never reconnects by itself: observe again with `resume=observer.position` to get the
changes made meanwhile or, if the server no longer has them, observe then read the keys again. The server also closes the connection after a
`restore`, when the user is deleted or changes password, and when the events are read too slowly.

#### `observer.position`

```python
observer.position: Position | None
```

Where to `resume` from after a lost connection: the last change given by the iteration.

It stays readable once the observer is closed. None if the server is too old to resume.

#### `observer.observe()`

```python
observer.observe(match: Match | str, pattern: str, *, on: EventType | str | Iterable[EventType | str] | None = None, resume: Position | None = None) -> None
```

Also follow the keys matching `pattern`, on the same connection (64 patterns at most).

A change that several patterns select is received once. The arguments and the exceptions are those of [`client.observe()`](#clientobserve). A refusal by the server leaves the observer as it was. To resume an observer of several patterns, give its `position` to each of them.

**Raises**

- `PayloadTooLargeError`: The observer already has 64 patterns.
- `ConnectionError`: The observer is closed, or the server is too old and closed the connection.

#### `observer.close()`

```python
observer.close() -> None
```

Close the connection. From another thread, it ends the iteration in progress.

## Module functions

### `zestdb.quote()`

```python
zestdb.quote(value: str) -> str
```

Put a value between double quotes, escaping `\` and `"` the way the server reads them.

### `zestdb.token()`

```python
zestdb.token(username: str, password: str) -> str
```

The sha256(username + password) token sent to authenticate.

### `zestdb.error_for_code()`

```python
zestdb.error_for_code(code: int) -> type[ZestError]
```

Return the exception class for a return code; an unknown code maps to its family, else ZestError.

### `zestdb.replication_lag()`

```python
zestdb.replication_lag(primary: Client, replica: Client) -> int
```

Writes the replica still has to apply: the primary's next_seq minus the replica's.

## Enums

Every enum is a `StrEnum` (`ReturnCode` is an `IntEnum`), so an equal str or int is accepted anywhere.

### `zestdb.Match`

How a pattern selects keys in `count`, `keys`, `get_by`, `take`, `set_by`, `delete_by` and `observe`.

| Member | Value | Meaning |
| --- | --- | --- |
| `EXACT` | `"eq"` | The key equals the pattern. |
| `PREFIX` | `"sw"` | The key starts with the pattern. |
| `SUFFIX` | `"ew"` | The key ends with the pattern. |
| `CONTAINS` | `"ct"` | The key contains the pattern. |
| `REGEX` | `"re"` | The whole key matches an ECMAScript regex, without back-references. |

### `zestdb.EventType`

What happened to a key, in an `Event`.

| Member | Value | Meaning |
| --- | --- | --- |
| `SET` | `"set"` | A value was written, by any command: `set`, `setnx`, `cas`, `getset`, `jset`, `jdel`, `jincr`, `incr`, `set_by`, a transaction, a script... |
| `DELETE` | `"del"` | The key was deleted, by `delete`, `delete_if`, `getdel`, `take`, `delete_by` or a transaction. |
| `EXPIRE` | `"expire"` | The key reached the end of its TTL. Only received when `on` asks for it. |

### `zestdb.Role`

A user's role: what commands it may run.

| Member | Value | Meaning |
| --- | --- | --- |
| `READ` | `"read"` | Read commands and `info`. |
| `WRITE` | `"write"` | Read and write commands, and `call`. |
| `ADMIN` | `"admin"` | Every command, including those of `client.admin`. |
| `REPLICA` | `"replica"` | Only the replication handshake, for a replica server. |

### `zestdb.ClientKind`

What a connection is used for, in `ClientInfo.kind`.

| Member | Value | Meaning |
| --- | --- | --- |
| `CLIENT` | `"client"` | An ordinary connection. |
| `OBSERVER` | `"observer"` | The link of an `observe`. |
| `REPLICA` | `"replica"` | The link of a replica server. |

### `zestdb.ReplicationRole`

The replication role of a server, in `Info.replication`.

| Member | Value | Meaning |
| --- | --- | --- |
| `PRIMARY` | `"primary"` |  |
| `REPLICA` | `"replica"` |  |

### `zestdb.ConfigParam`

Parameters `client.admin.set_config()` can change at runtime; values are the server's names.

| Member | Value | Meaning |
| --- | --- | --- |
| `SEG_SIZE` | `"SegSize"` |  |
| `MAX_KEY_SIZE` | `"MaxKeySize"` |  |
| `MAX_VALUE_SIZE` | `"MaxValueSize"` |  |
| `CACHE_SIZE` | `"CacheSize"` |  |
| `COMPACTING_INTERVAL` | `"CompactingInterval"` |  |
| `FLUSH_INTERVAL` | `"FlushInterval"` |  |
| `NETWORK_VALIDATION` | `"NetworkValidationStr"` |  |
| `IS_DEBUG` | `"isDebug"` |  |
| `JSON_ONLY` | `"jsonOnly"` |  |
| `READ_ONLY` | `"readOnly"` |  |
| `ARCHIVE_CREATION_DELAY` | `"ArchiveCreationDelay"` |  |
| `AUTO_ARCHIVE_SAVING` | `"AutoArchiveSaving"` |  |

`set_config()` also takes `"CacheMemory"` and `"IndexMemory"`, in bytes, which this enum does not have.

### `zestdb.ReturnCode`

The server return codes this client knows, named after `ResultType::Code`; each non-zero one has its exception.

Members are named after the server's codes (`SUCCESS = 0`, `KEY_NOT_FOUND = 200`, ...); see the [exceptions table](#server-return-codes) for every code.

## Result objects

All are frozen dataclasses.

### `zestdb.Reply`

Fields: `code, response, affected_rows, raw_response`

One server reply, as returned by `Client.execute_command()`.

**Attributes**

- `code`: The return code; a plain int when the server sends a code this client does not know.
- `response`: The decoded `response` field: a str, bytes for a value that is not UTF-8, or a list or dict for bulk commands.
- `affected_rows`: The number of entries read or modified.
- `raw_response`: The response exactly as the server sent it, in base64 for a value that is not UTF-8.

#### `Reply.ok`

*Property* → `bool`

True if the command succeeded (code 0).

### `zestdb.Event`

Fields: `type, key, value, seq`

A change of a key, received from `Client.observe()`.

**Attributes**

- `type`: Whether a value was written, or the key deleted or expired.
- `key`: The key.
- `value`: The new value, decoded like `get()`; None for a deletion or an expiry. A stored `null` also gives None: check `type`.
- `seq`: The sequence number of the change. It grows with gaps, the writes of one transaction share it, and it starts over when the server restarts.

### `zestdb.Position`

Fields: `history_id, seq`

Where an [Observer](#observer) is in the changes of its server, to resume from there. It can be saved and built again: `zestdb.Position(history_id, seq)`.

**Attributes**

- `history_id`: The history the number belongs to: the server draws a new one when it starts and after a `restore`.
- `seq`: The number of the first change to receive.

### `zestdb.Info`

Fields: `keys, disk_bytes, cache_hit_ratio, last_archive, replication, raw`

The database summary returned by `Client.info()`.

**Attributes**

- `keys`: Number of keys, counting expired ones until the next compaction drops them.
- `disk_bytes`: Size of every file of the database folder.
- `cache_hit_ratio`: Share of `get` and `get_by` without a cache miss since startup, and only `get` records misses; None before the first read.
- `last_archive`: The latest archive, or None.
- `replication`: The replication state, or None when replication is off.
- `raw`: The server's JSON reply, for fields this client does not expose yet.

### `zestdb.Archive`

Fields: `name, date`

A database archive created by `save`.

**Attributes**

- `name`: The archive file name, as `restore()` takes it.
- `date`: When the archive was created.

### `zestdb.ReplicationInfo`

Fields: `role, next_seq, history_id, replicas, connected, primary`

The replication state of a server.

**Attributes**

- `role`: Whether the server is a primary or a replica.
- `next_seq`: On a primary, the sequence number of its next write; on a replica, the next one it expects.
- `history_id`: The primary's history id; None on a replica.
- `replicas`: On a primary, the number of replicas streaming from it; None on a replica.
- `connected`: On a replica, whether it is linked to its primary; None on a primary.
- `primary`: On a replica, the primary's address; None on a primary.

### `zestdb.User`

Fields: `name, role, key_prefix`

A server user, as listed by `client.admin.users()`.

**Attributes**

- `name`: The user name.
- `role`: The user's role.
- `key_prefix`: The user only reaches the keys that start with it; None for every key.

### `zestdb.ClientInfo`

Fields: `id, user, ip, port, kind, age`

An open connection to the server, as listed by `client.admin.clients()`.

**Attributes**

- `id`: Its number, for `client.admin.clients_kill()`; never reused while the server runs.
- `user`: The authenticated user, or None before the login.
- `ip`: The client's address.
- `port`: The client's port.
- `kind`: What the connection is used for.
- `age`: Seconds since it was opened.

### `zestdb.SlowCommand`

Fields: `time, user, ip, command, code, ms`

A slow command, as listed by `client.admin.slowlog()`.

**Attributes**

- `time`: When it ended.
- `user`: Who sent it; `ZestLocalAdmin` for the server's console.
- `ip`: The client's address, or None for the server's console.
- `command`: The command, up to 500 characters, with its passwords masked.
- `code`: Its return code.
- `ms`: How long it ran, in milliseconds.

### `zestdb.ScriptList`

Fields: `scripts, functions, triggers`

The loaded Lua scripts, as listed by `client.admin.scripts()`; each list is sorted by name.

**Attributes**

- `scripts`: Script names.
- `functions`: Functions registered for `call`.
- `triggers`: Registered triggers.

### `zestdb.ReloadResult`

Fields: `loaded, failed`

The outcome of `client.admin.script_reload()`.

**Attributes**

- `loaded`: Scripts loaded or reloaded.
- `failed`: Scripts that failed to load; the server logs why.

## Exceptions

Base class of every error raised by zestdb.

**Attributes**

- `code`: The server return code, or None for an error raised by the client itself.
- `message`: The Lua error message for codes 600, 603 and 604; empty otherwise.
- `response`: The `response` field of the server reply.
- `affected_rows`: The `affectedRows` field of the server reply.
- `command`: The command that failed, or None.
- `results`: Set by `Pipeline.execute()`: one result or exception per queued command. None for a transaction that was not applied.

#### `ZestError.retryable`

*Property* → `bool`

True if retrying the same command later may succeed (rate limit or lost connection).

Errors from the server are grouped in families by the hundreds of their code, so you can catch broadly (`zestdb.DataError`) or precisely (`zestdb.KeyExistsError`). A code this client does not know raises its family, or `ZestError`.

```
Exception
└── ZestError
    ├── ConnectionError        (also builtins.ConnectionError)
    │   ├── TLSError
    │   └── TimeoutError       (also builtins.TimeoutError)
    ├── ProtocolError
    ├── RequestError           1xx
    ├── DataError              2xx
    ├── AccessError            3xx
    ├── ConfigError            4xx
    ├── ServerError            5xx
    └── ScriptingError         6xx
InsecureConnectionWarning (UserWarning)
```

`zestdb.ConnectionError` and `zestdb.TimeoutError` are left out of `__all__`, so `from zestdb import *` does not shadow the builtins. Write them `zestdb.ConnectionError` and `zestdb.TimeoutError`.

### Client-side errors

| Exception | Description |
| --- | --- |
| `ConnectionError` | The connection could not be opened, or was lost. |
| `TLSError` | The TLS handshake failed or the server certificate was refused. |
| `TimeoutError` | The server did not answer in time. |
| `ProtocolError` | The server sent a reply the client cannot read. |
| `InsecureConnectionWarning` | The connection or a password travels without TLS, or the server certificate is not checked. |

### Server return codes

| Code | Exception | Family | Meaning |
| ---: | --- | --- | --- |
| 100 | `NoCommandError` | `RequestError` | The command is empty or only whitespace. |
| 101 | `UnknownCommandError` | `RequestError` | The command, or its sub-command, does not exist. |
| 102 | `MissingKeyError` | `RequestError` | The command needs a key. |
| 103 | `MissingValueError` | `RequestError` | The command needs a value, or `script load` needs the code. |
| 104 | `MissingPatternError` | `RequestError` | A mode was given without a pattern. |
| 105 | `MissingArgumentsError` | `RequestError` | Not enough arguments. |
| 106 | `InvalidModeError` | `RequestError` | `delete_by()` with an invalid mode, or a regex that is invalid, too complex or uses back-references. Also `observe` when `on` is empty, or when the server is too old for `"expire"`, several events or `resume`. |
| 107 | `InvalidRegexError` | `RequestError` | Invalid mode, or a regex that is invalid, too complex, too slow or uses back-references. |
| 108 | `InvalidLimitError` | `RequestError` | `lim` is not followed by a whole number, or an option of `keys`, `getby`, `take` or `jfind` is unknown. |
| 109 | `InvalidTtlError` | `RequestError` | The TTL is not a positive integer. |
| 110 | `MalformedBatchError` | `RequestError` | A command length in the request frame does not match its content. |
| 111 | `PayloadTooLargeError` | `RequestError` | The request exceeds 64 MiB (1 MiB before authentication), or its reply would: read `keys()`, `get_by()` and `jfind()` [page by page](guide.md#reading-page-by-page). In a pipeline, the commands that follow 64 MiB of replies are not run, and get it too. |
| 112 | `InvalidIncrementError` | `RequestError` | The `incr` / `decr` / `jincr` increment is not an integer. |
| 113 | `InvalidValueFormatError` | `RequestError` | A value is not between double quotes, something follows it, or the command has too many words. |
| 114 | `InvalidPointerError` | `RequestError` | `jget`, `jset`, `jdel` or `jincr` with an invalid JSON Pointer, or `jdel` on the whole document. |
| 200 | `KeyNotFoundError` | `DataError` | The key does not exist, was deleted or has expired. |
| 201 | `InvalidKeyError` | `DataError` | The key is longer than `MaxKeySize`. |
| 202 | `ValueTooLargeError` | `DataError` | The value is longer than `MaxValueSize`. |
| 203 | `EmptyValueError` | `DataError` | `user add` or `user passwd` with an empty password. A server that does not have `take` also refuses an empty value. |
| 204 | `JsonOnlyError` | `DataError` | `jsonOnly` is enabled, or the command is `jset` or `jfind`, and the value is not valid JSON. |
| 205 | `NotAnIntegerError` | `DataError` | `incr` / `decr` / `jincr` on a value, or a field, that is not a 64-bit integer; it is left unchanged. |
| 206 | `IntegerOverflowError` | `DataError` | `incr` / `decr` / `jincr` would leave the 64-bit integer range; the value is left unchanged. |
| 207 | `KeyExistsError` | `DataError` | `setnx` or `check` on an existing key. `setnx()` and `check()` return False instead; seen via `execute_command`. |
| 208 | `ValueMismatchError` | `DataError` | `cas`, `delif` or `check` found another value. `cas()`, `delete_if()` and `check()` return False instead; seen via `execute_command`. |
| 209 | `ArchiveNotFoundError` | `DataError` | `restore`: no such archive in `ArchiveStoragePath`. |
| 210 | `InvalidArchiveError` | `DataError` | `restore`: the archive is unreadable or unsafe; the database is left unchanged. |
| 211 | `TransactionConflictError` | `DataError` | A `check`, `setnx`, `cas` or `delete_if` of a transaction failed, and nothing was applied. Read the values again and retry. |
| 212 | `NotJsonError` | `DataError` | `jget`, `jset`, `jdel` or `jincr` on a value that is not JSON. |
| 213 | `PathNotFoundError` | `DataError` | The pointer leads nowhere. `jget()` returns its default instead, `jset()` and `jdel()` False; `jincr()` raises it. |
| 214 | `HistoryLostError` | `DataError` | `observe()` cannot `resume`: the server no longer has every change since that position. Observe without `resume`, then read the keys again. |
| 215 | `IndexNotFoundError` | `DataError` | `jfind` with a prefix and a pointer that the server's `JsonIndexes` does not have. |
| 300 | `AuthenticationError` | `AccessError` | Wrong user or password, or the user is locked out for 60 s after 5 failures from this address. |
| 301 | `PermissionDeniedError` | `AccessError` | The user's role does not allow this command, or the key is outside the user's `keyPrefix`. |
| 302 | `SessionRevokedError` | `AccessError` | The user was deleted or its password changed; the connection is closed. |
| 303 | `ReadOnlyError` | `AccessError` | `readOnly` is enabled and the command writes. |
| 304 | `RateLimitedError` | `AccessError` | The user's rate or bandwidth limit is exceeded; the command was not run. Retry later. |
| 305 | `UserExistsError` | `AccessError` | `user add`: a user of that name already exists. |
| 306 | `UserNotFoundError` | `AccessError` | No user of that name. |
| 307 | `InvalidUserNameError` | `AccessError` | The user name is empty, too long, or holds a `.`, whitespace, a quote, a backslash or a non-ASCII character. |
| 308 | `InvalidRoleError` | `AccessError` | The role is not `read`, `write`, `admin` or `replica`, or one of the last two for a user with a key prefix. |
| 309 | `LastAdminError` | `AccessError` | The change would leave no admin. |
| 310 | `ReplicaNotAllowedError` | `AccessError` | `replicate`: the replica's address is not in `allowedReplicas`. |
| 311 | `NotPrimaryError` | `AccessError` | `replicate`: this instance is itself a replica. |
| 312 | `ReplicaReadOnlyError` | `AccessError` | A write, `call` or `restore` sent to a replica. |
| 313 | `ClientNotFoundError` | `AccessError` | `clients kill`: no open connection has this id. `clients_kill()` returns False instead. |
| 400 | `UnknownConfigParamError` | `ConfigError` | Unknown `scfg` parameter. |
| 401 | `InvalidConfigValueError` | `ConfigError` | The `scfg` value is invalid or out of range. |
| 402 | `ConfigNotReloadableError` | `ConfigError` | The setting cannot change at runtime: edit `config.yaml` and restart. |
| 403 | `ReloadFailedError` | `ConfigError` | `config.yaml` could not be read; the current configuration is kept. |
| 500 | `InternalError` | `ServerError` | The command raised an unexpected exception on the server. |
| 501 | `ReadFailedError` | `ServerError` | The value could not be read, failed its checksum, or could not be decompressed. |
| 502 | `WriteFailedError` | `ServerError` | The value, a script file or `config.yaml` could not be written. |
| 503 | `WalWriteFailedError` | `ServerError` | The write was applied but could not be logged in the WAL. |
| 504 | `ArchiveFailedError` | `ServerError` | `save` could not create the archive, or an archive or restore is in progress. |
| 505 | `RestoreFailedError` | `ServerError` | `restore` failed; the database keeps its previous data. |
| 506 | `ServerError` | `ServerError` | The key is new and the server has reached its `IndexMemory`. The existing keys can still be changed and deleted. |
| 600 | `ScriptError` | `ScriptingError` | A script failed to load or raised an error; `message` holds the Lua error. |
| 601 | `ScriptNotFoundError` | `ScriptingError` | No script of that name. |
| 602 | `FunctionNotFoundError` | `ScriptingError` | `call`: no registered function of that name. |
| 603 | `TriggerRejectedError` | `ScriptingError` | A `before` trigger rejected the write; `message` holds the Lua error. |
| 604 | `ScriptLimitExceededError` | `ScriptingError` | A script exceeded its instruction, memory or nesting limit; see `message`. |

## Constants and type aliases

### Constants

| Name | Value | Meaning |
| --- | --- | --- |
| `zestdb.DEFAULT_PORT` | `7321` | The server's default TCP port (`DBPort`). |
| `zestdb.DEFAULT_TIMEOUT` | `5.0` | Default timeout, in seconds, for connecting and for each reply. |
| `zestdb.MAX_KEY_SIZE` | `256` | The server's internal key size limit, in UTF-8 bytes; the configured `MaxKeySize` may be lower. |
| `zestdb.OBSERVE_TIMEOUT` | `5.0` | Seconds without anything from the server, which sends a heartbeat every second, before `observe()` gives up. |
| `zestdb.MAX_USERNAME_LENGTH` | `64` | Longest user name the server accepts. |
| `zestdb.MAX_REQUEST_SIZE` | `64 * 1024 * 1024` | Largest request payload after authentication, in bytes. |
| `zestdb.MAX_AUTH_REQUEST_SIZE` | `1024 * 1024` | Largest request payload before authentication, in bytes. |
| `zestdb.MAX_SCRIPT_NESTING` | `16` | Deepest nesting of Lua `zest.call` calls and triggers. |
| `zestdb.TTL_PERSISTENT` | `-1` | `ttl()` result for a key without a TTL. |
| `zestdb.TTL_MISSING` | `-2` | `ttl()` result for a key that does not exist. |

### Type aliases

| Alias | Type | Meaning |
| --- | --- | --- |
| `zestdb.Value` | `str \| bytes \| int \| float \| bool \| dict[str, Any] \| list[Any] \| None` | A value sent to or read from the server. A value that is neither a str nor bytes is stored as JSON. |
| `zestdb.Key` | `str` | A key: a non-empty str without whitespace. |
| `zestdb.Duration` | `int \| datetime.timedelta` | A relative duration: whole seconds, or a timedelta rounded up to the next second. |
| `zestdb.Timestamp` | `int \| datetime.datetime` | An absolute date: milliseconds since the Unix epoch, or a timezone-aware datetime. |

`zestdb.__version__` holds the installed package version.
