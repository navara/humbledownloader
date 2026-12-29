"""The library as the last complete read saw it: `<library>/.humble-catalog.json`.

{"version": 1, "read_at": "<UTC time>", "unread": ["<id of an item that failed>"],
 "items": [{"product_entitlement_id": str, "title": str, "files": [FileEntry]}]}

Holds titles, file names, sizes, md5s and dates only: no cookies, links or keys.
"""

import dataclasses
import datetime
import json
import logging

from . import state
from .catalog import MD5, FileEntry, Item, usable_size, when
from .flight import LayoutError

logger = logging.getLogger(__name__)

CACHE_NAME = ".humble-catalog.json"
VERSION = 1
MAX_AGE = datetime.timedelta(days=1)


class CacheError(Exception):
    pass


def save(path, items, unread, now=None):
    now = now or datetime.datetime.now(datetime.UTC)
    data = {
        "version": VERSION,
        "read_at": now.isoformat(timespec="seconds"),
        "unread": unread,
        "items": [
            {
                "product_entitlement_id": i.product_entitlement_id,
                "title": i.title,
                "files": [dataclasses.asdict(f) for f in i.files],
            }
            for i in items
        ],
    }
    # escaped: a title may hold half a surrogate pair, which UTF-8 cannot encode
    state.save(path, data, ensure_ascii=True)


def load(path, now=None):
    """(items, ids of the items that read could not read). Logs the age; files that
    are no longer available are dropped with a warning."""
    now = now or datetime.datetime.now(datetime.UTC)
    try:
        with open(path, encoding="utf-8") as f:
            items, unread, read_at = _parse(json.load(f))
        age = datetime.timedelta(seconds=int((now - read_at).total_seconds()))
        shown = read_at.astimezone().strftime("%Y-%m-%d %H:%M")
    except FileNotFoundError:
        raise CacheError(f"{path} does not exist. Run `humbledl list` first") from None
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        OverflowError,  # dates at the edge of the calendar
        RecursionError,
        LayoutError,
    ) as e:
        raise CacheError(
            f"{path} cannot be used ({e.__class__.__name__}). "
            "Run `humbledl list` to write it again"
        ) from e
    logger.info("Using the library as read on %s: %d items", shown, len(items))
    if age > MAX_AGE:
        logger.warning(
            "That was more than a day ago (%s). Anything Humble added or changed since "
            "is missing; run `humbledl list` to read the library again",
            age,
        )
    elif age < datetime.timedelta(0):
        logger.warning("That time is in the future: its real age is not known")
    for item in items:
        kept = []
        for f in item.files:
            if f.unavailable_after and now > when(f.unavailable_after):
                item.skipped.append(
                    f"{f.file_name}: not available after {f.unavailable_after}"
                )
            else:
                kept.append(f)
        item.files = kept
    return items, unread


def _parse(data):
    if data["version"] != VERSION:
        raise ValueError("other version")
    read_at = when(data["read_at"])
    items = [
        Item(
            _typed(i["product_entitlement_id"], str),
            _typed(i["title"], str),
            [_entry(f, i["product_entitlement_id"]) for f in _typed(i["files"], list)],
        )
        for i in _typed(data["items"], list)
    ]
    if not items:
        raise ValueError("no items")
    unread = [_typed(pid, str) for pid in _typed(data["unread"], list)]
    return items, unread, read_at


def _entry(raw, product_entitlement_id):
    entry = FileEntry(**raw)
    for field in dataclasses.fields(entry):
        _typed(getattr(entry, field.name), field.type)
    if entry.product_entitlement_id != product_entitlement_id:
        raise ValueError("file of another item")
    if not MD5.fullmatch(entry.md5):
        raise ValueError("not an md5")
    if not usable_size(entry.size):
        raise ValueError("not a size")
    if entry.unavailable_after:
        when(entry.unavailable_after)
    return entry


def _typed(value, type_):
    if not isinstance(value, type_):
        raise TypeError("unexpected type")
    return value
