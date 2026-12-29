import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

import humbledownloader
from humbledownloader import lock
from humbledownloader.lock import LOCK_NAME, LibraryLocked, Lock

SRC = str(Path(humbledownloader.__file__).parent.parent)
HOLD = """
import sys
from humbledownloader.lock import Lock
with Lock(sys.argv[1]):
    print("locked", flush=True)
    sys.stdin.read()
"""
COUNT = """
import sys
from pathlib import Path
from humbledownloader.lock import LibraryLocked, Lock
counter = Path(sys.argv[2])
done = 0
while done < 60:
    try:
        with Lock(sys.argv[1]):
            n = int(counter.read_text())
            counter.write_text(str(n + 1))
            done += 1
    except LibraryLocked as e:
        if "delete the file" in str(e):
            raise
"""


def start(code, *args):
    return subprocess.Popen(
        [sys.executable, "-c", code, *map(str, args)],
        env={**os.environ, "PYTHONPATH": SRC},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def test_running_process_holds_the_lock_and_a_killed_one_does_not(tmp_path):
    p = start(HOLD, tmp_path)
    try:
        assert p.stdout.readline() == "locked\n"
        pid = (tmp_path / LOCK_NAME).read_text()  # a venv's python.exe starts another
        with pytest.raises(LibraryLocked, match="working on this") as e, Lock(tmp_path):
            pass
        assert f"process {pid.replace(' ', ' on ')}" in str(e.value)
        os.kill(int(pid.split()[0]), 9)
        p.wait(10)
        assert (tmp_path / LOCK_NAME).exists()  # left behind, stops nobody
        with Lock(tmp_path):
            assert (tmp_path / LOCK_NAME).read_text() == own_name()
        assert not (tmp_path / LOCK_NAME).exists()
    finally:
        p.kill()
        p.communicate()


def own_name(pid=None):
    return f"{pid or os.getpid()} {lock._this_system()}"


@pytest.mark.parametrize("content", ["", "1 " + lock._this_system()])
def test_leftover_file_of_this_system_is_taken_over(tmp_path, monkeypatch, content):
    monkeypatch.setattr(lock.time, "sleep", lambda s: None)
    (tmp_path / LOCK_NAME).write_text(content, encoding="utf-8")
    with Lock(tmp_path):
        assert (tmp_path / LOCK_NAME).read_text(encoding="utf-8") == own_name()
        with pytest.raises(LibraryLocked, match="working on this"), Lock(tmp_path):
            pass
        assert (tmp_path / LOCK_NAME).read_text(encoding="utf-8") == own_name()
    assert not (tmp_path / LOCK_NAME).exists()


@pytest.mark.parametrize(
    "content, shown",
    [
        (b"1234", "process 1234)"),  # a run of version 1.0.x
        (b"1234 linux-elsewhere", "process 1234 on linux-elsewhere)"),
        (b"\xff\xfe\x00", "process ?)"),
        (b"12\n\x1b[2J", "process ?)"),
        (b"x" * 10000, "process ?)"),
    ],
)
def test_file_of_another_system_or_version_stops_the_run(tmp_path, content, shown):
    (tmp_path / LOCK_NAME).write_bytes(content)
    with pytest.raises(LibraryLocked, match="delete the file") as e, Lock(tmp_path):
        pass
    assert shown in str(e.value)
    assert (tmp_path / LOCK_NAME).read_bytes() == content


@pytest.mark.skipif(os.name == "nt", reason="removed while open on POSIX only")
def test_lock_file_that_cannot_be_removed_does_not_hide_the_result(
    tmp_path, monkeypatch, caplog
):
    def refuse(path):
        raise PermissionError(13, "in use", str(path))

    with pytest.raises(KeyError), Lock(tmp_path):
        monkeypatch.setattr(lock.os, "remove", refuse)
        raise KeyError("the real reason")
    assert "stays behind" in caplog.text
    monkeypatch.undo()
    with Lock(tmp_path):  # and it stops nobody
        pass


def test_only_one_of_several_processes_is_in_at_a_time(tmp_path):
    counter = tmp_path / "counter"
    counter.write_text("0")
    processes = [start(COUNT, tmp_path, counter) for _ in range(4)]
    for p in processes:
        p.communicate(timeout=60)
    assert [p.returncode for p in processes] == [0] * 4
    assert counter.read_text() == "240"


def test_new_file_carries_the_name_before_it_is_locked(tmp_path, monkeypatch):
    real, seen = lock._try_lock, []

    def look(fd):
        seen.append((tmp_path / LOCK_NAME).read_text(encoding="utf-8"))
        real(fd)

    monkeypatch.setattr(lock, "_try_lock", look)
    with Lock(tmp_path):
        assert seen == [own_name()]


def test_drive_without_locks_goes_by_the_file(tmp_path, monkeypatch):
    def unsupported(fd):
        raise OSError(errno.ENOLCK, "no locks available")

    monkeypatch.setattr(lock, "_try_lock", unsupported)
    with (
        Lock(tmp_path),
        pytest.raises(LibraryLocked, match="delete the file"),
        Lock(tmp_path),
    ):
        pass
    assert not (tmp_path / LOCK_NAME).exists()
