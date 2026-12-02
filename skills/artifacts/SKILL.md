---
name: artifacts
description: Share a page, report, deck or file as an artifact on the AlisX Platform, a private versioned link served in the account's brand, from this machine. Carries artifact.py, which checks that a page works in the artifacts sandbox and sends a file or a whole folder from disk for the AlisX connector to make the artifact from. Use when asked to share, publish or send a link to an HTML or Markdown page, a report, a dashboard or a file, when a page already on disk has to become an artifact or a new version of one, or when a connector answer or a skill names artifact.py or an `alis artifacts` command.
---

# Pages and files as links

The AlisX connector makes the artifact, its versions and its links. `scripts/artifact.py`, beside this file, does what has to happen where the files are: it checks a page and sends it. It needs only Python 3, and no sign-in: the address the connector hands out is its leave. Run it as `python3 <this skill's folder>/scripts/artifact.py`.

## Which way

| What there is | What to do |
| --- | --- |
| A page you are writing now: one HTML or Markdown file, or a few small text files | Do not write it to disk first. Put the text in the connector's `create`, kind `artifact`, `options.files` (path to text). One call, and the connector checks the page before it makes anything. |
| Files already on disk: a folder with its assets, a report a program wrote, images, a PDF, anything large or not text | `artifact.py send`, below. Never type a file's content or its base64 into a call. |
| A page on disk that changed | `artifact.py send` again, then `create`, kind `artifact version`, `in` `artifacts/<id>`. When the page is already shared, add `options.publish` true: updating a shared page means the links people have show the new version. |
| An artifact there already is, known by its title | `search`, kind `artifact`, with the title's words in `query`. |

Before writing a page, read the design kit once: `read`, thing `artifact-design`. It gives the two lines for the page's head and the roles to style with. Style with the roles, never with the brand's colours, fonts or a copied logo: the page is then served in the account's brand, and follows it when it changes.

## From disk: three steps

1. **Connector.** `create`, kind `upload`, with `options.files` naming what will be sent: `["<name>.zip"]` for a folder, the file's own name for one file. The answer gives an address for each name.
2. **Script.** `artifact.py send <folder or file> --to '<address>'`. It checks the page, packs a folder into one .zip, sends it, and prints what was kept: `uploads/<id>/<name>`. Do not run `check` first: `send` does.
3. **Connector.** `create`, kind `artifact`, with `options.title` and `options.uploaded_files` `{"<name>": "uploads/<id>/<name>"}`. When the person asked for a link, make it in this same call: `options.publish` true, with the link's gate beside it (see Links). A new version of an artifact there already is: kind `artifact version`, `in` `artifacts/<id>`, with the same `uploaded_files`.

An address takes its file again for 30 minutes. After a change to the page, repeat steps 2 and 3 only. One address takes at most 30 MB.

## The check

`artifact.py check <folder or file>` reads a page as the artifacts sandbox will serve it and names what would not work there, each with its file and line. It reads files only and reaches nothing. `send` runs the same check first and sends nothing when it finds a problem. The connector runs it too on what a call carries.

A problem stops the page working, so it stops the send:

- A load from another host: a font, script, stylesheet, image or `fetch` with an `https://` or `//` address. Put the file in the folder. The two hosted files the design kit names are the exception.
- A path that starts with `/`, or a file the page points at that is not in the folder. Use paths relative to the page.
- An `<iframe>`, a `<frame>` or a `<base>`; `eval` or `new Function`.
- A folder named `__alis`, more than 2,000 files, or no `index.html` (name another page with `--entrypoint`).

A warning stops nothing: browser storage or cookies (they throw in the sandbox: keep state in memory), a `<form>` (handle input in script), no viewport line, or a page that does not link the hosted tokens.

Fix what the check names and run it again. Do not rename things to get past it.

## Links

- A new artifact is private. Its answer carries an address for the person to look at it, good for 15 minutes; `read`, thing `artifacts/<id>`, part `preview` makes a new one.
- A link that lasts is made by publishing. Publish only when the person asked for a link or to share the page. When the artifact is being made: `options.publish` true in that `create`. Later: `publish`, thing `artifacts/<id>`, with `options.share` true.
- "A link only I can open" or "a link, but keep it private for now" is a published link whose `options.emails` holds their own address alone. They can widen it later.
- Other gates on a link: `password`, `emails` and `domains` (each verified), `verify_email`, `expires`.
- A PDF of a page: `options.pdf` true when the artifact or the version is made.

A page shared as a link is an artifact, never a deployed service.
