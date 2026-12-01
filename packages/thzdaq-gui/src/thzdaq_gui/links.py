r"""Links in what the assistant writes, and where a click on one goes.

An agent names a file by a Markdown link to its path, as Codex is told to:
[app.py](/abs/path/app.py:12), the target in <> when it has spaces; at times
with #L12 for its line, as a file: URL, relative to the workspace (where it
works), or, on Windows, as C:\...\app.py, C:/.../app.py or /C:/.../app.py.
A page is a link to its URL.

Each link names one target (target): a script opens in Editor at its line, a
measurement's file (or the records file of a running one) in Data and on its
graphs, another file or a folder as the system opens it (an image in the
viewer), a page in the browser. Each target tells Destinations (the chat's
Opener) which of these it is.

Qt's Markdown reads a backslash before punctuation as an escape: a Windows
path's \_internal or \.venv would lose its separator. So the backslashes of a
Windows path a link targets are doubled before Qt reads it (escaped). Read,
it takes / for its separators, as Windows does: the same on every system."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol, Union
from urllib.parse import unquote, urlsplit

from thzdaq_api.measurement_file import measurement_path

SCRIPT = ".py"
FILE_SCHEME = "file:"
LOCAL_HOST = "localhost"
# A Windows path: C:\x, C:/x, /C:/x (as a file URL's path has it), \\host\share
WINDOWS = re.compile(r"/?([A-Za-z]:[\\/].*|\\\\.*)", re.S)
# A URL's scheme: of two letters at least (C: is a drive)
SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]+:")
# The line after a path: app.py:12, app.py:12:5, app.py#L12, #L12C5, #L12-L20
LINE = re.compile(r"(?::(\d+)(?::\d+)?|#L(\d+)(?:C\d+)?(?:-L?\d+(?:C\d+)?)?)$")
# What escaped leaves as it is, code (fenced, to its end while it is still
# written, or inline), and what it changes: a Windows path a link targets,
# in <> or up to a space or ")"
TARGETS = re.compile(
    r"^ {0,3}(?P<mark>`{3,}|~{3,}).*?(?:^ {0,3}(?P=mark)|\Z)"
    r"|(?P<ticks>`+).+?(?P=ticks)"
    r"|\]\(\s*(?P<target><(?:[A-Za-z]:\\|\\\\)[^>\n]*>|(?:[A-Za-z]:\\|\\\\)[^\s)]*)",
    re.M | re.S,
)


def escaped(markdown: str) -> str:
    """markdown with the backslashes of the Windows paths its links target
    doubled: Qt's Markdown reads each pair as the one written."""

    def doubled(found: re.Match) -> str:
        target = found["target"]
        if target is None:
            return found[0]
        return found[0][: -len(target)] + target.replace("\\", "\\\\")

    return TARGETS.sub(doubled, markdown)


class Destinations(Protocol):
    """Where the targets of links go (the chat's Opener)."""

    def browse(self, url: str) -> None:
        ...

    def edit(self, path: Path, line: int) -> None:
        ...

    def measurement(self, path: Path) -> None:
        ...

    def file(self, path: Path) -> None:
        ...


@dataclass(frozen=True)
class Page:
    url: str

    def open(self, to: Destinations) -> None:
        to.browse(self.url)


@dataclass(frozen=True)
class Script:
    path: Path
    line: int = 0  # 0: none named

    def open(self, to: Destinations) -> None:
        to.edit(self.path, self.line)


@dataclass(frozen=True)
class MeasurementFile:
    path: Path

    def open(self, to: Destinations) -> None:
        to.measurement(self.path)


@dataclass(frozen=True)
class File:
    path: Path  # a file or a folder

    def open(self, to: Destinations) -> None:
        to.file(self.path)


Target = Union[Page, Script, MeasurementFile, File]


def target(href: str, base: Path) -> Optional[Target]:
    """What a link's href names; base: where a relative path starts. None:
    nothing to open (no href, or a place in the message itself: #...)."""
    href = href.strip()
    if not href or href.startswith("#"):
        return None
    if href[: len(FILE_SCHEME)].lower() == FILE_SCHEME:
        return local(url_path(href), base)
    if SCHEME.match(href):
        return Page(href)
    return local(href, base)


def url_path(href: str) -> str:
    """A file URL's path, its line (#L12) after it when it has one:
    file:///C:/My%20Data/x.py#L3 is /C:/My Data/x.py#L3."""
    parts = urlsplit(href)
    path = unquote(parts.path)
    if parts.netloc and parts.netloc != LOCAL_HOST:
        path = f"//{parts.netloc}{path}"  # a share: file://host/share/x
    return f"{path}#{parts.fragment}" if parts.fragment else path


def local(written: str, base: Path) -> Target:
    """A path as a link writes it, with its line, if any, after it."""
    found = LINE.search(written)
    line = int(found[1] or found[2]) if found else 0
    path = written[: found.start()] if found else written
    windows = WINDOWS.fullmatch(path)
    place = Path(windows[1].replace("\\", "/")) if windows else base / path
    if place.suffix.lower() == SCRIPT:
        return Script(place, line)
    measured = measurement_path(place)
    if measured is not None:
        return MeasurementFile(measured)
    return File(place)
