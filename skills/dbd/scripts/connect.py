#!/usr/bin/env python3
"""Connect this machine to AlisX, for the plugin's scripts.

    connect.py [--development]
    connect.py --status
    connect.py --disconnect

Connecting takes two runs, with the person in between. The first starts a
sign-in at AlisX's identity service and prints a link: the person opens it in
their browser, signed in as themselves, and allows it. The second waits for
that and keeps the sign-in on this machine, where only the person can read
it; the other scripts renew their own access from it. While the person has
not allowed it yet, a run says so and is run again to wait on. A link is good
for ten minutes.

Nobody hands this script a code or a credential: it asks the identity service
itself, as the app "Claude", and only the person's own approval makes a
sign-in of it.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _alisx as alisx  # noqa: E402


def who() -> str:
    """Who the sign-in is, as the API says it. Proves the API takes the sign-in."""
    me = alisx.api("IdentityService", "RetrieveMe")
    return me.get("email") or me.get("displayName") or me.get("user") or "the person signed in"


def minutes_left(pending: dict) -> str:
    minutes = max(1, round((float(pending.get("expires_at") or 0) - time.time()) / 60))
    return "%d minute%s" % (minutes, "" if minutes == 1 else "s")


def main() -> int:
    parser = argparse.ArgumentParser(description="Connect this machine to AlisX for the plugin's scripts.")
    parser.add_argument("--development", action="store_true", help="connect to AlisX's Development environment, not Production")
    parser.add_argument("--identity", help="an identity service's address, where it is neither environment's own")
    parser.add_argument("--client-id", help="the app to sign in as at --identity, by its client id")
    parser.add_argument("--status", action="store_true", help="say whether this machine is connected, and as whom")
    parser.add_argument("--disconnect", action="store_true", help="remove the sign-in from this machine")
    args = parser.parse_args()

    if args.disconnect:
        removed = alisx.forget_sign_in()
        alisx.say("Disconnected: the sign-in was removed from this machine." if removed else "This machine was not connected.")
        return 0

    if args.status:
        sign_in = alisx.load_sign_in()
        alisx.say("Connected as %s, through %s." % (who(), sign_in["identity"]))
        return 0

    if args.development and args.identity:
        parser.error("give --development or --identity, not both")
    named = args.development or args.identity or args.client_id
    identity = (args.identity or (alisx.DEVELOPMENT_IDENTITY if args.development else alisx.IDENTITY)).rstrip("/")
    client_id = args.client_id or alisx.CLIENT_IDS.get(identity)
    if not client_id:
        parser.error("give --client-id with an --identity that is not AlisX's own")

    # A sign-in already started is the one to finish, wherever it was started
    # for, unless this run names another.
    pending = alisx.pending_sign_in()
    if pending and named and (pending["identity"], pending["client_id"]) != (identity, client_id):
        pending = None

    if not pending:
        pending = alisx.start_sign_in(identity, client_id)
        alisx.say("To connect this machine, the person opens this link in their browser, signed in to AlisX as themselves, and allows the sign-in:")
        alisx.say()
        alisx.say("  " + pending["link"])
        alisx.say()
        alisx.say("The page shows the code %s. The link is good for %s." % (pending["user_code"], minutes_left(pending)))
        alisx.say("Next: give the person the link and the code, then run connect.py again: it waits for them to allow it.")
        return 0

    if not alisx.finish_sign_in(pending):
        raise alisx.Stop(
            "Not connected yet: the person has not allowed the sign-in. They open %s "
            "(it shows the code %s, and is good for another %s) and allow it. "
            "Run connect.py again to wait on." % (pending["link"], pending.get("user_code") or "it was started with", minutes_left(pending))
        )
    try:
        person = who()
    except alisx.NotConnected as refused:
        # A sign-in the API does not take is no sign-in: do not leave it behind.
        alisx.forget_sign_in()
        raise alisx.Stop(
            "The sign-in was allowed, but the AlisX API does not accept it, so nothing "
            "was kept. (%s)" % refused
        )
    except alisx.Stop as unchecked:
        raise alisx.Stop(
            "The sign-in was kept, but it couldn't be checked against the AlisX API, so "
            "the scripts may not work yet. Do not connect again until the API can be "
            "reached: `connect.py --status` checks it. (%s)" % unchecked
        )
    alisx.say("Connected as %s. The plugin's scripts on this machine now work as them." % person)
    alisx.say("The sign-in is listed at %s/devices, where they can end it." % pending["identity"])
    alisx.say("Next: run the command that needed the machine again.")
    return 0


if __name__ == "__main__":
    alisx.run(main)
