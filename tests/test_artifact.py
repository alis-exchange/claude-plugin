"""artifact.py, run as it is run for real.

    python3 -m unittest discover -s tests

Each test runs the script as its own process on a temporary folder. Neither
`check` nor `files` reaches a network. The check's cases are the AlisX CLI's own
(cli/v1/tui/internal/commands/artifacts_check_test.go), kept in step with it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "artifacts" / "scripts"
SCRIPT = SCRIPTS / "artifact.py"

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
        with a smaller limit on what one call takes."""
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
        self.assertIn("Couldn't read", err)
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
        self.assertIn("a page that links them and styles with their roles takes the account's brand fully", out)
        packed = self.bundle({"site.zip": "PK"}) / "site.zip"
        code, zipped, err = self.run_script("check", packed)
        self.assertEqual(code, 0)
        self.assertIn("A ZIP is not text, and the AlisX connector takes text files alone: give the folder it was packed from.", zipped)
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
        self.assertIn("artifact.py files <file or folder>", out)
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
        code, out, err = self.run_script("files", folder)
        self.assertEqual(code, 1)
        self.assertIn("Nothing was given", err)
        self.assertNotIn("<iframe>", out)


PICTURE = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + bytes(range(256))


class GivingFiles(ArtifactTest):
    """`files`: what the connector's upload_artifact is given, as text."""

    def given(self, *args, most: int = 0):
        code, out, err = self.run_script("files", *args, most=most)
        self.assertEqual(code, 0, out + err)
        lead = out.index("Give this list as `files`")
        head, listed = out[:lead], out[out.index("\n", lead) + 1:]
        return head, json.loads(listed)

    def test_a_folders_text_files_are_given_and_the_rest_named(self):
        bundle = dict(GOOD_BUNDLE, **{"img/chart.png": PICTURE})
        head, listed = self.given(self.bundle(bundle, "site"))
        self.assertEqual([f["path"] for f in listed],
                         ["css/site.css", "data/rows.json", "img/chart@2x.png", "img/paper.png", "index.html", "js/app.js", "js/rows.js"])
        self.assertEqual(listed[4], {"path": "index.html", "content": GOOD_PAGE})
        self.assertIn("Left out img/chart.png: it is not text (%d bytes)." % len(PICTURE), head)
        self.assertIn("where the page uses it, it will show nothing", head)

    def test_a_page_with_problems_gives_nothing(self):
        code, out, err = self.run_script("files", self.bundle({"index.html": REFUSED_PAGE}))
        self.assertEqual(code, 1)
        self.assertIn("12 problem(s) to fix before sending", out)
        self.assertIn("Nothing was given: fix what is listed as a problem and run this again.", err)
        self.assertNotIn("Give this list", out)

    def test_a_single_file_is_given_as_it_is(self):
        notes = self.bundle({"notes.md": "\ufeff# Notes\n\nDone.\n"}) / "notes.md"
        head, listed = self.given(notes)
        self.assertEqual(listed, [{"path": "notes.md", "content": "# Notes\n\nDone.\n"}])
        page = self.bundle({"q3.html": "<html><body><p>Q3</p></body></html>"}) / "q3.html"
        head, listed = self.given(page)
        self.assertIn("A single HTML file is sent by itself: everything it uses must be inline.", head)
        self.assertEqual(listed[0]["path"], "q3.html")

    def test_another_entrypoint_is_said(self):
        folder = self.bundle({"report.html": "<html><body>r</body></html>"})
        code, out, err = self.run_script("files", folder, "--entrypoint", "report.html")
        self.assertEqual(code, 0, err)
        self.assertIn('upload_artifact, with `entrypoint` "report.html"', out)

    def test_past_what_one_call_takes_is_left_out(self):
        folder = self.bundle({"index.html": "<html><body>%s</body></html>" % ("x" * 3000), "notes.md": "y" * 3000})
        head, listed = self.given(folder, most=4000)
        self.assertEqual([f["path"] for f in listed], ["index.html"])
        self.assertIn("Left out notes.md: the files before it come to the 3.9 kB one call takes", head)

    def test_nothing_that_is_text_is_said(self):
        picture = self.bundle({"chart.png": PICTURE}) / "chart.png"
        code, out, err = self.run_script("files", picture)
        self.assertEqual(code, 1)
        self.assertIn("No file of %s is text" % picture, err)


if __name__ == "__main__":
    unittest.main()
