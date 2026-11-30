#!/usr/bin/env python3
"""Check a page or a folder for the AlisX artifacts sandbox, and send it.

    artifact.py check <file or folder> [--entrypoint index.html] [--json]
    artifact.py send <file or folder> --to <address> [--entrypoint index.html]

check reads a static HTML page, or the folder of one, as the artifacts
sandbox will serve it and names what would not work there: a load from
another host, a file the page points at that is not in the folder, eval and
new Function, frames. It reads files only: it runs nothing, follows no
symlink and reaches no network. A problem stops a page working (exit 1); a
warning is worth a look and stops nothing.

send runs the same check, then sends the file as it is, or the folder packed
into one .zip, to an address the AlisX connector gave: create, kind "upload",
with options.files naming the file (a folder: ["<folder>.zip"]). An address
takes the one file it was made for, of at most 30 MB, for 30 minutes. The
address is the credential, so it is never printed. Nothing is made on AlisX
by sending: the last line says what to ask the connector for next.

Neither command needs this machine to be connected to AlisX.
"""
from __future__ import annotations

import argparse
import codecs
import http.client
import json
import os
import posixpath
import re
import stat
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

EXIT_FAILED = 1
EXIT_USAGE = 2
TIMEOUT = 120
# The most one address takes.
MOST = 30 << 20


class Stop(Exception):
    """A failure to tell the person about: what happened and what to do."""

    def __init__(self, message: str, code: int = EXIT_FAILED):
        super().__init__(message)
        self.code = code


def run(main) -> None:
    """Run the script's main and turn a Stop into one plain line and an exit code."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        code = main()
    except Stop as stop:
        print(str(stop), file=sys.stderr)
        sys.exit(stop.code)
    except KeyboardInterrupt:
        sys.exit(130)
    sys.exit(code or 0)


def say(line: str = "") -> None:
    print(line, flush=True)


# --- the check ---------------------------------------------------------------
#
# The same check as the AlisX CLI's `artifacts check`, rule for rule
# (cli/v1/tui/internal/commands/artifacts_check.go): a change there is a
# change here. The CLI reads bytes with expressions whose \s, \b and (?i)
# know ASCII alone (and, under (?i), the long s); the expressions below are
# written out to read the same in Python.

# The files an uploaded page may load from the artifacts site itself.
HOSTED = {
    "/_artifacts/assets/fonts.css",
    "/_artifacts/assets/alisx-tokens-0.39.1.css",
    "/_artifacts/assets/alisx-tokens-0.42.0.css",
}
# The hosted token file a new page links.
CURRENT_TOKENS = "/_artifacts/assets/alisx-tokens-0.42.0.css"
RESERVED_FOLDER = "__alis"
# A file past this size is not read for references; it is still sent.
MAX_CHECKED = 4 << 20
MAX_FILES = 2000
MAX_BYTES = 250 << 20

ZIP_NOTE = "A ZIP is checked by AlisX when the artifact is made from it; give the folder to check it here."
HTML_NOTE = "A single HTML file is uploaded by itself: everything it uses must be inline."

_S = rb"[\t\n\f\r ]"
_URL = rb"[uU][rR][lL]\("
CSS_REMOTE = re.compile(
    rb"(?:" + _URL + _S + rb"*[\"']?|@[iI][mM][pP][oO][rR][tT]" + _S + rb"+[\"'])" + _S
    + rb"*(?:[hH][tT][tT][pP](?:[sS]|\xc5\xbf)?:)?//[^\t\n\f\r \"')]+"
)
CSS_LOCAL = re.compile(_URL + _S + rb"*[\"']?([^\"')\t\n\f\r ]+)[\"']?" + _S + rb"*\)")
JS_DYNAMIC = re.compile(rb"\beval" + _S + rb"*\(|\bnew" + _S + rb"+Function" + _S + rb"*\(")
JS_REMOTE = re.compile(
    rb"(?:\bfetch" + _S + rb"*\(|\bimport" + _S + rb"*\(|\bfrom" + _S + rb"+|\bimportScripts" + _S
    + rb"*\(|new" + _S + rb"+(?:WebSocket|EventSource)" + _S + rb"*\()" + _S + rb"*[\"'`](?:https?:|wss?:)?//"
)
JS_STORAGE = re.compile(rb"\b(?:localStorage|sessionStorage|indexedDB)\b|document\.cookie")
LOADING_ATTRS = {
    "script": ("src",), "img": ("src", "srcset"), "source": ("src", "srcset"), "video": ("src", "poster"),
    "audio": ("src",), "track": ("src",), "embed": ("src",), "object": ("data",), "input": ("src",),
    "use": ("href", "xlink:href"), "image": ("href", "xlink:href"),
}
LOADING_LINKS = {"stylesheet", "icon", "preload", "modulepreload", "prefetch", "manifest", "apple-touch-icon", "shortcut"}
CHECKED_SUFFIX = {".html": "html", ".htm": "html", ".css": "css", ".js": "js", ".mjs": "js"}

# A tag is `<`, its name, then anything up to a `>` that is in no quoted
# value; a comment runs to its `-->`. HTML_ATTR reads a tag's attributes.
TAG_NAME = re.compile(rb"(/?)([a-zA-Z][a-zA-Z0-9:-]*)")
TAG_STOP = re.compile(rb"[>\"']")
HTML_ATTR = re.compile(
    rb"([^\t\n\f\r \"'=<>/]+)(?:" + _S + rb"*=" + _S + rb"*(?:\"([^\"]*)\"|'([^']*)'|([^\t\n\f\r \"'>]+)))?"
)
RAW_TEXT_END = {"script": re.compile(rb"</script", re.I), "style": re.compile(rb"</style", re.I)}
ENTITY = re.compile("&amp;|&quot;|&#39;|&lt;|&gt;")
ENTITIES = {"&amp;": "&", "&quot;": '"', "&#39;": "'", "&lt;": "<", "&gt;": ">"}
ESCAPED = re.compile(rb"%([0-9A-Fa-f]{2})")

# What the CLI trims and splits on: Unicode's white space, not Python's.
SPACE = "\t\n\v\f\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
FIELD = re.compile("[^" + SPACE + "]+")


# A byte that is not UTF-8 is read as the CLI reads it: one U+FFFD for each.
codecs.register_error("alisx-each-byte", lambda failed: ("\ufffd" * (failed.end - failed.start), failed.end))


def _text(data: bytes) -> str:
    return data.decode("utf-8", "alisx-each-byte")


def _lower(text: str) -> str:
    """Lower case one letter at a time, as the CLI does (so a dotted capital I is an i)."""
    if text.isascii():
        return text.lower()
    return "".join("i" if letter == "\u0130" else letter.lower() for letter in text)


def _same(text: str, word: str) -> bool:
    """Whether text is the lower-case ASCII word, whatever its case."""
    text = text.replace("\u017f", "s").replace("\u212a", "k")
    return text.isascii() and text.lower() == word


def _ext(name: str) -> str:
    """A name's suffix from its last dot, which may be its first letter (.html)."""
    last = name.rsplit("/", 1)[-1]
    dot = last.rfind(".")
    return last[dot:] if dot >= 0 else ""


def _clip(text: str, most: int = 120) -> str:
    raw = text.encode("utf-8")
    return _text(raw[:most]) + "\u2026" if len(raw) > most else text


def _unescape_path(target: str) -> str:
    """Undo %xx in a path; one that is not %xx throughout is left as it is."""
    raw = target.encode("utf-8")
    if raw.count(b"%") != len(ESCAPED.findall(raw)):
        return target
    return _text(ESCAPED.sub(lambda found: bytes([int(found.group(1), 16)]), raw))


def _unescape_html(text: str) -> str:
    """Undo the few entities an address is written with."""
    return ENTITY.sub(lambda found: ENTITIES[found.group()], text) if "&" in text else text


class _Lines:
    """The line a place in a file is on, asked for in rising order."""

    def __init__(self, data: bytes, first: int = 1):
        self.data, self.line, self.at = data, first, 0

    def of(self, at: int) -> int:
        if at < self.at:
            return self.line - self.data.count(b"\n", at, self.at)
        self.line += self.data.count(b"\n", self.at, at)
        self.at = at
        return self.line


class _Tags:
    """Finds a page's tags and comments, as the CLI's expression for them does.

    It is read by hand and not by one expression: Python's expressions retry
    where the CLI's do not, and a page with a quote left open would be read
    over and over.
    """

    def __init__(self, data: bytes):
        self.data = data
        self.comments = True  # whether a --> can still be found
        self.dead = set()  # the quotes outside a value that no later > closes
        self.seen = (0, -1)  # where the last look for a > or a quote began and ended

    def next(self, at: int):
        """The first tag or comment from `at`: (start, end, name or None, attributes)."""
        data = self.data
        while True:
            start = data.find(b"<", at)
            if start < 0:
                return None
            at = start + 1
            if data.startswith(b"<!--", start):
                end = data.find(b"-->", start + 4) if self.comments else -1
                if end >= 0:
                    return start, end + 3, None, None
                self.comments = False
                continue
            name = TAG_NAME.match(data, at)
            if not name:
                continue
            end = self._end(name.end())
            if end is not None:
                return start, end + 1, name, (name.end(), end)

    def _end(self, at: int):
        """The `>` that ends a tag whose attributes begin at `at`, or None."""
        data, passed = self.data, []
        while True:
            if not self.seen[0] <= at <= self.seen[1]:
                found = TAG_STOP.search(data, at)
                self.seen = (at, found.start() if found else len(data))
            stop = self.seen[1]
            if stop >= len(data) or stop in self.dead:
                break
            if data[stop] == 0x3E:
                return stop
            passed.append(stop)
            at = data.find(data[stop:stop + 1], stop + 1) + 1
            if not at:
                break
        self.dead.update(passed)
        return None


class Check:
    """What the check found. Problems stop a page working in the sandbox;
    warnings are worth a look and stop nothing."""

    def __init__(self, path: str):
        self.path = path
        self.entrypoint = ""
        self.files = 0
        self.bytes = 0
        self.problems = []
        self.warnings = []
        self.note = ""
        # Not part of the answer: whether a folder was given, and each file's size as it was read.
        self.folder = False
        self.sizes = {}

    @property
    def ok(self) -> bool:
        return not self.problems

    def problem(self, file: str, line: int, rule: str, message: str) -> None:
        self.problems.append((file, line, rule, message))

    def warning(self, file: str, line: int, rule: str, message: str) -> None:
        self.warnings.append((file, line, rule, message))

    def reference(self, file: str, line: int, raw: str, files: dict) -> None:
        """Judge one address a page loads something from."""
        raw = raw.strip(SPACE)
        if not raw or raw.startswith("#"):
            return
        lower = _lower(raw)
        if lower.startswith(("data:", "blob:", "about:", "javascript:", "mailto:", "tel:")):
            return
        if lower.startswith(("http://", "https://")) or raw.startswith("//"):
            self.problem(file, line, "other-host", "loads " + _clip(raw) + " from another host, which the sandbox blocks; put the file in the bundle")
            return
        target = re.split("[?#]", raw, maxsplit=1)[0]
        if target.startswith("/"):
            if target in HOSTED:
                return
            if target.startswith("/_artifacts/assets/"):
                self.problem(file, line, "hosted-file", target + " is not a hosted file; the hosted files are fonts.css and " + posixpath.basename(CURRENT_TOKENS))
                return
            self.problem(file, line, "root-relative", target + " starts at the site root, which is not the bundle; use a path relative to the page")
            return
        resolved = posixpath.normpath((posixpath.dirname(file) or ".") + "/" + _unescape_path(target))
        if resolved.startswith("../") or resolved == "..":
            self.problem(file, line, "missing-file", raw + " points outside the bundle")
            return
        if resolved not in files:
            self.problem(file, line, "missing-file", raw + " is not in the bundle")

    def css(self, file: str, first: int, data: bytes, files: dict) -> None:
        lines = _Lines(data, first)
        for found in CSS_REMOTE.finditer(data):
            self.problem(file, lines.of(found.start()), "other-host", "loads " + _clip(_text(found.group()).strip(SPACE)) + " from another host, which the sandbox blocks; put the file in the bundle")
        lines = _Lines(data, first)
        for found in CSS_LOCAL.finditer(data):
            address = _text(found.group(1))
            if "//" in address or _lower(address).startswith("data:") or address.startswith(("#", "var(")):
                continue
            self.reference(file, lines.of(found.start()), address, files)

    def js(self, file: str, first: int, data: bytes) -> None:
        lines = _Lines(data, first)
        for found in JS_DYNAMIC.finditer(data):
            self.problem(file, lines.of(found.start()), "dynamic-code", "uses " + _text(found.group()[:-1]).strip(SPACE) + ", which the content policy refuses; precompile the code")
        lines = _Lines(data, first)
        for found in JS_REMOTE.finditer(data):
            self.problem(file, lines.of(found.start()), "other-host", "calls another host, which the sandbox blocks; put the data in the bundle")
        found = JS_STORAGE.search(data)
        if found:
            self.warning(file, _Lines(data, first).of(found.start()), "storage", "uses " + _text(found.group()) + ", which throws in the sandbox; keep state in memory")

    def html(self, file: str, data: bytes, files: dict) -> None:
        """Read a page as a browser's tokenizer would in the cases that matter
        here: comments are skipped, and the text of a <script> or <style> runs
        to its closing tag whatever it contains."""
        viewport = tokens = False
        tags, lines, at = _Tags(data), _Lines(data), 0
        while True:
            found = tags.next(at)
            if not found:
                break
            start, end, name, inside = found
            at = end
            if name is None or name.group(1):
                continue  # a comment, or a closing tag
            tag = name.group(2).lower().decode("ascii")
            attrs = {}
            for attr in HTML_ATTR.finditer(data, inside[0], inside[1]):
                value = attr.group(4) if attr.group(4) is not None else attr.group(3) if attr.group(3) is not None else attr.group(2) or b""
                attrs[_lower(_text(attr.group(1)))] = _unescape_html(_text(value))
            line = lines.of(start)
            if tag in RAW_TEXT_END:
                # Raw text: everything up to the closing tag belongs to it.
                # The closing tag is looked for in the page as it is written.
                # The CLI looks in a lower-cased copy and counts from there,
                # so where the text holds a letter whose lower case is longer
                # or shorter in bytes (or bytes that are not UTF-8) its cut is
                # a few bytes off, and this one is not.
                closing = RAW_TEXT_END[tag].search(data, end)
                at = closing.start() if closing else len(data)
                kind = _lower(attrs.get("type", ""))
                if tag == "style":
                    self.css(file, lines.of(end), data[end:at], files)
                # A script that names a type other than JavaScript is data.
                elif kind in ("", "module") or "javascript" in kind:
                    self.js(file, lines.of(end), data[end:at])
            if tag == "meta":
                if _same(attrs.get("name", ""), "viewport"):
                    viewport = True
                if _same(attrs.get("http-equiv", ""), "refresh"):
                    self.warning(file, line, "redirect", "refreshes or redirects itself; a page that leaves the bundle shows nothing")
            elif tag == "link":
                if any(rel in LOADING_LINKS for rel in FIELD.findall(_lower(attrs.get("rel", "")))):
                    self.reference(file, line, attrs.get("href", ""), files)
                    tokens = tokens or attrs.get("href", "").startswith("/_artifacts/assets/alisx-tokens-")
            elif tag in ("iframe", "frame"):
                self.problem(file, line, "frames", "has an <" + tag + ">, which the sandbox does not load")
            elif tag == "form":
                self.warning(file, line, "forms", "has a <form>; submitting it is blocked, so handle input in script")
            elif tag == "base":
                self.problem(file, line, "base", "has a <base>, which the content policy refuses")
            for attribute in LOADING_ATTRS.get(tag, ()):
                value = attrs.get(attribute, "")
                if attribute == "srcset":
                    for candidate in value.split(","):
                        fields = FIELD.findall(candidate)
                        if fields:
                            self.reference(file, line, fields[0], files)
                    continue
                self.reference(file, line, value, files)
            if attrs.get("style"):
                self.css(file, line, attrs["style"].encode("utf-8"), files)
        if file == self.entrypoint:
            if not viewport:
                self.warning(file, 0, "viewport", 'has no <meta name="viewport" content="width=device-width, initial-scale=1">; it will be small on a phone')
            if not tokens:
                self.warning(file, 0, "tokens", "does not link the hosted tokens (" + CURRENT_TOKENS + "); a page styled with their roles takes the account's brand fully (the AlisX connector's `read` of `artifact-design` gives the lines for the page's head)")

    def findings(self) -> list:
        """One line for each problem, then each warning, then the note."""
        lines = []
        for title, found in (("problem", self.problems), ("warning", self.warnings)):
            for file, line, _, message in found:
                lines.append("%s  %s %s" % (title, "%s:%d" % (file, line) if line > 0 else file, message))
        if self.note:
            lines.append(self.note)
        return lines

    def summary(self) -> str:
        if self.ok:
            closing = "Ready to send: %d file(s), %d bytes" % (self.files, self.bytes)
        else:
            closing = "%d problem(s) to fix before sending" % len(self.problems)
        return "\n".join(self.findings() + [closing])

    def answer(self) -> dict:
        """The result as the CLI's --json gives it."""
        def listed(found):
            return [
                dict([("file", file)] + ([("line", line)] if line else []) + [("rule", rule), ("message", message)])
                for file, line, rule, message in found
            ]
        answer = {"path": self.path}
        if self.entrypoint:
            answer["entrypoint"] = self.entrypoint
        answer.update(files=self.files, bytes=self.bytes, ok=self.ok, problems=listed(self.problems), warnings=listed(self.warnings))
        if self.note:
            answer["note"] = self.note
        return answer


def _open(path: str):
    """Open a regular file to read, and never what a symlink points at."""
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise OSError("it is not a regular file")
    return os.fdopen(descriptor, "rb")


def _walk(root: str) -> list:
    """All that a folder holds but its folders, as (name, entry), each folder's
    entries in order of name. A symlink is listed and never followed."""
    def listed(folder: str, prefix: str):
        with os.scandir(folder) as entries:
            return iter([(prefix + entry.name, entry) for entry in sorted(entries, key=lambda entry: os.fsencode(entry.name))])

    found, open_folders = [], [listed(root, "")]
    while open_folders:
        name, entry = next(open_folders[-1], (None, None))
        if entry is None:
            open_folders.pop()
        elif entry.is_dir(follow_symlinks=False):
            open_folders.append(listed(entry.path, name + "/"))
        else:
            try:
                name.encode("utf-8")
            except UnicodeEncodeError:
                raise Stop("A file in %s has a name that is not UTF-8 (%s), which a bundle cannot carry. Rename it and run this again." % (root, ascii(name)))
            found.append((name, entry))
    return found


def check(root: str, entrypoint: str = "index.html") -> Check:
    """Inspect the file or folder at root as it would be sent."""
    try:
        return _check(root, entrypoint)
    except OSError as failed:
        raise Stop("Could not read %s (%s). Give the path of a page, a file or a folder that is on this machine." % (failed.filename or root, failed.strerror or failed))


def _check(root: str, entrypoint: str) -> Check:
    info = os.lstat(root)
    result = Check(root)
    files = {}
    if stat.S_ISLNK(info.st_mode):
        raise Stop("%s is a symlink, and a symlink is never followed. Give the file or the folder itself." % root)
    if stat.S_ISDIR(info.st_mode):
        result.folder = True
        result.entrypoint = entrypoint
        for name, entry in _walk(root):
            if not entry.is_file(follow_symlinks=False):
                result.problem(name, 0, "regular-files", "is not a regular file; a bundle holds only files and folders")
                continue
            size = entry.stat(follow_symlinks=False).st_size
            result.files += 1
            result.bytes += size
            result.sizes[name] = size
            files[name] = None
            if _lower(_ext(name)) in CHECKED_SUFFIX and size <= MAX_CHECKED:
                with _open(entry.path) as source:
                    files[name] = source.read(MAX_CHECKED)
        if result.files > MAX_FILES:
            result.problem(".", 0, "limits", "holds %d files; a bundle holds at most 2,000" % result.files)
        if result.bytes > MAX_BYTES:
            result.problem(".", 0, "limits", "is larger than 250 MiB expanded")
        if entrypoint not in files:
            result.problem(entrypoint, 0, "entrypoint", "is missing: the bundle needs this page, or name another with --entrypoint")
        for name in sorted(files):
            if name == RESERVED_FOLDER or name.startswith(RESERVED_FOLDER + "/"):
                result.problem(name, 0, "reserved-folder", "is in the " + RESERVED_FOLDER + " folder, which the artifacts service keeps for itself; rename the folder")
    elif not stat.S_ISREG(info.st_mode):
        raise Stop("%s is not a file or a folder, so it cannot be sent. Give the path of a page, a file or a folder." % root)
    else:
        name = os.path.basename(os.path.abspath(root))
        result.files, result.bytes = 1, info.st_size
        if _same(_ext(name), ".zip"):
            result.note = ZIP_NOTE
        elif CHECKED_SUFFIX.get(_lower(_ext(name))) == "html":
            if info.st_size <= MAX_CHECKED:
                with _open(root) as source:
                    files[name] = source.read()
            result.entrypoint = name
            result.note = HTML_NOTE
    for name in sorted(files):
        data = files[name]
        if data is None:
            continue
        kind = CHECKED_SUFFIX.get(_lower(_ext(name)))
        if kind == "html":
            result.html(name, data, files)
        elif kind == "css":
            result.css(name, 1, data, files)
        elif kind == "js":
            result.js(name, 1, data)
    if result.bytes < 1:
        result.problem(".", 0, "limits", "is empty")
    return result


# --- packing and sending -----------------------------------------------------


def pack(root: str, sizes: dict, out) -> None:
    """Pack a folder's files into one ZIP as AlisX packs one: in order of
    path, with forward slashes, deflated, each a plain file of mode 0644 dated
    1 January 1980 and no entry for a folder, so that the same files always
    give the same bytes. `sizes` is each file's size as the check read it."""
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(sizes):
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            entry.file_size = size = sizes[name]
            copied = 0
            try:
                with _open(os.path.join(root, *name.split("/"))) as source, archive.open(entry, "w") as target:
                    while copied <= size:
                        piece = source.read(min(1 << 20, size + 1 - copied))
                        if not piece:
                            break
                        target.write(piece)
                        copied += len(piece)
            except OSError:
                copied = -1
            if copied != size:
                raise Stop("%s changed while it was being packed, so nothing was sent. Run this again once nothing is writing to the folder." % name)


def size(count: int) -> str:
    if count >= 1 << 20:
        return "%.1f MB" % (count / (1 << 20))
    if count >= 1 << 10:
        return "%.1f kB" % (count / (1 << 10))
    return "%d bytes" % count


UPLOAD_PATH = re.compile(r"^/uploads/([A-Za-z0-9_-]+)/([^/]+)$")
UPLOAD_REFERENCE = re.compile(r"uploads/[0-9a-f]{16}/[^`\s]+")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
NOT_AN_ADDRESS = (
    "The address given with --to is not one the AlisX connector gives. An address is "
    "https://<the connector>/uploads/<token>/<file name>, as the answer to create (kind "
    "\"upload\") has it: pass it whole and unchanged. Nothing was sent."
)


class Address:
    """Where a file is sent. It is the credential: only its host and the file
    name it was made for are ever said."""

    def __init__(self, given: str):
        given = given.strip()
        try:
            parts = urllib.parse.urlsplit(given)
            host, _ = parts.hostname, parts.port
            path = UPLOAD_PATH.match(parts.path)
            name = urllib.parse.unquote(path.group(2), errors="strict") if path else ""
        except ValueError:
            raise Stop(NOT_AN_ADDRESS, EXIT_USAGE)
        if (re.search(r"[\x00-\x20\x7f]", given) or parts.scheme not in ("http", "https") or not host or not name
                or parts.query or parts.fragment or parts.username or parts.password):
            raise Stop(NOT_AN_ADDRESS, EXIT_USAGE)
        if parts.scheme == "http" and host not in LOCAL_HOSTS:
            raise Stop(
                "The address given with --to is plain http, to %s. AlisX gives only https addresses: "
                "pass the address as the connector's answer has it. Nothing was sent." % host, EXIT_USAGE
            )
        self.url, self.host, self.name = given, host, name
        # What must never be said: the address, its path, and its token alone.
        self._unsaid = sorted({given, parts.path} | ({path.group(1)} if len(path.group(1)) >= 16 else set()), key=len, reverse=True)

    def without(self, text: str) -> str:
        """Text with the address taken out of it, wherever it came from."""
        for unsaid in self._unsaid:
            text = text.replace(unsaid, "<the address>")
        return text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The address goes to the one place it was made for."""

    def redirect_request(self, *args, **kwargs):
        return None


def put(address: Address, body: bytes) -> tuple:
    """Send the bytes with one PUT; answer (status, the server's words)."""
    request = urllib.request.Request(
        address.url, data=body, method="PUT",
        headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(body))},
    )
    try:
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as response:
                status, raw = response.status, response.read(1 << 16)
        except urllib.error.HTTPError as refused:
            status, raw = refused.code, refused.read(1 << 16)
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as failed:
        reason = address.without(str(getattr(failed, "reason", failed) or type(failed).__name__))
        raise Stop(
            "Could not reach %s (%s). Nothing was sent. In a cloud session the environment's "
            "allowed domains must include it; otherwise check the network and run this again." % (address.host, reason)
        )
    return status, address.without(raw.decode("utf-8", "replace")).strip()[:500]


def zip_name(folder: str) -> str:
    """A name for a folder's .zip that an address can be asked for."""
    name = re.sub(r"[^\w .()-]+", "-", os.path.basename(os.path.abspath(folder))).lstrip(" ._()-")
    return (name or "artifact") + ".zip"


def too_large(what: str, count: int) -> Stop:
    return Stop(
        "%s is %s, more than the %s one address takes, so nothing was sent. A larger bundle "
        "needs its big files left out, or the AlisX CLI." % (what, size(count), size(MOST))
    )


def send(path: str, to: str, entrypoint: str) -> int:
    address = Address(to)
    result = check(path, entrypoint)
    if not result.ok:
        say(result.summary())
        raise Stop("Nothing was sent: fix what is listed as a problem and run this again.")
    for line in result.findings():
        say(line)
    if result.folder:
        if not address.name.lower().endswith(".zip"):
            name = zip_name(path)
            raise Stop(
                "The address was made for a file named `%s`, and a folder is sent as one .zip. Ask the "
                "AlisX connector for an address for `%s` (create, kind \"upload\", options.files %s) and "
                "run this again with it. Nothing was sent." % (address.name, name, json.dumps([name], ensure_ascii=False))
            )
        with tempfile.TemporaryFile() as packed:
            pack(path, result.sizes, packed)
            if packed.tell() > MOST:
                raise too_large("%s packed as a .zip" % path, packed.tell())
            packed.seek(0)
            body = packed.read()
    else:
        if result.bytes > MOST:
            raise too_large(path, result.bytes)
        try:
            with _open(path) as source:
                body = source.read(result.bytes + 1)
        except OSError:
            body = b""
        if len(body) != result.bytes:
            raise Stop("%s changed while it was being read, so nothing was sent. Run this again once nothing is writing to it." % path)
        own = os.path.basename(os.path.abspath(path))
        if own != address.name:
            say("Sending %s as %s: the address was made for that name, and it is the name AlisX keeps." % (own, address.name))

    status, words = put(address, body)
    if status == 200:
        say(words)
        reference = UPLOAD_REFERENCE.search(words)
        if reference:
            say(
                "Next, with the AlisX connector: create, kind \"artifact\", with options.uploaded_files {%s: %s} "
                "and a title (a new version of an existing artifact: kind \"artifact version\", in artifacts/<id>)."
                % (json.dumps(address.name, ensure_ascii=False), json.dumps(reference.group(), ensure_ascii=False))
            )
        return 0
    if 300 <= status < 400:
        raise Stop(
            "%s answered with a redirect (%d), and a redirect is never followed: an address is sent "
            "only to where it was made for. Nothing was kept. Ask the AlisX connector for a new "
            "address and run this again." % (address.host, status)
        )
    raise Stop(words or "%s answered %d with no words, and kept nothing. Ask the AlisX connector for a new address and run this again." % (address.host, status))


class _Parser(argparse.ArgumentParser):
    """A parser that never says an address back, whatever was wrong with the line."""

    def error(self, message: str):
        for word in sys.argv[1:]:
            for part in (word, word.split("=", 1)[-1]):
                if "://" in part or "/uploads/" in part:
                    message = message.replace(part, "<the address>")
        super().error(message)


def main() -> int:
    parser = _Parser(prog="artifact.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", metavar="{check,send}")
    commands.required = True
    checking = commands.add_parser("check", help="check a page or a folder works in the artifacts sandbox, without sending it",
                                   description="Check a page or a folder works in the artifacts sandbox, without sending it.")
    sending = commands.add_parser("send", help="check a page, a file or a folder, then send it to an address the AlisX connector gave",
                                  description="Check a page, a file or a folder, then send it to an address the AlisX connector gave.")
    for command in (checking, sending):
        command.add_argument("path", metavar="file-or-folder", help="the page, the file, or the folder that holds the page")
        command.add_argument("--entrypoint", default="index.html", help="the page a folder opens with (default: index.html)")
    checking.add_argument("--json", action="store_true", help="print the result as JSON")
    sending.add_argument("--to", required=True, metavar="address",
                         help="the address the connector's create (kind \"upload\") gave for this file; a folder needs one for <folder>.zip")
    args = parser.parse_args()

    if args.command == "send":
        return send(args.path, args.to, args.entrypoint)
    result = check(args.path, args.entrypoint)
    say(json.dumps(result.answer(), indent=2, ensure_ascii=False) if args.json else result.summary())
    return 0 if result.ok else EXIT_FAILED


if __name__ == "__main__":
    run(main)
