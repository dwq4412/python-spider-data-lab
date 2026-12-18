from datetime import datetime

import pytest

from store import canonical, connect, in_window, save


def test_upsert(tmp_path):
    item = dict(url="https://www.carbonbrief.org/a/?utm_source=mail", title="Example",
                published="2025-11-05")
    with connect(tmp_path / "data.sqlite") as db:
        first = dict(kind="excel", locator="a:3", section="自然")
        second = dict(kind="live", locator="b", section="政策")
        assert save(db, item, first) == "inserted"
        item.update(url="https://www.carbonbrief.org/a/#top", body="文" * 40000)
        assert save(db, item, second) == "updated"
        assert save(db, dict(item, body=""), second) == "unchanged"
        assert db.execute("SELECT count(*) FROM articles").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM origins").fetchone()[0] == 2
        assert db.execute("SELECT length(body) FROM articles").fetchone()[0] == 40000


def test_dates():
    assert in_window(datetime(2023, 1, 1)) == "2023-01-01"
    assert in_window("2025-12-31") == "2025-12-31"
    for value in [None, "2022-12-31", "2026-01-01", "2023-02-29"]:
        assert in_window(value) is None


def test_canonical():
    assert canonical("https://www.conservation.org/news?id=7&fbclid=1") == "https://www.conservation.org/news?id=7"
    for url in ["javascript:alert(1)", "https://www.conservation.org.fake/a",
                "https://www.conservation.org@other.com/a"]:
        with pytest.raises(ValueError):
            canonical(url)
