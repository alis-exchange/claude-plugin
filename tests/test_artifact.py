"""artifact.py, run as it is run for real.

    python3 -m unittest discover -s tests

Each test runs the script as its own process on a temporary folder. `check`
reaches no network; `send` reaches only a stand-in for the connector's upload
address on this machine. The check's cases are the AlisX CLI's own
(cli/v1/tui/internal/commands/artifacts_check_test.go), kept in step with it.
"""
from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "artifacts" / "scripts"
SCRIPT = SCRIPTS / "artifact.py"
# A token shaped like one AlisX makes: 48 bytes, in the letters of a URL.
TOKEN = "Zm9vYmFyYmF6cXV4-Zm9vYmFyYmF6cXV4_Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4"
KEPT_ID = "0123456789abcdef"

GOOD_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="stylesheet" href="/_artifacts/assets/fonts.css">
  <link rel="stylesheet" href="/_artifacts/assets/alisx-tokens-0.42.0.css">
  <link rel="stylesheet" href="css/site.css?v=2">
  <link rel="canonical" href="https://example.com/report">
  <style>body { background: var(--background) url("img/paper.png"); }</style>
</head>
<body>
  <img class="brand-logo" alt="">
  <img src="img/chart.png" srcset="img/chart.png 1x, img/chart@2x.png 2x" alt="Chart">
  <a href="https://example.com/more">Read more</a>
  <script type="application/json" id="data">{"note": "eval( is only text here"}</script>
  <script type="module" src="js/app.js"></script>
  <script>fetch('data/rows.json').then(r => r.json())</script>
</body>
</html>"""

GOOD_BUNDLE = {
    "index.html": GOOD_PAGE,
    "css/site.css": 'h1 { background: url("../img/paper.png"); font-family: var(--font-heading, var(--font-sans)); }',
    "img/paper.png": "png",
    "img/chart.png": "png",
    "img/chart@2x.png": "png",
    "js/app.js": "import { rows } from './rows.js'; console.log(rows)",
    "js/rows.js": "export const rows = []",
    "data/rows.json": "[]",
}

REFUSED_PAGE = """<html><head>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">
<link rel="stylesheet" href="/_artifacts/assets/alisx-tokens-9.9.9.css">
<link rel="stylesheet" href="/css/site.css">
<script src="//cdn.example.com/lib.js"></script>
<style>@import "https://cdn.example.com/a.css"; body { background: url(https://cdn.example.com/bg.png) }</style>
</head><body>
<img src="img/missing.png">
<iframe src="embed.html"></iframe>
<form action="/send"></form>
<script>
const f = new Function('return 1')
eval("1")
fetch("https://api.example.com/rows")
localStorage.setItem('a', 'b')
</script>
<div style="background:url(../outside.png)"></div>
</body></html>"""

# Where Python's expressions and the CLI's (RE2) would part if they were
# copied letter for letter: \s and \v, \b beside a letter that is not ASCII,
# (?i) and the long s, a name that is only a suffix, %xx in a path, a quote
# left open. What is expected below is what the CLI's check answers for these
# same files.
CORNERS = {
    "index.html": (
        b"<!doctype html>\n<html><head>\n<meta NAME=\"ViewPort\" content=\"width=device-width\">\n"
        b"<LINK REL=\"StyleSheet\" HREF=\"/_artifacts/assets/alisx-tokens-0.42.0.css\">\n"
        b"<!-- <iframe src=\"gone.html\"></iframe> -->\n"
        b"<link rel=\"icon shortcut\" href=\"a%20b.png\">\n"
        b"<link rel=stylesheet href=a%zzb.css>\n"
        b"<link rel=preload href=\"%2e%2e/up.css\">\n"
        b"<meta http-equiv=\"Refresh\" content=\"0\">\n"
        b"</head><body>\n"
        b"<script>const a = '<iframe>'; new\x0bFunction('x'); my_eval(1); \xc3\xa9eval\n (2)</SCRIPT >\n"
        b"<script type=\"text/template\">eval(3)</script>\n"
        b"<img src=\"x&amp;y.png\" srcset=\"one.png 1x, , a%20b.png 2x\">\n"
        b"<p title=\"a > b\" style='background: URL( \"//cdn.example/bg.png\" )'>\n"
        b"<style>@IMPORT\t'http\xc5\xbf://fonts.example/a.css'; a { b: url(#frag) url(var(--x)) url(DATA:x) url(sub/) }</style>\n"
        b"<use xlink:href=\"#icon\"/><image href=\"pic.svg?v=1#top\"/>\n"
        b"<a href=\"https://example.com\">out</a>\n"
        b"<p class=\"never closed>\n<base href=\"/\">\n"
    ),
    "a b.png": b"png", "one.png": b"png", "pic.svg": b"<svg/>",
    ".html": b"<frame>",
    "js/app.MJS": b"import x from\n\"./x.js\"\nfetch ( `//api.example/rows`)\nnew  EventSource('wss://e')\nsessionStorage.a = document.cookie\n",
    "css/site.CSS": b"a { b: url(../one.png) url('../../out.png') url(/abs.png) }\n",
    "big.bin": b"\x00" * 10,
}
CORNERS_PROBLEMS = [
    ".html:1:frames", "css/site.CSS:1:missing-file", "css/site.CSS:1:root-relative",
    "index.html:7:missing-file", "index.html:8:missing-file", "index.html:11:dynamic-code",
    "index.html:14:missing-file", "index.html:15:other-host", "index.html:16:other-host",
    "index.html:16:missing-file", "index.html:20:base", "js/app.MJS:3:other-host", "js/app.MJS:4:other-host",
]
CORNERS_WARNINGS = ["index.html:9:redirect", "js/app.MJS:5:storage"]


def rules(findings: list) -> str:
    return " ".join(f["file"] + ":" + f["rule"] for f in findings)


def placed(findings: list) -> list:
    return ["%s:%d:%s" % (f["file"], f.get("line", 0), f["rule"]) for f in findings]


class Uploads:
    """A stand-in for the connector's upload address, on one local port. It
    keeps every request it was sent, whatever the method."""

    def __init__(self):
        self.requests = []
        self.answer = "kept"
        uploads = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def say(self, status: int, words: str, headers: dict = None) -> None:
                raw = (words + "\n").encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def take(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                uploads.requests.append({"method": self.command, "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                name = self.path.rsplit("/", 1)[-1]
                if self.path.startswith("/elsewhere"):
                    return self.say(200, "Kept elsewhere.")
                if uploads.answer == "kept":
                    return self.say(200, "Kept %s (%d bytes). Give `uploads/%s/%s` as `upload` to the tool that takes it, within the hour." % (name, len(body), KEPT_ID, name))
                if uploads.answer == "plain":
                    return self.say(200, "Done.")
                if uploads.answer == 404:
                    return self.say(404, "This address takes no file: it is not one AlisX gave for this file's name, or its 30 minutes are over. Get a new one with create (kind \"upload\").")
                if uploads.answer == 413:
                    return self.say(413, "%s is 31.0 MB, more than the 30.0 MB one file may be here. Nothing was kept." % name)
                if uploads.answer == "echo":
                    return self.say(502, "AlisX couldn't keep %s just now, sent to %s. Send it again in a moment." % (name, self.path))
                if uploads.answer == 302:
                    return self.say(302, "", {"Location": "/elsewhere" + self.path})

            do_PUT = do_GET = do_POST = take

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def address(self, name: str) -> str:
        return "%s/uploads/%s/%s" % (self.origin, TOKEN, name)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class ArtifactTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="alisx-artifact-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.count = 0
        self.env = dict(os.environ)
        # Nothing here goes through a proxy, and nothing is signed in.
        for name in list(self.env):
            if name.lower() in ("http_proxy", "https_proxy", "all_proxy"):
                del self.env[name]
        self.env.update({"NO_PROXY": "*", "no_proxy": "*", "HOME": str(self.root / "home"), "ALISX_PLUGIN_HOME": str(self.root / "home" / "none")})

    def bundle(self, files: dict, name: str = "") -> Path:
        """A folder holding the files given."""
        self.count += 1
        folder = self.root / (name or "bundle-%d" % self.count)
        for relative, content in files.items():
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return folder

    def run_script(self, *args, most: int = 0):
        """Run artifact.py; answer (exit code, stdout, stderr). `most` runs it
        with a smaller limit on what one address takes."""
        command = [sys.executable, str(SCRIPT)]
        if most:
            command = [sys.executable, "-c", "import sys; sys.path.insert(0, %r); sys.argv[0] = 'artifact.py'; import artifact; artifact.MOST = %d; artifact.run(artifact.main)" % (str(SCRIPTS), most)]
        done = subprocess.run(command + [str(a) for a in args], cwd=str(self.root), env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, encoding="utf-8")
        return done.returncode, done.stdout, done.stderr

    def check(self, path, *args) -> dict:
        code, out, err = self.run_script("check", path, "--json", *args)
        result = json.loads(out)
        self.assertEqual(code, 0 if result["ok"] else 1, err)
        return result


class Checking(ArtifactTest):
    def test_a_page_the_sandbox_serves_passes(self):
        # Bundle-relative files, the hosted fonts and tokens, ordinary links
        # out, and data that only looks like code.
        result = self.check(self.bundle(GOOD_BUNDLE))
        self.assertTrue(result["ok"])
        self.assertEqual((result["problems"], result["warnings"]), ([], []))
        self.assertEqual((result["files"], result["entrypoint"]), (8, "index.html"))

    def test_what_the_sandbox_refuses_is_named_with_its_file_and_line(self):
        result = self.check(self.bundle({"index.html": REFUSED_PAGE, "__alis/brand/content.css": "body{}"}))
        got = rules(result["problems"])
        for want in ("__alis/brand/content.css:reserved-folder", "index.html:other-host", "index.html:hosted-file",
                     "index.html:root-relative", "index.html:missing-file", "index.html:frames", "index.html:dynamic-code"):
            self.assertIn(want, got)
        self.assertFalse(result["ok"])
        # The font sheet, the script, the @import, the background, the fetch.
        self.assertEqual(got.count("index.html:other-host"), 5, result["problems"])
        self.assertEqual(got.count("index.html:dynamic-code"), 2)
        # The image, and the path outside the bundle.
        self.assertEqual(got.count("index.html:missing-file"), 2, result["problems"])
        warned = rules(result["warnings"])
        for want in ("index.html:forms", "index.html:storage", "index.html:viewport"):
            self.assertIn(want, warned)
        self.assertEqual(sorted(f["line"] for f in result["problems"] if f["rule"] == "dynamic-code"), [12, 13])

    def test_the_entrypoint_and_single_files(self):
        folder = self.bundle({"page.html": GOOD_PAGE})
        result = self.check(folder)
        self.assertFalse(result["ok"])
        self.assertIn("index.html:entrypoint", rules(result["problems"]))
        named = self.check(folder, "--entrypoint", "page.html")
        self.assertEqual(named["entrypoint"], "page.html")
        self.assertNotIn(":entrypoint", rules(named["problems"]))
        # A page with its own design passes; it is told the roles exist.
        plain = self.check(self.bundle({"index.html": '<html><head><meta name="viewport" content="width=device-width"><style>body{background:#111}</style></head></html>'}))
        self.assertTrue(plain["ok"])
        self.assertEqual(rules(plain["warnings"]), "index.html:tokens")
        # A Markdown file and any other single file have nothing to check.
        notes = self.check(self.bundle({"notes.md": "# Notes\n![x](https://example.com/x.png)"}) / "notes.md")
        self.assertTrue(notes["ok"])
        self.assertEqual(notes["files"], 1)
        # A single HTML file is sent alone, so a sibling it points at is missing.
        single = self.bundle({"report.html": '<html><head><meta name="viewport" content="width=device-width"><link rel="stylesheet" href="site.css"></head></html>', "site.css": ""})
        result = self.check(single / "report.html")
        self.assertFalse(result["ok"])
        self.assertIn("report.html:missing-file", rules(result["problems"]))
        self.assertTrue(result["note"])
        self.assertEqual(result["entrypoint"], "report.html")
        code, out, err = self.run_script("check", folder / "absent")
        self.assertEqual(code, 1)
        self.assertIn("Could not read", err)
        self.assertEqual(out, "")

    def test_the_corners_are_read_as_the_cli_reads_them(self):
        result = self.check(self.bundle(CORNERS))
        self.assertEqual(placed(result["problems"]), CORNERS_PROBLEMS)
        self.assertEqual(placed(result["warnings"]), CORNERS_WARNINGS)
        self.assertEqual((result["files"], result["bytes"]), (8, 1081))
        said = {(f["file"], f.get("line")): f["message"] for f in result["problems"]}
        self.assertEqual(said[("index.html", 14)], "x&y.png is not in the bundle")
        self.assertEqual(said[("index.html", 15)], 'loads URL( "//cdn.example/bg.png from another host, which the sandbox blocks; put the file in the bundle')
        self.assertEqual(said[("index.html", 8)], "%2e%2e/up.css points outside the bundle")

    def test_a_long_address_is_cut_and_limits_are_problems(self):
        long = "https://cdn.example.com/" + "a" * 200
        result = self.check(self.bundle({"index.html": '<img src="%s">' % long, "empty.css": ""}))
        self.assertEqual(result["problems"][0]["message"], "loads " + long[:120] + "… from another host, which the sandbox blocks; put the file in the bundle")
        empty = self.check(self.bundle({"index.html": ""}))
        self.assertEqual(placed(empty["problems"]), [".:0:limits"])
        self.assertEqual(empty["problems"][0]["message"], "is empty")
        self.assertEqual(rules(empty["warnings"]), "index.html:viewport index.html:tokens")

    def test_a_page_with_a_quote_left_open_is_read_once(self):
        # Many tags that never end: read by one expression in Python this
        # takes minutes; the CLI's reads it in one pass.
        page = "<html><head></head><body>" + "<a b " * 30000 + '<p title="open>' + "x" * 400000
        code, out, err = self.run_script("check", self.bundle({"index.html": page}))
        self.assertEqual(code, 0, err)
        self.assertIn("Ready to send: 1 file(s), %d bytes" % len(page), out)

    def test_the_words_printed(self):
        code, out, err = self.run_script("check", self.bundle({"index.html": REFUSED_PAGE}))
        self.assertEqual((code, err), (1, ""))
        lines = out.splitlines()
        self.assertEqual(lines[0], "problem  index.html:2 loads https://fonts.googleapis.com/css2?family=Inter from another host, which the sandbox blocks; put the file in the bundle")
        self.assertIn("warning  index.html:10 has a <form>; submitting it is blocked, so handle input in script", lines)
        self.assertIn('warning  index.html has no <meta name="viewport" content="width=device-width, initial-scale=1">; it will be small on a phone', lines)
        self.assertEqual(lines[-1], "12 problem(s) to fix before sending")
        code, out, err = self.run_script("check", self.bundle(GOOD_BUNDLE))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "Ready to send: 8 file(s), %d bytes\n" % sum(len(body.encode()) for body in GOOD_BUNDLE.values()))

    def test_no_message_names_a_command_of_the_cli(self):
        page = self.bundle({"index.html": "<html></html>"})
        code, out, err = self.run_script("check", page)
        self.assertEqual(code, 0)
        self.assertIn("(the AlisX connector's `read` of `artifact-design` gives the lines for the page's head)", out)
        packed = self.bundle({"site.zip": "PK"}) / "site.zip"
        code, zipped, err = self.run_script("check", packed)
        self.assertEqual(code, 0)
        self.assertIn("A ZIP is checked by AlisX when the artifact is made from it; give the folder to check it here.", zipped)
        self.assertNotIn("alis artifacts", out + zipped)
        self.assertNotIn("`alis ", out + zipped)

    def test_the_json_is_the_clis(self):
        code, out, err = self.run_script("check", self.bundle({"index.html": "<iframe></iframe>"}), "--json")
        self.assertEqual(code, 1)
        result = json.loads(out)
        self.assertEqual(list(result), ["path", "entrypoint", "files", "bytes", "ok", "problems", "warnings"])
        self.assertEqual(list(result["problems"][0]), ["file", "line", "rule", "message"])
        self.assertEqual(list(result["warnings"][0]), ["file", "rule", "message"])
        single = self.check(self.bundle({"notes.md": "# Notes"}) / "notes.md")
        self.assertEqual(list(single), ["path", "files", "bytes", "ok", "problems", "warnings"])

    def test_the_script_stands_alone(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("_alisx", source)
        self.assertTrue(source.isascii())
        code, out, err = self.run_script("--help")
        self.assertEqual(code, 0)
        self.assertIn("artifact.py send <file or folder> --to <address>", out)
        code, out, err = self.run_script("check")
        self.assertEqual(code, 2)


@unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "symlinks as POSIX has them")
class Symlinks(ArtifactTest):
    def test_a_symlink_given_as_the_path_is_refused(self):
        folder = self.bundle(GOOD_BUNDLE)
        for target, link in ((folder, self.root / "linked-folder"), (folder / "index.html", self.root / "linked.html")):
            os.symlink(target, link)
            code, out, err = self.run_script("check", link)
            self.assertEqual(code, 1)
            self.assertIn("is a symlink, and a symlink is never followed", err)
            self.assertEqual(out, "")

    def test_a_symlink_in_the_folder_is_a_problem_and_never_followed(self):
        outside = self.bundle({"secret.html": "<iframe></iframe>", "more/deep.js": "eval(1)"}, "outside")
        folder = self.bundle(GOOD_BUNDLE)
        os.symlink(outside / "secret.html", folder / "linked.html")
        os.symlink(outside, folder / "linked")
        os.symlink(folder / "nowhere", folder / "broken.css")
        result = self.check(folder)
        self.assertEqual(placed(result["problems"]), ["broken.css:0:regular-files", "linked:0:regular-files", "linked.html:0:regular-files"])
        self.assertEqual(result["problems"][0]["message"], "is not a regular file; a bundle holds only files and folders")
        # Nothing behind a link was counted or read.
        self.assertEqual(result["files"], 8)
        uploads = Uploads()
        self.addCleanup(uploads.close)
        code, out, err = self.run_script("send", folder, "--to", uploads.address("site.zip"))
        self.assertEqual(code, 1)
        self.assertIn("Nothing was sent", err)
        self.assertEqual(uploads.requests, [])


class Sending(ArtifactTest):
    def setUp(self):
        super().setUp()
        self.uploads = Uploads()
        self.addCleanup(self.uploads.close)

    def send(self, path, name: str, *args, most: int = 0, address: str = ""):
        """Send to the stand-in; the address is never said back, however it goes."""
        address = address or self.uploads.address(name)
        code, out, err = self.run_script("send", path, "--to", address, *args, most=most)
        for unsaid in (address, TOKEN, "/uploads/"):
            self.assertNotIn(unsaid, out + err)
        return code, out, err

    def test_a_folder_is_packed_the_same_way_every_time(self):
        folder = self.bundle(dict(GOOD_BUNDLE, **{"a-b.txt": "x", "a/b.txt": "y", "café.txt": "z"}), "site")
        (folder / "empty").mkdir()
        code, out, err = self.send(folder, "site.zip")
        self.assertEqual(code, 0, err)
        os.utime(folder / "index.html", (1700000000, 1700000000))
        os.utime(folder / "js", (1600000000, 1600000000))
        os.chmod(folder / "css" / "site.css", 0o600)
        code, out, err = self.send(folder, "site.zip")
        self.assertEqual(code, 0, err)
        first, second = self.uploads.requests
        self.assertEqual(first["body"], second["body"])

        self.assertEqual((first["method"], first["path"]), ("PUT", "/uploads/%s/site.zip" % TOKEN))
        self.assertEqual(first["headers"]["content-type"], "application/octet-stream")
        self.assertEqual(first["headers"]["content-length"], str(len(first["body"])))
        with zipfile.ZipFile(io.BytesIO(first["body"])) as archive:
            self.assertIsNone(archive.testzip())
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            # In order of path, as the connector packs: a-b.txt before a/b.txt.
            self.assertEqual(names, sorted(list(GOOD_BUNDLE) + ["a-b.txt", "a/b.txt", "café.txt"]))
            self.assertLess(names.index("a-b.txt"), names.index("a/b.txt"))
            for entry in entries:
                self.assertFalse(entry.is_dir())
                self.assertNotIn("\\", entry.filename)
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.external_attr >> 16, 0o100644)
                self.assertEqual(entry.compress_type, zipfile.ZIP_DEFLATED)
                self.assertEqual(archive.read(entry), (folder / entry.filename).read_bytes())

    def test_what_comes_next_is_said(self):
        folder = self.bundle(GOOD_BUNDLE, "site")
        code, out, err = self.send(folder, "site.zip")
        self.assertEqual((code, err), (0, ""))
        size = len(self.uploads.requests[0]["body"])
        self.assertEqual(out.splitlines(), [
            "Kept site.zip (%d bytes). Give `uploads/%s/site.zip` as `upload` to the tool that takes it, within the hour." % (size, KEPT_ID),
            'Next, with the AlisX connector: create, kind "artifact", with options.uploaded_files {"site.zip": "uploads/%s/site.zip"} '
            'and a title (a new version of an existing artifact: kind "artifact version", in artifacts/<id>).' % KEPT_ID,
        ])
        # Words that name nothing kept are printed alone.
        self.uploads.answer = "plain"
        code, out, err = self.send(folder, "site.zip")
        self.assertEqual((code, out), (0, "Done.\n"))

    def test_a_single_file_is_sent_as_it_is(self):
        picture = bytes(range(256)) * 40
        for name, body in (("chart.png", picture), ("notes.md", b"# Notes\n"), ("site.zip", b"PK\x03\x04 not unpacked here"), ("report.pdf", b"%PDF-1.7")):
            path = self.bundle({name: body}) / name
            code, out, err = self.send(path, name)
            self.assertEqual(code, 0, err)
            sent = self.uploads.requests[-1]
            self.assertEqual((sent["method"], sent["body"]), ("PUT", body))
            self.assertEqual(sent["headers"]["content-length"], str(len(body)))
            self.assertNotIn("Sending", out)
            self.assertIn('{"%s": "uploads/%s/%s"}' % (name, KEPT_ID, name), out)
        page = self.bundle({"report.html": '<html><head><meta name="viewport" content="x"></head><body><form></form></body></html>'}) / "report.html"
        code, out, err = self.send(page, "q3 report (final).html".replace(" ", "%20"))
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        # Warnings and the note are said and stop nothing.
        self.assertTrue(lines[0].startswith("warning  report.html:1 has a <form>"))
        self.assertIn("A single HTML file is uploaded by itself: everything it uses must be inline.", lines)
        self.assertIn("Sending report.html as q3 report (final).html: the address was made for that name, and it is the name AlisX keeps.", lines)
        self.assertEqual(self.uploads.requests[-1]["path"], "/uploads/%s/q3%%20report%%20(final).html" % TOKEN)

    def test_a_page_with_problems_is_not_sent(self):
        code, out, err = self.send(self.bundle({"index.html": REFUSED_PAGE}), "site.zip")
        self.assertEqual(code, 1)
        self.assertIn("problem  index.html:9 has an <iframe>, which the sandbox does not load", out)
        self.assertIn("12 problem(s) to fix before sending", out)
        self.assertIn("Nothing was sent", err)
        self.assertEqual(self.uploads.requests, [])

    def test_a_folder_needs_an_address_for_a_zip(self):
        folder = self.bundle(GOOD_BUNDLE, "_q3 report")
        code, out, err = self.send(folder, "index.html")
        self.assertEqual(code, 1)
        self.assertIn("The address was made for a file named `index.html`, and a folder is sent as one .zip.", err)
        self.assertIn('an address for `q3 report.zip` (create, kind "upload", options.files ["q3 report.zip"])', err)
        self.assertIn("Nothing was sent", err)
        self.assertEqual(self.uploads.requests, [])
        code, out, err = self.send(folder, "Site.ZIP")
        self.assertEqual(code, 0, err)

    def test_more_than_an_address_takes_is_not_sent(self):
        # A file of one byte more than 30 MB, which takes no room on disk.
        big = self.root / "film.bin"
        with open(big, "wb") as handle:
            handle.truncate((30 << 20) + 1)
        code, out, err = self.send(big, "film.bin")
        self.assertEqual(code, 1)
        self.assertIn("is 30.0 MB, more than the 30.0 MB one address takes, so nothing was sent.", err)
        self.assertIn("big files left out, or the AlisX CLI", err)
        # A folder is measured as it is sent: packed.
        noise = os.urandom(6000)
        folder = self.bundle(dict(GOOD_BUNDLE, **{"noise.bin": noise}), "site")
        code, out, err = self.send(folder, "site.zip", most=4000)
        self.assertEqual(code, 1)
        self.assertIn("packed as a .zip is", err)
        self.assertIn("more than the 3.9 kB one address takes, so nothing was sent.", err)
        self.assertEqual(self.uploads.requests, [])
        code, out, err = self.send(folder, "site.zip", most=40000)
        self.assertEqual(code, 0, err)

    def test_a_refusal_is_said_in_the_servers_words(self):
        folder = self.bundle(GOOD_BUNDLE, "site")
        for answer, words in ((404, "This address takes no file: it is not one AlisX gave for this file's name, or its 30 minutes are over."),
                              (413, "site.zip is 31.0 MB, more than the 30.0 MB one file may be here. Nothing was kept."),
                              ("echo", "AlisX couldn't keep site.zip just now, sent to <the address>. Send it again in a moment.")):
            self.uploads.answer = answer
            code, out, err = self.send(folder, "site.zip")
            self.assertEqual((code, out), (1, ""), answer)
            self.assertIn(words, err)
            self.assertNotIn("Next, with the AlisX connector", out + err)

    def test_a_redirect_is_never_followed(self):
        self.uploads.answer = 302
        code, out, err = self.send(self.bundle(GOOD_BUNDLE, "site"), "site.zip")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("127.0.0.1 answered with a redirect (302), and a redirect is never followed", err)
        self.assertNotIn("elsewhere", out + err)
        # One request, to the address: the file went nowhere else.
        self.assertEqual([(r["method"], r["path"]) for r in self.uploads.requests], [("PUT", "/uploads/%s/site.zip" % TOKEN)])

    def test_a_host_that_cannot_be_reached_is_named_alone(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            port = taken.getsockname()[1]
        folder = self.bundle(GOOD_BUNDLE, "site")
        code, out, err = self.send(folder, "site.zip", address="http://127.0.0.1:%d/uploads/%s/site.zip" % (port, TOKEN))
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("Could not reach 127.0.0.1 ("), err)
        self.assertIn("Nothing was sent. In a cloud session the environment's allowed domains must include it; otherwise check the network and run this again.", err)
        # https to a server that speaks none: the same line, whatever the reason.
        code, out, err = self.send(folder, "site.zip", address=self.uploads.address("site.zip").replace("http://", "https://"))
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("Could not reach 127.0.0.1 ("), err)
        self.assertNotIn("Traceback", err)

    def test_an_address_that_is_not_one_is_refused_without_saying_it(self):
        folder = self.bundle(GOOD_BUNDLE, "site")
        for address in ("http://example.com/uploads/%s/site.zip" % TOKEN,
                        "ftp://127.0.0.1/uploads/%s/site.zip" % TOKEN,
                        self.uploads.origin + "/uploads/%s" % TOKEN,
                        self.uploads.origin + "/files/%s/site.zip" % TOKEN,
                        self.uploads.address("site.zip") + "?x=1",
                        self.uploads.address("a/b/site.zip"),
                        "uploads/%s/site.zip" % TOKEN):
            code, out, err = self.run_script("send", folder, "--to", address)
            self.assertEqual((code, out), (2, ""), address)
            self.assertIn("The address given with --to is", err)
            self.assertNotIn(TOKEN, err)
            self.assertEqual(len(err.splitlines()), 1)
        # A line that does not parse does not say the address either.
        for args in (["send", folder, "--to", self.uploads.address("site.zip"), self.uploads.address("more.zip")],
                     ["send", "--to=" + self.uploads.address("site.zip")],
                     ["post", self.uploads.address("site.zip")]):
            code, out, err = self.run_script(*args)
            self.assertEqual(code, 2)
            self.assertNotIn(TOKEN, out + err)
        self.assertEqual(self.uploads.requests, [])


class Packing(ArtifactTest):
    """What cannot be seen from outside a process: a file that changes while
    it is packed. The script's own functions are called here."""

    def test_a_file_that_changed_size_is_refused(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        import artifact
        folder = self.bundle(GOOD_BUNDLE, "site")
        result = artifact.check(str(folder), "index.html")
        self.assertTrue(result.ok)
        for change in ("longer", "shorter", "gone"):
            path = folder / "js" / "rows.js"
            if change == "gone":
                path.unlink()
            else:
                path.write_text(GOOD_BUNDLE["js/rows.js"] + "\n// more" if change == "longer" else "export")
            with self.assertRaises(artifact.Stop) as stopped:
                artifact.pack(str(folder), result.sizes, io.BytesIO())
            self.assertIn("js/rows.js changed while it was being packed, so nothing was sent.", str(stopped.exception))


if __name__ == "__main__":
    unittest.main()
