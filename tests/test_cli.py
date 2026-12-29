import os

import pytest

from humbledownloader.cli import main


def test_help_exits_cleanly(capsys):
    with pytest.raises(SystemExit) as ex:
        main(["--help"])
    assert ex.value.code == 0
    assert "humbledl" in capsys.readouterr().out


def test_version_matches_the_package_metadata(capsys):
    """__version__ and pyproject.toml are bumped by hand; catch one lagging."""
    from importlib.metadata import version

    with pytest.raises(SystemExit) as ex:
        main(["--version"])
    assert ex.value.code == 0
    assert capsys.readouterr().out.strip() == f"humbledl {version('humbledownloader')}"


def test_cookie_on_another_drive_and_exit_codes(tmp_path, monkeypatch):
    from humbledownloader import cli
    from humbledownloader.run import Summary

    lib = tmp_path / "lib"
    lib.mkdir()
    seen = {}

    def fake_run(library, site, exclude, **options):
        seen.update(library=library, exclude=exclude, **options)
        s = Summary()
        s.counts["skipped"] = 1
        return s

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(cli, "load_session", lambda path: object())
    other_drive = r"Z:\elsewhere\cookies.txt" if os.name == "nt" else "/elsewhere/c.txt"
    cli.main(["list", "-l", str(lib), "-c", other_drive])
    assert seen == {
        "library": str(lib),
        "exclude": {"mac", "linux"},
        "dry_run": True,
        "only": None,
        "use_cache": False,
        "retry_broken": False,
    }
    cli.main(["download", "-l", str(lib), "-c", other_drive, "--use-cache"])
    assert seen["use_cache"] is True and seen["dry_run"] is False


def test_use_cache_with_list_is_refused(capsys):
    with pytest.raises(SystemExit) as ex:
        main(["list", "-l", "x", "-c", "y", "--use-cache"])
    assert ex.value.code == 2
    assert "download only" in capsys.readouterr().err


def test_retry_broken_is_passed_on_and_refused_with_list(tmp_path, monkeypatch, capsys):
    from humbledownloader import cli
    from humbledownloader.run import Summary

    seen = {}
    monkeypatch.setattr(
        cli, "run", lambda *a, **options: seen.update(options) or Summary()
    )
    monkeypatch.setattr(cli, "load_session", lambda path: object())
    cli.main(["download", "-l", str(tmp_path), "-c", "c.txt", "--retry-broken"])
    assert seen["retry_broken"] is True
    with pytest.raises(SystemExit) as ex:
        main(["list", "-l", "x", "-c", "y", "--retry-broken"])
    assert ex.value.code == 2 and "download only" in capsys.readouterr().err


@pytest.fixture
def close_log():
    import logging

    yield
    for h in logging.getLogger().handlers[:]:
        if type(h) is logging.FileHandler:
            logging.getLogger().removeHandler(h)
            h.close()


def test_log_is_appended_with_the_same_text_as_the_screen(
    tmp_path, monkeypatch, capsys, close_log
):
    import logging

    from humbledownloader import cli
    from humbledownloader.run import Summary

    def fake_run(*args, **options):
        s = Summary()
        s.counts["broken at Humble"] = 1
        s.broken.append("B/T/a.zip")
        logging.getLogger("t").warning("link https://cdn.humble.com/a?t=SECRETTOKEN")
        return s

    monkeypatch.setattr(cli, "run", fake_run)
    monkeypatch.setattr(cli, "load_session", lambda path: object())
    log = tmp_path / "humble.log"
    log.write_text("kept\n", encoding="utf-8")
    for command in ("list", "download"):
        cli.main([command, "-l", str(tmp_path), "-c", "c.txt", "--log", str(log)])
    err = capsys.readouterr().err
    text = log.read_text(encoding="utf-8")
    assert text.startswith("kept\n")
    assert "humbledl" in text and " list, " in text and " download, " in text
    for shown in (
        "broken at Humble     1",
        "--retry-broken",
        "B/T/a.zip",
        "<redacted>",
    ):
        assert text.count(shown) >= 2 and shown in err
    assert "SECRETTOKEN" not in text


def test_short_options(tmp_path):
    from humbledownloader.cli import AUTO_LOG, parse_args

    long = "download --library L --cookie C --item I --use-cache --retry-broken --log F"
    short = "download -l L -c C -i I -u -r -o F"
    for extra_long, extra_short in (("", ""), (" --exclude-platform a b", " -x a b")):
        assert parse_args((long + extra_long).split()) == parse_args(
            (short + extra_short).split()
        )
    args = parse_args(["download", "-l", "L", "--cookie-file", "C", "-ur", "-o"])
    assert args.use_cache and args.retry_broken and args.log is AUTO_LOG


@pytest.mark.parametrize("command", ["list", "download"])
@pytest.mark.parametrize("options", ["--log", "-o", "-x mac", "-x mac --log", "-i X"])
def test_command_may_stand_anywhere(command, options):
    from humbledownloader.cli import parse_args

    before = parse_args(f"{command} -l L -c C {options}".split())
    assert before.command == command
    assert parse_args(f"-l L -c C {options} {command}".split()) == before
    assert parse_args(f"-l L {options} {command} -c C".split()) == before


def test_values_named_like_a_command_stay_values():
    from humbledownloader.cli import parse_args

    args = parse_args(["list", "-l", "L", "-c", "C", "-i", "download"])
    assert (args.command, args.item) == ("list", "download")
    args = parse_args(["-l", "L", "-c", "C", "--log", "list", "download"])
    assert (args.command, args.log) == ("download", "list")


def test_automatic_log_names_are_never_shared(tmp_path, monkeypatch):
    from humbledownloader.cli import new_log

    monkeypatch.chdir(tmp_path)
    assert len({new_log() for _ in range(5)}) == 5 == len(os.listdir(tmp_path))


def test_empty_log_name_is_refused(capsys):
    with pytest.raises(SystemExit) as ex:
        main(["list", "-l", "x", "-c", "y", "--log", ""])
    assert ex.value.code == 2 and "--log" in capsys.readouterr().err


def test_log_without_a_name_gets_one(tmp_path, monkeypatch, capsys, close_log):
    import re

    from humbledownloader import cli
    from humbledownloader.run import Summary

    monkeypatch.setattr(cli, "run", lambda *args, **options: Summary())
    monkeypatch.setattr(cli, "load_session", lambda path: object())
    monkeypatch.chdir(tmp_path)
    cli.main(["list", "--log", "-l", str(tmp_path), "-c", "c.txt"])
    (name,) = os.listdir(tmp_path)
    assert re.fullmatch(r"humbledl-\d{8}-\d{6}\.log", name)
    assert name in capsys.readouterr().err
    assert "Summary" in (tmp_path / name).read_text(encoding="utf-8")


def test_crash_with_a_full_disk_stays_redacted(
    tmp_path, capsys, close_log, monkeypatch
):
    import logging
    import sys
    import threading

    from humbledownloader import redact

    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    redact.install(logging.INFO)
    redact.log_to_file(str(tmp_path / "l.txt"), "t")

    def full():
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(logging.getLogger().handlers[-1], "flush", full)
    try:
        raise RuntimeError("boom https://x/a?t=SECRETTOKEN")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())
    err = capsys.readouterr().err
    assert "could not be written" in err and "SECRETTOKEN" not in err
    monkeypatch.undo()


def test_crash_reaches_the_log(tmp_path, capsys, close_log):
    import logging
    import sys

    from humbledownloader import redact

    hooks = sys.excepthook, __import__("threading").excepthook
    try:
        redact.install(logging.INFO)
        redact.log_to_file(str(tmp_path / "l.txt"), "t")
        try:
            raise RuntimeError("boom https://x/a?t=SECRETTOKEN")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
    finally:
        sys.excepthook, __import__("threading").excepthook = hooks
    text = (tmp_path / "l.txt").read_text(encoding="utf-8")
    assert "RuntimeError: boom" in text and "SECRETTOKEN" not in text


def test_log_that_cannot_be_written_exits_1(tmp_path, capsys):
    from humbledownloader import cli

    with pytest.raises(SystemExit) as ex:
        cli.main(["list", "-l", str(tmp_path), "-c", "c.txt", "--log", str(tmp_path)])
    assert ex.value.code == 1
    assert "log file cannot be written" in capsys.readouterr().err


def test_missing_catalog_exits_1(tmp_path, monkeypatch, capsys):
    from humbledownloader import cli

    monkeypatch.setattr(cli, "load_session", lambda path: object())
    with pytest.raises(SystemExit) as ex:
        cli.main(["download", "-l", str(tmp_path), "-c", "c.txt", "--use-cache"])
    assert ex.value.code == 1
    assert "Run `humbledl list` first" in capsys.readouterr().err


def test_session_lost_exits_1(tmp_path, monkeypatch):
    from humbledownloader import cli
    from humbledownloader.site import SessionLost

    def lost(path):
        raise SessionLost("gone")

    monkeypatch.setattr(cli, "load_session", lost)
    with pytest.raises(SystemExit) as ex:
        cli.main(["download", "-l", str(tmp_path), "-c", "c.txt"])
    assert ex.value.code == 1


def test_cloudflare_block_exits_1_without_the_cookie_hint(
    tmp_path, monkeypatch, capsys
):
    from humbledownloader import cli
    from humbledownloader.site import Blocked

    def blocked(path):
        raise Blocked("POST /home/library: HTTP 403")

    monkeypatch.setattr(cli, "load_session", blocked)
    with pytest.raises(SystemExit) as ex:
        cli.main(["list", "-l", str(tmp_path), "-c", "c.txt"])
    assert ex.value.code == 1
    err = capsys.readouterr().err
    assert "Cloudflare blocked the request" in err
    assert "Export" not in err


def test_cookie_file_error_exits_1_with_one_hint(tmp_path, capsys):
    from humbledownloader import cli

    lib = tmp_path / "lib"
    lib.mkdir()
    with pytest.raises(SystemExit) as ex:
        cli.main(["list", "-l", str(lib), "-c", str(tmp_path / "typo.txt")])
    assert ex.value.code == 1
    err = capsys.readouterr().err
    assert "cannot be read" in err and "Session lost" not in err
    assert err.count("Export the humblebundle.com cookies again") == 1


def test_summary_shows_newer_and_current_counts(caplog):
    import logging

    from humbledownloader.cli import print_summary
    from humbledownloader.run import Summary

    s = Summary()
    s.counts.update({"downloaded": 1, "newer than catalog": 2, "already current": 1})
    with caplog.at_level(logging.INFO):
        print_summary(s, dry_run=False)
    assert "newer than catalog   2" in caplog.text
    assert "already current      1" in caplog.text
