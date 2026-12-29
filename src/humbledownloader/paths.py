"""Where a catalog file lives on disk: `<library>/<product>/<entitlement>/<file>`."""

import errno
import ntpath
import os
import re
import stat
import unicodedata

# Windows refuses these names, with or without an extension
RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{p}{n}" for p in ("COM", "LPT") for n in "123456789¹²³"
}
BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# control characters, line separators, and characters that reverse the text direction
# and so can hide a file's real extension
HIDDEN_CHARS = re.compile(
    "[\x00-\x1f\x7f-\x9f\u061c\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
# a download until it is checked, in the target's folder; short, so that it needs no more
# room than "<file>.part" would
PART_NAME = ".part"
OWN_PREFIX = ".humble"  # names the tool keeps for its own files
MAX_PATH = 260  # classic Windows limit; Explorer and many tools still enforce it
LONG_MAX_PATH = 32767  # Windows with long paths switched on
MAX_NAME = 255  # one file or folder name, on NTFS and nearly everywhere else


class PathError(Exception):
    pass


def clean_name(dirty):
    """Folder name from a title, as hbd made them (existing folders depend on it).

    hbd could leave a trailing space after removing trailing dots, which Windows
    drops silently; strip until stable so the computed name equals the real one.
    """
    allowed = (" ", "_", ".", "-", "[", "]")
    name = "".join(
        c
        for c in dirty.replace("+", "_").replace(":", " -")
        if c.isalpha() or c.isdigit() or c in allowed
    )
    prev = None
    while name != prev:
        prev = name
        name = name.strip().rstrip(".")
    return name


def check_component(name):
    if not name or name in (".", ".."):
        raise PathError(f"empty or relative name {name!r}")
    if BAD_CHARS.search(name):
        raise PathError(f"illegal character in {name!r}")
    if HIDDEN_CHARS.search(name):
        raise PathError(f"control character in {name!r}")
    if name.lower().startswith(OWN_PREFIX + "-") or name.lower() == PART_NAME:
        raise PathError(f"{name!r} is a name this tool uses itself")
    if name[-1] in " .":
        raise PathError(f"trailing dot or space in {name!r}")
    if name.split(".")[0].strip().upper() in RESERVED:
        raise PathError(f"reserved name {name!r}")


def _long_paths_enabled():
    """The Windows switch for long paths; python.exe and the packaged humbledl.exe
    declare the support that is needed besides it."""
    import winreg

    key = r"SYSTEM\CurrentControlSet\Control\FileSystem"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            return winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except OSError:  # not set: off
        return False


def path_limits(library):
    """(path, name): what the system takes for files in the existing folder `library`.

    The path limit counts a closing NUL, the name limit does not. Both are in the
    units of `_length`.
    """
    if os.name == "nt":
        return LONG_MAX_PATH if _long_paths_enabled() else MAX_PATH, MAX_NAME
    longest = os.pathconf(library, "PC_PATH_MAX")
    name = os.pathconf(library, "PC_NAME_MAX")
    # -1: the system states no limit
    return longest if longest > 0 else LONG_MAX_PATH, name if name > 0 else MAX_NAME


def _length(text):
    """Length as the system counts it: UTF-16 units on Windows, bytes elsewhere."""
    if os.name == "nt":
        return len(text.encode("utf-16-le", "surrogatepass")) // 2
    return len(text.encode("utf-8", "surrogatepass"))


def part_path(target):
    return os.path.join(os.path.dirname(target), PART_NAME)


def _under(path, root):
    return os.path.normcase(path).startswith(
        os.path.normcase(os.path.join(root, ""))  # works for share roots too
    )


def check_inside(library, path):
    """Refuse a path that a link or junction in the library leads out of it."""
    if not _under(os.path.realpath(path), os.path.realpath(library)):
        raise PathError(f"{path!r} leads out of the library through a link")


def _encodable(text):
    """False for half a surrogate pair, which neither files nor system calls take."""
    try:
        text.encode()
    except UnicodeEncodeError:
        return False
    return True


def recorded_path(library, relative):
    """Full path of a file from the state file, which others may have edited.
    Links on the way are not looked at: see check_inside."""
    parts = re.split(r"[\\/]" if os.name == "nt" else "/", relative)
    if (
        os.path.isabs(relative)
        or ntpath.splitdrive(relative)[0]
        or any(p in ("", ".", "..") for p in parts)
        or HIDDEN_CHARS.search(relative)
        or not _encodable(relative)
    ):
        raise PathError(f"recorded path {relative!r} is not inside the library")
    return os.path.join(library, relative)


def open_new(path):
    """Binary file for writing at one of the tool's own temporary names. A leftover is
    removed first; a link planted there is removed too, never followed."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags, 0o666), "wb")


def check_regular(path):
    """Refuse a link (hard links too), folder or device where one of the tool's own
    files belongs."""
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(found.st_mode) or found.st_nlink > 1:
        raise OSError(errno.EINVAL, "is a link or not a regular file; remove it", path)


def _check_length(path, names, limits):
    max_path, max_name = limits
    for n in names:
        if _length(n) > max_name:
            raise PathError(f"name too long ({_length(n)}, limit {max_name}): {n!r}")
    if _length(path) >= max_path:
        hint = "; see 'path too long' in the README" if max_path == MAX_PATH else ""
        raise PathError(
            f"path too long ({_length(path)}, limit {max_path - 1}): {path!r}{hint}"
        )


def add_suffix(path, suffix, limits):
    """`path` with `suffix` before the extension, the stem cut where the result would
    be too long for the system."""
    stem, ext = os.path.splitext(path)
    folder, stem = os.path.split(stem)
    while True:
        name = stem + suffix + ext
        candidate = os.path.join(folder, name)
        if len(stem) <= 1 or (
            _length(name) <= limits[1] and _length(candidate) < limits[0]
        ):
            return candidate
        stem = stem[:-1]


def target_path(library, entry, limits):
    """Path of a file; `limits` comes from `path_limits`."""
    parts = [
        clean_name(entry.product_title),
        clean_name(entry.entitlement_title),
        entry.file_name,
    ]
    for p in parts:
        check_component(p)
    if not _encodable(entry.key + entry.product_entitlement_id):
        raise PathError(f"broken character in {entry.key!r}")
    root = os.path.abspath(library)
    path = os.path.abspath(os.path.join(root, *parts))
    if not _under(path, root):
        raise PathError(f"{path!r} is outside the library")
    _check_length(path, parts, limits)
    _check_length(part_path(path), [], limits)
    return path


def collision_key(path):
    """Same file on this filesystem: NTFS treats names case-insensitively; also
    compare Unicode-normalised."""
    return os.path.normcase(unicodedata.normalize("NFC", path))


def _portable_key(path):
    """Same name on NTFS, on every OS: the library must stay usable on Windows."""
    return ntpath.normcase(unicodedata.normalize("NFC", path))


def assign_targets(library, entries):
    """Map entries to paths.

    Returns (targets, conflicts, errors):
    - targets: {entry.key: path} for every usable entry; entries that resolve to
      the same path with the same md5 share it
    - conflicts: {path: [entries]} where one path would get different contents;
      none of those entries gets a target
    - errors: [(entry, message)] for names that cannot be used
    """
    limits = path_limits(library)
    by_path = {}
    errors = []
    for e in entries:
        try:
            path = target_path(library, e, limits)
        except PathError as err:
            errors.append((e, str(err)))
            continue
        by_path.setdefault(_portable_key(path), (path, []))[1].append(e)
    targets, conflicts = {}, {}
    for path, group in by_path.values():
        if len({e.md5 for e in group}) > 1:
            conflicts[path] = group
            continue
        for e in group:
            targets[e.key] = path
    return targets, conflicts, errors
