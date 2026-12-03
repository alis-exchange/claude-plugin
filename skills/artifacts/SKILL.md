---
name: artifacts
description: Share a page, report, deck or file as an artifact on the AlisX Platform, a private versioned link served in the account's brand, from this machine. Carries artifact.py, which checks that a page works in the artifacts sandbox and gives a page or a whole folder on disk as the text files the AlisX connector's upload_artifact takes. Use when asked to share, publish or send a link to an HTML or Markdown page, a report, a dashboard or a file, when a page already on disk has to become an artifact or a new version of one, or when a skill names artifact.py or an `alis artifacts` command.
---

# Pages and files as links

The AlisX connector makes the artifact, its versions and its links: `upload_artifact` makes an artifact or a new version of one from text files, and `share_artifact` publishes it and makes its links. `scripts/artifact.py`, beside this file, does what has to happen where the files are: it checks a page and gives its files as text. It needs only Python 3, and no sign-in. Run it as `python3 <this skill's folder>/scripts/artifact.py`.

## Which way

| What there is | What to do |
| --- | --- |
| A page you are writing now: one HTML or Markdown file, or a few small text files | Do not write it to disk first. Put the text in `upload_artifact`'s `files` (`[{"path": "index.html", "content": "..."}]`) with a `title`. The connector checks the page before it makes anything. |
| Files already on disk: a folder with its assets, a report a program wrote | `artifact.py files <folder or file>`. It checks the page and prints the list to give as `files`. |
| A page on disk that changed | `artifact.py files` again, then `upload_artifact` with `artifact` `artifacts/<id>`. When the page is already shared, `share_artifact` with `artifact` alone afterwards: the links serve the earlier version until it is published. |
| An artifact there already is, known by its title | `list_artifacts`, with the title's words in `query`. |

The connector takes text files alone, at most 10 MB a call and 2,000 files. An image, a PDF, a font or a .zip cannot be sent: `artifact.py files` leaves each out and names it. Tell the person what was left out and that the page shows nothing where it used it. Never type a file's base64 into a call.

Style a page with the roles of the hosted tokens (link `/_artifacts/assets/fonts.css` and `/_artifacts/assets/alisx-tokens-0.42.0.css` in its head), never with the brand's colours, fonts or a copied logo: the page is then served in the account's brand, and follows it when it changes.

## The check

`artifact.py check <folder or file>` reads a page as the artifacts sandbox will serve it and names what would not work there, each with its file and line. It reads files only and reaches nothing. `files` runs the same check first and gives nothing when it finds a problem. The connector runs it too on what a call carries.

A problem stops the page working, so it stops `files`:

- A load from another host: a font, script, stylesheet, image or `fetch` with an `https://` or `//` address. Put the file in the folder. The two hosted files above are the exception.
- A path that starts with `/`, or a file the page points at that is not in the folder. Use paths relative to the page.
- An `<iframe>`, a `<frame>` or a `<base>`; `eval` or `new Function`.
- A folder named `__alis`, more than 2,000 files, or no `index.html` (name another page with `--entrypoint`, and give it to `upload_artifact` as `entrypoint`).

A warning stops nothing: browser storage or cookies (they throw in the sandbox: keep state in memory), a `<form>` (handle input in script), no viewport line, or a page that does not link the hosted tokens.

Fix what the check names and run it again. Do not rename things to get past it.

## Links

- A new artifact is private and unpublished. `get_artifact` gives an address for the person to look at it, good for a short while.
- A link that lasts is made by `share_artifact`, with who may open it: `emails`, `domains` (each verified when the link is opened) or `open_to_anyone`. It publishes the artifact where it is not yet. Share only when the person asked for a link or to share the page.
- "A link only I can open" or "a link, but keep it private for now" is a link whose `emails` holds their own address alone. They can widen it later: `share_artifact` with `share` naming that link.
- A new version is not served by the links until `share_artifact` publishes it (`artifact` alone).
- Taking a link back (`revoke`) or the artifact offline (`unpublish`) is asked first: the first call answers with the question for the person.

A page shared as a link is an artifact, never a deployed service.
