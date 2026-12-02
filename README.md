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

If your Claude account already has the AlisX connector at `https://mcp-v2.alisx.com` (added in Claude's settings), Claude Code may list the plugin's own entry beside it as needing a sign-in, and tell you it cannot reach AlisX until you sign it in. Sign it in once with `/mcp`: both are the same server.

## What is in it

| Part | Where | What it is for |
| --- | --- | --- |
| The AlisX connector | `.mcp.json` | The platform's work: skills, Alis Ideate, artifacts, and Define, Build, Deploy. It is the server `alis.os.mcp.v2` at `https://mcp-v2.alisx.com` |
| The `dbd` skill | `skills/dbd/` | The machine's work on a service's code, and the order in which machine steps and connector calls alternate |
| Seven scripts | `skills/dbd/scripts/` | What has to happen where the code is |
| The `artifacts` skill | `skills/artifacts/` | Sharing a page or a file as a link: which way a page reaches the connector, and what the check before sending looks for |
| One script | `skills/artifacts/scripts/` | `artifact.py`: checks a page as the artifacts sandbox will serve it, and sends a file or a folder from disk |

The skills are few on purpose. The connector describes itself (its instructions, its tools, its `describe` tool), and how to do a piece of work lives in the AlisX Skill Store, which the connector searches. The plugin's skills hold only what neither can know: the machine's half.

There are no hooks yet. Everything here works where no hook runs.

## The scripts

Python 3 and git, standard library only: nothing to install.

| Script | What it does |
| --- | --- |
| `connect.py` | Trades the connector's one-time code for a sign-in kept on the machine |
| `git.py` | `clone`, `pull` (`--rebase` too) and `push` a product's repos, signed in for that one command |
| `install_packages.py` | Signs the machine in to a product's package registries and runs the install commands AlisX generates (`--after <operation>`: waits for a define first; `--auth-only`: the sign-in alone) |
| `fetch_envs.py` | Writes a deployment environment's variables to `.alis/.env` in the product's clone |
| `run.py` | Runs a service on the machine against a deployment environment: its variables, its key and the package registries |
| `create_block.py` | Creates a code block from a service's files |
| `merge_block.py` | Merges an installed block's branch into the main branches and pushes |

`_alisx.py` is what they share: the sign-in, the calls to the API, names and folders, and git.

`artifact.py`, in the `artifacts` skill, stands alone and needs no sign-in: `check` reads a page and reaches nothing, and `send` sends to an address the connector made for that one file, which is its leave.

## How sign-in works

1. Claude signs in to the connector by identifying itself (a Client ID Metadata Document). The plugin holds the connector's address and nothing else: no client id, no secret.
2. A script that needs the platform says the machine is not connected. Claude calls the connector's `connect` tool, and the answer is a one-time code in the command to run.
3. `connect.py` trades the code at the identity service for a sign-in, kept in `~/.alisx/plugin/` where only the person can read it. No client secret is involved.
4. Each script renews a short-lived token from that sign-in. The token is for the AlisX API (`api.alisx.com`) and for build work alone (`build:read build:write`). It is also the password git is given, for the one command that needs it.

The scripts call the public API in JSON over HTTPS: `POST https://api.alisx.com/alis.os.gateway.v1.<Service>/<Method>`.

| Setting | Default | What it changes |
| --- | --- | --- |
| `ALISX_PLUGIN_HOME` | `~/.alisx/plugin` | Where the sign-in is kept |
| `ALISX_API_URL` | `https://api.alisx.com`, or `https://api.alisx.dev` for a Development sign-in | The API's address |
| `ALISX_GIT_URL` | `https://git.{build_environment}.alis.dev/{build_environment}`, or `https://git.{build_environment}.alisdev.dev/{build_environment}` for a Development sign-in | A build environment's git host |
| `ALIS_WORKSPACE_ROOT` | `~/alis.build` | Where products are cloned, as for the AlisX CLI |

## What it sends, and where

| Where | What goes there | When |
| --- | --- | --- |
| `https://mcp-v2.alisx.com` | Claude's calls to the AlisX connector | Whenever Claude uses a connector tool, signed in as you |
| `https://identity.alisx.com` | The connector's one-time code, traded for a sign-in | Once, when `connect.py` connects the computer |
| `https://api.alisx.com` (`https://api.alisx.dev` for a Development sign-in) | The scripts' API calls: names, versions, deployment environments, operations | Each script that needs AlisX |
| `https://git.{build environment}.alis.dev` (`alisdev.dev` for Development) | git clone, pull and push of a product's repos | `git.py` and `merge_block.py`, for that one command |
| A product's package registries, as AlisX names them | The install commands of Go, npm, pip and Dart, signed in with your token | `install_packages.py` |
| An upload address the connector gives | The page, file or folder you chose to share | `artifact.py send`, for that one file |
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
