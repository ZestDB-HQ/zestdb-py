# Guide

This guide walks through the `zestdb` package. Every function, class and exception is listed in the [API reference](api.md). For the server itself (commands, configuration, protocol), see the [ZestDB documentation](https://github.com/ZestDB-HQ/ZestDB/tree/main/docs).

- [Installing](#installing)
- [Connecting](#connecting)
- [Keys and values](#keys-and-values)
- [JSON fields](#json-fields)
- [Expiration](#expiration)
- [Atomic operations](#atomic-operations)
- [Pattern commands](#pattern-commands)
- [Following changes](#following-changes)
- [Lua functions](#lua-functions)
- [Pipelines](#pipelines)
- [Transactions](#transactions)
- [Administration](#administration)
- [Errors](#errors)
- [Connections and threads](#connections-and-threads)
- [Replication](#replication)

## Installing

The package is published on PyPI as `zestdb-py` and imported as `zestdb`. It needs Python 3.11 or later and has no dependencies.

```bash
pip install zestdb-py
```

## Connecting

`zestdb.connect()` opens the TCP connection, runs the TLS handshake if asked, authenticates, and returns a ready `Client`. Use it as a context manager to close the connection on exit.

```python
import zestdb

with zestdb.connect("db.example.com", username="bob", password="s3cret",
                    tls=True, cert="/etc/zestdb/ca.pem") as client:
    client.set("greeting", "hello")
```

- `host` defaults to `"localhost"` and `port` to `7321`. Every argument after `host` is keyword-only.
- The password is never sent as is: the client sends `sha256(username + password)`.
- `tls=True` encrypts the connection; the server must run with `useSSL: true`. With `cert`, the server certificate is checked against that PEM file, host name included.

The client emits `zestdb.InsecureConnectionWarning` when the connection is not safe on an untrusted network:

| Settings | What happens |
| --- | --- |
| `tls=False` | Plain TCP. The authentication token travels in clear and could be replayed: a warning on each `connect()`. |
| `tls=True`, no `cert` | Encrypted, but the certificate is not checked: a warning. |
| `tls=True`, `cert="ca.pem"` | Encrypted and checked. No warning. |

For local development, silence it with:

```python
import warnings
warnings.filterwarnings("ignore", category=zestdb.InsecureConnectionWarning)
```

## Keys and values

```python
client.set("user:1", {"name": "Bob", "tags": ["admin"]})
client.get("user:1")                 # {'name': 'Bob', 'tags': ['admin']}
client.get("missing")                # None
client.get("missing", default=0)     # 0
client.exists("user:1")              # True
client.delete("user:1")              # True: the key existed
```

- A key is a non-empty `str` without whitespace, at most `MaxKeySize` bytes (256 at most). A key with whitespace raises `ValueError` before anything is sent.
- A `str` value is stored as is. Any other value (`dict`, `list`, `int`, `float`, `bool`, `None`) is stored as JSON.
- On reading, stored text that is valid JSON comes back decoded, and any other text comes back as a `str`. So `set("n", "42")` then `get("n")` gives `42`, an `int`.
- `get(key, raw=True)` returns the stored text exactly, without decoding. Use it when the difference matters: a stored `"null"` otherwise reads as `None`, like a missing key.
- `bytes` are stored as is too. A value that is not UTF-8 comes back as `bytes`; bytes that are valid UTF-8 come back as a text.
- A value may be empty.

Bytes and empty values need a ZestDB server that has the `take` command. An older one refuses an empty value with `EmptyValueError`, and cannot give back a value that is not UTF-8.

## JSON fields

Read or change one part of a JSON value, without exchanging the rest:

```python
client.set("user:1", {"name": "Bob", "address": {"city": "Paris"}, "tags": ["a"]})

client.jget("user:1", "/address/city")            # 'Paris'
client.jset("user:1", "/address/city", "Lyon")    # True: replaced
client.jset("user:1", "/age", 42)                 # True: added
client.jset("user:1", "/tags/-", "b")             # True: appended
client.jincr("user:1", "/visits")                 # 1: a missing field counts as 0
client.jdel("user:1", "/name")                    # True: deleted
client.jget("user:1", "/name", "?")               # '?'
```

- The path is a [JSON Pointer](https://datatracker.ietf.org/doc/html/rfc6901): `/` before each field name or array index. In a name, write `~1` for `/` and `~0` for `~`.
- `jset` only creates the last part of the path. It returns `False` if the key or the parent does not exist, and `jdel` if there is nothing to delete; `jincr` raises `KeyNotFoundError` or `PathNotFoundError`.
- Clients that change different fields of a key at the same time lose nothing.
- `NotJsonError` means that the stored value is not JSON.

They need a ZestDB server that has the `jget` command, and `jincr` one that has the `jincr` command.

### Finding keys by a field

`jfind` returns the entries whose JSON holds a value, without reading the others. The server needs an index on that field, declared in its [`JsonIndexes`](https://github.com/ZestDB-HQ/ZestDB/blob/main/docs/configuration.md#json-indexes) with a key prefix and a pointer:

```yaml
JsonIndexes:
  - { prefix: "user:", pointer: /address/city }
  - { prefix: "user:", pointer: /age }
```

```python
client.jfind("user:", "/address/city", "Paris")    # {'user:1': {...}, 'user:8': {...}}
client.jfind("user:", "/age", 42, limit=100)       # the first 100
```

- Give the prefix and the pointer of the index: any other pair raises `IndexNotFoundError`.
- A string, a number, a boolean or `None` can be found, not an object nor an array. `"42"` is a text and `42` a number.
- It takes the same options as `get_by`: see [ranges and reverse order](#ranges-and-reverse-order) and [reading page by page](#reading-page-by-page).

## Expiration

```python
import datetime

client.set("session:42", "token", ttl=3600)                         # expires in one hour
client.set("report", "...", ttl=datetime.timedelta(minutes=5))
client.set("promo", "on", expire_at=datetime.datetime(2027, 1, 1, tzinfo=datetime.UTC))

client.ttl("session:42")    # seconds left, rounded up
client.expire("user:1", 60) # False if the key does not exist
client.persist("user:1")    # remove the TTL
```

`getex` reads a value and restarts its TTL at once, for a session that lasts as long as it is used. It needs a ZestDB server that has the `getex` command:

```python
client.getex("session:42", 3600)   # 'token', None if the session has expired
```

`ttl()` returns `zestdb.TTL_PERSISTENT` (-1) for a key without a TTL and `zestdb.TTL_MISSING` (-2) for a missing key. Durations are whole seconds or a `timedelta` rounded up; absolute dates are milliseconds since the epoch or a timezone-aware `datetime`.

## Atomic operations

Each runs under the server shard's lock, so concurrent clients never lose an update.

```python
client.incr("visits")               # 1: a missing key counts as 0
client.incr("visits", 10)           # 11
client.decr("stock:42")

client.setnx("user:1", "Bob")       # True only if the key was absent

client.set("balance", "100")
client.cas("balance", "100", "80")  # True: replaced
client.cas("balance", "100", "60")  # False: the value is now "80"
```

`cas` compares the stored text byte for byte, so `expected` must be a `str` or `bytes`. `incr` and `decr` keep the key's TTL.

### Checking a value

`check` compares a value without returning it:

```python
client.check("balance", "80")   # True if the stored text is exactly "80"
client.check("balance", None)   # True if the key does not exist
```

It only tells what was true when it ran: another client can change the key right after. To write only if a value has not changed, use `cas`, which compares and writes at once, or a [transaction](#transactions). `check` needs a ZestDB server that has the `check` command.

### One-time tokens and queues

`getdel` reads and deletes a key at once, so only one client gets the value. `getset` stores a value and returns the one it replaced:

```python
client.set("token:8f3a", "user:42", ttl=600)
client.getdel("token:8f3a")         # 'user:42', for the first client only
client.getdel("token:8f3a")         # None

client.getset("config", "v2")       # the previous value, None if there was none
```

Both need a ZestDB server that has the `getdel` command.

`take` does the same for the first keys of a pattern, which makes a queue shared by several workers:

```python
from zestdb import Match

client.set("job:0001", {"photo": "a.png"})

while jobs := client.take(Match.PREFIX, "job:", limit=10):    # up to 10 jobs, 1 without limit
    for key, job in jobs.items():
        ...
```

- Two workers never get the same job, and an empty answer means that there is none left.
- The jobs come in the byte order of their keys: write the numbers with a fixed width, since `job:10` is before `job:9`.
- `take` needs a ZestDB server that has the `take` command.

A value is gone once `getdel` or `take` has returned it: if the client crashes before using it, or the connection drops before the reply arrives, it is lost. If an `after` trigger of the server fails, `take` raises its error, whose `response` holds the entries already deleted.

### Locks

`setnx` with a `ttl` and `delete_if` make a lock shared by several clients:

```python
import uuid

me = f"worker:{uuid.uuid4()}"                       # a value no other holder uses
if client.setnx("lock:report", me, ttl=30):
    try:
        ...                                         # must take less than 30 s
    finally:
        client.delete_if("lock:report", me)         # only if the lock is still ours
```

The lock expires on its own if its holder crashes. Past the TTL another client can take it, and `delete_if` then returns `False` and leaves it. Both need a ZestDB server that has the `delif` command.

## Pattern commands

`count`, `keys`, `get_by`, `take`, `set_by` and `delete_by` select keys with a `zestdb.Match` rule and a pattern (which cannot hold whitespace):

| Match | Selects keys that |
| --- | --- |
| `Match.EXACT` | equal the pattern |
| `Match.PREFIX` | start with the pattern |
| `Match.SUFFIX` | end with the pattern |
| `Match.CONTAINS` | contain the pattern |
| `Match.REGEX` | match the ECMAScript regex, whole key, no back-references |

```python
from zestdb import Match

client.count()                                    # every live key
client.count(Match.PREFIX, "user:")
client.keys(Match.PREFIX, "user:", limit=100)     # the 100 smallest, sorted
client.get_by(Match.PREFIX, "user:")              # {'user:1': {...}, 'user:2': {...}}
client.set_by(Match.SUFFIX, ":status", "paid")    # how many keys changed
client.delete_by(Match.REGEX, r"^tmp:[0-9]+$")    # how many keys were deleted
```

`Match.EXACT` needs a server that has the `eq` mode (the same versions as `observe`).

### Ranges and reverse order

`keys`, `get_by`, `take` and `jfind` also take `between`, for the keys from one to another (both included, in byte order), and `reverse`, for the last keys first:

```python
client.get_by(Match.PREFIX, "temp:kitchen:", reverse=True, limit=10)                       # the last 10 values
client.get_by(between=("temp:kitchen:2026-11-01", "temp:kitchen:2026-11-02"))              # one day
client.keys(Match.PREFIX, "log:", between=("log:2026-11", "log:2026-12"), reverse=True)    # with a pattern too
```

The upper bound is a key, not a prefix: `log:2026-11-02T08:00` sorts after `log:2026-11-02`. Both options need a ZestDB server that has the `take` command.

### Reading page by page

`keys` and `get_by` return the smallest keys first when they have a `limit`. Give the last key of a page as `after` to get the next one, until a page is empty (with `reverse`, the pages go from the last key to the first):

```python
after = None
while page := client.get_by(Match.PREFIX, "user:", limit=1000, after=after):
    for key, value in page.items():
        ...
    after = next(reversed(page))
```

A key present from the first page to the last is returned exactly once. With `PREFIX` or no pattern, a page only costs the entries it returns; with the other modes, the server also tests the keys in between, so prefer large pages when few of them match. `after` needs a ZestDB server that has the `delif` command: an older one ignores it in `get_by` and would answer the first page forever.

A reply holds 64 MiB at most. A larger `keys`, `get_by` or `jfind` raises `PayloadTooLargeError`: read a large database this way.

## Following changes

`observe()` gives each change of the matching keys as it happens. The loop waits for the next one:

```python
from zestdb import EventType, Match

with client.observe(Match.PREFIX, "sensor:") as stream:
    for event in stream:
        if event.type is EventType.SET:
            print(event.key, "=", event.value)    # decoded like get(); raw=True for the stored text
        else:
            print(event.key, "deleted")
```

`on` chooses the events: `"set"`, `"del"`, `"expire"`, or a list of them. Without it, the loop receives the writes and the deletions, so ask for the keys that reach the end of their TTL with `on=["set", "del", "expire"]`. The `read` role is enough, and a user limited to a key prefix only receives the changes of its own keys. The commands `expire`, `persist` and `getex` give no event.

Each observer has its own connection, so `client` stays usable inside the loop; it counts in the server's `MaxConnections`. `stream.close()`, even from another thread, ends the loop. To follow several patterns on one connection, add them with `stream.observe(Match.PREFIX, "alarm:")`, from the thread of the loop.

If the connection is lost, the loop raises `ConnectionError`. The client does not reconnect by itself: observe again with `resume=stream.position`, and the server first sends the changes made meanwhile. The last event received comes again, since the others of its transaction may have been lost.

The server only keeps its last writes in memory. When it no longer has them all, or after its restart or a `restore`, `observe()` raises `HistoryLostError`: read the keys again. To keep a copy up to date, start observing before reading the current state:

```python
position = None
while True:
    try:
        with client.observe(Match.PREFIX, "config:", on=list(EventType), resume=position) as stream:
            if position is None:
                cache = client.get_by(Match.PREFIX, "config:")
            try:
                for event in stream:
                    if event.type is EventType.SET:
                        cache[event.key] = event.value
                    else:
                        cache.pop(event.key, None)
            finally:
                position = stream.position
    except zestdb.HistoryLostError:
        position = None
    except zestdb.ConnectionError:
        time.sleep(1)
```

`"expire"`, several events, `resume` and `stream.observe()` need ZestDB 1.0.0 or later. An older server refuses the first three with `InvalidModeError`, and closes the connection on the last.

The server closes the connection when it stops, after a `restore`, when the user is deleted or its password or key prefix changes, on a `clients_kill()`, and when more than 16 MiB of events wait to be read: keep the loop fast.

## Lua functions

`call()` runs a function that a Lua script registered on the server, and decodes its result like `get()`. Each argument is sent as a string; non-`str` arguments are converted to JSON first.

```python
client.call("transfer", "alice", "bob", 20)
```

A failing function raises `ScriptError`, `TriggerRejectedError` or `ScriptLimitExceededError`, with the Lua message in `.message`. Loading and listing scripts is done through `client.admin` (see [Administration](#administration)).

## Pipelines

A pipeline queues commands and sends them in one frame: one round trip, and one WAL write on the server. It is not a [transaction](#transactions): each command succeeds or fails on its own.

```python
with client.pipeline() as p:
    p.set("a", "1").incr("a").get("a").setnx("a", "x")
    p.execute()        # [None, 2, 2, False]
```

- Every command method of the client (and of `pipeline.admin`) is available. Arguments are checked when the command is queued; the method returns the pipeline, so calls chain.
- `execute()` returns one result per command, converted as the client would. The queue is then empty.
- By default `execute()` raises the first error, with every result in its `.results` attribute. With `client.pipeline(raise_on_error=False)`, failed commands appear in the list as exceptions instead.
- Leaving the `with` block without calling `execute()` discards the queue: nothing is sent.
- The commands that follow 64 MiB of replies are not run, and fail with `PayloadTooLargeError`. Split a pipeline that reads that much.

## Transactions

A transaction applies several writes together, or none of them. Read the values, compute the new ones, then `check` that nobody changed them meanwhile:

```python
def transfer(client, source, target, amount):
    while True:
        a, b = client.get(source, raw=True), client.get(target, raw=True)
        with client.transaction() as t:
            t.check(source, a).check(target, b)
            t.set(source, int(a or 0) - amount).set(target, int(b or 0) + amount)
            try:
                return t.execute()      # [True, True, None, None]
            except zestdb.TransactionConflictError:
                continue                # another client changed one of them: read again
```

- It accepts `check` and every command that writes one key: `set`, `setnx`, `cas`, `getset`, `incr`, `decr`, `jset`, `jdel`, `jincr`, `expire`, `expireat`, `persist`, `getex`, `delete`, `getdel` and `delete_if`. They run in order, and each one sees the changes of the ones before it.
- A `setnx`, a `cas` or a `delete_if` that is refused stops the transaction with `TransactionConflictError`, like a `check`. A `jset`, a `jdel` or a `jincr` of a missing key stops it with `KeyNotFoundError`. The other commands accept a missing key.
- `check` compares the stored text: read it with `raw=True`. `check(key, None)`, which is also what `get` gives for a missing key, requires that the key does not exist.
- `execute()` returns one result per command, converted as the client would. If it raises a server error, nothing was applied, except with `WalWriteFailedError`; the error's `command` is the one that stopped the transaction.
- Nothing is locked between your reads and `execute()`, so a client that crashes blocks nobody. If many clients change the same key, they retry often: for a counter, use `incr`, alone or in the transaction, instead of a `check` and a `set`.
- A transaction counts for as many commands as it holds in the user's rate limit: one with more commands than the user's `burst` is always refused.

It needs a ZestDB server that has the `multi` command. One that does not have `take` only accepts `check`, `set`, `getset`, `delete` and `getdel`, and refuses the others with `UnknownCommandError`.

## Administration

Commands that need the `admin` role live under `client.admin`. They share the client's connection; a user without the role gets `PermissionDeniedError` on the first call.

```python
from zestdb import ConfigParam, Role

admin = client.admin

admin.user_add("carol", "n3w-pass", Role.READ)
admin.user_role("carol", Role.WRITE)
admin.user_prefix("carol", "shop:")   # only the keys that start with shop:, None for every key
admin.users()                         # [User(name='bob', role=<Role.ADMIN: 'admin'>, key_prefix=None), ...]

for c in admin.clients():             # ClientInfo(id=42, user='bob', ip='10.0.0.8', port=40022, kind=..., age=12)
    if c.user == "bob" and c.age > 86400:
        admin.clients_kill(c.id)      # True: closed

for c in admin.slowlog():             # the latest slow commands, the newest first
    print(f"{c.ms:.0f} ms  {c.user}  {c.command}")

admin.script_load("bank", open("bank.lua").read())
admin.scripts()                       # ScriptList(scripts=['bank'], functions=[...], triggers=[...])

admin.set_config(ConfigParam.CACHE_SIZE, 500)
admin.get_config()

admin.save()
admin.list_saves()                    # archive names, oldest first
```

`user_add` and `user_passwd` send the password inside the command, so they warn when the connection has no TLS. `restore()` replaces the whole database with an archive: everything written since that archive is lost.

`clients()` lists the open connections, and `clients_kill()` closes one at once. The client may connect again: to keep someone out, change the password or delete the user, which also closes their connections. Both need a ZestDB server that has the `clients` command.

`slowlog()` lists the commands that took at least the server's `SlowLogThreshold` (100 ms by default), and `slowlog_clear()` empties the list. They need a server that has the `slowlog` command.

## Errors

Every non-zero return code raises a subclass of `zestdb.ZestError`, grouped in families by the hundreds of the code. Catch broadly or precisely:

```python
try:
    client.incr("name")
except zestdb.NotAnIntegerError:
    ...                      # 205: the value is not an integer
except zestdb.DataError:
    ...                      # any other 2xx error
except zestdb.ZestError as e:
    print(e.code, e.command, e.message)
```

| Family | Codes | Examples |
| --- | --- | --- |
| `RequestError` | 1xx | `InvalidRegexError`, `PayloadTooLargeError` |
| `DataError` | 2xx | `KeyNotFoundError`, `ValueTooLargeError` |
| `AccessError` | 3xx | `AuthenticationError`, `PermissionDeniedError`, `RateLimitedError` |
| `ConfigError` | 4xx | `UnknownConfigParamError` |
| `ServerError` | 5xx | `WriteFailedError`, `ArchiveFailedError` |
| `ScriptingError` | 6xx | `ScriptError`, `FunctionNotFoundError` |

The full list, one exception per code, is in the [API reference](api.md#server-return-codes). A few codes are turned into return values instead of exceptions: a missing key gives `None` (or `default`) for `get`, `jget`, `getdel`, `getex` and `getset`, and `False` for `delete`, `delete_if`, `jset`, `jdel`, `expire`, `expireat` and `persist`; a refused `setnx`, `cas` or `delete_if`, or a `check` that does not match, gives `False`, and so does `clients_kill` for a connection that is not open.

Network failures raise `zestdb.ConnectionError`, with the subclasses `zestdb.TLSError` and `zestdb.TimeoutError`. They also inherit from Python's built-in `ConnectionError` and `TimeoutError`. `e.retryable` is `True` for these and for `RateLimitedError`.

To send a command the client does not cover yet, `client.execute_command("...")` returns the raw `Reply` without raising on its code.

## Connections and threads

- A `Client` holds one TCP connection guarded by a lock, so it can be shared between threads; commands from different threads run one after the other.
- `timeout` (5 s by default) bounds the wait for each reply; `connect_timeout` bounds the connection, TLS handshake and authentication.
- The server closes idle connections after its `IdleTimeout` (300 s by default). With `retry_on_disconnect=True` (the default), the client notices this before sending and reconnects. A request is never sent twice: if the connection drops after a request left, the client raises `ConnectionError` instead of replaying it, since replaying an `incr` would count it twice.

## Replication

Replication is set up in the server's `config.yaml`, not through the client. The client exposes its state:

```python
info = client.info()
info.replication          # ReplicationInfo(role=<ReplicationRole.PRIMARY: 'primary'>, next_seq=1500, ...)

zestdb.replication_lag(primary_client, replica_client)    # writes the replica still has to apply
```

`client.admin.user_add("repl", "...", Role.REPLICA)` creates the user a replica authenticates with. A write, `call` or `restore` sent to a replica raises `ReplicaReadOnlyError`.
