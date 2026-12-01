# zestdb-python

[![CI/CD](https://github.com/ZestDB-HQ/zestdb-python/actions/workflows/ci.yml/badge.svg)](https://github.com/ZestDB-HQ/zestdb-python/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/zestdb-python)](https://pypi.org/project/zestdb-python/)

Official Python client for ZestDB.

> **Status:** under development. The client API is not stable yet.

For everything about the ZestDB server itself, see the [ZestDB documentation](https://github.com/ZestDB-HQ/ZestDB/tree/main/docs).

## Requirements

- Python 3.14 or later
- A reachable ZestDB server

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

See the repository's `LICENSE` file.
