# When a skill or an answer names an `alis` command

Many skills in the AlisX Skill Store were written for the AlisX CLI (`alis ...`) or for an older connector. Where the CLI is not installed, the same work is done by a connector tool or by one of this skill's scripts. Follow the skill's steps and substitute from the tables.

Each connector tool says what it takes in its own description. When a call is refused, its answer says what to change: never install the AlisX CLI to get round it.

## `alis` commands

| The skill says | Do this |
| --- | --- |
| `alis clone <build environment>.<product>` | `git.py clone <build environment>.<product>` |
| `git clone`, `git pull`, `git push` on a product's or the definitions repo | `git.py clone`, `git.py pull`, `git.py push` |
| `alis define <package> --dry-run` | No check before pushing: push, `define_service`, and `get_operation` says what in the protos failed |
| `alis define <package>` | Connector: `define_service`, then `get_operation` with `wait_seconds` until it is done |
| `alis define <package> --install` | Connector: `define_service`. Then `install_packages.py <package> --after <its operation>`, which waits for the define and installs: no `get_operation` first |
| `alis packages install <package>` | `install_packages.py <package>` |
| `alis packages upgrade <package>` | `install_packages.py <package>`, or with `--upgrade-all` for third-party packages too |
| `alis packages add <package>` | `install_packages.py <package> --add` |
| `alis build <package>` | Connector: `build_service`, then `get_operation` |
| `alis build <package> --deploy -e <environment>` | Connector: `build_service`, `get_operation` until it is done, then `deploy_service` with `environments`, and `get_operation` again: building deploys nothing |
| `alis deploy <package>` | Connector: `deploy_service`, with `version` and `environments`, then `get_operation` |
| `alis operations wait <operation>` | Connector: `get_operation` with `wait_seconds` (at most 55); call it again until it is done |
| `alis logs` | Connector: `get_service_logs` |
| Build or deploy logs | Connector: `get_operation` with `service`: a failed one carries the end of its logs |
| `alis call`, `alis rpc invoke`, `alis rpc describe` | `invoke.py <package>` for its methods, `invoke.py <method> --describe`, `invoke.py <method> <deployment environment> '<request JSON>'` |
| `alis environment list` | Connector: `list_environments` |
| `alis environment refresh` | `fetch_envs.py <build environment>.<product> <deployment environment>` |
| `alis environment set`, `unset` | Connector: `update_environment`, with `variables` or `unset` |
| `alis service new <package>` | Connector: `create_service`. Then make its folders by hand (see SKILL.md, "Where things are") |
| `alis blocks merge` | `merge_block.py <code block ID> <package>`, after the block was installed (see `blocks.md`) |
| `alis blocks create` | `create_block.py` (see `blocks.md`) |
| `alis skills search`, `suggest`, `load` | Connector: `search_skills`; `load_skill` |
| `alis skills create`, `edit`, `publish`, `share` | Connector: `upload_skill`, `share_skill` |
| `alis artifacts check <path>` | `artifact.py check <path>`, the `artifacts` skill's script |
| `alis artifacts create <path>` | A page being written now: connector `upload_artifact`, its text in `files`. Files on disk: `artifact.py files <path>`, then `upload_artifact` with the list it prints |
| `alis artifacts versions upload` | The same, with `artifact` naming it |
| `alis artifacts versions preview` | Connector: `get_artifact`, which gives a preview address |
| `alis artifacts publish`, `shares create` | Connector: `share_artifact` |
| `alis ideate context <project>` | Connector: `get_project` |
| `alis specialist ...` | Connector: `list_conversations`, `get_conversation`, `send_message`, `resolve_conversation` |
| `alis whoami` | Connector: `whoami` |

`--json`, `--async` and `--approve` have no counterpart: a connector tool answers in words, starts an operation to follow with `get_operation`, and asks the person itself where that is needed. `--confirm-production` is the connector's `confirm_production`, and `--production` of `fetch_envs.py`, `run.py` and `invoke.py`, passed only on the person's word.

## No counterpart here

Say so; do not improvise them.

- `alis blocks install`, `upgrade`, `uninstall`, `publish`, and finding a code block account: the connector has no code-block tools (see `blocks.md`).
- `alis catch-up`: the connector does not give what the team did lately.
- `alis artifacts design`: there is no design kit to read; `artifacts` says how a page takes the account's brand.
- `alis preview`, `alis workstation handoff`, `alis doctor`, `alis upgrade`, `alis login`: the CLI's own.
- `.NET`, Swift, Rust, Java and Kotlin packages: `install_packages.py` sets up Go, Node, Python and Dart.

## Older tool names

| The skill says | Do this |
| --- | --- |
| `define`, `build`, `deploy` | `define_service`, `build_service` (then `deploy_service`: a build deploys nothing), `deploy_service` |
| `wait`, `wait_for_operation`, `read` of `operations/<id>` | `get_operation`, with `wait_seconds` to wait |
| `call`, `call_service_method`, `describe_service_api` | `invoke.py` |
| `read` of `skills/<id>`, `search` kind `skill`, `list_skills` | `load_skill`, `search_skills` |
| `read` of `products/<...>`, `view_product` | `get_product`, `list_services`, `list_environments` |
| `read` of `services/<package>` | `get_service` |
| `read` of `services/<package>`, part `logs` | `get_service_logs` |
| `update` of an environment's variables | `update_environment` |
| `create`, kind `artifact`; `publish`; `read` of `artifacts/<id>` | `upload_artifact`; `share_artifact`; `get_artifact` |
| `read` of `ideas/<id>`, `search` kind `project` | `get_project`, `search_projects` |
| `read` of `me` | `whoami` |
| `describe` | Nothing to call: each tool's description says what it takes |
| `connect` | Nothing to call: a script that needs this machine connected says so, and `connect.py` connects it |
| `get_git_credentials` | Nothing to fetch: `git.py` signs git in |
| `reveal_environment_variables` | `fetch_envs.py`, which writes the values to a file and never shows them |
| `run_sandbox_command` and the other sandbox tools | Run the command on this machine |

Any other older name is a connector tool named for what it does, a verb and the thing: `create_service`, `get_environment`, `list_interviews`.

An organisation is a build environment, a landing zone is a build environment, and a neuron is a service: older skills use the first word of each pair.
