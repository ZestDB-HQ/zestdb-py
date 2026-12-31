# zestdb-py

[![CI/CD](https://github.com/ZestDB-HQ/zestdb-py/actions/workflows/ci.yml/badge.svg)](https://github.com/ZestDB-HQ/zestdb-py/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/zestdb-py)](https://pypi.org/project/zestdb-py/)

Official Python client for ZestDB.

> **Status:** under development. The client API is not stable yet.

For everything about the ZestDB server itself, see the [ZestDB documentation](https://github.com/ZestDB-HQ/ZestDB/tree/main/docs).

## Requirements

- Python 3.11 or later
- A reachable ZestDB server

## Installation

```bash
uv add zestdb-py
```

or with pip:

```bash
pip install zestdb-py
```

## Usage

```python
import zestdb
from zestdb import Match

with zestdb.connect("localhost", username="bob", password="s3cret") as client:
    client.set("user:1", {"name": "Bob"})  # non-str values are stored as JSON
    client.set("session:42", "token", ttl=3600)
    print(client.get("user:1"))  # {'name': 'Bob'}
    print(client.get("absent", default="?"))  # '?'

    client.incr("visits")
    if not client.setnx("lock:job", "me", ttl=30):
        print("already taken")

    users = client.get_by(Match.PREFIX, "user:", limit=100)
    jobs = client.take(Match.PREFIX, "job:", limit=10)  # read and delete: a shared queue

    # Several commands in one round trip
    with client.pipeline() as p:
        p.set("a", "1").incr("a").get("a")
        print(p.execute())  # [None, 2, 2]
```

Follow the changes of some keys as they happen:

```python
with client.observe(Match.PREFIX, "user:") as stream:
    for event in stream:
        print(event.type, event.key, event.value)
```

Admin commands (users, connections, slow commands, scripts, configuration, archives) live under `client.admin`. Every non-zero return code raises a typed exception under `zestdb.ZestError`, such as `zestdb.AuthenticationError` or `zestdb.KeyExistsError`.

Use `tls=True` outside a trusted network, with `cert="ca.pem"` to check the server certificate. Without TLS, or without `cert`, the client emits `zestdb.InsecureConnectionWarning`.

## Documentation

- [Guide](https://zestdb-hq.github.io/zestdb-py/guide/): connecting, values, JSON fields, expiration, pattern commands, following changes, pipelines, transactions, administration, errors.
- [API reference](https://zestdb-hq.github.io/zestdb-py/api/): every function, class, enum, exception and constant of the package.

## Development

```bash
git clone https://github.com/ZestDB-HQ/zestdb-py.git
cd zestdb-py
uv sync
uv run pytest
uvx ruff check
uv build
```

The pages of `docs/` are published on <https://zestdb-hq.github.io/zestdb-py/> from `main`. To preview them on <http://localhost:8000>:

```bash
pip install -r requirements-docs.txt
zensical serve
```

A list needs an empty line before it, or the site shows it as plain text.

## Releasing

The GitHub Actions pipeline ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) builds the package with `uv build` on every push and pull request. Pushing a `vX.Y.Z` tag publishes the package to PyPI with `uv publish`:

```bash
uv version --bump patch   # updates the version in pyproject.toml
git commit -am "Release vX.Y.Z"
git tag -a vX.Y.Z -m "Release vX.Y.Z"   # annotated: --follow-tags skips lightweight tags
git push --follow-tags
```

Publishing uses PyPI [Trusted Publishing](https://docs.pypi.org/trusted-publishers/): no token is stored in the repository.

## License

[MIT](https://github.com/ZestDB-HQ/zestdb-py/blob/main/LICENSE)
