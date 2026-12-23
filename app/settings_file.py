"""The settings file (``.env``): how its text is read, and how a line of it is written.

Odicto, Setup, the tray and Subtitles all read and write it through these functions, so a line means the same to each.
"""

from __future__ import annotations

import codecs
import contextlib
import io
import os
import re
import sys
from collections import ChainMap
from typing import Iterator, Mapping, NamedTuple

from dotenv.parser import Binding, parse_stream
from dotenv.variables import parse_variables


class Setting(NamedTuple):
    value: str  # before any ``${NAME}`` in it is replaced
    text: str  # its statement as the person wrote it, which can be several lines


def _decoded(line: bytes) -> str:
    try:
        return line.decode("utf-8")
    except UnicodeDecodeError:  # from an editor that uses the computer's own encoding
        return line.decode("mbcs" if sys.platform == "win32" else "cp1252", "replace")


def read_text(path, keep_line_ends: bool = False) -> str:
    """The text of a file that a person may have written, "" without one. No byte in it makes this fail."""
    try:
        with open(path, "rb") as file:
            raw = file.read()
    except OSError:
        if os.path.isfile(path):
            raise
        return ""
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = raw.decode("utf-16", "replace")
    else:
        text = "".join(map(_decoded, raw.removeprefix(codecs.BOM_UTF8).splitlines(keepends=True)))
    text = text.replace("\0", "")
    return text if keep_line_ends else text.replace("\r\n", "\n").replace("\r", "\n")


def _statements(text: str) -> Iterator[Binding]:
    """Every statement, comment and blank line. Their ``original.string`` make up the whole text."""
    return parse_stream(io.StringIO(text, newline=""))


def _unreadable(statement: Binding) -> bool:
    return statement.error or (statement.key is not None and statement.value is None)


def values(text: str, env: Mapping[str, str] = os.environ) -> dict[str, str]:
    """{name: value} as Odicto uses it. A ``${NAME}`` takes the value of a line above, else the one in ``env``."""
    found: dict[str, str] = {}
    for statement in _statements(text):
        if statement.value is not None:
            found[statement.key] = "".join(
                part.resolve(ChainMap(found, env)) for part in parse_variables(statement.value))
    return found


def settings(text: str) -> dict[str, Setting]:
    """{name: its statement}. The last one of a name counts, as it does for ``values``."""
    return {statement.key: Setting(statement.value, statement.original.string.strip())
            for statement in _statements(text) if statement.value is not None}


def unreadable_lines(text: str) -> list[int]:
    """The numbers of the lines that say nothing Odicto can read."""
    return [statement.original.line + re.match(r"\s*", statement.original.string).group().count("\n")
            for statement in _statements(text) if _unreadable(statement)]


def load(path) -> None:
    """Put the file's values into ``os.environ``, over what is there."""
    for name, value in values(read_text(path)).items():
        with contextlib.suppress(ValueError):  # a name or a length that this system refuses
            os.environ[name] = value


def assignment(name: str, value: str) -> str:
    """The one line that gives exactly ``value`` back: as it is where that is enough, else in double quotes."""
    name = f"'{name}'" if re.search(r"[\s#=]", name) else name
    if list(values(f"{name}={value}", {}).values()) == [value]:
        return f"{name}={value}"
    for special, written in (("\\", "\\\\"), ('"', '\\"'), ("\n", "\\n"), ("\r", "\\r"), ("${", "${:-$}{")):
        value = value.replace(special, written)
    return f'{name}="{value}"'


def with_value(text: str, name: str, value: str) -> str:
    """``text`` with this one setting changed, or added at its end. Every other character stays."""
    parts, found = [], False
    for statement in _statements(text):
        part = statement.original.string
        if statement.key == name:
            start, end = len(part) - len(part.lstrip()), len(part.rstrip("\r\n"))
            part = part[:start] + assignment(name, value) + (part[end:] or "\n")
            found = True
        parts.append(part)
    if not found:
        if parts and not parts[-1].endswith(("\n", "\r")):
            parts.append("\n")
        parts.append(assignment(name, value) + "\n")
    return "".join(parts)


def with_marks(text: str) -> str:
    """``text`` with ``#? `` before each line that Odicto cannot read, so that its open quote harms no other line."""
    return "".join(re.sub(r"(?m)^(?=.*\S)", "#? ", statement.original.string) if _unreadable(statement)
                   else statement.original.string for statement in _statements(text))


def marked(text: str) -> list[str]:
    """The lines that ``with_marks`` has marked, now or at an earlier Save."""
    written = (statement.original.string.strip() for statement in _statements(text) if statement.key is None)
    return [line for line in written if line.startswith("#? ")]
