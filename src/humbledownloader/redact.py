"""Keep secrets out of everything the tool prints, tracebacks included.

Signed download URLs carry their token in the query string (`?t=...`), the session
lives in cookies, and library data can carry product keys. requests and urllib3
put URLs into exception and warning text, so formatting our own messages
carefully is not enough. install() redacts every log record when it is created
(so every handler sees only redacted text), uncaught exceptions in the main
thread and in other threads, and warnings.
"""

import datetime
import logging
import re
import sys
import threading
import traceback

from .paths import HIDDEN_CHARS, check_regular

# any query string after a URL or a bare path ("': /humblebundle/a.pdf?t=...")
URL_QUERY = re.compile(r"((?:https?://|(?<![\w.~-])/)[^\s?#\"'<>]*)\?[^\s\"'<>)]*")
# any other query holding a "=", wherever it starts (a quote in the path, no scheme)
QUERY = re.compile(r"\?(?=[^\s\"'<>)]*=)[^\s\"'<>)]*")
COOKIE_PAIR = re.compile(
    r"((?:ory_session_|csrf_token_)\w*['\"]?\s*[:=]\s*['\"]?)[^;\s'\"]+"
)
COOKIE_HEADER = re.compile(r"((?:set-)?cookie['\"]?\s*[:=]\s*)[^\r\n]*", re.IGNORECASE)
KEY_FIELD = re.compile(
    r"(['\"]?(?:keyFormatted|redemptionData)['\"]?\s*[:=]\s*)[^\r\n]*", re.IGNORECASE
)
# product keys like ABCDE-FGHIJ-KLMNO; at least one letter, not part of a longer
# dash-joined token (so UUIDs and version strings stay readable)
PRODUCT_KEY = re.compile(
    r"(?<![\w-])(?=[A-Z0-9-]*[A-Z])[A-Z0-9]{3,6}(?:-[A-Z0-9]{3,6}){2,}(?![\w-])"
)


def redact(text):
    text = URL_QUERY.sub(r"\1?<redacted>", text)
    text = QUERY.sub("?<redacted>", text)
    text = COOKIE_HEADER.sub(r"\1<redacted>", text)
    text = COOKIE_PAIR.sub(r"\1<redacted>", text)
    text = KEY_FIELD.sub(r"\1<redacted>", text)
    return PRODUCT_KEY.sub("<redacted>", text)


def _escape(text, keep=""):
    """Control characters made visible: site text must not steer the terminal."""
    return HIDDEN_CHARS.sub(
        lambda m: m[0] if m[0] in keep else m[0].encode("unicode_escape").decode(),
        text,
    )


def one_line(text):
    """For site text inside a message: no line breaks either. Redacted first, since
    an escaped character next to a key would hide it."""
    return _escape(redact(text))


def _redact_record(record):
    if isinstance(record.args, tuple):
        record.args = tuple(
            one_line(str(a)) if isinstance(a, (str, BaseException)) else a
            for a in record.args
        )
    record.msg = _escape(redact(record.getMessage()), keep="\n\t")
    record.args = None
    if record.exc_info:
        record.exc_text = redact(
            "".join(traceback.format_exception(*record.exc_info))
        ).rstrip()
        record.exc_info = None
    elif record.exc_text:
        record.exc_text = redact(record.exc_text)
    if record.stack_info:
        record.stack_info = redact(record.stack_info)
    return record


_installed = False


def install(level=logging.INFO, stream=None):
    """Log to stderr; redact every record, uncaught exception and warning."""
    global _installed
    if not _installed:
        make_record = logging.getLogRecordFactory()
        logging.setLogRecordFactory(
            lambda *a, **k: _redact_record(make_record(*a, **k))
        )
        _installed = True
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.captureWarnings(True)

    def excepthook(exc_type, exc, tb):
        text = redact("".join(traceback.format_exception(exc_type, exc, tb)))
        text = _escape(text, keep="\n\t")
        sys.stderr.write(text)
        for h in root.handlers:
            if isinstance(h, logging.FileHandler):
                try:
                    h.stream.write(text)
                    h.flush()
                except (OSError, ValueError):
                    # raising here would make Python print the unredacted original
                    sys.stderr.write("The log file could not be written\n")

    def thread_hook(args):
        excepthook(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = excepthook
    threading.excepthook = thread_hook


def log_to_file(path, title):
    """Append everything logged from now on to `path` too, after a line with `title`."""
    check_regular(path)
    handler = logging.FileHandler(path, encoding="utf-8", errors="backslashreplace")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    now = datetime.datetime.now().astimezone().isoformat(" ", "seconds")
    handler.stream.write(f"\n=== {title}, {now}\n")
    logging.getLogger().addHandler(handler)
