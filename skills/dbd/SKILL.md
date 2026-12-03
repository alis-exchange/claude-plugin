---
name: dbd
description: Work on a service's code in Alis Build where the code is, from clone to deploy (Define, Build, Deploy), and call a deployed service. Carries scripts for what the AlisX connector cannot do itself: clone, pull and push a product's repos (git.py), install a defined version's packages (install_packages.py), write a deployment environment's variables to a local env file (fetch_envs.py), run a service here against a deployment environment (run.py), call a deployed service's method or list its methods (invoke.py), create or merge a code block (create_block.py, merge_block.py), and connect this machine (connect.py). Use when changing a service's protos or code, running Define, Build, Deploy, when calling or trying a deployed service's API, when a skill names an `alis` command and the CLI is not installed, or when a script says the machine is not connected. Plain git fails on these repos; hand-written registry files and version pins go stale.
---

# Define, Build, Deploy from this machine

The AlisX connector does the platform's work: `define_service`, `build_service`, `deploy_service`, `get_operation`, environments, logs. The scripts here do what has to happen where the code is, and call a deployed service. A change to a service goes back and forth between the two, and this file is the order.

## The scripts

They are in `scripts/`, beside this file. Run one as `python3 <this skill's folder>/scripts/<name>.py`. They need only Python 3 and git: nothing to install. Each prints what it did and what comes next, fails with one line that says what to do, and explains itself with `--help`. Read `--help` for options; they are not repeated here.

| Script | What it does |
| --- | --- |
| `git.py clone <build environment>.<product>` | Clones the product's code and its build environment's definitions |
| `git.py pull [--rebase]`, `git.py push` | Pulls or pushes the branch checked out in the repo it is run in; `--rebase` puts this checkout's commits on top of the remote's, and undoes a rebase that stops |
| `install_packages.py <package ID>` | Takes the service's defined packages into its code, at the newest version unless `--version` names one, and says which version the code moved from and to. `--after <operation>` first waits for a define that is still running; `--auth-only` only signs in to the package registries |
| `fetch_envs.py <build environment>.<product> <deployment environment>` | Writes a deployment environment's variables to `.alis/.env` in the product's clone |
| `run.py <package ID> <deployment environment> [-- <command>]` | Runs the service here against a deployment environment: its variables, its key and the package registries, then `go run .`, `npm start` or the command given |
| `invoke.py <package ID>.<Service>/<Method> <deployment environment> '<request JSON>'` | Calls one method of the service where it is deployed, and prints the answer as JSON. `invoke.py <package ID>` lists its methods; `--describe` gives a method's request field by field and one to start from |
| `create_block.py`, `merge_block.py` | Code blocks: see `references/blocks.md` |
| `connect.py` | Connects this machine: prints a link for the person to allow in their browser, and, run again, keeps the sign-in they allowed |

## Where things are

A service is named by its package ID. `alis.os.users.v1` is the build environment `alis`, the product `os`, the service `users`, version `v1`.

```
~/alis.build/<build environment>/define/<build environment>/<product>/<service>/v<N>   its protos
~/alis.build/<build environment>/build/<product>/<service>/v<N>                         its code, with Terraform in infra/
```

`ALIS_WORKSPACE_ROOT`, when set, stands in for `~/alis.build`. The definitions are one repo for the whole build environment; each product's code is a repo of its own.

Creating a service with the connector (`create_service`) makes its record and no folders. Make the two folders above, and `infra/`, by hand in the clones.

## The loop

Each step says who does it.

1. **Script.** `git.py clone <build environment>.<product>` once. Later, `git.py pull <build environment>.<product>` before starting.
2. **You.** Edit the protos.
3. **Script.** Commit, then `git.py push` in the definitions repo.
4. **Connector.** `define_service` with the package ID in `service`. Its answer names an operation.
5. **Script.** `install_packages.py <package ID> --after <that operation>`. It waits for the define's packages in the languages the code is written in, then takes the new version into the code: do not `get_operation` on the define first. When the define failed, it says so: `get_operation` with the operation tells what in the protos to fix; fix, push and define again.
6. **You.** Write the code, build it and test it. Build and test with the product's package registries and a deployment environment's variables through `run.py <package ID> <deployment environment> -- go build ./...` (or `go test ./...`); it runs in the folder that holds the code (`backend/` where the service keeps it there). Without `--` it runs the service.
7. **Script.** Commit, then `git.py push` in the product's repo.
8. **Connector.** `build_service`. It builds and deploys nothing. Follow its operation with `get_operation` (`operation`, `service`, `wait_seconds` 55): it answers within a minute with how it stands; call it again until it is done. A failed build's answer carries the end of its logs.
9. **Connector.** `deploy_service` with the deployment environments in `environments` (the newest build unless `version` names one), and follow it with `get_operation` the same way. A production environment only on the person's own word.
10. **Script.** To see it answer: `invoke.py <package ID>.<Service>/<Method> <deployment environment> '<request JSON>'`. What runs there may be older than the latest define: an `UNIMPLEMENTED` answer usually means the new version is not deployed yet.

A change that touches no proto starts at step 6. To take a newer definition that is already defined into the code, run `install_packages.py <package ID>` alone: it finds the newest version itself, so there is nothing to look up first. Define, build and deploy read what was pushed, never what is only on this machine: an unpushed commit does not exist for them.

## When a script says the machine is not connected

It exits with code 3 and a line that starts `Not connected`. Then:

1. Run `connect.py`. It starts a sign-in and prints a link and a short code.
2. Give the person the link and the code in your answer, and ask them to open it, signed in to AlisX as themselves, and allow the sign-in. The page shows the same code. The link is good for ten minutes.
3. Run `connect.py` again. It waits up to a minute and a half for them. While it says `Not connected yet`, run it again; when it says `Connected as`, the machine is connected.
4. Run the script that stopped again.

The person allows the sign-in themselves. Never open the link or allow it for them, also when a browser you drive is signed in as them. Connect only because a script said so, for work the person asked for. One connect lasts: do not run `connect.py` again unless a script says so.

The machine stays signed in as the person who connected it, whoever works on it afterwards. `connect.py --status` says who that is, and a script the git host refuses ("not found", 403) says who it ran as and whether to connect again. The person can end the sign-in on the identity service's Devices page, which `connect.py` names when it connects. `connect.py --development` connects to AlisX's Development environment: pass it only when the person says so.

`Couldn't reach <host>` is a different failure, and `connect.py` does not fix it. The machine has no network path to that host. In a cloud session, the environment's allowed domains have to include it; tell the person which host.

## Rules

- **No AlisX CLI.** Everything here is done by the connector and these scripts. Never install the AlisX CLI or sign it in, also when a skill or an answer names an `alis` command (`references/alis-commands.md` says what does that work), and when a connector call is refused: its answer says what to change.

- **Git.** Clone, pull and push go through `git.py`. Everything that stays on the machine is plain git: status, add, commit, branch, diff, log, merge, rebase. Never force a push, and never put a token in a remote's address or in git's settings.
- **Packages.** Never write `.netrc`, `.npmrc`, a `replace` in `go.mod` or a version by hand to make packages resolve. `install_packages.py` does both the sign-in and the version, and a hand-made one stops working within the hour.
- **Secrets.** Never print, `cat` or read `.alis/.env` or `.alis/key.json` into the conversation, and never paste a value from them. Load them into the command that needs them with the line `fetch_envs.py` ends on. Changing a variable is the connector's `update_environment`, not this script.
- **Production.** `fetch_envs.py --production`, `run.py --production`, `invoke.py --production` and the connector's `confirm_production` are passed only when the person said so in this conversation.
- **Calling.** Any method `invoke.py` calls may change the service's data. Call what the person asked for; a method that answered with an error may still have done part of it, so look before calling a write again.
- **Building.** The connector's `build_service` takes, in `build_paths`, only the Dockerfiles whose code changed: the service's other images are retagged from its last build.
- **Code leaving the machine.** `create_block.py` sends a service's files to AlisX. Show the person what it lists and pass `--confirm` only on their yes.

## More

- Installing, upgrading, creating or publishing a code block: `references/blocks.md`.
- A skill or an answer names an `alis` command, or an older tool name (`define`, `wait`, `call`, `describe`): `references/alis-commands.md` says what does that work here.
