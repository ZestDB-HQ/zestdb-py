# zestdb-python

[![CI/CD](https://github.com/ZestDB-HQ/zestdb-python/actions/workflows/ci.yml/badge.svg)](https://github.com/ZestDB-HQ/zestdb-python/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/zestdb-python)](https://pypi.org/project/zestdb-python/)

Official Python client for [ZestDB](https://github.com/ZestDB-HQ/ZestDB), a high-performance, disk-persistent key-value database written in C++20.

> **Status:** under development. The client API is not stable yet.

## About ZestDB

ZestDB provides:

- key-value commands: `get`, `set`, `del`, TTL (`setex`, `expire`, `ttl`), atomic `incr`, `setnx`, `cas`;
- pattern commands (`getby`, `setby`, `delby`, `count`, `keys`) matching by prefix, suffix, substring or regex;
- durable storage: 32 shards, write-ahead log, zstd compression, CRC-32 checksums, background compaction;
- server-side Lua scripting (functions and triggers) in a sandbox;
- an asynchronous TCP server with optional TLS, per-user roles and an IP allow-list;
- asynchronous primary-to-replica replication;
- HTTP stats as JSON and Prometheus metrics.

The full server documentation (commands, protocol, configuration) lives in the [ZestDB repository](https://github.com/ZestDB-HQ/ZestDB).

## Requirements

- Python 3.14 or later
- A reachable ZestDB server (default TCP port: `7321`)

To run a local server with Docker:

```bash
docker run -it -p 7321:7321 -p 1237:1237 -v zestdb-data:/data/db benahmedadam/zestdb:latest
```

The Docker image has no user account by default: mount your own `config.yaml` to accept TCP clients (see the ZestDB docs).

## Installation

```bash
uv add zestdb-python
```

or with pip:

```bash
pip install zestdb-python
```

## Development

```bash
git clone https://github.com/ZestDB-HQ/zestdb-python.git
cd zestdb-python
uv sync
uv build
```

## Releasing

The GitHub Actions pipeline ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) builds the package with `uv build` on every push and pull request. Pushing a `vX.Y.Z` tag publishes the package to PyPI with `uv publish`:

```bash
uv version --bump patch   # updates the version in pyproject.toml
git commit -am "Release vX.Y.Z"
git tag vX.Y.Z
git push --follow-tags
```

Publishing uses PyPI [Trusted Publishing](https://docs.pypi.org/trusted-publishers/): no token is stored in the repository.

## License

See the repository's `LICENSE` file. The ZestDB server is distributed under the GPL-3.0 license.
