#!/usr/bin/env python3
"""Call a method of a service deployed in Alis Build, or see what it offers.

    invoke.py <package ID>                                    its services and methods
    invoke.py <package ID>.<Service>/<Method> --describe      a method's request, field by field, and one to start from
    invoke.py <package ID>.<Service>/<Method> <deployment environment> [<request JSON>]
              [--request-file FILE] [--service NAME] [--timeout SECONDS] [--production]

What a service offers is its latest Define, which may be newer than what a
deployment environment runs. A call is made by AlisX, as the environment's
deployment account, to the service where it runs there: the request goes in
as JSON and the answer comes back as JSON. No credential comes to this
machine. Only methods that take one request and give one answer are called.

The request is the method's request message in JSON, with proto field names
(page_size) or JSON ones (pageSize); 64-bit numbers may be given as strings.
A field the request does not have is refused before anything is called.
Leave it out for an empty request. Any method may change the service's data:
a production environment is called only with --production, on the person's
own word.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _alisx as alisx  # noqa: E402
import fetch_envs  # noqa: E402

# How long a method may take, in seconds: AlisX waits at most CALL_MOST.
CALL_TIME = 60
CALL_MOST = 180
# How deep a request is opened when it is described.
DEPTH = 4
VERSION = re.compile(r"^v[0-9]+$")

# Types JSON writes as something other than their fields: shown as what they take.
WELL_KNOWN = {
    ".google.protobuf.Timestamp": ("Timestamp", "an RFC 3339 time, \"2026-12-03T10:00:00Z\"", "2026-12-03T10:00:00Z"),
    ".google.protobuf.Duration": ("Duration", "seconds with an s, \"1.5s\"", "1s"),
    ".google.protobuf.FieldMask": ("FieldMask", "field paths joined by commas, \"name,title\"", ""),
    ".google.protobuf.Struct": ("Struct", "any JSON object", {}),
    ".google.protobuf.Value": ("Value", "any JSON value", None),
    ".google.protobuf.ListValue": ("ListValue", "any JSON list", []),
    ".google.protobuf.Empty": ("Empty", "{}", {}),
    ".google.protobuf.Any": ("Any", "{\"@type\": \"type.googleapis.com/<message>\", ...its fields}", {}),
    ".google.protobuf.StringValue": ("StringValue", "a string, or null", ""),
    ".google.protobuf.BoolValue": ("BoolValue", "true or false, or null", False),
    ".google.protobuf.Int32Value": ("Int32Value", "a number, or null", 0),
    ".google.protobuf.UInt32Value": ("UInt32Value", "a number, or null", 0),
    ".google.protobuf.Int64Value": ("Int64Value", "a number as a string, or null", "0"),
    ".google.protobuf.UInt64Value": ("UInt64Value", "a number as a string, or null", "0"),
    ".google.protobuf.DoubleValue": ("DoubleValue", "a number, or null", 0),
    ".google.protobuf.FloatValue": ("FloatValue", "a number, or null", 0),
    ".google.protobuf.BytesValue": ("BytesValue", "base64, or null", ""),
}

SCALARS = {
    "TYPE_DOUBLE": ("double", 0), "TYPE_FLOAT": ("float", 0), "TYPE_INT32": ("int32", 0), "TYPE_UINT32": ("uint32", 0),
    "TYPE_SINT32": ("sint32", 0), "TYPE_FIXED32": ("fixed32", 0), "TYPE_SFIXED32": ("sfixed32", 0),
    "TYPE_INT64": ("int64", "0"), "TYPE_UINT64": ("uint64", "0"), "TYPE_SINT64": ("sint64", "0"),
    "TYPE_FIXED64": ("fixed64", "0"), "TYPE_SFIXED64": ("sfixed64", "0"),
    "TYPE_BOOL": ("bool", False), "TYPE_STRING": ("string", ""), "TYPE_BYTES": ("bytes", ""),
}


def split_reference(given: str) -> tuple:
    """A package ID and what follows it: (package, Service, Method), with
    Service and Method empty for a package alone."""
    text = given.strip()
    method = ""
    if "/" in text:
        text, _, method = text.partition("/")
        if not method or "/" in method or "." in method:
            raise alisx.Stop("%r is not a method. Name it <package ID>.<Service>/<Method>, for example alis.os.users.v1.UsersService/GetUser." % given, alisx.EXIT_USAGE)
    parts = text.split(".")
    end = next((i + 1 for i, part in enumerate(parts) if i >= 3 and VERSION.match(part)), 0)
    if not end or not all(parts):
        raise alisx.Stop(
            "%r does not start with a package ID. A service is named <build environment>.<product>.<service>.v<N>, "
            "for example alis.os.users.v1, and a method <package ID>.<Service>/<Method>." % given, alisx.EXIT_USAGE)
    package, rest = ".".join(parts[:end]), parts[end:]
    if method:
        if len(rest) != 1:
            raise alisx.Stop("%r is not a method. Name it %s.<Service>/<Method>." % (given, package), alisx.EXIT_USAGE)
        return package, rest[0], method
    if len(rest) == 2:
        return package, rest[0], rest[1]
    if rest:
        raise alisx.Stop("%r is not a method. Name it %s.<Service>/<Method>." % (given, package), alisx.EXIT_USAGE)
    return package, "", ""


def without_nulls(value):
    """The API writes a field that is not set as null: the same as left out."""
    if isinstance(value, dict):
        return {key: without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [without_nulls(item) for item in value if item is not None]
    return value


class Descriptors:
    """A package's latest Define, as the API gives it in JSON."""

    def __init__(self, package: str, answer: dict):
        self.package = package
        answer = without_nulls(answer)
        self.messages, self.enums, self.services = {}, {}, []
        for file in answer.get("file", []):
            prefix = "." + file["package"] if file.get("package") else ""
            for message in file.get("messageType", []):
                self._message(prefix, message)
            for enum in file.get("enumType", []):
                self.enums[prefix + "." + enum["name"]] = enum
            if file.get("package") == package:
                self.services += file.get("service", [])
        self.services.sort(key=lambda s: s["name"])

    def _message(self, prefix: str, message: dict) -> None:
        name = prefix + "." + message["name"]
        self.messages[name] = message
        for nested in message.get("nestedType", []):
            self._message(name, nested)
        for enum in message.get("enumType", []):
            self.enums[name + "." + enum["name"]] = enum

    def short(self, type_name: str) -> str:
        own = "." + self.package + "."
        return type_name[len(own):] if type_name.startswith(own) else type_name.lstrip(".")

    def method(self, service: str, method: str) -> dict:
        names = [s["name"] for s in self.services]
        for svc in self.services:
            if svc["name"] != service:
                continue
            for m in svc.get("method", []):
                if m["name"] == method:
                    return m
            raise alisx.Stop("%s.%s has no method %s. Its methods: %s." % (
                self.package, service, method, ", ".join(m["name"] for m in svc.get("method", []))))
        raise alisx.Stop("%s has no service %s in its latest Define. Its services: %s." % (
            self.package, service, ", ".join(names) or "none"))

    def streams(self, method: dict) -> str:
        client, server = method.get("clientStreaming"), method.get("serverStreaming")
        if client and server:
            return "streams both ways"
        if client:
            return "takes a stream"
        if server:
            return "answers with a stream"
        return ""

    def is_map(self, field: dict) -> bool:
        entry = self.messages.get(field.get("typeName", ""))
        return field.get("label") == "LABEL_REPEATED" and bool(entry and entry.get("options", {}).get("mapEntry"))

    def type_of(self, field: dict) -> str:
        kind = field.get("type", "")
        if self.is_map(field):
            key, value = self.messages[field["typeName"]]["field"]
            return "map<%s, %s>" % (self.type_of(key), self.type_of(value))
        if kind in SCALARS:
            text = SCALARS[kind][0]
        elif field.get("typeName") in WELL_KNOWN:
            text = WELL_KNOWN[field["typeName"]][0]
        else:
            text = self.short(field.get("typeName", "?"))
        return ("repeated " if field.get("label") == "LABEL_REPEATED" else "") + text

    def tree(self, type_name: str, depth: int = 0, seen: tuple = ()) -> list:
        """A message's fields, one a line, nested messages opened below their field."""
        lines = []
        seen = seen + (type_name,)
        message = self.messages.get(type_name, {})
        oneofs = [o.get("name") for o in message.get("oneofDecl", [])]
        for field in message.get("field", []):
            note = ""
            if "oneofIndex" in field and not field.get("proto3Optional") and field["oneofIndex"] < len(oneofs):
                note = "  (one of %s)" % oneofs[field["oneofIndex"]]
            name = field.get("typeName", "")
            if name in WELL_KNOWN:
                note += "  " + WELL_KNOWN[name][1]
            elif field.get("type") == "TYPE_ENUM" and name in self.enums:
                note += "  " + " | ".join(v["name"] for v in self.enums[name].get("value", []))
            lines.append("%s%s %s = %s;%s" % ("  " * depth, self.type_of(field), field["name"], field.get("number"), note))
            opened = name
            if self.is_map(field):
                opened = self.messages[name]["field"][1].get("typeName", "")
            if field.get("type") == "TYPE_MESSAGE" and opened in self.messages and opened not in WELL_KNOWN:
                if opened in seen:
                    lines.append("%s  (%s, as above)" % ("  " * depth, self.short(opened)))
                elif depth + 1 >= DEPTH:
                    lines.append("%s  (describe %s for its fields)" % ("  " * depth, self.short(opened)))
                else:
                    lines += self.tree(opened, depth + 1, seen)
        return lines

    def example(self, type_name: str, depth: int = 0, seen: tuple = ()) -> dict:
        """A request with every field at a zero or example value, as a call takes it."""
        body = {}
        message = self.messages.get(type_name, {})
        oneofs_taken = set()
        for field in message.get("field", []):
            index = field.get("oneofIndex")
            if index is not None and not field.get("proto3Optional"):
                if index in oneofs_taken:
                    continue
                oneofs_taken.add(index)
            value = self.value(field, depth, seen + (type_name,))
            if value is not _SKIP:
                body[field["name"]] = value
        return body

    def value(self, field: dict, depth: int, seen: tuple):
        if self.is_map(field):
            key, value = self.messages[field["typeName"]]["field"]
            inner = self.value(dict(value, label="LABEL_OPTIONAL"), depth, seen)
            return {} if inner is _SKIP else {str(self.value(dict(key, label="LABEL_OPTIONAL"), depth, seen) or "key"): inner}
        single = dict(field, label="LABEL_OPTIONAL")
        if field.get("label") == "LABEL_REPEATED":
            inner = self.value(single, depth, seen)
            return [] if inner is _SKIP else [inner]
        kind, name = field.get("type"), field.get("typeName", "")
        if kind in SCALARS:
            return SCALARS[kind][1]
        if kind == "TYPE_ENUM":
            values = self.enums.get(name, {}).get("value", [])
            return values[0]["name"] if values else 0
        if name in WELL_KNOWN:
            return WELL_KNOWN[name][2]
        if name in seen or depth + 1 >= DEPTH:
            return _SKIP
        return self.example(name, depth + 1, seen)


_SKIP = object()


def neuron_of(package: str) -> str:
    return alisx.Service(package).name


def descriptors(package: str) -> Descriptors:
    answer = alisx.api("NeuronsService", "ViewNeuronDescriptors", {"neuron": neuron_of(package)})
    found = Descriptors(package, answer)
    if not found.services:
        raise alisx.Stop("%s declares no services in its latest Define, so it has nothing to call." % package)
    return found


def list_methods(package: str) -> int:
    found = descriptors(package)
    alisx.say("%s offers, as its latest Define says:" % package)
    for svc in found.services:
        alisx.say("")
        alisx.say(svc["name"])
        for m in svc.get("method", []):
            streams = found.streams(m)
            alisx.say("  %s(%s) returns (%s)%s" % (m["name"], found.short(m["inputType"]), found.short(m["outputType"]),
                                                   "  [%s: not called here]" % streams if streams else ""))
    first = found.services[0]
    if first.get("method"):
        alisx.say("")
        alisx.say("Describe a method's request: invoke.py %s.%s/%s --describe" % (package, first["name"], first["method"][0]["name"]))
    return 0


def describe(package: str, service: str, method: str) -> int:
    found = descriptors(package)
    m = found.method(service, method)
    alisx.say("%s.%s/%s, from the latest Define:" % (package, service, method))
    alisx.say("")
    alisx.say("Request %s:" % found.short(m["inputType"]))
    for line in found.tree(m["inputType"]) or ["(no fields)"]:
        alisx.say("  " + line)
    alisx.say("")
    alisx.say("Answer %s:" % found.short(m["outputType"]))
    for line in found.tree(m["outputType"]) or ["(no fields)"]:
        alisx.say("  " + line)
    streams = found.streams(m)
    alisx.say("")
    if streams:
        alisx.say("It %s, so it is not called here." % streams)
        return 0
    alisx.say("A request to start from:")
    alisx.say(json.dumps(found.example(m["inputType"]), indent=2))
    alisx.say("")
    alisx.say("Call it: invoke.py %s.%s/%s <deployment environment> '<request JSON>'" % (package, service, method))
    return 0


def read_request(given: str, path: str) -> str:
    if given and path:
        raise alisx.Stop("Give the request as JSON or with --request-file, not both.", alisx.EXIT_USAGE)
    text = given
    if path:
        try:
            text = sys.stdin.read() if path == "-" else Path(path).expanduser().read_text(encoding="utf-8")
        except OSError as failed:
            raise alisx.Stop("Couldn't read the request from %s: %s." % (path, failed.strerror or failed), alisx.EXIT_USAGE)
    if not text.strip():
        return ""
    try:
        parsed = json.loads(text)
    except ValueError as bad:
        raise alisx.Stop("The request is not JSON (%s). Give one JSON object, for example '{\"name\": \"books/1\"}'." % bad, alisx.EXIT_USAGE)
    if not isinstance(parsed, dict):
        raise alisx.Stop("The request is one JSON object, {...}: it is the method's request message.", alisx.EXIT_USAGE)
    return text


def call(package: str, service: str, method: str, wanted: str, request: str, cloud_run: str, timeout: int, production: bool) -> int:
    alisx_service = alisx.Service(package)
    environment = fetch_envs.find_environment(alisx_service.organisation, alisx_service.product, wanted)
    label = environment.get("displayName") or environment["name"].rsplit("/", 1)[-1]
    if environment.get("type") == "PROD" and not production:
        raise alisx.Stop(
            "%s is a production environment, and any method may change the service's data there. "
            "Call it only on the person's own word: ask them, and run this again with --production "
            "if they say so. Nothing was called." % label)
    body = {
        "neuron": alisx_service.name,
        "environment": environment["name"],
        "method": "%s.%s/%s" % (package, service, method),
        "requestJson": request,
        "timeout": "%ds" % timeout,
    }
    if cloud_run:
        body["service"] = cloud_run
    if production:
        body["allowProduction"] = True
    answer = alisx.api("NeuronsService", "CallNeuronMethod", body, timeout=timeout + 60)
    where = "%s (%s)" % (label, environment["name"].rsplit("/", 1)[-1])
    called = answer.get("method") or body["method"]
    short = called.rsplit(".", 1)[-1]
    error = answer.get("error")
    if error:
        raise alisx.Stop(
            "%s answered %s in %s: %s. The call reached the method, which may have done part of what was asked: "
            "look before calling a method that changes something again."
            % (short, error.get("code") or "an error", where, error.get("message") or "no message"))
    try:
        shown = json.dumps(json.loads(answer.get("responseJson") or "{}"), indent=2, ensure_ascii=False)
    except ValueError:
        shown = answer.get("responseJson") or "{}"
    lead = "%s answered in %s" % (short, where)
    if answer.get("serviceAccount"):
        lead += ", called as %s" % answer["serviceAccount"]
    alisx.say(lead + ":")
    alisx.say(shown)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Call a method of a service deployed in Alis Build, or see what it offers.",
        epilog="invoke.py alis.os.users.v1 lists the methods; add .<Service>/<Method> --describe for a method's "
               "request; add a deployment environment (and the request JSON) to call it.")
    parser.add_argument("reference", help="a package ID (alis.os.users.v1) or a method (alis.os.users.v1.UsersService/GetUser)")
    parser.add_argument("environment", nargs="?", help="the deployment environment to call the method in, by name or ID, for example Development")
    parser.add_argument("request", nargs="?", default="", help="the method's request as one JSON object; leave out for an empty request")
    parser.add_argument("--describe", action="store_true", help="show the method's request and answer, field by field, and a request to start from")
    parser.add_argument("--request-file", default="", help="read the request JSON from this file, or from standard input with -")
    parser.add_argument("--service", default="", help="the Cloud Run service to call, when the service runs as several there")
    parser.add_argument("--timeout", type=int, default=CALL_TIME, help="seconds the method may take (default %d, at most %d)" % (CALL_TIME, CALL_MOST))
    parser.add_argument("--production", action="store_true",
                        help="pass only when the person said, in this conversation, to call a production environment")
    args = parser.parse_args()

    package, service, method = split_reference(args.reference)
    if not method:
        if args.environment or args.describe:
            raise alisx.Stop("Name the method: %s.<Service>/<Method>. Run invoke.py %s for the methods." % (package, package), alisx.EXIT_USAGE)
        return list_methods(package)
    if args.describe:
        return describe(package, service, method)
    if not args.environment:
        raise alisx.Stop(
            "Name the deployment environment to call %s in, for example Development, or pass --describe "
            "to see its request." % method, alisx.EXIT_USAGE)
    if not 0 < args.timeout <= CALL_MOST:
        raise alisx.Stop("--timeout is between 1 and %d seconds." % CALL_MOST, alisx.EXIT_USAGE)
    request = read_request(args.request, args.request_file)
    return call(package, service, method, args.environment, request, args.service.strip(), args.timeout, args.production)


if __name__ == "__main__":
    alisx.run(main)
