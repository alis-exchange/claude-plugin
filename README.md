# AlisX

AlisX is the agent-native platform that brings structure to how and where AI work happens. With it, Claude works from your team's skills in the AlisX Skill Store, from your projects, interviews and artifacts in Alis Ideate, and from your build environments in Alis Build, where it defines, builds and deploys your services from where your code is. When you need a person, it writes to AlisX Specialists.

The AlisX plugin for Claude holds the AlisX connector and two skills, `dbd` and `artifacts`, with the scripts for the steps that happen on the computer where your code is.

## Install

Once AlisX is in Claude's plugin directory, install it from there. In Claude Code you can also add this repo as a marketplace:

```
/plugin marketplace add alis-exchange/claude-plugin
/plugin install alisx@alisx
```

If you have the earlier AlisX plugin for the CLI, turn it off first (`/plugin disable alis@alis`): the two give opposite advice on whether to use the CLI. Before version 2.0.0 this plugin was named `alis` too: if you installed `alis@alisx`, uninstall it and install `alisx@alisx`.

If your Claude account already has the AlisX connector at `https://mcp-v3.alisx.com` (added in Claude's settings), Claude Code may list the plugin's own entry beside it as needing a sign-in, and tell you it cannot reach AlisX until you sign it in. Sign it in once with `/mcp`: both are the same server.

## What is in it

| Part | Where | What it is for |
| --- | --- | --- |
| The AlisX connector | `.mcp.json` | The platform's work: skills, Alis Ideate, artifacts, and Define, Build, Deploy. It is the server `alis.os.mcp.v3` at `https://mcp-v3.alisx.com` |
| The `dbd` skill | `skills/dbd/` | The machine's work on a service's code, and the order in which machine steps and connector calls alternate |
| Eight scripts | `skills/dbd/scripts/` | What has to happen where the code is, and calling a deployed service |
| The `artifacts` skill | `skills/artifacts/` | Sharing a page or a file as a link: which way a page reaches the connector, and what the check before sending looks for |
| One script | `skills/artifacts/scripts/` | `artifact.py`: checks a page as the artifacts sandbox will serve it, and gives a file or a folder on disk as the text files the connector takes |

The skills are few on purpose. The connector describes itself (its instructions and its tools' descriptions), and how to do a piece of work lives in the AlisX Skill Store, which the connector searches. The plugin's skills hold only what neither can know: the machine's half.

There are no hooks yet. Everything here works where no hook runs.

## The scripts

Python 3 and git, standard library only: nothing to install.

| Script | What it does |
| --- | --- |
| `connect.py` | Connects the machine: prints a link you allow in your browser, then keeps the sign-in you allowed |
| `git.py` | `clone`, `pull` (`--rebase` too) and `push` a product's repos, signed in for that one command |
| `install_packages.py` | Signs the machine in to a product's package registries and runs the install commands AlisX generates (`--after <operation>`: waits for a define first; `--auth-only`: the sign-in alone) |
| `fetch_envs.py` | Writes a deployment environment's variables to `.alis/.env` in the product's clone |
| `run.py` | Runs a service on the machine against a deployment environment: its variables, its key and the package registries |
| `invoke.py` | Calls a method of a service where it is deployed, with the request and the answer as JSON, or lists its methods and a method's request. AlisX makes the call: no credential for the service comes to the machine |
| `create_block.py` | Creates a code block from a service's files |
| `merge_block.py` | Merges an installed block's branch into the main branches and pushes |

`_alisx.py` is what they share: the sign-in, the calls to the API, names and folders, and git.

`artifact.py`, in the `artifacts` skill, stands alone, needs no sign-in and reaches nothing: `check` reads a page, and `files` prints a page's or a folder's text files for Claude to give the connector.

## How sign-in works

The connector and the scripts sign in apart, and neither hands the other a credential.

1. Claude signs in to the connector by identifying itself (a Client ID Metadata Document). For the connector the plugin holds its address and nothing else.
2. A script that needs the platform says the machine is not connected. Claude runs `connect.py`, which asks AlisX's identity service to start a sign-in (a device sign-in, RFC 8628) and prints a link and a short code.
3. You open the link in your browser, signed in to AlisX as yourself, check that the page shows the same code, and allow it. Nothing is connected until you do, and Claude is told never to allow it for you.
4. `connect.py`, run again, collects the sign-in and keeps it in `~/.alisx/plugin/`, where only you can read it. The scripts sign in as the app "Claude" by its client id, which is not a secret; no client secret is involved. The sign-in is listed on the identity service's Devices page (`https://identity.alisx.com/devices`), where you can end it.
5. Each script renews a short-lived token from that sign-in. The token is for the AlisX API (`api.alisx.com`) and for build work alone (`build:read build:write`). It is also the password git is given, for the one command that needs it.

The scripts call the public API in JSON over HTTPS: `POST https://api.alisx.com/alis.os.gateway.v1.<Service>/<Method>`.

| Setting | Default | What it changes |
| --- | --- | --- |
| `ALISX_PLUGIN_HOME` | `~/.alisx/plugin` | Where the sign-in is kept |
| `ALISX_CONNECT_WAIT` | `90` | How many seconds one run of `connect.py` waits for you to allow the sign-in |
| `ALISX_API_URL` | `https://api.alisx.com`, or `https://api.alisx.dev` for a Development sign-in | The API's address |
| `ALISX_GIT_URL` | `https://git.{build_environment}.alis.dev/{build_environment}`, or `https://git.{build_environment}.alisdev.dev/{build_environment}` for a Development sign-in | A build environment's git host |
| `ALIS_WORKSPACE_ROOT` | `~/alis.build` | Where products are cloned, as for the AlisX CLI |

## What it sends, and where

| Where | What goes there | When |
| --- | --- | --- |
| `https://mcp-v3.alisx.com` | Claude's calls to the AlisX connector | Whenever Claude uses a connector tool, signed in as you |
| `https://identity.alisx.com` (`https://identity.alisx.dev` for a Development sign-in) | The request that starts a sign-in, then the requests that collect it once you allowed it; afterwards each renewal of the scripts' short-lived token | When `connect.py` connects the computer, and when a script's token has run out |
| `https://api.alisx.com` (`https://api.alisx.dev` for a Development sign-in) | The scripts' API calls: names, versions, deployment environments, operations, and a request `invoke.py` asks AlisX to send to a deployed service | Each script that needs AlisX |
| `https://git.{build environment}.alis.dev` (`alisdev.dev` for Development) | git clone, pull and push of a product's repos | `git.py` and `merge_block.py`, for that one command |
| A product's package registries, as AlisX names them | The install commands of Go, npm, pip and Dart, signed in with your token | `install_packages.py` |
| The AlisX API | A service's code, Terraform and protos, listed for you first | `create_block.py`, only with `--confirm` after you said yes |

Kept on the computer and sent nowhere else:

- the sign-in, in `~/.alisx/plugin/`, readable only by you
- a deployment environment's variables and service account key, in the clone's `.alis/` folder, which `fetch_envs.py` writes and never prints
- the package registries' sign-in, which `install_packages.py` adds for those hosts alone to `~/.netrc`, `~/.npmrc` and Dart's `pub-tokens.json`

The plugin sends nothing for analytics.

## Testing

```sh
python3 -m unittest discover -s tests
```

The tests run each script as its own process against a stand-in for the identity service and the API (`tests/fake.py`), a temporary home folder and throwaway git repos. Nothing reaches the network. They need git, and git-lfs for one case that is skipped without it.

## Not here yet

- **Five languages.** `install_packages.py` sets up Go, Node, Python and Dart. .NET, Swift, Rust, Java and Kotlin are named and left to the AlisX CLI.
- **Previews and workstation handoff** stay with the AlisX CLI.
- **Files that are not text** (images, PDFs, fonts) cannot be shared as artifacts yet: the connector takes text files alone.
- **Code blocks**: installing, upgrading and publishing one has no connector tool; the AlisX console does it.
