# zestdb-py

Official Python client for [ZestDB](https://zestdb-hq.github.io/ZestDB/), a sharded key-value store with Lua scripting and replication.

```bash
pip install zestdb-py
```

```python
import zestdb
from zestdb import Match

with zestdb.connect("localhost", username="bob", password="s3cret") as client:
    client.set("user:1", {"name": "Bob"}, ttl=3600)
    print(client.get("user:1"))  # {'name': 'Bob'}
    print(client.get_by(Match.PREFIX, "user:", limit=100))
```

| Page | Content |
| --- | --- |
| [Guide](guide.md) | Connecting, values, JSON fields, expiration, pattern commands, following changes, pipelines, transactions, administration, errors |
| [API reference](api.md) | Every function, class, enum, exception and constant of the package |
