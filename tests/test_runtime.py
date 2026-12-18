import sqlite3
from importlib import import_module


def test_runtime():
    for module in ("scrapy", "redis", "openpyxl", "fastapi", "uvicorn", "httpx", "sklearn"):
        import_module(module)
    with sqlite3.connect(":memory:") as db:
        assert db.execute("SELECT 1").fetchone() == (1,)
