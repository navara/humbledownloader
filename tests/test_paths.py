import os

import pytest

from humbledownloader import paths
from humbledownloader.catalog import FileEntry
from humbledownloader.paths import (
    PathError,
    add_suffix,
    assign_targets,
    check_component,
    clean_name,
    target_path,
)

LIB = os.path.abspath("lib")
LIMITS = (260, 255)


def entry(
    product="Bundle", ent="Book", web="book.pdf", md5="a" * 32, key="k", eid="e1"
):
    return FileEntry("p1", product, eid, ent, key, "ebook", web, 10, md5)


@pytest.mark.parametrize(
    "title, folder",
    [
        # folder names as hbd created them
        (
            "Humble Book Bundle: Lantern Keeper's Night Library",
            "Humble Book Bundle - Lantern Keepers Night Library",
        ),
        (
            "Humble Tabletop Bundle: Sky Isles – Ships, Storms, Charts and more",
            "Humble Tabletop Bundle - Sky Isles  Ships Storms Charts and more",
        ),
        ("Humble Desk & Pocket Bundle 7", "Humble Desk  Pocket Bundle 7"),
        ("Far Away: Ω Edition Android", "Far Away - Ω Edition Android"),
        ("C++ Primer", "C__ Primer"),
        ("Ends with dots...", "Ends with dots"),
        ("Dot then space . ", "Dot then space"),
    ],
)
def test_clean_name(title, folder):
    assert clean_name(title) == folder


@pytest.mark.parametrize(
    "name", ["", "..", "CON", "nul.txt", "a.", "a ", "a:b", "a\x01"]
)
def test_check_component_rejects(name):
    with pytest.raises(PathError):
        check_component(name)


def test_target_path_uses_file_name_without_publisher_prefix():
    p = target_path(LIB, entry(product="B: X", web="publisher/game.zip"), LIMITS)
    assert p == os.path.join(LIB, "B - X", "Book", "game.zip")


def test_target_path_too_long():
    e = entry(web="a-name-longer-than-the-temporary-one.pdf")
    length = len(target_path(LIB, e, LIMITS))
    target_path(LIB, e, (length + 1, 255))  # the limit counts a closing NUL
    with pytest.raises(PathError, match="path too long"):
        target_path(LIB, e, (length, 255))


@pytest.mark.parametrize("length", range(1, 13))
def test_the_temporary_file_needs_no_more_room_than_a_part_suffix(length):
    e = entry(web="x" * length)
    path = target_path(LIB, e, (4096, 255))
    assert target_path(LIB, e, (len(path) + len(".part") + 1, 255)) == path
    folder = len(os.path.dirname(path))
    with pytest.raises(PathError, match="path too long"):  # no room for ".part" itself
        target_path(LIB, e, (folder + len(".part") + 1, 255))


def test_long_path_is_fine_where_the_system_takes_it():
    e = entry(product="x" * 200, ent="y" * 200)
    with pytest.raises(PathError, match="README"):
        target_path(LIB, e, LIMITS)
    assert len(target_path(LIB, e, (4096, 255))) > 400


def test_name_too_long():
    target_path(LIB, entry(web="x" * 255), (4096, 255))
    with pytest.raises(PathError, match="name too long"):
        target_path(LIB, entry(web="x" * 256), (4096, 255))
    with pytest.raises(PathError, match="name too long"):
        target_path(LIB, entry(ent="x" * 256), (4096, 255))


def test_add_suffix_cuts_the_stem_only_where_needed():
    folder = os.path.join(LIB, "a.b")
    short = add_suffix(os.path.join(folder, "book.pdf"), "_old-1", (4096, 255))
    assert short == os.path.join(folder, "book_old-1.pdf")
    path = os.path.join(folder, "x" * 246 + ".pdf")
    name = os.path.basename(add_suffix(path, "_old-1", (4096, 255)))
    assert name == "x" * 245 + "_old-1.pdf"
    cut = add_suffix(path, "_old-1", (260, 255))
    assert len(cut) == 259 and cut.endswith("x_old-1.pdf")


def test_name_length_is_in_units_of_the_system():
    e = entry(ent="\u00e9" * 128)  # 256 bytes in UTF-8
    if os.name == "nt":
        target_path(LIB, e, (4096, 255))
    else:
        with pytest.raises(PathError, match="name too long"):
            target_path(LIB, e, (4096, 255))


@pytest.mark.skipif(os.name != "nt", reason="Windows switch")
@pytest.mark.parametrize("enabled, limit", [(True, 32767), (False, 260)])
def test_limits_follow_the_windows_switch(monkeypatch, enabled, limit):
    monkeypatch.setattr(paths, "_long_paths_enabled", lambda: enabled)
    assert paths.path_limits(LIB) == (limit, 255)


@pytest.mark.skipif(os.name != "nt", reason="Windows switch")
def test_windows_switch_not_set_means_off(monkeypatch):
    import winreg

    def missing(*args):
        raise FileNotFoundError

    monkeypatch.setattr(winreg, "QueryValueEx", missing)
    assert paths._long_paths_enabled() is False


@pytest.mark.skipif(os.name == "nt", reason="POSIX limits")
def test_limits_come_from_the_file_system(tmp_path, monkeypatch):
    assert paths.path_limits(tmp_path)[0] > 260
    monkeypatch.setattr(os, "pathconf", lambda path, name: -1)
    assert paths.path_limits(tmp_path) == (32767, 255)


def test_empty_title_is_an_error():
    with pytest.raises(PathError):
        target_path(LIB, entry(product="!!!"), LIMITS)


def test_assign_targets_shares_same_md5_and_reports_conflicts(tmp_path):
    lib = str(tmp_path)
    a = entry(eid="e1")
    b = entry(eid="e2")  # same path, same md5: shared
    c = entry(web="other.pdf", md5="b" * 32, eid="e3")
    d = entry(web="OTHER.pdf", md5="c" * 32, eid="e4")  # same path on NTFS, other md5
    bad = entry(ent="CON", eid="e5")
    targets, conflicts, errors = assign_targets(lib, [a, b, c, d, bad])
    assert (
        targets[a.key]
        == targets[b.key]
        == os.path.join(lib, "Bundle", "Book", "book.pdf")
    )
    assert c.key not in targets and d.key not in targets
    assert len(conflicts) == 1 and len(next(iter(conflicts.values()))) == 2
    assert [e.key for e, _ in errors] == [bad.key]


@pytest.mark.parametrize("name", ["COM¹", "CONIN$", "CON .txt", "lpt1.pdf"])
def test_check_component_rejects_other_reserved_forms(name):
    with pytest.raises(PathError):
        check_component(name)


def test_check_component_works_where_os_path_is_posixpath(monkeypatch):
    import posixpath

    monkeypatch.setattr(paths.os, "path", posixpath)
    check_component("book.pdf")
    with pytest.raises(PathError):
        check_component("CONIN$")


def test_share_root_library_works():
    p = target_path("\\server\\share", entry(), LIMITS)
    assert p.endswith(os.path.join("Bundle", "Book", "book.pdf"))
