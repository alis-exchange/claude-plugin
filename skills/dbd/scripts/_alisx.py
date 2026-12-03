"""Shared code of the AlisX plugin's scripts. Standard library only.

Every script signs in the same way. connect.py keeps a sign-in on this
machine, which the person allowed in their browser (a device sign-in at
AlisX's identity service), and each call here trades it for a short-lived
token for the AlisX API (api.alisx.com). That token is also the password git
is given.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# The API's name in a token. It is the same in every environment: the address
# the API answers at differs (api.alisx.com, api.alisx.dev), its name does not.
RESOURCE = "https://api.alisx.com"
# What the scripts ask a token for: build work, and nothing else the sign-in
# could carry.
SCOPE = "build:read build:write"
# AlisX's identity service, in each environment, and the app "Claude" there:
# the client the scripts sign in as. A client id names the app and is not a
# secret, and the scripts hold no secret.
IDENTITY = "https://identity.alisx.com"
DEVELOPMENT_IDENTITY = "https://identity.alisx.dev"
CLIENT_IDS = {
    IDENTITY: "0f29254c-954f-4c26-bc7c-58c1f1dce654",
    DEVELOPMENT_IDENTITY: "f71cc463-31a4-4cac-9285-6216ca873623",
}
# The grant of a device sign-in (RFC 8628): the machine asks for a code, the
# person allows it in a browser, and the machine asks for the sign-in.
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
# How long one run of connect.py waits for the person to allow the sign-in:
# short of the two minutes a command is commonly given, and it is run again
# to wait on.
CONNECT_WAIT = int(os.environ.get("ALISX_CONNECT_WAIT") or 90)
API_PACKAGE = "alis.os.gateway.v1"
TIMEOUT = 120
# How many a list is asked for at once. The services refuse a page of 100 or
# more, so a list is read in pages of this many.
PAGE_SIZE = 50

EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_NOT_CONNECTED = 3

NOT_CONNECTED = (
    "Not connected: this machine has no AlisX sign-in. Run connect.py, give the "
    "person the link it prints, run connect.py again once they have allowed it, "
    "then run this again."
)


class Stop(Exception):
    """A failure to tell the person about: what happened and what to do."""

    def __init__(self, message: str, code: int = EXIT_FAILED):
        super().__init__(message)
        self.code = code


class NotConnected(Stop):
    def __init__(self, message: str = NOT_CONNECTED):
        super().__init__(message, EXIT_NOT_CONNECTED)


class ApiError(Stop):
    """The API refused a call. `status` is its word for why (not_found, ...)."""

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def run(main) -> None:
    """Run a script's main and turn a Stop into one plain line and an exit code."""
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


# --- the sign-in kept on this machine ---------------------------------------


def home() -> Path:
    """Where the plugin keeps its sign-in: apart from the AlisX CLI's own."""
    override = os.environ.get("ALISX_PLUGIN_HOME")
    return Path(override) if override else Path.home() / ".alisx" / "plugin"


def write_private(path: Path, text: str) -> None:
    """Write a file only its owner can read, whole or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _sign_in_path() -> Path:
    return home() / "sign-in.json"


def _token_path() -> Path:
    return home() / "token.json"


def _pending_path() -> Path:
    return home() / "pending.json"


def load_sign_in() -> dict:
    try:
        sign_in = json.loads(_sign_in_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise NotConnected()
    if not sign_in.get("refresh_token") or not sign_in.get("client_id"):
        raise NotConnected()
    return sign_in


def _keep(path: Path, kept: dict) -> None:
    """Keep something of the sign-in's in the plugin's folder, the person's alone."""
    directory = home()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    write_private(path, json.dumps(kept, indent=2) + "\n")


def save_sign_in(sign_in: dict) -> None:
    _keep(_sign_in_path(), sign_in)


def _forget(*paths: Path) -> bool:
    removed = False
    for path in paths:
        try:
            path.unlink()
            removed = True
        except OSError:
            pass
    return removed


def forget_sign_in() -> bool:
    """Remove the sign-in from this machine, and one that was still being
    waited for. True when there was either."""
    return _forget(_sign_in_path(), _token_path(), _pending_path())


def forget_pending() -> bool:
    return _forget(_pending_path())


def pending_sign_in() -> dict | None:
    """The sign-in connect.py started and the person has yet to allow. None
    when there is none, or when its code has lapsed (it is then removed)."""
    try:
        pending = json.loads(_pending_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    whole = isinstance(pending, dict) and all(pending.get(key) for key in ("identity", "client_id", "device_code", "link"))
    if not whole or float(pending.get("expires_at") or 0) <= time.time():
        forget_pending()
        return None
    return pending


def development(identity: str) -> bool:
    """Whether an identity service is Development's. Each environment has its
    own addresses (the API, git), and a sign-in says which it belongs to."""
    host = urllib.parse.urlparse(identity).hostname or ""
    return host.endswith(".alisx.dev")


def api_address(identity: str) -> str:
    """The API's address for an identity service: each environment has its own."""
    override = os.environ.get("ALISX_API_URL")
    if override:
        return override.rstrip("/")
    return "https://api.alisx.dev" if development(identity) else "https://api.alisx.com"


# --- talking to the identity service and the API ----------------------------


def _unreachable(url: str, reason) -> Stop:
    host = urllib.parse.urlparse(url).hostname or url
    return Stop(
        "Couldn't reach %s (%s). Nothing was changed. In a cloud session the "
        "environment's allowed domains must include it; otherwise check the network "
        "and run this again." % (host, reason)
    )


def post_json(url: str, body: dict, headers: dict | None = None, timeout: int = TIMEOUT):
    """POST JSON, answer (HTTP status, parsed body). A refusal is an answer too."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"content-type": "application/json", "accept": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw, status = response.read(), response.status
    except urllib.error.HTTPError as refused:
        raw, status = refused.read(), refused.code
    except (urllib.error.URLError, OSError) as failed:
        raise _unreachable(url, getattr(failed, "reason", failed))
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        parsed = {"message": raw.decode("utf-8", "replace")[:500]}
    return status, parsed if isinstance(parsed, dict) else {"value": parsed}


def claims(token: str) -> dict:
    """What a signed token says of itself. Read, never trusted: the API checks it."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        return {}


def _token_refusal(answer: dict) -> Stop:
    error = answer.get("error", "")
    said = answer.get("error_description") or answer.get("message") or error or "no reason given"
    if error in ("invalid_target", "invalid_scope"):
        return Stop(
            "AlisX would not give this sign-in a token for its API (%s). The sign-in "
            "does not carry build access; tell the person." % said
        )
    if error in ("invalid_grant", "invalid_client"):
        return NotConnected(
            "This machine's AlisX sign-in is no longer good (%s). Run connect.py "
            "again and have the person allow the link it prints." % said
        )
    return Stop("AlisX's identity service refused the sign-in (%s)." % said)


def start_sign_in(identity: str, client_id: str) -> dict:
    """Start a device sign-in: ask the identity service for a code, and keep
    what is asked with later where only the person can read it. The answer
    holds the link the person allows the sign-in at, and the code it shows."""
    identity = identity.rstrip("/")
    status, answer = post_json(identity + "/device_authorization", {"client_id": client_id})
    link = answer.get("verification_uri_complete") or answer.get("verification_uri")
    if status != 200 or not answer.get("device_code") or not answer.get("user_code") or not link:
        error = answer.get("error", "")
        said = answer.get("error_description") or answer.get("message") or error or "no reason given"
        if error in ("unauthorized_client", "invalid_client"):
            raise Stop(
                "AlisX's identity service (%s) does not let the plugin's scripts sign in "
                "this way (%s). Nothing was started. It is AlisX's to put right, not the "
                "person's: tell them." % (urllib.parse.urlparse(identity).hostname or identity, said)
            )
        raise Stop("AlisX's identity service couldn't start a sign-in (%s). Nothing was started; run this again in a moment." % said)
    pending = {
        "identity": identity,
        "client_id": client_id,
        "device_code": answer["device_code"],
        "user_code": answer["user_code"],
        "link": link,
        "interval": int(answer.get("interval") or 5),
        "expires_at": time.time() + int(answer.get("expires_in") or 600),
    }
    _keep(_pending_path(), pending)
    return pending


def finish_sign_in(pending: dict, wait: int | None = None) -> dict | None:
    """Ask for the sign-in the person allowed, for up to `wait` seconds, and
    keep it. None when they have not allowed it yet: what was started stays,
    to be asked for again."""
    deadline = time.time() + (CONNECT_WAIT if wait is None else wait)
    every = max(int(pending.get("interval") or 5), 1)
    while True:
        unreached = None
        try:
            status, answer = post_json(
                pending["identity"] + "/token",
                {"grant_type": DEVICE_GRANT, "device_code": pending["device_code"], "client_id": pending["client_id"]},
            )
        except Stop as failed:
            # A service that could not be reached has said nothing of the
            # sign-in: the person may allow it a moment later.
            status, answer, unreached = 0, {}, failed
        if status == 200 and answer.get("refresh_token"):
            sign_in = {
                "identity": pending["identity"],
                "client_id": pending["client_id"],
                "api": api_address(pending["identity"]),
                "refresh_token": answer["refresh_token"],
            }
            save_sign_in(sign_in)
            _forget(_pending_path(), _token_path())
            return sign_in
        error = answer.get("error", "")
        if error == "access_denied":
            forget_pending()
            raise Stop(
                "The sign-in was declined on AlisX's page, so this machine was not connected "
                "and nothing was kept. Run connect.py again only if the person asks."
            )
        if error in ("expired_token", "invalid_grant") or float(pending.get("expires_at") or 0) <= time.time():
            forget_pending()
            raise Stop(
                "The link lapsed before the sign-in was allowed, so this machine was not "
                "connected. Run connect.py again for a new link."
            )
        if error == "slow_down":
            every += 5
        elif error != "authorization_pending" and unreached is None and status < 500:
            forget_pending()
            raise _token_refusal(answer)
        if time.time() + every > deadline:
            if unreached is not None:
                raise unreached
            return None
        time.sleep(every)


def access_token(fresh: bool = False, need: int = 120) -> str:
    """A token for the API, good for at least `need` more seconds."""
    sign_in = load_sign_in()
    if not fresh:
        try:
            kept = json.loads(_token_path().read_text(encoding="utf-8"))
            if kept.get("for") == sign_in["refresh_token"][-12:] and kept.get("exp", 0) - time.time() > need:
                return kept["access_token"]
        except (OSError, ValueError, KeyError):
            pass
    status, answer = post_json(
        sign_in["identity"] + "/token",
        {
            "grant_type": "refresh_token",
            "refresh_token": sign_in["refresh_token"],
            "client_id": sign_in["client_id"],
            "resource": RESOURCE,
            "scope": SCOPE,
        },
    )
    token = answer.get("access_token")
    if status != 200 or not token:
        raise _token_refusal(answer)
    # A sign-in whose refresh token is replaced on use hands the next one back.
    replaced = answer.get("refresh_token")
    if replaced and replaced != sign_in["refresh_token"]:
        sign_in["refresh_token"] = replaced
        save_sign_in(sign_in)
    expires = claims(token).get("exp") or (time.time() + int(answer.get("expires_in") or 300))
    write_private(
        _token_path(),
        json.dumps({"access_token": token, "exp": expires, "for": sign_in["refresh_token"][-12:]}),
    )
    return token


# What a script was doing, in the person's words, for a refusal to name it.
DOING = {
    ("IdentityService", "RetrieveMe"): "say who is signed in",
    ("NeuronsService", "ListNeurons"): "list the product's services",
    ("NeuronsService", "GeneratePackageScripts"): "give the commands that install the packages",
    ("ProductsService", "GenerateRegistryCredentials"): "sign in to the product's package registries",
    ("OperationsService", "GetOperation"): "say how the define stands",
    ("EnvironmentsService", "GetEnvironment"): "read the deployment environment",
    ("EnvironmentsService", "ListEnvironments"): "list the deployment environments",
    ("BlocksService", "CreateBlock"): "create the code block",
    ("BlocksService", "ListBlockInstances"): "list where the code block is installed",
    ("NeuronsService", "ViewNeuronDescriptors"): "say what the service offers",
    ("NeuronsService", "CallNeuronMethod"): "call the service's method",
}


def refused(service: str, method: str, said: str) -> str:
    doing = DOING.get((service, method))
    if doing:
        return "AlisX refused to %s: %s (%s.%s)" % (doing, said, service, method)
    return "AlisX refused %s.%s: %s" % (service, method, said)


def api(service: str, method: str, body: dict | None = None, timeout: int = TIMEOUT) -> dict:
    """Call one method of the AlisX API as the person, in JSON. timeout is how
    long its answer is waited for, in seconds."""
    sign_in = load_sign_in()
    url = "%s/%s.%s/%s" % (sign_in.get("api") or api_address(sign_in["identity"]), API_PACKAGE, service, method)
    answer: dict = {}
    for attempt in (1, 2):
        token = access_token(fresh=attempt == 2)
        status, answer = post_json(url, body or {}, {"authorization": "Bearer " + token, "connect-protocol-version": "1"}, timeout)
        if status == 200:
            return answer
        # A token that ran out between the check and the call: once more, fresh.
        if status == 401 and attempt == 1:
            continue
        break
    word = str(answer.get("code") or status)
    said = answer.get("message") or "no reason given"
    if word == "unauthenticated":
        raise NotConnected(
            "The AlisX API did not take this machine's sign-in (%s). Run connect.py "
            "again and have the person allow the link it prints." % said
        )
    if word == "permission_denied":
        raise ApiError(word, refused(service, method, said) + ". The person signed in may not do this.")
    if word == "unimplemented" or status == 404:
        raise ApiError(
            "unimplemented",
            "The AlisX API here does not have %s.%s yet (%s). The plugin is newer than "
            "the API it reached; tell the person." % (service, method, said),
        )
    raise ApiError(word, refused(service, method, said))


# --- names and folders -------------------------------------------------------


class Service:
    """A service by its package ID: <build environment>.<product>.<path...>.v<N>."""

    def __init__(self, package: str):
        parts = package.strip().split(".")
        last = parts[-1] if parts else ""
        if len(parts) < 4 or not all(parts) or not (last[:1] == "v" and last[1:].isdigit()):
            raise Stop(
                "%r is not a package ID. A service is named <build environment>."
                "<product>.<service>.v<N>, for example alis.os.users.v1." % package,
                EXIT_USAGE,
            )
        self.package = ".".join(parts)
        self.organisation, self.product = parts[0], parts[1]
        self.path = parts[2:]

    @property
    def neuron(self) -> str:
        return "-".join(self.path)

    @property
    def product_name(self) -> str:
        return product_name(self.organisation, self.product)

    @property
    def name(self) -> str:
        return "%s/neurons/%s" % (self.product_name, self.neuron)

    @property
    def build_folder(self) -> Path:
        return build_root(self.organisation, self.product).joinpath(*self.path)

    @property
    def define_folder(self) -> Path:
        return define_root(self.organisation).joinpath(self.organisation, self.product, *self.path)


def product_name(organisation: str, product: str) -> str:
    return "organisations/%s/products/%s" % (organisation, product)


def split_product(given: str):
    """<build environment>.<product>, as `alis.os`."""
    parts = given.strip().split(".")
    if len(parts) != 2 or not all(parts):
        raise Stop(
            "%r is not a product. Name it <build environment>.<product>, for example alis.os." % given,
            EXIT_USAGE,
        )
    return parts[0], parts[1]


def workspace_root() -> Path:
    """Where products are cloned: the AlisX CLI's own folder, so both see one tree."""
    root = os.environ.get("ALIS_WORKSPACE_ROOT", "")
    return Path(root) if os.path.isabs(root) else Path.home() / "alis.build"


def build_root(organisation: str, product: str) -> Path:
    return workspace_root() / organisation / "build" / product


def define_root(organisation: str) -> Path:
    return workspace_root() / organisation / "define"


def service_name(service: Service) -> str:
    """The service's resource name, as the API lists it (its id is not always its path)."""
    page = ""
    while True:
        answer = api("NeuronsService", "ListNeurons", {"parent": service.product_name, "pageSize": PAGE_SIZE, "pageToken": page})
        for neuron in answer.get("neurons", []):
            # The API gives a service's package ID bare (alis.os.users.v1) or as
            # a name (packages/alis.os.users.v1), and a new service has none yet:
            # its resource name ends in the id with dashes (users-v1).
            package = (neuron.get("packageId") or "").removeprefix("packages/")
            if package == service.package or neuron.get("name", "").endswith("/neurons/" + service.neuron):
                return neuron["name"]
        page = answer.get("nextPageToken") or ""
        if not page:
            break
    raise Stop(
        "AlisX has no service %s in the product %s.%s. Check the package ID, or create "
        "the service with the connector first." % (service.package, service.organisation, service.product)
    )


# --- git, with the person's sign-in for this one command ---------------------

# The helper git asks for a password. It reads the token from the environment
# of the one git command it was started for: nothing is written to git's
# config, a credential store or the command line.
_HELPER = '!f() { test "$1" = get && printf "username=%s\\npassword=%s\\n" "$ALISX_GIT_USER" "$ALISX_GIT_TOKEN"; }; f'


def git_environment(remote: bool) -> dict:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if not remote:
        return env
    settings = [
        ("credential.helper", ""),  # no stored helper answers before ours
        ("credential.helper", _HELPER),
        ("credential.useHttpPath", "false"),
    ]
    start = int(env.get("GIT_CONFIG_COUNT") or 0)
    for index, (key, value) in enumerate(settings, start):
        env["GIT_CONFIG_KEY_%d" % index] = key
        env["GIT_CONFIG_VALUE_%d" % index] = value
    env["GIT_CONFIG_COUNT"] = str(start + len(settings))
    env["ALISX_GIT_USER"] = "alisx-plugin"
    # Long enough for a clone or a push of some size.
    env["ALISX_GIT_TOKEN"] = access_token(need=240)
    return env


class GitFailed(Stop):
    def __init__(self, args, output: str, means: str = ""):
        super().__init__("git %s failed:\n%s%s" % (" ".join(args), output.strip(), "\n" + means if means else ""))
        self.output = output


def signed_in_as() -> str:
    """Who this machine is signed in as, as its token names them. '' when it does not say."""
    try:
        return str(claims(access_token()).get("email") or "")
    except Stop:
        return ""


def git_refusal(output: str) -> str:
    """What the git host's refusal of a signed-in command means, and what to do.

    The host answers "not found" for a repo the person may not read, as it does
    for one that is not there, and 403 for a person it has no account for.
    Either way the first question is who git ran as: this machine keeps the
    sign-in of whoever connected it, whoever is working on it since, and git's
    own words name nobody.
    """
    said = output.lower()
    if "repository" in said and "not found" in said:
        what = ("The git host shows a repo only to a person with a role on it, and says "
                "\"not found\" for anyone else as it does for a repo that is not there.")
    elif "returned error: 403" in said:
        what = "The git host has no account for the person git ran as: they have no role in this build environment."
    elif "authentication failed" in said:
        what = "The git host did not take the sign-in git was handed."
    else:
        return ""
    who = signed_in_as() or "the person this machine was connected as (connect.py --status says who)"
    return (
        "%s git ran as %s, the sign-in kept on this machine. If that is not who is working "
        "here now, run connect.py, have the right person allow the link it prints, run it again, "
        "then run this again. If that is the right person, they need "
        "the builder or admin role on the build environment (for its definitions) and on the "
        "product (for its code), which a build environment's or product's admin gives "
        "(the connector's `share_build_environment` and `share_product`)." % (what, who)
    )


def git_bytes(directory, *args, remote: bool = False, stdin: str | None = None, stdout_only: bool = True) -> bytes:
    """Run git in a folder and answer its output as it came, byte for byte."""
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=str(directory),
            env=git_environment(remote),
            input=None if stdin is None else stdin.encode("utf-8", "surrogateescape"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if stdout_only else subprocess.STDOUT,
        )
    except FileNotFoundError:
        raise Stop("git is not installed on this machine. Install git and run this again.")
    if done.returncode != 0:
        output = ((done.stderr if stdout_only else done.stdout) or b"").decode("utf-8", "replace")
        raise GitFailed(args, output, git_refusal(output) if remote else "")
    return done.stdout


def git(directory, *args, remote: bool = False, stdin: str | None = None, stdout_only: bool = False) -> str:
    """Run git in a folder and answer what it printed. `remote` signs it in.

    `stdout_only` leaves warnings out of the answer, for output that is parsed.
    """
    out = git_bytes(directory, *args, remote=remote, stdin=stdin, stdout_only=stdout_only)
    return out.decode("utf-8", "surrogateescape")


def git_ok(directory, *args, remote: bool = False) -> bool:
    try:
        git(directory, *args, remote=remote)
        return True
    except GitFailed:
        return False


def git_host(organisation: str) -> str:
    """A build environment's git host. Its repos: `proto`, and one per product.

    Development's build environments are on a domain of their own, as its API
    is: which one is meant is read from the sign-in.
    """
    template = os.environ.get("ALISX_GIT_URL")
    if not template:
        domain = "alisdev.dev" if development(load_sign_in()["identity"]) else "alis.dev"
        template = "https://git.{build_environment}." + domain + "/{build_environment}"
    # {organisation} is the older name for the same field, kept for settings made before.
    return template.format(build_environment=organisation, organisation=organisation).rstrip("/")
