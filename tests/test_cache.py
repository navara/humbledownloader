import datetime
import json
import logging

import pytest

from humbledownloader import cache
from humbledownloader.catalog import FileEntry, Item

NOW = datetime.datetime(2026, 5, 10, 12, 0, tzinfo=datetime.UTC)
HOUR = datetime.timedelta(hours=1)


def entry(name="a.pdf", after=None):
    return FileEntry(
        "p1", "Bundle", "e1", "Book", "k", "ebook", name, 10, "a" * 32, after
    )


def saved(tmp_path, *files, unread=()):
    path = str(tmp_path / cache.CACHE_NAME)
    cache.save(path, [Item("p1", "Bundle", list(files))], list(unread), NOW)
    return path


def test_round_trip(tmp_path, caplog):
    path = saved(tmp_path, entry(), entry("b.pdf"), unread=["p9"])
    with caplog.at_level(logging.INFO):
        items, unread = cache.load(path, NOW + HOUR)
    assert items == [Item("p1", "Bundle", [entry(), entry("b.pdf")])]
    assert unread == ["p9"]
    assert "Using the library as read on" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_title_that_is_not_valid_unicode_survives(tmp_path):
    path = str(tmp_path / cache.CACHE_NAME)
    item = Item("p1", "Broken \ud83d", [entry()])
    cache.save(path, [item], [], NOW)
    assert cache.load(path, NOW)[0] == [item]


@pytest.mark.parametrize(
    "age, warning",
    [
        (24 * HOUR, None),
        (25 * HOUR, "more than a day ago (1 day, 1:00:00)"),
        (-HOUR, "in the future"),
    ],
)
def test_age_warning(tmp_path, caplog, age, warning):
    path = saved(tmp_path, entry())
    assert cache.load(path, NOW + age)[0]
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert (warning in warnings[0]) if warning else not warnings


def test_file_no_longer_available_is_dropped(tmp_path):
    soon = (NOW + HOUR).isoformat()
    path = saved(tmp_path, entry(), entry("gone.pdf", soon))
    assert len(cache.load(path, NOW)[0][0].files) == 2
    item = cache.load(path, NOW + 2 * HOUR)[0][0]
    assert item.files == [entry()]
    assert item.skipped == [f"gone.pdf: not available after {soon}"]


def test_missing_cache_says_to_run_list(tmp_path):
    with pytest.raises(cache.CacheError, match="Run `humbledl list` first"):
        cache.load(str(tmp_path / cache.CACHE_NAME))


def broken(**changes):
    def change(data):
        data.update(changes)

    return change


def broken_file(**changes):
    def change(data):
        data["items"][0]["files"][0].update(changes)

    return change


@pytest.mark.parametrize(
    "change",
    [
        broken(version=2),
        broken(read_at="yesterday"),
        broken(read_at="2026-05-10T12:00:00"),
        broken(items=[]),
        broken(items=None),
        broken(unread="p1"),
        broken_file(size="10"),
        broken_file(size=-1),
        broken_file(size=1 << 63),
        broken_file(web_path=None),
        broken_file(md5="\ud800"),
        broken_file(extra=1),
        broken_file(product_entitlement_id="p2"),
        broken_file(unavailable_after="soon"),
        lambda data: data.pop("unread"),
        lambda data: data["items"][0]["files"][0].pop("md5"),
    ],
)
def test_unusable_cache_is_refused_and_left_alone(tmp_path, change):
    path = saved(tmp_path, entry())
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    text = json.dumps(data)
    (tmp_path / cache.CACHE_NAME).write_text(text, encoding="utf-8")
    with pytest.raises(cache.CacheError, match="cannot be used"):
        cache.load(path, NOW)
    assert (tmp_path / cache.CACHE_NAME).read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "read_at, warning",
    [
        ("0001-01-01T00:00:00+00:00", "more than a day ago"),
        ("9999-12-31T23:59:59+00:00", "in the future"),
    ],
)
def test_date_at_the_edge_of_the_calendar(tmp_path, caplog, read_at, warning):
    path = saved(tmp_path, entry())
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data["read_at"] = read_at
    (tmp_path / cache.CACHE_NAME).write_text(json.dumps(data), encoding="utf-8")
    try:
        cache.load(path)
    except cache.CacheError as e:  # the system or time zone cannot show that date
        assert "cannot be used" in str(e)
    else:
        assert warning in caplog.text


@pytest.mark.parametrize("content", [b"", b"{", b"[]", b"\xff\xfe", b"[" * 100000])
def test_damaged_cache_is_refused(tmp_path, content):
    (tmp_path / cache.CACHE_NAME).write_bytes(content)
    with pytest.raises(cache.CacheError, match="cannot be used"):
        cache.load(str(tmp_path / cache.CACHE_NAME), NOW)
