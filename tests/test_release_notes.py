import importlib.util
from pathlib import Path

from humbledownloader import __version__

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location(
    "release_notes", ROOT / "packaging" / "release_notes.py"
)
release_notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_notes)


def test_this_version_has_notes():
    text = release_notes.CHANGELOG.read_text(encoding="utf-8")
    assert release_notes.section(text, __version__)


def test_section_ends_at_the_next_version():
    text = "# C\n\n## 1.1.0 (x)\n\n### New\n\n- a\n\n## 1.0.0\n\n- b\n"
    assert release_notes.section(text, "1.1.0") == "### New\n\n- a"
    assert release_notes.section(text, "1.0.0") == "- b"
    assert release_notes.section(text, "1.1") == ""


def test_wrapped_lines_are_joined():
    text = "## 1.0.0\n\n- one\n  two\n- three\n  - four\n\nfive\n"
    joined = "- one two\n- three\n  - four\n\nfive"
    assert release_notes.section(text, "1.0.0") == joined
