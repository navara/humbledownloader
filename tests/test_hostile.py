"""Site data, state, catalog and library folder as an attacker could prepare them."""

import json
import logging
import os
import subprocess

import pytest

from humbledownloader import cache, redact, state
from humbledownloader.catalog import FileEntry, Item, purchased_product_ids
from humbledownloader.download import DownloadError, fetch
from humbledownloader.flight import LayoutError, find_value
from humbledownloader.lock import LibraryLocked, Lock
from humbledownloader.paths import (
    PART_NAME,
    PathError,
    assign_targets,
    recorded_path,
    target_path,
)
from humbledownloader.run import (
    MOVES_LOG,
    Summary,
    Task,
    execute,
    plan,
    rename_aside,
)
from humbledownloader.site import Site
from tests.fakes import FakeHttp, FakeResponse, md5

DATA = b"new content"
SECRET = b"private file of the user"
URL = "https://cdn.humble.com/x/a.pdf?t=TOKEN"


def entry(web="a.pdf", title="B", eid="e"):
    return FileEntry("p", title, eid, "T", "k", "ebook", web, len(DATA), md5(DATA))


def link(where, target, folder=False):
    """A symbolic link, or for folders on Windows a junction (no privilege needed)."""
    if folder and os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(where), str(target)],
            check=True,
            capture_output=True,
        )
        return
    try:
        os.symlink(target, where, target_is_directory=folder)
    except OSError:
        pytest.skip("symbolic links need a privilege here")


@pytest.fixture
def outside(tmp_path):
    folder = tmp_path / "outside"
    folder.mkdir()
    (folder / "secret").write_bytes(SECRET)
    return folder


@pytest.fixture
def lib(tmp_path):
    folder = tmp_path / "lib"
    folder.mkdir()
    return folder


def go(lib, records):
    e = entry()
    summary = Summary()
    items = [(None, Item("p", "B", [e]))]
    tasks = plan(str(lib), items, records, set(), summary)
    return tasks, summary, items


# --- state file


@pytest.mark.parametrize(
    "kind", ["absolute", "dots", "dots inside", "drive", "share", "slash"]
)
def test_recorded_path_outside_the_library_is_never_moved(lib, outside, kind, caplog):
    path = {
        "absolute": str(outside / "secret"),
        "dots": os.path.join("..", "outside", "secret"),
        "dots inside": os.path.join("B", "..", "..", "outside", "secret"),
        "drive": "C:secret",
        "share": "\\\\host\\share\\secret",
        "slash": "/etc/hostname",
    }[kind]
    records = {entry().key: {"path": path, "md5": md5(DATA), "disk_size": len(SECRET)}}
    tasks, _, _ = go(lib, records)
    assert [t.action for t in tasks] == [state.Action.DOWNLOAD]
    assert "State file" in caplog.text
    assert (outside / "secret").read_bytes() == SECRET


def test_recorded_path_through_a_link_is_never_moved(lib, outside):
    link(lib / "Old", outside, folder=True)
    records = {
        entry().key: {
            "path": os.path.join("Old", "secret"),
            "md5": md5(DATA),
            "disk_size": len(SECRET),
        }
    }
    tasks, _, _ = go(lib, records)
    assert [t.action for t in tasks] == [state.Action.DOWNLOAD]


@pytest.mark.parametrize("name", ["a\nb", "a\tb", "a\x00", "a\ud800"])
def test_recorded_path_with_odd_characters_is_ignored(lib, name, caplog):
    records = {entry().key: {"path": os.path.join("B", name), "md5": md5(DATA)}}
    tasks, _, _ = go(lib, records)
    assert [t.action for t in tasks] == [state.Action.DOWNLOAD]
    assert "State file" in caplog.text


def test_recorded_path_inside_is_accepted(lib):
    relative = os.path.join("B..", "T", "..a.pdf")
    assert recorded_path(str(lib), relative) == os.path.join(str(lib), relative)


@pytest.mark.parametrize("record", ["text", 5, None, {"path": 5}, {"path": ["a"]}])
def test_state_record_of_another_shape_stops_with_a_message(tmp_path, record):
    path = tmp_path / "s.json"
    text = json.dumps({"version": 1, "files": {"k": record}})
    path.write_text(text, encoding="utf-8")
    with pytest.raises(state.StateError):
        state.load(str(path))
    assert path.read_text(encoding="utf-8") == text


def test_state_with_a_broken_character_is_a_state_error(tmp_path):
    with pytest.raises(state.StateError):
        state.save(str(tmp_path / "s.json"), {"files": {"k": "\ud800"}})
    assert not (tmp_path / "s.json").exists()


# --- links planted in the library


def test_part_never_follows_a_link(lib, outside):
    (lib / "B").mkdir()
    link(lib / "B" / PART_NAME, outside / "secret")
    http = FakeHttp()
    http.add("GET", URL, FakeResponse(200, content=DATA))
    part, _, _ = fetch(URL, str(lib / "B" / "a"), len(DATA), md5(DATA), http=http)
    assert (outside / "secret").read_bytes() == SECRET
    assert not os.path.islink(part)


def test_state_save_never_follows_a_link(lib, outside):
    link(lib / "s.json.tmp", outside / "secret")
    state.save(str(lib / "s.json"), {"version": 1, "files": {}})
    assert (outside / "secret").read_bytes() == SECRET
    assert not (lib / "s.json").is_symlink()


def test_part_never_writes_through_a_hard_link(lib, outside):
    os.link(outside / "secret", lib / PART_NAME)
    http = FakeHttp()
    http.add("GET", URL, FakeResponse(200, content=DATA))
    fetch(URL, str(lib / "a"), len(DATA), md5(DATA), http=http)
    assert (outside / "secret").read_bytes() == SECRET


class SigningSite:
    def sign(self, pid, html, ids):
        return {("k", "a.pdf"): URL}


def test_download_through_a_folder_link_is_refused(lib, outside):
    link(lib / "B", outside, folder=True)
    http = FakeHttp()
    tasks, summary, items = go(lib, {})
    data = {"version": 1, "files": {}}
    path = str(lib / state.STATE_NAME)
    execute(str(lib), SigningSite(), items, tasks, data, path, summary, False, http)
    assert summary.counts["failed"] == 1 and "through a link" in summary.failures[0]
    assert os.listdir(outside) == ["secret"] and http.calls == []


def test_library_that_is_itself_a_link_works(lib, tmp_path):
    link(tmp_path / "alias", lib, folder=True)
    http = FakeHttp()
    http.add("GET", URL, FakeResponse(200, content=DATA))
    tasks, summary, items = go(tmp_path / "alias", {})
    data = {"version": 1, "files": {}}
    path = str(tmp_path / "alias" / state.STATE_NAME)
    execute(
        str(tmp_path / "alias"), SigningSite(), items, tasks, data, path, summary,
        False, http,
    )  # fmt: skip
    assert summary.counts["downloaded"] == 1 and not summary.failures
    assert (lib / "B" / "T" / "a.pdf").read_bytes() == DATA


def test_moves_log_that_is_a_link_stops_the_move(lib, outside):
    old = lib / "Old" / "a.pdf"
    old.parent.mkdir()
    old.write_bytes(DATA)
    link(lib / MOVES_LOG, outside / "secret")
    e = entry()
    target = str(lib / "B" / "T" / "a.pdf")
    data = {"version": 1, "files": {e.key: {"path": os.path.join("Old", "a.pdf")}}}
    summary = Summary()
    tasks = [Task(e, target, state.Action.MOVE)]
    path = str(lib / state.STATE_NAME)
    execute(str(lib), None, [], tasks, data, path, summary, False)
    assert summary.counts["failed"] == 1 and old.read_bytes() == DATA
    assert (outside / "secret").read_bytes() == SECRET


def test_link_at_the_target_is_kept_aside_as_a_link(lib, outside):
    folder = lib / "B" / "T"
    folder.mkdir(parents=True)
    link(folder / "a.pdf", outside / "secret")
    http = FakeHttp()
    http.add("GET", URL, FakeResponse(200, content=DATA))
    tasks, summary, items = go(lib, {})
    assert [t.action for t in tasks] == [state.Action.UPDATE]
    data = {"version": 1, "files": {}}
    path = str(lib / state.STATE_NAME)
    execute(str(lib), SigningSite(), items, tasks, data, path, summary, False, http)
    assert summary.counts["updated"] == 1
    assert (folder / "a.pdf").read_bytes() == DATA and not (
        folder / "a.pdf"
    ).is_symlink()
    assert (outside / "secret").read_bytes() == SECRET
    assert os.stat(outside / "secret").st_nlink == 1
    assert all(p.is_symlink() for p in folder.iterdir() if "_old-" in p.name)


def test_moves_log_that_is_a_hard_link_stops_the_move(lib, outside):
    old = lib / "Old" / "a.pdf"
    old.parent.mkdir()
    old.write_bytes(DATA)
    os.link(outside / "secret", lib / MOVES_LOG)
    e = entry()
    data = {"version": 1, "files": {e.key: {"path": os.path.join("Old", "a.pdf")}}}
    summary = Summary()
    tasks = [Task(e, str(lib / "B" / "T" / "a.pdf"), state.Action.MOVE)]
    path = str(lib / state.STATE_NAME)
    execute(str(lib), None, [], tasks, data, path, summary, False)
    assert summary.counts["failed"] == 1 and old.read_bytes() == DATA
    assert (outside / "secret").read_bytes() == SECRET


def test_text_in_a_lock_file_is_not_shown(lib):
    with Lock(str(lib)):
        with open(lib / ".humble-lock", "r+b") as f:
            f.write(b"\x1b[2J" * 99)
        with pytest.raises(LibraryLocked, match=r"process \?"), Lock(str(lib)):
            pass


@pytest.mark.parametrize("hard", [True, False])
def test_lock_file_that_is_a_link_is_not_written(lib, outside, hard):
    if hard:
        os.link(outside / "secret", lib / ".humble-lock")
    else:
        link(lib / ".humble-lock", outside / "secret")
    with pytest.raises(OSError, match="is a link"), Lock(str(lib)):
        pass
    assert (outside / "secret").read_bytes() == SECRET


# --- download links


@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.humble.com/x",
        "https://127.0.0.1/x",
        "https://evil.example/x",
        "https://evilhumble.com/x",
        "https://cdn.humble.com.evil.example/x",
        "https://cdn.humble.com@evil.example/x",
        "https://evil.example\\@cdn.humble.com/x",
        "https://cdn.humble.com:8443/x",
        "https://cdn.humble.com",
        "ftp://cdn.humble.com/x",
        "cdn.humble.com/x?TOKEN",
        "",
    ],
)
def test_other_download_hosts_are_refused_without_a_request(tmp_path, url):
    http = FakeHttp()
    with pytest.raises(DownloadError) as e:
        fetch(url, str(tmp_path / "a"), 1, "x", http=http)
    assert http.calls == [] and "TOKEN" not in str(e.value)

    http.add("GET", URL, FakeResponse(302, headers={"Location": url or "http://h/"}))
    if "://" in url:
        with pytest.raises(DownloadError, match="over https"):
            fetch(URL, str(tmp_path / "a"), 1, "x", http=http)
        assert len(http.calls) == 1


def test_redirect_inside_humble_is_followed_and_a_loop_ends(tmp_path):
    http = FakeHttp()
    http.add("GET", URL, FakeResponse(302, headers={"Location": "/y/a.pdf"}))
    http.add("GET", "https://cdn.humble.com/y/a.pdf", FakeResponse(200, content=DATA))
    assert fetch(URL, str(tmp_path / "a"), len(DATA), md5(DATA), http=http)[1]
    assert all(kw["allow_redirects"] is False for _, _, kw in http.calls)
    http.add("GET", URL, FakeResponse(302, headers={"Location": URL}))
    with pytest.raises(DownloadError, match="too many redirects"):
        fetch(URL, str(tmp_path / "a"), len(DATA), md5(DATA), http=http)


@pytest.mark.parametrize("headers", [{}, {"Content-Length": "20"}])
def test_endless_body_is_cut_off(tmp_path, headers):
    class Endless(FakeResponse):
        sent = 0

        def iter_content(self, chunk_size=1):
            while True:
                self.sent += 10
                yield b"x" * 10

    r = Endless(200, headers=headers)
    http = FakeHttp()
    http.add("GET", URL, r)
    with pytest.raises(DownloadError, match="more than"):
        fetch(URL, str(tmp_path / "a"), 15, "x", http=http)
    assert r.sent <= 30 and os.listdir(tmp_path) == []


def test_odd_answers_of_the_server_are_download_errors(tmp_path):
    http = FakeHttp()
    http.add("GET", URL, FakeResponse(302, headers={"Location": "//["}))
    with pytest.raises(DownloadError):
        fetch(URL, str(tmp_path / "a"), 1, "x", http=http)
    http.add("GET", URL, ValueError(URL))
    with pytest.raises(DownloadError) as e:
        fetch(URL, str(tmp_path / "a"), 1, "x", http=http)
    assert "TOKEN" not in str(e.value)
    long = {"Content-Length": str(len(DATA)), "ETag": f'"{"0" * 32}-{"9" * 5000}"'}
    http.add("GET", URL, FakeResponse(200, content=DATA, headers=long))
    with pytest.raises(DownloadError, match="md5"):
        fetch(URL, str(tmp_path / "a"), len(DATA), "x", http=http)
    long = {"Content-Length": "9" * 5000}
    http.add("GET", URL, FakeResponse(200, content=DATA, headers=long))
    with pytest.raises(DownloadError, match="more than"):
        fetch(URL, str(tmp_path / "a"), 1, "x", http=http)


# --- names and texts from the site


@pytest.mark.parametrize(
    "web",
    ["photo\u202egnp.exe", "a\x7f.pdf", "a\x9b.pdf", "a\u2028.pdf", "\ud800.zip"]
    + [PART_NAME, PART_NAME.upper(), ".humble-state.json"],
)
def test_names_that_hide_something_are_refused(web):
    with pytest.raises(PathError):
        target_path("lib", entry(web), (4096, 255))


@pytest.mark.parametrize(
    "title",
    [".humble-state.json.tmp", ".Humble-Catalog.json.tmp", MOVES_LOG, ".humble-lock"],
)
def test_titles_equal_to_the_tools_own_files_are_refused(title):
    with pytest.raises(PathError):
        target_path("lib", entry(title=title), (4096, 255))


def test_broken_character_in_an_id_is_one_failure(lib):
    bad, good = entry(eid="\ud83d"), entry("b.pdf")
    targets, _, errors = assign_targets(str(lib), [bad, good])
    assert list(targets) == [good.key] and [e for e, _ in errors] == [bad]


def test_site_text_cannot_steer_the_terminal(capsys):
    make_record = logging.getLogRecordFactory()
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    logging.setLogRecordFactory(
        lambda *a, **k: redact._redact_record(make_record(*a, **k))
    )
    try:
        handler = logging.StreamHandler()
        root.handlers[:] = [handler]
        root.setLevel(logging.INFO)
        bad = "T\x1b[2J\rx\nFORGED\u202e"
        logging.getLogger("t").warning("%s: %s", bad, ValueError(bad))
        summary = Summary()
        summary.fail(f"{bad}: failed")
        logging.getLogger("t").error("Failures:\n  " + "\n  ".join(summary.failures))
        logging.getLogger("t").error("%s", "\nABCDE-FGHIJ-KLMNO")
    finally:
        logging.setLogRecordFactory(make_record)
        root.handlers[:] = handlers
        root.setLevel(level)
    err = capsys.readouterr().err
    assert not set("\x1b\r\u202e") & set(err.replace(os.linesep, "\n"))
    assert len(err.splitlines()) == 5 and "\nFORGED" not in err
    assert "KLMNO" not in err


@pytest.mark.parametrize("pid", ["../x", "a?b=c", "a/b", "", "a#b", "a%2e", "a\n"])
def test_item_id_cannot_name_another_page(pid):
    http = FakeHttp()
    site = Site(http, sleep=lambda s: None)
    with pytest.raises(LayoutError):
        site.item(pid)
    with pytest.raises(LayoutError):
        site.sign(pid, None, ["e"])
    assert http.calls == []


def test_deeply_nested_or_odd_page_data_is_a_layout_error(monkeypatch):
    with pytest.raises(LayoutError):
        purchased_product_ids(["text"])

    def too_deep(text):  # how deep is too deep depends on the machine's stack
        raise RecursionError

    monkeypatch.setattr(json, "loads", too_deep)
    with pytest.raises(LayoutError):
        find_value('"k":[[]]', "k")


def test_catalog_save_never_follows_a_link(lib, outside):
    link(lib / (cache.CACHE_NAME + ".tmp"), outside, folder=True)
    cache.save(str(lib / cache.CACHE_NAME), [], [])
    assert os.listdir(outside) == ["secret"]
    assert json.loads((lib / cache.CACHE_NAME).read_bytes())["items"] == []


# --- dates


def test_file_dated_beyond_the_calendar_is_kept_aside(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"old")
    try:
        os.utime(path, (4e11, 4e11))
    except (OSError, OverflowError):
        pytest.skip("this system cannot store such a date")
    kept = rename_aside(str(path))
    assert open(kept, "rb").read() == b"old"  # noqa: SIM115
