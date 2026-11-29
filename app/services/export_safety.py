"""Protect exported spreadsheet cells and ZIP member names."""

import re
from unicodedata import category, normalize

_FILENAME_DELIMITERS = re.compile(r'[<>:"/\\|?*]')
_CSV_WHITESPACE = "\t\r\n"


def _without_invisible_controls(text: str, *, preserve: str = "") -> str:
    return "".join(
        character for character in text
        if character in preserve or category(character) not in ("Cc", "Cf", "Cs")
    )


def safe_cell(value: object) -> str:
    text = "" if value is None else _without_invisible_controls(str(value), preserve=_CSV_WHITESPACE)
    normalized = normalize("NFKC", text)
    leading = normalized[:len(normalized) - len(normalized.lstrip())]
    if any(character in leading for character in _CSV_WHITESPACE) or normalized.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _filename_text(value: object) -> str:
    text = _without_invisible_controls(str(value))
    text = _FILENAME_DELIMITERS.sub("_", text).replace("..", "_")
    return text.strip(" .")


def safe_filename(name: str, student_id: int, job: str) -> str:
    def chunk(value: str) -> str:
        return _filename_text(value).encode("utf-8")[:72].decode("utf-8", errors="ignore").rstrip(" .") or "resume"

    return f"{chunk(name)}_{student_id}_{chunk(job)}.docx"


def safe_archive_member(name: str, student_id: int) -> str:
    """Recheck document names in snapshots written before filename validation."""
    text = _filename_text(name)
    return text if text.lower().endswith(".docx") else f"resume-{student_id}.docx"
