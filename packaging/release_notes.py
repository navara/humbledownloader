"""Print the section of CHANGELOG.md for one version; exit 1 when there is none.

The release workflow uses it for the text of the release page.
"""

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).parent.parent / "CHANGELOG.md"


def section(text, version):
    m = re.search(
        rf"^## {re.escape(version)}(?: [^\n]*)?\n(.*?)(?=^## |\Z)",
        text,
        re.MULTILINE | re.DOTALL,
    )
    # a release page shows every line break: join the wrapped lines
    return re.sub(r"(?<=\S)\n +(?=[^\s-])", " ", m[1].strip()) if m else ""


if __name__ == "__main__":
    notes = section(CHANGELOG.read_text(encoding="utf-8"), sys.argv[1])
    if not notes:
        sys.exit(f"CHANGELOG.md has no notes for version {sys.argv[1]}")
    sys.stdout.reconfigure(encoding="utf-8")
    print(notes)
