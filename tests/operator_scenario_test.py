#!/usr/bin/env python3
"""Operator scenario: v1 and v2 groups coexisting on one reg-my-ip server.

See tests/README.md for the full story. In short: a pre-versioning database
with two groups is put under the new server; one group stays version 1 for an
existing application, the other is upgraded to version 2; machine ip updates,
group ip-list views and the addition of new machines/apps are exercised on
both groups through both API generations against a live uvicorn server.

Requires: mongo_conn_str pointing at a MongoDB replica set (the runner script
provides a temporary container).
"""
import base64
import contextlib
import io
import json
import os
import secrets as pysecrets
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
for p in ("core/src", "cli/src", "server/src"):
    sys.path.insert(0, os.path.join(REPO, p))

from reg_my_ip_core import RegMyIP  # noqa: E402
from reg_my_ip_core.digest_tools import md5_hash  # noqa: E402
from reg_my_ip_core.message_tools import encrypt_command, decrypt_message  # noqa: E402
import reg_my_ip_cli  # noqa: E402

DB_NAME = "reg-my-ip"  # the CLI manages this fixed database name
ENCRYPT_TOKEN = base64.urlsafe_b64encode(pysecrets.token_bytes(32)).decode()

# plaintext secrets of the pre-versioning (legacy) database
SECRETS = {
    "grp-legacy": "GRPLEGACYSECRETGRPLEGACYSECRET12",
    "m-legacy-1": "MLEGACY1SECRETMLEGACY1SECRETMA12",
    "app-legacy": "APPLEGACYSECRETAPPLEGACYSECRET12",
    "grp-upgrade": "GRPUPSECRETGRPUPSECRETGRPUPSEC12",
    "m-up-1": "MUP1SECRETMUP1SECRETMUP1SECRET12",
    "app-up": "APPUPSECRETAPPUPSECRETAPPUPSEC12",
}


def http(method, url, body=None, headers=None):
    """Tiny urllib helper -> (status_code, parsed_json_or_None)."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
        method=method,
    )
    try:
        with urllib.request.urlopen(request) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        e.close()
        return e.code, None


def cli(*argv, expect=0):
    """Run a reg-my-ip CLI command in-process, return its stdout."""
    sys.argv = ["reg-my-ip", *argv]
    out, code = io.StringIO(), 0
    with contextlib.redirect_stdout(out):
        try:
            reg_my_ip_cli.exec()
        except SystemExit as e:
            code = e.code
    assert code == expect, f"cli {argv} exited {code}: {out.getvalue()}"
    return out.getvalue().strip()


class OperatorScenarioTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        os.environ["ENCRYPT_TOKEN"] = ENCRYPT_TOKEN
        cls.reg = RegMyIP.from_connection_str(os.environ["mongo_conn_str"], DB_NAME, ENCRYPT_TOKEN)
        cls.reg.get_client().drop_database(DB_NAME)
        cls._seed_legacy_database()
        cls._start_server()

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.reg.get_client().drop_database(DB_NAME)
        cls.reg.get_client().close()

    @classmethod
    def _seed_legacy_database(cls):
        """Recreate the database exactly as the pre-versioning system left it:
        no `version` field, plaintext secrets, no signed ip data."""
        db = cls.reg.get_db()
        for group, machine, application in [("grp-legacy", "m-legacy-1", "app-legacy"),
                                            ("grp-upgrade", "m-up-1", "app-up")]:
            db.get_collection("conf").insert_one(
                {"group": group, "description": f"{group} description", "secret": SECRETS[group]})
            machine_id = db.get_collection("machines").insert_one(
                {"group": group, "name": machine, "description": "legacy machine",
                 "tags": [f"used-by: {application}"], "ip": "10.0.0.1",
                 "secret": SECRETS[machine]}).inserted_id
            ip_list_id = db.get_collection("ip-list").insert_one(
                {"ips": {str(machine_id): {"name": machine, "ip": "10.0.0.1"}},
                 "etag": md5_hash(json.dumps({str(machine_id): {"name": machine, "ip": "10.0.0.1"}})),
                 "last_update": "2026-01-01T00:00:00+08:00"}).inserted_id
            db.get_collection("applications").insert_one(
                {"group": group, "name": application, "description": "legacy app",
                 "secret": SECRETS[application], "ips": str(ip_list_id)})

    @classmethod
    def _start_server(cls):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = {**os.environ,
               "PYTHONPATH": os.pathsep.join(os.path.join(REPO, p) for p in ("core/src", "server/src")),
               "db_name": DB_NAME,
               "ENCRYPT_TOKEN": ENCRYPT_TOKEN,
               "MACHINE_IP_MAX_AGE_SECONDS": "3600"}
        cls.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "reg_my_ip_server._module_server:app",
             "--host", "127.0.0.1", "--port", str(cls.port), "--log-level", "warning"],
            env=env)
        for _ in range(50):
            try:
                if http("GET", f"{cls.base}/api/v2/my-ip")[0] == 200:
                    return
            except Exception:
                pass
            time.sleep(0.2)
        raise RuntimeError("server did not become ready")

    # -- helpers ------------------------------------------------------------

    def v2_command(self, target, secret, command, args=None):
        return http("POST", f"{self.base}/api/v2/command",
                    {"target": target, "message": encrypt_command(secret, command, target, args or {})})

    def machine_doc(self, name):
        return self.reg.get_db().get_collection("machines").find_one({"name": name})

    # -- the scenario (single ordered story) --------------------------------

    def test_operator_scenario(self):
        step = lambda n, text: print(f"\n[step {n}] {text}", flush=True)

        step(1, "legacy group keeps serving the existing application through the v1 API")
        # the machine heartbeats its ip through the legacy un-prefixed URL
        code, body = http("GET", f"{self.base}/api/group/grp-legacy/machine/m-legacy-1/token/{SECRETS['m-legacy-1']}/ip/10.0.0.2")
        self.assertEqual(code, 200)
        self.assertEqual(body["ip"], "10.0.0.2")
        # the existing application views the group ip list, with ETag caching
        code, body = http("GET", f"{self.base}/api/v1/group/grp-legacy/app/app-legacy/token/{SECRETS['app-legacy']}")
        self.assertEqual(code, 200)
        self.assertEqual([(e["name"], e["ip"], e["stale"]) for e in body["data"]],
                         [("m-legacy-1", "10.0.0.2", False)])
        code, _ = http("GET", f"{self.base}/api/v1/group/grp-legacy/app/app-legacy/token/{SECRETS['app-legacy']}",
                       headers={"If-None-Match": f'"{body["etag"]}"'})
        self.assertEqual(code, 304)
        # backend-only effect: the update transparently stamped the signed ip data
        doc = self.machine_doc("m-legacy-1")
        self.assertEqual(doc["seq"], 1)
        self.assertTrue(self.reg.group("grp-legacy").machine("m-legacy-1").verify_ip_signature())

        step(2, "migration script stamps signed ip data on machines that never updated")
        self.assertNotIn("signature", self.machine_doc("m-up-1"))
        run = lambda: subprocess.run(
            [sys.executable, os.path.join(REPO, "scripts", "migrate_add_machine_ip_signature.py")],
            env={**os.environ, "PYTHONPATH": os.path.join(REPO, "core/src"), "db_name": DB_NAME},
            capture_output=True, text=True)
        result = run()
        self.assertIn("updated with last_update/seq/signature: 1", result.stdout, result.stderr)
        self.assertIn("updated with last_update/seq/signature: 0", run().stdout)  # idempotent
        self.assertTrue(self.reg.group("grp-upgrade").machine("m-up-1").verify_ip_signature())

        step(3, "operator upgrades grp-upgrade to version 2 via the CLI")
        upgraded = json.loads(cli("db", "group", "grp-upgrade", "upgrade-from-v1"))
        self.assertEqual(upgraded["version"], 2)
        # secrets are now encrypted at rest ...
        self.assertTrue(self.machine_doc("m-up-1")["secret"].startswith("gAAAA"))
        # ... but their VALUES are unchanged: machines/apps keep their installed secret
        self.assertEqual(self.reg.group("grp-upgrade").machine("m-up-1").view()["secret"], SECRETS["m-up-1"])
        self.assertEqual(self.reg.group("grp-upgrade").app("app-up").view()["secret"], SECRETS["app-up"])
        # the untouched group is still version 1, plaintext at rest
        self.assertNotIn("version", self.reg.get_db().get_collection("conf").find_one({"group": "grp-legacy"}))
        self.assertEqual(self.machine_doc("m-legacy-1")["secret"], SECRETS["m-legacy-1"])

        step(4, "machine ip update works for both groups through both APIs")
        # v1 group through the v2 command API
        m_legacy = {"group": "grp-legacy", "kind": "machine", "name": "m-legacy-1"}
        code, body = self.v2_command(m_legacy, SECRETS["m-legacy-1"], "register-ip", {"ip": "10.0.0.3"})
        self.assertEqual(code, 200)
        self.assertEqual(decrypt_message(SECRETS["m-legacy-1"], body["message"])["ip"], "10.0.0.3")
        # upgraded v2 group still serves its old v1 clients with the same token
        code, _ = http("GET", f"{self.base}/api/v1/group/grp-upgrade/machine/m-up-1/token/{SECRETS['m-up-1']}/ip/10.0.1.2")
        self.assertEqual(code, 200)
        # v2 group through the CLI client command against the live server
        sent = json.loads(cli("update-ip-v2", "send", self.base, "10.0.1.3",
                              "-g", "grp-upgrade", "-m", "m-up-1", "--secret", SECRETS["m-up-1"]))
        self.assertEqual(sent, {"group": "grp-upgrade", "machine": "m-up-1", "ip": "10.0.1.3",
                                "last_update": sent["last_update"]})
        self.assertEqual(self.machine_doc("m-up-1")["ip"], "10.0.1.3")

        step(5, "group ip list view through the v2 API, with etag flow")
        app_up = {"group": "grp-upgrade", "kind": "app", "name": "app-up"}
        code, body = self.v2_command(app_up, SECRETS["app-up"], "list-ips")
        self.assertEqual(code, 200)
        listing = decrypt_message(SECRETS["app-up"], body["message"])
        self.assertEqual([(e["name"], e["ip"], e["stale"]) for e in listing["data"]],
                         [("m-up-1", "10.0.1.3", False)])
        code, body = self.v2_command(app_up, SECRETS["app-up"], "list-ips", {"etag": listing["etag"]})
        self.assertEqual(decrypt_message(SECRETS["app-up"], body["message"]),
                         {"etag": listing["etag"], "not_modified": True})

        step(6, "operator adds a new machine and a new app to each group via the CLI")
        for group, new_machine, new_app, ip in [("grp-legacy", "m-legacy-new", "app-legacy-new", "10.0.0.50"),
                                                ("grp-upgrade", "m-up-new", "app-up-new", "10.0.1.50")]:
            encrypted_at_rest = (group == "grp-upgrade")
            cli("db", "machine", "-g", group, new_machine, "create", "-d", "new machine")
            cli("db", "app", "-g", group, new_app, "create", "-d", "new app")
            cli("db", "app", "-g", group, new_app, "link-to-machine", "-m", new_machine)
            # the operator reads the secrets once, to install on the machine/app
            machine_secret = json.loads(cli("db", "machine", "-g", group, new_machine, "show"))["secret"]
            app_secret = json.loads(cli("db", "app", "-g", group, new_app, "show"))["secret"]
            self.assertEqual(len(machine_secret), 32)
            # at rest: plaintext in the v1 group, encrypted in the v2 group
            self.assertEqual(self.machine_doc(new_machine)["secret"].startswith("gAAAA"), encrypted_at_rest)
            # signed ip data from birth
            self.assertEqual(self.machine_doc(new_machine)["seq"], 1)
            self.assertTrue(self.reg.group(group).machine(new_machine).verify_ip_signature())
            # the new machine registers through the v1 API ...
            code, _ = http("GET", f"{self.base}/api/v1/group/{group}/machine/{new_machine}/token/{machine_secret}/ip/{ip}")
            self.assertEqual(code, 200)
            # ... and through the v2 API
            target = {"group": group, "kind": "machine", "name": new_machine}
            code, body = self.v2_command(target, machine_secret, "register-ip", {"ip": ip})
            self.assertEqual(code, 200)
            # the new app sees it through both APIs
            code, body = http("GET", f"{self.base}/api/v1/group/{group}/app/{new_app}/token/{app_secret}")
            self.assertEqual([(e["name"], e["ip"]) for e in body["data"]], [(new_machine, ip)])
            app_target = {"group": group, "kind": "app", "name": new_app}
            code, body = self.v2_command(app_target, app_secret, "list-ips")
            listing = decrypt_message(app_secret, body["message"])
            self.assertEqual([(e["name"], e["ip"]) for e in listing["data"]], [(new_machine, ip)])

        step(7, "a DB-tampered machine ip never reaches consumers, and heals on the next heartbeat")
        self.reg.get_db().get_collection("machines").update_one({"name": "m-up-new"}, {"$set": {"ip": "6.6.6.6"}})
        app_secret = self.reg.group("grp-upgrade").app("app-up-new").view()["secret"]
        app_target = {"group": "grp-upgrade", "kind": "app", "name": "app-up-new"}
        code, body = self.v2_command(app_target, app_secret, "list-ips")
        self.assertEqual(decrypt_message(app_secret, body["message"])["data"], [])
        machine_secret = self.reg.group("grp-upgrade").machine("m-up-new").view()["secret"]
        code, _ = http("GET", f"{self.base}/api/v1/group/grp-upgrade/machine/m-up-new/token/{machine_secret}/ip/10.0.1.50")
        self.assertEqual(code, 200)
        code, body = self.v2_command(app_target, app_secret, "list-ips")
        self.assertEqual([(e["name"], e["ip"]) for e in decrypt_message(app_secret, body["message"])["data"]],
                         [("m-up-new", "10.0.1.50")])

        print("\noperator scenario completed successfully", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
