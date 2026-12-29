import argparse
import datetime
import itertools
import logging
import os
import sys

from . import __version__, redact
from .cache import CacheError
from .flight import LayoutError
from .lock import LibraryLocked
from .run import run
from .site import (
    Blocked,
    Challenge,
    CookieFileError,
    RateLimited,
    SessionLost,
    Site,
    SiteError,
    load_session,
)
from .state import StateError

logger = logging.getLogger(__name__)

DEFAULT_EXCLUDE = ["mac", "linux"]
COMMANDS = ["list", "download"]
AUTO_LOG = object()  # --log without a file name; an empty name stays an error


def parse_args(args):
    parser = argparse.ArgumentParser(
        prog="humbledl",
        usage="humbledl [-h] [--version] {list,download} -l LIBRARY -c COOKIE_FILE "
        "[-x [PLATFORM ...]] [-i ITEM] [-u] [-r] [-o [FILE]]",
        description="Download your Humble Bundle library from the Humble website.",
    )
    parser.add_argument(
        "--version", action="version", version=f"humbledl {__version__}"
    )
    parser.add_argument(
        "command",
        choices=COMMANDS,
        help="list: show what would be adopted and downloaded (changes no files, "
        "saves what it read for --use-cache); "
        "download: adopt existing files and download the rest",
    )
    parser.add_argument("-l", "--library", required=True, help="library folder")
    parser.add_argument(
        "-c",
        "--cookie-file",
        "--cookie",
        required=True,
        help="Netscape cookie export of humblebundle.com",
    )
    parser.add_argument(
        "-x",
        "--exclude-platform",
        nargs="*",
        default=DEFAULT_EXCLUDE,
        help="platforms to skip (default: mac linux); "
        "seen values: windows mac linux ebook audio video android image other",
    )
    parser.add_argument(
        "-i",
        "--item",
        help="only items whose title contains this text (all pages are still read, "
        "except with --use-cache)",
    )
    parser.add_argument(
        "-u",
        "--use-cache",
        action="store_true",
        help="download only: use the library as the last list or download read it, "
        "without reading it again",
    )
    parser.add_argument(
        "-r",
        "--retry-broken",
        action="store_true",
        help="download only: try again files found broken on Humble's server before",
    )
    parser.add_argument(
        "-o",
        "--log",
        nargs="?",
        const=AUTO_LOG,
        metavar="FILE",
        help="also append everything the tool prints to this file, with times "
        "(without FILE: humbledl-<date>-<time>.log in the current folder)",
    )
    # -o and -x would take a command that follows them for their own value
    found = [n for n, a in enumerate(args) if a in COMMANDS]
    if len(found) == 1:
        args = [args[found[0]], *args[: found[0]], *args[found[0] + 1 :]]
    parsed = parser.parse_args(args)
    if parsed.use_cache and parsed.command == "list":
        parser.error("--use-cache works with download only")
    if parsed.retry_broken and parsed.command == "list":
        parser.error("--retry-broken works with download only")
    if parsed.log == "":
        parser.error("--log got an empty file name")
    return parsed


def new_log():
    """Create humbledl-<date>-<time>.log in the current folder, with -1, -2 and so on
    when another run took the name in the same second."""
    stem = f"humbledl-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    for n in itertools.count():
        name = f"{stem}-{n}.log" if n else f"{stem}.log"
        try:
            open(name, "x").close()
        except FileExistsError:
            continue
        return name


def print_summary(summary, dry_run):
    c = summary.counts
    lines = ["", "Summary:"]
    for label in (
        "skipped",
        "adopted",
        "downloaded",
        "updated",
        "already current",
        "newer than catalog",
        "moved",
        "would move",
        "conflicts",
        "would download",
        "would update",
        "excluded",
        "items without files",
        "broken at Humble",
        "failed",
    ):
        if c.get(label):
            lines.append(f"  {label:<20} {c[label]}")
    gb = (summary.pending_bytes if dry_run else summary.downloaded_bytes) / 1e9
    lines.append(f"  {'to download' if dry_run else 'downloaded'}: {gb:.1f} GB")
    logger.info("\n".join(lines))
    if summary.broken:
        logger.warning(
            "Broken on Humble's server, not tried again (download --retry-broken "
            "does):\n  " + "\n  ".join(summary.broken)
        )
    if summary.failures:
        logger.error("Failures:\n  " + "\n  ".join(summary.failures))


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    redact.install(logging.INFO)
    if args.log:
        try:
            if args.log is AUTO_LOG:
                args.log = new_log()
            redact.log_to_file(args.log, f"humbledl {__version__} {args.command}")
        except OSError as e:
            logger.error("The log file cannot be written: %s", e)
            sys.exit(1)
        logger.info("Log file: %s", os.path.abspath(args.log))
    library = os.path.abspath(args.library)
    if not os.path.isdir(library):
        logger.error("Library folder %s does not exist", library)
        sys.exit(1)
    cookie = os.path.abspath(args.cookie_file)
    if os.path.normcase(cookie).startswith(os.path.normcase(os.path.join(library, ""))):
        logger.warning(
            "Note: the cookie file is inside the library; it travels with any copy "
            "or backup of the library"
        )
    exclude = {p.lower() for p in args.exclude_platform}
    dry_run = args.command == "list"
    try:
        site = Site(load_session(cookie))
        summary = run(
            library,
            site,
            exclude,
            dry_run=dry_run,
            only=args.item,
            use_cache=args.use_cache,
            retry_broken=args.retry_broken,
        )
    except CookieFileError as e:
        logger.error("%s. Export the humblebundle.com cookies again.", e)
        sys.exit(1)
    except SessionLost as e:
        logger.error("Session lost (%s). Export the humblebundle.com cookies again.", e)
        sys.exit(1)
    except Blocked as e:
        logger.error(
            "%s: Cloudflare blocked the request. This is not a session problem; new "
            "cookies will not help.",
            e,
        )
        sys.exit(1)
    except Challenge as e:
        logger.error("%s. Try again later; this tool does not solve browser checks.", e)
        sys.exit(1)
    except RateLimited as e:
        logger.error("%s: Humble asks to slow down. Try again later.", e)
        sys.exit(1)
    except (
        LayoutError,
        SiteError,
        StateError,
        CacheError,
        LibraryLocked,
        OSError,
    ) as e:
        logger.error("%s", e)
        sys.exit(1)
    except KeyboardInterrupt:
        logger.error("Interrupted")
        sys.exit(1)
    print_summary(summary, dry_run)
    if summary.counts.get("failed"):
        sys.exit(1)
