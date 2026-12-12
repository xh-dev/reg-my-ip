#!/usr/bin/env python3
"""Migration: add `last_update`, `seq` and the ip-data integrity `signature` to existing machines.

For every machine missing any of them, the group, machine name, ip address,
last update date and update sequence number are joined and HMAC-signed with
the machine secret, so tampering with the stored ip data becomes detectable.
Machines signed with an older payload layout (without `seq`) are re-signed.
The script is idempotent: machines that already carry all fields are skipped.
"""
import argparse
import datetime as dt
import os
from zoneinfo import ZoneInfo

from j_vault_http_client_xethhung12 import client
from reg_my_ip_core import RegMyIP
from reg_my_ip_core.secret_tools import sign_machine_ip


def main():
    argparse.ArgumentParser(
        description="Migration: add `last_update`, `seq` and the ip-data integrity `signature` to existing machines. Idempotent.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "required environment variables:\n"
            "  mongo_conn_str        MongoDB connection string\n"
            "  ENCRYPT_TOKEN         encryption token (needed for version-2 groups)\n"
            "\n"
            "optional environment variables:\n"
            "  db_name               database name (defaults to \"reg-my-ip\")"
        ),
    ).parse_args()

    client.load_to_env()
    conn_str = os.getenv("mongo_conn_str")
    if conn_str is None:
        raise Exception("Environment variable [mongo_conn_str] is not set")
    db_name = os.getenv("db_name", "reg-my-ip")

    reg = RegMyIP.from_connection_str(conn_str, db_name, os.getenv("ENCRYPT_TOKEN"))
    try:
        machines = reg.get_db().get_collection("machines")
        total, updated = 0, 0
        for group_name in reg.list_groups():
            for machine in reg.group(group_name).machines():
                total += 1
                view = machine.view()  # machine secret is decrypted here for v2 groups
                if all(k in view for k in ('last_update', 'seq', 'signature')):
                    continue
                last_update = view.get('last_update', dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat())
                seq = view.get('seq', 1)
                machines.update_one(
                    {"_id": machine.id},
                    {"$set": {
                        "last_update": last_update,
                        "seq": seq,
                        "signature": sign_machine_ip(view['secret'], view['group'], view['name'], view['ip'], last_update, seq),
                    }}
                )
                updated += 1
        print(f"Machines checked: {total}")
        print(f"Machines updated with last_update/seq/signature: {updated}")
    finally:
        reg.get_client().close()


if __name__ == "__main__":
    main()
