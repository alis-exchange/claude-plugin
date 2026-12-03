"""The plugin's scripts, run as they are run for real.

    python3 -m unittest discover -s tests

Each test runs a script as its own process against a stand-in for AlisX
(tests/fake.py) and a temporary home folder. Nothing reaches the network.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake import SCRIPTS, GitHost, Machine, Platform, Refused  # noqa: E402

SERVICE = "organisations/alis/products/os/neurons/users-v1"


class ScriptTest(unittest.TestCase):
    def setUp(self):
        self.platform = Platform()
        self.machine = Machine(self.platform)
        self.addCleanup(self.platform.close)
        self.addCleanup(self.machine.close)
        self.platform.methods["NeuronsService/ListNeurons"] = lambda body: {
            "neurons": [{"name": SERVICE, "packageId": "alis.os.users.v1"}]
        }

    def private(self, path: Path) -> None:
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, "%s must be readable by its owner alone" % path)


class Connecting(ScriptTest):
    def setUp(self):
        super().setUp()
        self.kept = self.machine.home / ".alisx" / "plugin"

    def test_a_script_says_it_is_not_connected(self):
        for script, args in (("connect.py", ["--status"]), ("fetch_envs.py", ["alis.os", "Development"]), ("git.py", ["clone", "alis.os"])):
            code, out, err = self.machine.run(script, *args)
            self.assertEqual(code, 3, script)
            self.assertIn("Not connected", err)
            self.assertIn("Run connect.py", err)
            # Connecting is the script's own work, and nobody else's to hand out.
            self.assertNotIn("`connect` tool", err)
            self.assertNotIn("connector", err)

    def test_the_first_run_prints_a_link_for_the_person_and_keeps_the_rest_private(self):
        code, out, err = self.machine.start_connecting()
        self.assertEqual(code, 0, err)
        self.assertIn(self.platform.address + "/device?user_code=BCDF-GHJK", out)
        self.assertIn("The page shows the code BCDF-GHJK", out)
        self.assertIn("good for 10 minutes", out)
        self.assertIn("run connect.py again", out)
        # It asks as the app, with no secret and no code from anyone.
        self.assertEqual(self.platform.device_requests, [{"client_id": "the-claude-app"}])
        self.assertEqual(self.platform.token_requests, [])
        # What the sign-in is asked for with stays on the machine, the person's alone.
        self.assertNotIn("device-1", out + err)
        self.private(self.kept / "pending.json")
        self.assertEqual(json.loads((self.kept / "pending.json").read_text())["device_code"], "device-1")
        self.assertFalse((self.kept / "sign-in.json").exists())

    def test_the_run_after_the_person_allowed_it_keeps_a_sign_in_private(self):
        self.machine.start_connecting()
        self.platform.decide("approved")
        code, out, err = self.machine.run("connect.py")
        self.assertEqual(code, 0, err)
        self.assertIn("Connected as builder@example.com", out)
        self.assertIn(self.platform.address + "/devices", out)
        asked = self.platform.token_requests[0]
        self.assertEqual(asked, {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": "device-1", "client_id": "the-claude-app"})
        self.private(self.kept / "sign-in.json")
        self.assertEqual(json.loads((self.kept / "sign-in.json").read_text())["refresh_token"], "refresh-1")
        self.assertFalse((self.kept / "pending.json").exists())
        # Each token the scripts ask for is for the API and for build work alone.
        renewed = [r for r in self.platform.token_requests if r["grant_type"] == "refresh_token"][0]
        self.assertEqual((renewed["resource"], renewed["scope"], renewed["client_id"]), ("https://api.alisx.com", "build:read build:write", "the-claude-app"))
        self.assertNotIn("device-1", out + err)
        self.assertNotIn("refresh-1", out + err)
        # Only one sign-in was ever started.
        self.assertEqual(len(self.platform.device_requests), 1)

    def test_a_sign_in_not_allowed_yet_is_waited_for_by_running_again(self):
        self.machine.start_connecting()
        for _ in range(2):
            code, out, err = self.machine.run("connect.py")
            self.assertEqual(code, 1, out + err)
            self.assertIn("Not connected yet", err)
            self.assertIn(self.platform.address + "/device?user_code=BCDF-GHJK", err)
            self.assertIn("Run connect.py again", err)
            self.assertNotIn("device-1", out + err)
        self.assertTrue((self.kept / "pending.json").exists())
        self.assertFalse((self.kept / "sign-in.json").exists())
        self.assertEqual(len(self.platform.device_requests), 1)
        self.platform.decide("approved")
        code, out, err = self.machine.run("connect.py")
        self.assertEqual(code, 0, err)
        self.assertIn("Connected as builder@example.com", out)

    def test_a_run_waits_for_the_person_and_asks_no_faster_than_it_was_told(self):
        self.platform.interval = 1
        self.machine.env["ALISX_CONNECT_WAIT"] = "20"
        self.platform.allows_after = 1
        self.machine.start_connecting()
        began = time.time()
        code, out, err = self.machine.run("connect.py")
        self.assertEqual(code, 0, err)
        self.assertIn("Connected as builder@example.com", out)
        asks = [r for r in self.platform.token_requests if r["grant_type"].endswith("device_code")]
        self.assertEqual(len(asks), 2)
        self.assertGreaterEqual(time.time() - began, 1)

    def test_a_sign_in_the_person_declined_is_said_and_dropped(self):
        self.machine.start_connecting()
        self.platform.decide("denied")
        code, out, err = self.machine.run("connect.py")
        self.assertEqual(code, 1, out + err)
        self.assertIn("declined", err)
        self.assertFalse((self.kept / "pending.json").exists())
        self.assertFalse((self.kept / "sign-in.json").exists())

    def test_a_link_that_lapsed_is_said_and_the_next_run_starts_anew(self):
        self.machine.start_connecting()
        self.platform.decide("expired")
        code, out, err = self.machine.run("connect.py")
        self.assertEqual(code, 1, out + err)
        self.assertIn("lapsed", err)
        self.assertIn("Run connect.py again for a new link", err)
        self.assertFalse((self.kept / "pending.json").exists())
        code, out, err = self.machine.start_connecting()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.platform.device_requests), 2)

    def test_a_link_past_its_time_on_this_machine_is_not_asked_for(self):
        self.machine.start_connecting()
        pending = json.loads((self.kept / "pending.json").read_text())
        pending["expires_at"] = 1
        (self.kept / "pending.json").write_text(json.dumps(pending))
        code, out, err = self.machine.run("connect.py", "--client-id", "the-claude-app", "--identity", self.platform.address)
        self.assertEqual(code, 0, err)
        self.assertIn("/device?user_code=", out)
        self.assertEqual(len(self.platform.device_requests), 2)
        self.assertEqual(self.platform.token_requests, [])

    def test_an_app_that_may_not_sign_in_this_way_is_alisxs_to_put_right(self):
        self.platform.device_sign_in = False
        code, out, err = self.machine.start_connecting()
        self.assertEqual(code, 1, out + err)
        self.assertIn("does not let the plugin's scripts sign in this way", err)
        self.assertIn("AlisX's to put right", err)
        self.assertFalse((self.kept / "pending.json").exists())

    def test_a_run_that_names_another_identity_service_starts_its_own_sign_in(self):
        self.machine.start_connecting()
        other = Platform()
        self.addCleanup(other.close)
        code, out, err = self.machine.run("connect.py", "--client-id", "the-claude-app", "--identity", other.address)
        self.assertEqual(code, 0, err)
        self.assertIn(other.address + "/device?user_code=", out)
        self.assertEqual(json.loads((self.kept / "pending.json").read_text())["identity"], other.address)

    def test_an_identity_service_that_is_not_alisxs_needs_its_client_named(self):
        code, out, err = self.machine.run("connect.py", "--identity", self.platform.address)
        self.assertEqual(code, 2, out + err)
        self.assertIn("--client-id", err)
        self.assertEqual(self.platform.device_requests, [])

    def test_each_environment_has_its_identity_service_and_its_app(self):
        asked = subprocess.run(
            [sys.executable, "-c", "import sys; sys.path.insert(0, %r); import _alisx, json\nprint(json.dumps(_alisx.CLIENT_IDS))" % str(SCRIPTS)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
        )
        ids = json.loads(asked.stdout)
        self.assertEqual(sorted(ids), ["https://identity.alisx.com", "https://identity.alisx.dev"], asked.stderr)
        self.assertEqual(len(set(ids.values())), 2)

    def test_a_sign_in_that_ended_says_to_connect_again(self):
        self.machine.connect()
        self.platform.refresh_tokens.clear()
        (self.kept / "token.json").unlink()
        code, out, err = self.machine.run("connect.py", "--status")
        self.assertEqual(code, 3)
        self.assertIn("no longer good", err)
        self.assertIn("Run connect.py again", err)

    def test_disconnect_removes_the_sign_in(self):
        self.machine.connect()
        code, out, err = self.machine.run("connect.py", "--disconnect")
        self.assertEqual(code, 0)
        self.assertFalse((self.kept / "sign-in.json").exists())

    def test_disconnect_removes_a_sign_in_still_waited_for(self):
        self.machine.start_connecting()
        code, out, err = self.machine.run("connect.py", "--disconnect")
        self.assertEqual(code, 0)
        self.assertIn("Disconnected", out)
        self.assertFalse((self.kept / "pending.json").exists())


class FetchingEnvs(ScriptTest):
    def setUp(self):
        super().setUp()
        self.machine.connect()
        self.repo = self.machine.workspace / "alis" / "build" / "os"
        self.repo.mkdir(parents=True)
        self.machine.git(self.repo, "init", "--quiet")
        product = "organisations/alis/products/os"
        self.platform.methods["EnvironmentsService/ListEnvironments"] = lambda body: {"environments": [
            {"name": product + "/environments/dev-1", "displayName": "Development", "type": "DEV"},
            {"name": product + "/environments/prod-1", "displayName": "Production", "type": "PROD"},
        ]}
        self.platform.methods["EnvironmentsService/GenerateEnvironmentCredentials"] = lambda body: {
            "dotenv": base64.b64encode(b"SEARCH_ENABLED=\"true\"\nAPI_KEY=\"s3cret-value\"\n").decode(),
            "serviceAccountKey": base64.b64encode(b'{"private_key": "k3y-value"}').decode(),
        }

    def test_the_values_go_to_a_private_file_and_only_names_are_printed(self):
        code, out, err = self.machine.run("fetch_envs.py", "alis.os", "development")
        self.assertEqual(code, 0, err)
        env, key = self.repo / ".alis" / ".env", self.repo / ".alis" / "key.json"
        self.assertIn("API_KEY=\"s3cret-value\"", env.read_text())
        self.private(env)
        self.private(key)
        self.assertIn("SEARCH_ENABLED, API_KEY", out)
        self.assertNotIn("s3cret-value", out + err)
        self.assertNotIn("k3y-value", out + err)
        self.assertIn("/.alis/", (self.repo / ".gitignore").read_text())
        asked = self.platform.called("EnvironmentsService/GenerateEnvironmentCredentials")[0]
        self.assertEqual(asked["environment"], "organisations/alis/products/os/environments/dev-1")
        self.assertEqual(asked["credentialsPath"], str(key))
        self.assertIn('set -a; . "%s"; set +a' % env, out)

    def test_production_waits_for_the_persons_word(self):
        code, out, err = self.machine.run("fetch_envs.py", "alis.os", "Production")
        self.assertEqual(code, 1)
        self.assertIn("production environment", err)
        self.assertEqual(self.platform.called("EnvironmentsService/GenerateEnvironmentCredentials"), [])
        self.assertFalse((self.repo / ".alis").exists())
        code, out, err = self.machine.run("fetch_envs.py", "alis.os", "Production", "--production")
        self.assertEqual(code, 0, err)

    def test_an_unknown_environment_names_the_ones_there_are(self):
        code, out, err = self.machine.run("fetch_envs.py", "alis.os", "Staging")
        self.assertEqual(code, 1)
        self.assertIn("Development (dev-1)", err)

    def test_environments_are_listed_in_pages_the_services_take(self):
        self.machine.run("fetch_envs.py", "alis.os", "Development")
        for asked in self.platform.called("EnvironmentsService/ListEnvironments"):
            self.assertLess(asked["pageSize"], 100)

    def test_an_environment_named_by_its_id_is_read_alone(self):
        product = "organisations/alis/products/os"
        self.platform.methods["EnvironmentsService/GetEnvironment"] = lambda body: (
            {"name": body["name"], "displayName": "Development", "type": "DEV"} if body["name"] == product + "/environments/dev-1"
            else (_ for _ in ()).throw(Refused("not_found", "no such environment", 404)))
        code, out, err = self.machine.run("fetch_envs.py", "alis.os", "dev-1")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.platform.called("EnvironmentsService/ListEnvironments"), [])
        # A name that is no id is looked for among them all.
        code, out, err = self.machine.run("fetch_envs.py", "alis.os", "development")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.platform.called("EnvironmentsService/ListEnvironments")), 1)

    def test_a_refusal_fails_the_run(self):
        def refuse(body):
            raise Refused("invalid_argument", "validation error: page_size must be less than 100")
        self.platform.methods["EnvironmentsService/ListEnvironments"] = refuse
        code, out, err = self.machine.run("fetch_envs.py", "alis.os", "Development")
        self.assertEqual(code, 1)
        self.assertIn("page_size must be less than 100", err)


class InstallingPackages(ScriptTest):
    def setUp(self):
        super().setUp()
        self.machine.connect()
        self.folder = self.machine.workspace / "alis" / "build" / "os" / "users" / "v1"
        self.machine.write(self.folder, {
            "go.mod": "module alis.os.users.v1\n\nrequire (\n\talis.build/alis/os/users v1.3.0\n\talis.build/alis/os/iam/v2 v2.1.0\n)\n",
            "web/package.json": '{"dependencies": {"left-pad": "1.0.0"}}',
            "web/node_modules/dep/package.json": "{}",
            "tool/Cargo.toml": "[package]\n",
        })
        self.platform.methods["ProductsService/GenerateRegistryCredentials"] = lambda body: {
            "accessToken": "registry-token", "hosts": [
                {"registry": "GO", "host": "https://europe-west1-go.pkg.dev/proj/define-go"},
                {"registry": "NPM", "host": "europe-west1-npm.pkg.dev/proj/define-ecmascript/"},
                {"registry": "DART", "host": "https://dart.example", "token": "dart-token"},
            ]}

        def scripts(body):
            return {"scripts": [{
                "workingDirectory": location["workingDirectory"], "language": location["language"],
                "installPackages": "echo install >> ran.txt", "upgradeDefined": "echo upgrade-%s >> ran.txt" % (body.get("definedVersion") or "latest"),
                "addDefined": "echo add >> ran.txt", "upgradePackages": "echo all >> ran.txt",
            } for location in body["locations"]]}
        self.platform.methods["NeuronsService/GeneratePackageScripts"] = scripts

    def test_it_signs_in_to_the_registries_and_runs_what_alisx_generated(self):
        (self.machine.home / ".netrc").write_text("machine other.example\nlogin me\npassword mine\n")
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1", "--version", "1.4.0")
        self.assertEqual(code, 0, out + err)
        asked = self.platform.called("NeuronsService/GeneratePackageScripts")[0]
        self.assertEqual(asked["neuron"], SERVICE)
        self.assertEqual(asked["definedVersion"], "1.4.0")
        found = {(Path(l["workingDirectory"]).name, l["language"]): l["usesScopedDefinedPackage"] for l in asked["locations"]}
        # node_modules is never walked, and Rust is left to the CLI.
        self.assertEqual(found, {("v1", "GO"): True, ("web", "NODE"): False})
        # The Go manifest names the service's own package: install, then that package at the version.
        self.assertEqual((self.folder / "ran.txt").read_text().split(), ["install", "upgrade-1.4.0"])
        self.assertEqual((self.folder / "web" / "ran.txt").read_text().split(), ["install"])
        netrc = (self.machine.home / ".netrc").read_text()
        self.assertIn("machine europe-west1-go.pkg.dev\nlogin oauth2accesstoken\npassword registry-token", netrc)
        self.assertIn("machine other.example\nlogin me\npassword mine", netrc)
        self.private(self.machine.home / ".netrc")
        self.assertIn("//europe-west1-npm.pkg.dev/proj/define-ecmascript/:_authToken=registry-token", (self.machine.home / ".npmrc").read_text())
        self.assertIn("Left alone (Rust)", out)
        self.assertNotIn("registry-token", out + err)

    def test_after_a_define_it_waits_for_its_own_languages_and_takes_that_version(self):
        # The Go package is ready on the third ask; Swift never is, and is not waited for.
        asks = []

        def operation(body):
            asks.append(body["name"])
            go = "GENERATED" if len(asks) >= 3 else "GENERATING"
            return {"name": body["name"], "done": False, "metadata": {
                "@type": "type.googleapis.com/alis.os.gateway.v1.RunDefineMetadata", "version": "1.5.0" if len(asks) > 1 else "",
                "artifacts": [
                    {"name": "packages/alis.os.users.v1/versions/1.5.0/artifacts/golang_artifact_registry", "state": go},
                    {"name": "packages/alis.os.users.v1/versions/1.5.0/artifacts/swift_package_registry", "state": "QUEUED"},
                ]}}
        self.platform.methods["OperationsService/GetOperation"] = operation
        self.platform.methods["NeuronsService/GeneratePackageScripts"] = lambda body: {"scripts": [{
            "workingDirectory": l["workingDirectory"], "language": l["language"],
            "installPackages": "true", "upgradeDefined": "sed -i.bak 's#os/users v1.3.0#os/users v%s#' go.mod" % body["definedVersion"],
        } for l in body["locations"]]}
        self.machine.env["ALISX_DEFINE_ASK_EVERY"] = "0.01"
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1", "--after", "define-1", "--language", "go")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asks, ["operations/define-1"] * 3)
        self.assertEqual(self.platform.called("NeuronsService/GeneratePackageScripts")[0]["definedVersion"], "1.5.0")
        self.assertIn("Defined 1.5.0", out)
        self.assertIn("still generating, and not needed here: swift_package_registry", out)
        self.assertIn("go.mod: the service's own package went from v1.3.0 to v1.5.0.", out)

    def test_after_a_define_that_failed_nothing_is_installed(self):
        self.platform.methods["OperationsService/GetOperation"] = lambda body: {"name": body["name"], "done": True, "error": {"code": 3, "message": "users.proto:12: field number 4 is used twice"}}
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1", "--after", "operations/define-2")
        self.assertEqual(code, 1)
        self.assertIn("field number 4 is used twice", err)
        self.assertIn("Nothing was installed", err)
        self.assertEqual(self.platform.called("NeuronsService/GeneratePackageScripts"), [])
        # A package of this service's language that failed to generate stops it too.
        self.platform.methods["OperationsService/GetOperation"] = lambda body: {"name": body["name"], "done": False, "metadata": {
            "@type": "type.googleapis.com/alis.os.gateway.v1.RunDefineMetadata", "version": "1.5.0",
            "artifacts": [{"name": "packages/alis.os.users.v1/versions/1.5.0/artifacts/golang_artifact_registry", "state": "FAILED", "errorMessage": "go vet failed"}]}}
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1", "--after", "operations/define-3", "--language", "go")
        self.assertEqual(code, 1)
        self.assertIn("golang_artifact_registry package failed to generate: go vet failed", err)
        # What is no define is said so.
        self.platform.methods["OperationsService/GetOperation"] = lambda body: {"name": body["name"], "done": True, "metadata": {"@type": "type.googleapis.com/alis.os.gateway.v1.RunBuildMetadata", "version": "1.0.1"}}
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1", "--after", "operations/build-1")
        self.assertEqual(code, 2)
        self.assertIn("is not a define", err)

    def test_auth_only_signs_in_and_changes_nothing_else(self):
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1", "--auth-only")
        self.assertEqual(code, 0, out + err)
        self.assertIn("machine europe-west1-go.pkg.dev", (self.machine.home / ".netrc").read_text())
        self.assertEqual(self.platform.called("NeuronsService/GeneratePackageScripts"), [])
        self.assertFalse((self.folder / "ran.txt").exists())
        self.assertIn("Nothing was installed", out)
        self.assertNotIn("registry-token", out + err)

    def test_the_service_is_found_in_pages_the_services_take(self):
        self.machine.run("install_packages.py", "alis.os.users.v1")
        for asked in self.platform.called("NeuronsService/ListNeurons"):
            self.assertLess(asked["pageSize"], 100)

    def test_the_service_is_found_by_its_package_name_or_its_resource_name(self):
        # The API names a service's package as packages/<id>, and a service just
        # made has none: both are found (a new service was "not on AlisX").
        for neuron in ({"name": SERVICE, "packageId": "packages/alis.os.users.v1"}, {"name": SERVICE}):
            self.platform.methods["NeuronsService/ListNeurons"] = lambda body, neuron=neuron: {"neurons": [neuron]}
            code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1")
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("has no service", err)

    def test_a_second_run_replaces_the_registry_entry(self):
        self.machine.run("install_packages.py", "alis.os.users.v1")
        self.machine.run("install_packages.py", "alis.os.users.v1")
        self.assertEqual((self.machine.home / ".netrc").read_text().count("machine europe-west1-go.pkg.dev"), 1)
        self.assertEqual((self.machine.home / ".npmrc").read_text().count("_authToken"), 1)

    def test_a_failing_command_fails_the_run_and_says_where(self):
        self.platform.methods["NeuronsService/GeneratePackageScripts"] = lambda body: {"scripts": [
            {"workingDirectory": l["workingDirectory"], "language": l["language"], "installPackages": "exit 7"} for l in body["locations"]]}
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1", "--language", "go")
        self.assertEqual(code, 1)
        self.assertIn("Failed in: Go in .", err)

    def test_a_service_that_is_not_cloned_says_to_clone(self):
        code, out, err = self.machine.run("install_packages.py", "alis.os.mail.v1")
        self.assertEqual(code, 1)
        self.assertIn("git.py clone alis.os", err)

    def test_an_api_without_the_method_is_said_plainly(self):
        del self.platform.methods["NeuronsService/GeneratePackageScripts"]
        code, out, err = self.machine.run("install_packages.py", "alis.os.users.v1")
        self.assertEqual(code, 1)
        self.assertIn("does not have NeuronsService.GeneratePackageScripts yet", err)


class Running(ScriptTest):
    def setUp(self):
        super().setUp()
        self.machine.connect()
        self.repo = self.machine.workspace / "alis" / "build" / "os"
        self.folder = self.repo / "users" / "v1"
        self.machine.write(self.folder, {"go.mod": "module alis.os.users.v1\n", "main.go": "package main\n"})
        self.machine.git(self.repo, "init", "--quiet")
        product = "organisations/alis/products/os"
        self.platform.methods["EnvironmentsService/ListEnvironments"] = lambda body: {"environments": [
            {"name": product + "/environments/dev-1", "displayName": "Development", "type": "DEV"},
            {"name": product + "/environments/prod-1", "displayName": "Production", "type": "PROD"},
        ]}
        self.platform.methods["EnvironmentsService/GenerateEnvironmentCredentials"] = lambda body: {
            "dotenv": base64.b64encode(b'SEARCH_ENABLED="true"\nGOPROXY="https://europe-west1-go.pkg.dev/proj/define-go,direct"\nAPI_KEY="s3cret-value"\n').decode(),
            "serviceAccountKey": base64.b64encode(b'{"private_key": "k3y-value"}').decode(),
        }
        self.platform.methods["ProductsService/GenerateRegistryCredentials"] = lambda body: {
            "accessToken": "registry-token", "hosts": [{"registry": "GO", "host": "https://europe-west1-go.pkg.dev/proj/define-go"}]}
        self.show = [sys.executable, "-c", "import os; print('seen', os.environ['SEARCH_ENABLED'], os.environ['GOPROXY'], os.getcwd())"]

    def test_the_service_runs_with_the_environments_values_and_registries(self):
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Development", "--", *self.show)
        self.assertEqual(code, 0, out + err)
        self.assertIn("seen true https://europe-west1-go.pkg.dev/proj/define-go,direct %s" % self.folder, out)
        self.assertIn("machine europe-west1-go.pkg.dev", (self.machine.home / ".netrc").read_text())
        self.private(self.repo / ".alis" / ".env")
        self.assertNotIn("s3cret-value", out + err)
        self.assertNotIn("k3y-value", out + err)
        self.assertNotIn("registry-token", out + err)
        # The values are kept, and used again without a new key.
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Development", "--", *self.show)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.platform.called("EnvironmentsService/GenerateEnvironmentCredentials")), 1)
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Development", "--fresh", "--", *self.show)
        self.assertEqual(len(self.platform.called("EnvironmentsService/GenerateEnvironmentCredentials")), 2)

    def test_the_commands_exit_code_is_the_runs(self):
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Development", "--", sys.executable, "-c", "raise SystemExit(4)")
        self.assertEqual(code, 4)

    def test_production_waits_for_the_persons_word(self):
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Production", "--", *self.show)
        self.assertEqual(code, 1)
        self.assertIn("production environment", err)
        self.assertEqual(self.platform.called("EnvironmentsService/GenerateEnvironmentCredentials"), [])
        # Values kept from Development are not taken for Production.
        self.machine.run("run.py", "alis.os.users.v1", "Development", "--", *self.show)
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Production", "--", *self.show)
        self.assertEqual(code, 1)

    def test_code_kept_in_backend_runs_there(self):
        # Services made from the usual template keep their Go code in
        # backend/: the command runs there, signed in to its registries.
        (self.folder / "go.mod").unlink()
        (self.folder / "main.go").unlink()
        backend = self.folder / "backend"
        self.machine.write(backend, {"go.mod": "module alis.os.users.v1\n", "main.go": "package main\n"})
        self.machine.write(self.folder / "infra", {"main.tf": "\n"})
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Development", "--", *self.show)
        self.assertEqual(code, 0, out + err)
        self.assertIn("seen true https://europe-west1-go.pkg.dev/proj/define-go,direct %s" % backend, out)
        self.assertIn("machine europe-west1-go.pkg.dev", (self.machine.home / ".netrc").read_text())

    def test_a_service_with_no_usual_command_asks_for_one(self):
        (self.folder / "go.mod").unlink()
        code, out, err = self.machine.run("run.py", "alis.os.users.v1", "Development")
        self.assertEqual(code, 2)
        self.assertIn("name the command after --", err)
        self.assertEqual(self.platform.called("EnvironmentsService/GenerateEnvironmentCredentials"), [])


class Invoking(ScriptTest):
    BOOKS = "organisations/alis/products/zz/neurons/books-v1"
    DEV = "organisations/alis/products/zz/environments/dev-1"

    def setUp(self):
        super().setUp()
        self.machine.connect()
        product = "organisations/alis/products/zz"
        self.platform.methods["EnvironmentsService/ListEnvironments"] = lambda body: {"environments": [
            {"name": product + "/environments/dev-1", "displayName": "Development", "type": "DEV"},
            {"name": product + "/environments/prod-1", "displayName": "Production", "type": "PROD"},
        ]}
        descriptors = json.loads((Path(__file__).resolve().parent / "books_descriptors.json").read_text())
        self.platform.methods["NeuronsService/ViewNeuronDescriptors"] = lambda body: descriptors
        self.answer = {
            "method": "alis.zz.books.v1.BooksService/GetBook", "environment": self.DEV, "service": "books-v1",
            "uri": "https://books-v1-abc.a.run.app", "serviceAccount": "alis-build@zz-dev.iam.gserviceaccount.com",
            "responseJson": '{"name":"books/1","page_count":"9007199254740993"}',
        }
        self.platform.methods["NeuronsService/CallNeuronMethod"] = lambda body: self.answer

    def test_a_package_alone_lists_its_methods(self):
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1")
        self.assertEqual(code, 0, err)
        self.assertIn("BooksService", out)
        self.assertIn("GetBook(GetBookRequest) returns (Book)", out)
        self.assertIn("WatchBooks(ListBooksRequest) returns (Book)  [answers with a stream: not called here]", out)
        self.assertEqual(self.platform.called("NeuronsService/ViewNeuronDescriptors"), [{"neuron": self.BOOKS}])
        self.assertEqual(self.platform.called("NeuronsService/CallNeuronMethod"), [])

    def test_describe_gives_the_fields_and_a_request_to_start_from(self):
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/UpdateBook", "--describe")
        self.assertEqual(code, 0, err)
        self.assertIn("Book book = 1;", out)
        self.assertIn("Book.State state = 6;  STATE_UNSPECIFIED | DRAFT | PUBLISHED", out)
        self.assertIn("string isbn = 7;  (one of source)", out)
        self.assertIn("(Book, as above)", out)
        template = json.loads(out[out.index("A request to start from:") + len("A request to start from:"):out.index("Call it:")])
        self.assertEqual(template["book"]["page_count"], "0")
        self.assertIn("isbn", template["book"])
        self.assertNotIn("url", template["book"])
        self.assertEqual(self.platform.called("NeuronsService/CallNeuronMethod"), [])

    def test_unset_fields_the_api_writes_as_null_change_nothing(self):
        code, want, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/UpdateBook", "--describe")
        self.assertEqual(code, 0, err)
        unset = ("oneofIndex", "proto3Optional", "options", "typeName", "jsonName", "defaultValue", "extendee",
                 "clientStreaming", "serverStreaming", "sourceCodeInfo", "syntax", "edition")

        def as_the_gateway_writes_it(value):
            if isinstance(value, dict):
                value = {key: as_the_gateway_writes_it(item) for key, item in value.items()}
                if "name" in value:
                    value.update({key: None for key in unset if key not in value})
            elif isinstance(value, list):
                value = [as_the_gateway_writes_it(item) for item in value]
            return value
        served = as_the_gateway_writes_it(json.loads((Path(__file__).resolve().parent / "books_descriptors.json").read_text()))
        self.platform.methods["NeuronsService/ViewNeuronDescriptors"] = lambda body: served
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/UpdateBook", "--describe")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, want)
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1")
        self.assertEqual(code, 0, err)
        self.assertIn("WatchBooks(ListBooksRequest) returns (Book)  [answers with a stream: not called here]", out)

    def test_a_call_is_made_by_alisx_and_its_answer_shown(self):
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/GetBook", "development", '{"name": "books/1"}')
        self.assertEqual(code, 0, err)
        asked = self.platform.called("NeuronsService/CallNeuronMethod")
        self.assertEqual(asked, [{
            "neuron": self.BOOKS, "environment": self.DEV, "method": "alis.zz.books.v1.BooksService/GetBook",
            "requestJson": '{"name": "books/1"}', "timeout": "60s",
        }])
        self.assertIn("GetBook answered in Development (dev-1), called as alis-build@zz-dev.iam.gserviceaccount.com:", out)
        self.assertIn('"page_count": "9007199254740993"', out)

    def test_the_request_can_come_from_a_file_or_standard_input(self):
        request = self.machine.root / "request.json"
        request.write_text('{"name": "books/2"}')
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/GetBook", "Development", "--request-file", request)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.platform.called("NeuronsService/CallNeuronMethod")[0]["requestJson"], '{"name": "books/2"}')
        done = subprocess.run([sys.executable, str(SCRIPTS / "invoke.py"), "alis.zz.books.v1.BooksService.GetBook", "Development", "--request-file", "-"],
                              input='{"name": "books/3"}', env=self.machine.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.platform.called("NeuronsService/CallNeuronMethod")[1]["requestJson"], '{"name": "books/3"}')

    def test_no_request_is_the_empty_request(self):
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/ListBooks", "Development")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.platform.called("NeuronsService/CallNeuronMethod")[0]["requestJson"], "")

    def test_production_waits_for_the_persons_word(self):
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/GetBook", "Production", "{}")
        self.assertEqual(code, 1)
        self.assertIn("production environment", err)
        self.assertEqual(self.platform.called("NeuronsService/CallNeuronMethod"), [])
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/GetBook", "Production", "{}", "--production")
        self.assertEqual(code, 0, err)
        self.assertIs(self.platform.called("NeuronsService/CallNeuronMethod")[0]["allowProduction"], True)

    def test_the_methods_own_error_is_said_as_its_answer(self):
        self.answer = {"method": "alis.zz.books.v1.BooksService/GetBook", "environment": self.DEV,
                       "error": {"code": "NOT_FOUND", "message": "books/9 was not found"}}
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/GetBook", "Development", '{"name": "books/9"}')
        self.assertEqual(code, 1)
        self.assertIn("GetBook answered NOT_FOUND in Development (dev-1): books/9 was not found", err)

    def test_a_refusal_by_alisx_is_said(self):
        def refuse(body):
            raise Refused("invalid_argument", "the request does not fit alis.zz.books.v1.GetBookRequest: unknown field \"nmae\"")
        self.platform.methods["NeuronsService/CallNeuronMethod"] = refuse
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/GetBook", "Development", '{"nmae": "books/1"}')
        self.assertEqual(code, 1)
        self.assertIn("AlisX refused to call the service's method", err)
        self.assertIn('unknown field "nmae"', err)

    def test_what_is_not_a_call_is_refused_before_anything_is_asked(self):
        for args in (["alis.zz.books.v1.BooksService/GetBook", "Development", "not json"],
                     ["alis.zz.books.v1.BooksService/GetBook", "Development", "[1, 2]"],
                     ["alis.zz.books.v1.BooksService/GetBook"],
                     ["alis.zz.books.v1", "Development"],
                     ["books.v1.BooksService/GetBook", "Development"],
                     ["alis.zz.books.v1.BooksService/GetBook", "Development", "--timeout", "500"]):
            code, out, err = self.machine.run("invoke.py", *args)
            self.assertEqual(code, 2, (args, out, err))
        self.assertEqual(self.platform.calls, [c for c in self.platform.calls if c[0] == "IdentityService/RetrieveMe"])

    def test_a_method_or_service_it_has_not_names_what_it_has(self):
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.BooksService/GetBok", "--describe")
        self.assertEqual(code, 1)
        self.assertIn("Its methods: GetBook, ListBooks, UpdateBook, WatchBooks", err)
        code, out, err = self.machine.run("invoke.py", "alis.zz.books.v1.ShelvesService/GetShelf", "--describe")
        self.assertIn("Its services: BooksService", err)


class CreatingABlock(ScriptTest):
    def setUp(self):
        super().setUp()
        self.machine.connect()
        self.folder = self.machine.workspace / "alis" / "build" / "os" / "users" / "v1"
        self.machine.write(self.folder, {
            "main.go": "package main\n", "infra/main.tf": "# terraform\n", ".env": "SECRET=1\n", ".env.local": "SECRET=2\n",
            "key.json": "{}", "node_modules/x/index.js": "x", ".alis/.env": "SECRET=3\n", "big.bin": b"0" * (600 << 10),
        })
        self.machine.write(self.machine.workspace / "alis" / "define" / "alis" / "os" / "users" / "v1", {"users.proto": 'syntax = "proto3";\n'})
        self.platform.methods["BlocksService/CreateBlock"] = lambda body: {"block": "blocks/users", "instance": "blocks/users/instances/a1"}
        self.args = ["users", "alis.os.users.v1", "--account", "accounts/acme", "--name", "Users"]

    def test_nothing_is_sent_until_confirmed(self):
        code, out, err = self.machine.run("create_block.py", *self.args)
        self.assertEqual(code, 0, err)
        self.assertIn("Nothing was sent", out)
        self.assertIn("skipped, over 512 KiB: build/big.bin", out)
        self.assertEqual(self.platform.called("BlocksService/CreateBlock"), [])

    def test_confirmed_it_sends_the_services_files_and_no_secrets(self):
        code, out, err = self.machine.run("create_block.py", *self.args, "--confirm")
        self.assertEqual(code, 0, err)
        sent = self.platform.called("BlocksService/CreateBlock")[0]
        self.assertEqual((sent["neuron"], sent["blockId"], sent["displayName"], sent["account"]), (SERVICE, "users", "Users", "accounts/acme"))
        self.assertEqual(sorted(f["filename"] for f in sent["buildFiles"]), [".skill/SKILL.md", "main.go"])
        self.assertEqual([f["filename"] for f in sent["infraFiles"]], ["main.tf"])
        self.assertEqual([f["filename"] for f in sent["protoFiles"]], ["users.proto"])
        content = {f["filename"]: base64.b64decode(f["content"]) for f in sent["buildFiles"]}
        self.assertEqual(content["main.go"], b"package main\n")
        self.assertNotIn("SECRET", json.dumps(sent))
        self.assertIn("blocks/users/instances/a1", out)

    def test_a_bad_block_id_is_refused_before_anything_is_read(self):
        code, out, err = self.machine.run("create_block.py", "Users!", "alis.os.users.v1", "--account", "accounts/acme", "--name", "Users")
        self.assertEqual(code, 2)


class Git(ScriptTest):
    def setUp(self):
        super().setUp()
        self.machine.connect()
        self.machine.remote("alis", "proto", {"alis/os/users/v1/users.proto": 'syntax = "proto3";\n'})
        self.machine.remote("alis", "os", {"users/v1/main.go": "package main\n", "other/v1/keep.txt": "keep\n"})
        self.build = self.machine.workspace / "alis" / "build" / "os"
        self.define = self.machine.workspace / "alis" / "define"

    def test_clone_pull_and_push(self):
        code, out, err = self.machine.run("git.py", "clone", "alis.os")
        self.assertEqual(code, 0, err)
        self.assertTrue((self.build / "users" / "v1" / "main.go").exists())
        self.assertTrue((self.define / "alis" / "os" / "users" / "v1" / "users.proto").exists())
        # Nothing of the sign-in is left in the clone's own settings.
        self.assertNotIn("helper", self.machine.git(self.build, "config", "--local", "--list"))

        # Someone else pushes; pull brings it in.
        seed = self.machine.root / "seed-alis-os"
        self.machine.write(seed, {"users/v1/theirs.go": "package main\n"})
        self.machine.git(seed, "add", "-A")
        self.machine.git(seed, "commit", "--quiet", "-m", "theirs")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        code, out, err = self.machine.run("git.py", "pull", cwd=self.build / "users")
        self.assertEqual(code, 0, err)
        self.assertTrue((self.build / "users" / "v1" / "theirs.go").exists())

        # A commit is pushed, and the commit is named for the connector's next step.
        self.machine.write(self.build, {"users/v1/mine.go": "package main\n", "users/v1/unsaved.go": "x"})
        self.machine.git(self.build, "add", "users/v1/mine.go")
        self.machine.git(self.build, "commit", "--quiet", "-m", "mine")
        code, out, err = self.machine.run("git.py", "push", cwd=self.build)
        self.assertEqual(code, 0, err)
        commit = self.machine.git(self.build, "rev-parse", "HEAD").strip()
        self.assertIn("Commit: " + commit, out)
        self.assertIn("1 changed file(s) are not committed", out)
        self.assertIn("`build_service`", out)
        self.assertEqual(self.machine.git(self.machine.remotes / "alis" / "os.git", "rev-parse", "main").strip(), commit)

        # Cloning again pulls and does not fail.
        code, out, err = self.machine.run("git.py", "clone", "alis.os")
        self.assertEqual(code, 0, err)
        self.assertIn("Already cloned", out)

    def test_git_is_handed_the_sign_in_for_one_command_and_no_other_helper_answers(self):
        # A clone the AlisX CLI set up has a helper of its own in its settings.
        self.machine.run("git.py", "clone", "alis.os")
        self.machine.git(self.build, "config", "credential.https://git.alis.alis.dev.helper", "!echo password=from-another-helper")
        asked = subprocess.run(
            [sys.executable, "-c",
             "import subprocess, sys; sys.path.insert(0, %r); import _alisx\n"
             "done = subprocess.run(['git', 'credential', 'fill'], input='protocol=https\\nhost=git.alis.alis.dev\\n\\n',"
             " env=_alisx.git_environment(True), stdout=subprocess.PIPE, universal_newlines=True)\n"
             "print(done.stdout)" % str(SCRIPTS)],
            cwd=str(self.build), env=self.machine.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
        )
        self.assertEqual(asked.returncode, 0, asked.stderr)
        self.assertIn("username=alisx-plugin", asked.stdout)
        self.assertRegex(asked.stdout, r"password=\S+\.\S+\.signature")
        self.assertNotIn("from-another-helper", asked.stdout)

    def test_the_git_host_is_the_sign_ins_environments(self):
        # Development's build environments are on a domain of their own, as
        # its API is, and the sign-in says which environment it belongs to.
        kept = self.machine.home / ".alisx" / "plugin" / "sign-in.json"
        sign_in = json.loads(kept.read_text())
        env = {name: value for name, value in self.machine.env.items() if name not in ("ALISX_GIT_URL", "ALISX_API_URL")}
        for identity, git, api in (
            ("https://identity.alisx.com", "https://git.dev7.alis.dev/dev7", "https://api.alisx.com"),
            ("https://identity.alisx.dev", "https://git.dev7.alisdev.dev/dev7", "https://api.alisx.dev"),
        ):
            kept.write_text(json.dumps(dict(sign_in, identity=identity)))
            asked = subprocess.run(
                [sys.executable, "-c",
                 "import sys; sys.path.insert(0, %r); import _alisx\n"
                 "print(_alisx.git_host('dev7'), _alisx.api_address(_alisx.load_sign_in()['identity']))" % str(SCRIPTS)],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
            )
            self.assertEqual(asked.returncode, 0, asked.stderr)
            self.assertEqual(asked.stdout.split(), [git, api], identity)
        # A host that was set is the one used, whatever the sign-in.
        asked = subprocess.run(
            [sys.executable, "-c", "import sys; sys.path.insert(0, %r); import _alisx\nprint(_alisx.git_host('dev7'))" % str(SCRIPTS)],
            env=dict(env, ALISX_GIT_URL="https://git.example.test/{organisation}/"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
        )
        self.assertEqual(asked.stdout.strip(), "https://git.example.test/dev7", asked.stderr)

    def test_a_refusal_by_the_git_host_says_who_git_ran_as(self):
        # The machine keeps the sign-in of whoever connected it, whoever is
        # working on it since, and git's own words ("repository ... not
        # found") name nobody.
        for status, said in (
            (404, 'says "not found" for anyone else'),
            (403, "has no account for the person git ran as"),
            (401, "did not take the sign-in"),
        ):
            host = GitHost(status)
            self.addCleanup(host.close)
            self.machine.env["ALISX_GIT_URL"] = host.address + "/{organisation}"
            code, out, err = self.machine.run("git.py", "clone", "dev7.zz")
            self.assertEqual(code, 1, "%d: %s%s" % (status, out, err))
            self.assertIn(said, err, status)
            self.assertIn("git ran as builder@example.com, the sign-in kept on this machine", err, status)
            self.assertIn("run connect.py, have the right person allow the link it prints", err, status)
            self.assertIn("`share_build_environment` and `share_product`", err, status)
            self.assertFalse((self.machine.workspace / "dev7" / "define" / ".git").exists())

    def test_a_failure_that_is_no_refusal_is_left_in_gits_words(self):
        code, out, err = self.machine.run("git.py", "clone", "alis.nope")
        self.assertEqual(code, 1, out + err)
        self.assertIn("nope.git", err)
        self.assertNotIn("git ran as", err)

    def test_pull_rebase_puts_this_checkouts_commits_on_top(self):
        self.machine.run("git.py", "clone", "alis.os")
        seed = self.machine.root / "seed-alis-os"
        self.machine.write(seed, {"users/v1/theirs.go": "package main\n"})
        self.machine.git(seed, "add", "-A")
        self.machine.git(seed, "commit", "--quiet", "-m", "theirs")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        self.machine.write(self.build, {"users/v1/mine.go": "package main\n", "users/v1/unsaved.go": "x"})
        self.machine.git(self.build, "add", "users/v1/mine.go")
        self.machine.git(self.build, "commit", "--quiet", "-m", "mine")
        code, out, err = self.machine.run("git.py", "pull", cwd=self.build)
        self.assertEqual(code, 1)
        self.assertIn("git.py pull --rebase", err)
        code, out, err = self.machine.run("git.py", "pull", "--rebase", cwd=self.build)
        self.assertEqual(code, 0, err)
        self.assertIn("on top of its remote", out)
        log = self.machine.git(self.build, "log", "--format=%s", "-3").split()
        self.assertEqual(log[:2], ["mine", "theirs"])
        # A change that was not committed is still there.
        self.assertEqual((self.build / "users" / "v1" / "unsaved.go").read_text(), "x")

    def test_a_rebase_that_stops_is_undone(self):
        self.machine.run("git.py", "clone", "alis.os")
        seed = self.machine.root / "seed-alis-os"
        self.machine.write(seed, {"users/v1/main.go": "package main // theirs\n"})
        self.machine.git(seed, "commit", "--quiet", "-am", "theirs")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        self.machine.write(self.build, {"users/v1/main.go": "package main // mine\n"})
        self.machine.git(self.build, "commit", "--quiet", "-am", "mine")
        before = self.machine.git(self.build, "rev-parse", "HEAD").strip()
        code, out, err = self.machine.run("git.py", "pull", "--rebase", cwd=self.build)
        self.assertEqual(code, 1)
        self.assertIn("left as it was", err)
        self.assertIn("users/v1/main.go", err)
        self.assertEqual(self.machine.git(self.build, "rev-parse", "HEAD").strip(), before)
        self.assertEqual(self.machine.git(self.build, "status", "--porcelain").strip(), "")
        self.assertFalse((self.build / ".git" / "rebase-merge").exists())

    @unittest.skipUnless(shutil.which("git-lfs"), "git-lfs is not installed")
    def test_files_committed_before_the_lfs_rules_neither_stop_a_rebase_nor_count_as_changes(self):
        # As in alis.zz: images committed plain, then rules that keep images in
        # Git LFS. Wherever git-lfs is installed they read as changed, and a
        # rebase refused ("You have unstaged changes"): Claude went round it
        # with stashes and a second worktree, and tried to force a push.
        seed = self.machine.root / "seed-alis-os"
        self.machine.write(seed, {"users/v1/logo.png": b"\x89PNG\r\n\x1a\n" + b"\x00\xff" * 64})
        self.machine.git(seed, "add", "users/v1/logo.png")
        self.machine.git(seed, "commit", "--quiet", "-m", "logo")
        self.machine.write(seed, {".gitattributes": "*.png filter=lfs diff=lfs merge=lfs -text\n"})
        self.machine.git(seed, "add", ".gitattributes")
        self.machine.git(seed, "commit", "--quiet", "-m", "images in lfs")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        code, out, err = self.machine.run("git.py", "clone", "alis.os")
        self.assertEqual(code, 0, out + err)
        self.assertIn("show as changed but are not", out)
        self.assertIn("users/v1/logo.png", out)
        self.machine.write(seed, {"users/v1/theirs.go": "package main\n"})
        self.machine.git(seed, "add", "users/v1/theirs.go")
        self.machine.git(seed, "commit", "--quiet", "-m", "theirs")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        self.machine.write(self.build, {"users/v1/mine.go": "package main\n"})
        self.machine.git(self.build, "add", "users/v1/mine.go")
        self.machine.git(self.build, "commit", "--quiet", "-m", "mine")
        code, out, err = self.machine.run("git.py", "pull", "--rebase", cwd=self.build)
        self.assertEqual(code, 0, out + err)
        self.assertIn("on top of its remote", out)
        self.assertEqual(self.machine.git(self.build, "log", "--format=%s", "-2").split(), ["mine", "theirs"])
        code, out, err = self.machine.run("git.py", "push", cwd=self.build)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("not committed", out)

    def test_a_push_the_remote_is_ahead_of_is_not_forced(self):
        self.machine.run("git.py", "clone", "alis.os")
        seed = self.machine.root / "seed-alis-os"
        self.machine.write(seed, {"users/v1/theirs.go": "package main\n"})
        self.machine.git(seed, "add", "-A")
        self.machine.git(seed, "commit", "--quiet", "-m", "theirs")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        self.machine.write(self.build, {"users/v1/mine.go": "package main\n"})
        self.machine.git(self.build, "add", "-A")
        self.machine.git(self.build, "commit", "--quiet", "-m", "mine")
        code, out, err = self.machine.run("git.py", "push", cwd=self.build)
        self.assertEqual(code, 1)
        self.assertIn("nothing was forced", err)


class MergingABlock(ScriptTest):
    BRANCH = "block/simpleapi/alis.os.users.v1/a1"

    def setUp(self):
        super().setUp()
        self.machine.connect()
        self.machine.remote("alis", "proto", {"alis/os/users/v1/users.proto": 'syntax = "proto3";\n'})
        seed = self.machine.remote("alis", "os", {"users/v1/main.go": "package main\n", "other/v1/keep.txt": "keep\n"})
        # AlisX writes the block's files to a branch that also drops what lies
        # outside the service's folder.
        self.machine.git(seed, "checkout", "--quiet", "-b", self.BRANCH)
        self.machine.git(seed, "rm", "--quiet", "-r", "other")
        self.machine.write(seed, {"users/v1/block.go": "package main // from the block\n"})
        self.machine.git(seed, "add", "-A")
        self.machine.git(seed, "commit", "--quiet", "-m", "block files")
        self.machine.git(seed, "push", "--quiet", "origin", self.BRANCH)
        self.machine.run("git.py", "clone", "alis.os")
        self.build = self.machine.workspace / "alis" / "build" / "os"
        self.platform.methods["BlocksService/ListBlockInstances"] = lambda body: {"blockInstances": [
            {"name": "blocks/simpleapi/instances/a1", "neuron": SERVICE, "state": "PENDING_INSTALLATION", "gitBranch": self.BRANCH}]}

    def test_the_block_reaches_main_and_nothing_outside_its_folder_is_lost(self):
        # The person is in the middle of something: it must be left as it is.
        self.machine.write(self.build, {"users/v1/wip.txt": "half done\n"})
        code, out, err = self.machine.run("merge_block.py", "simpleapi", "alis.os.users.v1")
        self.assertEqual(code, 0, out + err)
        asked = self.platform.called("BlocksService/ListBlockInstances")[0]
        self.assertEqual((asked["parent"], asked["filter"]), ("blocks/simpleapi", 'neuron = "%s"' % SERVICE))
        remote = self.machine.remotes / "alis" / "os.git"
        on_main = self.machine.git(remote, "ls-tree", "-r", "--name-only", "main").split()
        self.assertEqual(sorted(on_main), ["other/v1/keep.txt", "users/v1/block.go", "users/v1/main.go"])
        self.assertIn("Kept 1 file(s) outside users/v1/", out)
        # The definitions repo has no such branch: said, and not a failure.
        self.assertIn("nothing to merge there", out)
        # The checkout was moved up to the merge, with the unfinished file untouched.
        self.assertTrue((self.build / "users" / "v1" / "block.go").exists())
        self.assertEqual((self.build / "users" / "v1" / "wip.txt").read_text(), "half done\n")
        self.assertEqual(self.machine.git(self.build, "worktree", "list").count("\n"), 1)

    def test_a_second_run_finds_nothing_left_to_merge(self):
        self.machine.run("merge_block.py", "simpleapi", "alis.os.users.v1")
        code, out, err = self.machine.run("merge_block.py", "simpleapi", "alis.os.users.v1")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Nothing was left to merge", out)

    def test_a_conflict_inside_the_blocks_folder_changes_nothing(self):
        seed = self.machine.root / "seed-alis-os"
        self.machine.git(seed, "checkout", "--quiet", "main")
        self.machine.write(seed, {"users/v1/block.go": "package main // ours\n"})
        self.machine.git(seed, "add", "-A")
        self.machine.git(seed, "commit", "--quiet", "-m", "ours")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        before = self.machine.git(self.machine.remotes / "alis" / "os.git", "rev-parse", "main")
        code, out, err = self.machine.run("merge_block.py", "simpleapi", "alis.os.users.v1")
        self.assertEqual(code, 1)
        self.assertIn("No repo was changed", err)
        self.assertIn("settled by hand", err)
        self.assertEqual(self.machine.git(self.machine.remotes / "alis" / "os.git", "rev-parse", "main"), before)

    def test_without_a_branch_from_alisx_it_is_found_on_the_remote(self):
        self.platform.methods["BlocksService/ListBlockInstances"] = lambda body: {"blockInstances": []}
        code, out, err = self.machine.run("merge_block.py", "simpleapi", "alis.os.users.v1")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Merging " + self.BRANCH, out)

    @unittest.skipUnless(shutil.which("git-lfs"), "git-lfs is not installed")
    def test_a_file_the_repo_keeps_in_git_lfs_reaches_main_as_a_pointer(self):
        # Main says images go through Git LFS; AlisX wrote the block's image plain.
        seed = self.machine.root / "seed-alis-os"
        self.machine.git(seed, "checkout", "--quiet", "main")
        self.machine.write(seed, {".gitattributes": "*.png filter=lfs diff=lfs merge=lfs -text\n"})
        self.machine.git(seed, "add", "-A")
        self.machine.git(seed, "commit", "--quiet", "-m", "images in lfs")
        self.machine.git(seed, "push", "--quiet", "origin", "HEAD:main")
        self.machine.git(seed, "checkout", "--quiet", self.BRANCH)
        self.machine.write(seed, {"users/v1/logo.png": b"\x89PNG\r\n\x1a\n" + b"\x00\xff" * 64})
        self.machine.git(seed, "add", "-A")
        self.machine.git(seed, "commit", "--quiet", "-m", "block image")
        self.machine.git(seed, "push", "--quiet", "origin", self.BRANCH)
        code, out, err = self.machine.run("merge_block.py", "simpleapi", "alis.os.users.v1")
        self.assertEqual(code, 0, out + err)
        self.assertIn("with Git LFS", out)
        stored = self.machine.git(self.machine.remotes / "alis" / "os.git", "cat-file", "blob", "main:users/v1/logo.png")
        self.assertTrue(stored.startswith("version https://git-lfs.github.com/spec/"), stored[:80])

    def test_refused_by_alisx_is_said_and_nothing_is_merged(self):
        def refuse(body):
            raise Refused("permission_denied", "not a builder of alis.os", 403)
        self.platform.methods["BlocksService/ListBlockInstances"] = refuse
        code, out, err = self.machine.run("merge_block.py", "simpleapi", "alis.os.users.v1")
        self.assertEqual(code, 1)
        self.assertIn("not a builder of alis.os", err)


if __name__ == "__main__":
    unittest.main()
