from reg_my_ip_core import RegMyIP
from reg_my_ip_core.message_tools import encrypt_command, decrypt_message
import os
import base64
import ipaddress
import secrets
import argparse
import json
import urllib.request
import urllib.error

def _print_json(data):
    """Helper to pretty-print dictionary data."""
    if data is None:
        print("null")
        return
    # A simple way to handle non-serializable BSON types like ObjectId
    print(json.dumps(data, indent=2, default=str))


def _update_ip_v2(args):
    """Client side of the v2 register-ip flow: build the signed payload and
    optionally send it. Uses only the machine secret, no database access."""
    secret = args.secret or os.getenv("machine_secret")
    if secret is None:
        print("Error: no machine secret, pass --secret or set the [machine_secret] environment variable")
        exit(1)
    try:
        ipaddress.ip_address(args.ip)
    except ValueError:
        print(f"Error: IP[{args.ip}] not valid")
        exit(1)

    target = {"group": args.group, "kind": "machine", "name": args.machine}
    body = {"target": target, "message": encrypt_command(secret, "register-ip", target, {"ip": args.ip})}

    if args.action == "payload":
        if args.curl:
            print(f"curl -X POST -H 'Content-Type: application/json' -d '{json.dumps(body)}' {args.host.rstrip('/')}/api/v2/command")
        else:
            _print_json(body)
        return

    # send
    request = urllib.request.Request(
        args.host.rstrip('/') + "/api/v2/command",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as response:
            response_body = json.loads(response.read())
    except urllib.error.HTTPError as e:
        print(f"Error: server responded with status {e.code}")
        exit(1)
    except urllib.error.URLError as e:
        print(f"Error: cannot reach server: {e.reason}")
        exit(1)
    # the response is encrypted with the same machine secret
    _print_json(decrypt_message(secret, response_body["message"]))


def exec():
    parser = argparse.ArgumentParser(
        description="Manage IP configurations with reg-my-ip.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "environment variables:\n"
            "  mongo_conn_str        MongoDB connection string (required for `db` commands)\n"
            "  ENCRYPT_TOKEN         encryption token for group/machine/app secrets at rest\n"
            "                        (required for group create and all version-2 group operations;\n"
            "                        generate with `reg-my-ip token`)\n"
            "  machine_secret        fallback machine secret for `update-ip-v2` when --secret\n"
            "                        is not passed (keeps the secret out of the command line)"
        ),
    )
    subparsers = parser.add_subparsers(dest="top_command", required=True, help="Sub-command help")

    # Database management commands live under `db`
    parser_db = subparsers.add_parser("db", help="Manage database records (groups, machines, applications)")
    db_subparsers = parser_db.add_subparsers(dest="command", required=True, help="Sub-command help")

    parser_group = db_subparsers.add_parser("groups", help="Manage groups")
    # Group commands
    parser_group = db_subparsers.add_parser("group", help="Manage group")
    parser_group.add_argument("name", help="Group name")
    group_subparsers = parser_group.add_subparsers(dest="action", required=True)
    
    g_create = group_subparsers.add_parser("create", help="Create a new group (version 2: secrets encrypted at rest, needs ENCRYPT_TOKEN)")
    # g_create.add_argument("--name", "-n", help="Group name")
    g_create.add_argument("--description", "-d", help="Group description", required=True)

    g_delete = group_subparsers.add_parser("delete", help="Delete a group")
    # g_delete.add_argument("--name", "-n", help="Group name")

    # g_list = group_subparsers.add_parser("list", help="List all groups")

    g_show = group_subparsers.add_parser("show", help="Show group details")
    # g_show.add_argument("--name", "-n", help="Group name")

    g_edit_desc = group_subparsers.add_parser("edit-desc", help="Update a group's description")
    g_edit_desc.add_argument("description", help="The new description")

    group_subparsers.add_parser("upgrade-from-v1", help="Upgrade a group to version 2 (encrypts group/machine/app secrets with ENCRYPT_TOKEN and stamps signed ip data on machines)")

    parser_machines = db_subparsers.add_parser("machines", help="Manage machines")
    parser_machines.add_argument("--group", "-g", help="Group name", required=True)
    # Machine commands
    parser_machine = db_subparsers.add_parser("machine", help="Manage machine")
    parser_machine.add_argument("--group", "-g", help="Group name", required=True)
    parser_machine.add_argument("name", help="Machine name")
    machine_subparsers = parser_machine.add_subparsers(dest="action", required=True)

    m_create = machine_subparsers.add_parser("create", help="Create a new machine in a group")
    m_create.add_argument("--description", "-d", help="Machine description", required=True)
    m_create.add_argument("--tags", nargs='*', help="Tags for the machine", default=[])

    m_delete = machine_subparsers.add_parser("delete", help="Delete a machine from a group")

    m_show = machine_subparsers.add_parser("show", help="Show machine details")

    m_edit_desc = machine_subparsers.add_parser("edit-desc", help="Update a machine's description")
    m_edit_desc.add_argument("description", help="The new description")


    m_update_ip = machine_subparsers.add_parser("update-ip", help="Update a machine's IP address")
    m_update_ip.add_argument("--ip", help="The new IP address", required=True)

    m_add_tags = machine_subparsers.add_parser("add-tags", help="Add one or more tags to a machine")
    m_add_tags.add_argument("--tags", nargs='+', help="Tags to add", required=True)

    m_remove_tags = machine_subparsers.add_parser("remove-tags", help="Remove one or more tags from a machine")
    m_remove_tags.add_argument("--tags", nargs='+', help="Tags to remove", required=True)

    m_refresh_secret = machine_subparsers.add_parser("refresh-secret", help="Refresh a machine's secret")

    # Applications commands
    parser_app = db_subparsers.add_parser("apps", help="Manage applications")
    parser_app.add_argument("--group", "-g", help="Group name", required=True)

    # Application commands
    parser_app = db_subparsers.add_parser("app", help="Manage application")
    parser_app.add_argument("--group", "-g", help="Group name", required=True)
    parser_app.add_argument("name", help="Application name")
    app_subparsers = parser_app.add_subparsers(dest="action", required=True)

    a_create = app_subparsers.add_parser("create", help="Create a new application in a group")
    a_create.add_argument("--description", "-d", help="Application description", required=True)

    a_delete = app_subparsers.add_parser("delete", help="Delete an application from a group")

    a_show = app_subparsers.add_parser("show", help="Show application details")

    a_show_ips = app_subparsers.add_parser("show-ips", help="Show IP list for an application")

    a_edit_desc = app_subparsers.add_parser("edit-desc", help="Update an application's description")
    a_edit_desc.add_argument("description", help="The new description")

    a_create = app_subparsers.add_parser("refresh-ips", help="Create a new application in a group")

    app_subparsers.add_parser("refresh-secret", help="Refresh an application's secret")

    a_link = app_subparsers.add_parser("link-to-machine", help="Create a link to machine")
    a_link.add_argument("--machine", "-m", help="Machine name to link to", required=True)

    # Token command
    subparsers.add_parser("token", help="Generate a new ENCRYPT_TOKEN for the server")

    # v2 ip registration commands (client side: no database access needed; the
    # machine secret comes from --secret or the `machine_secret` env variable)
    parser_uip = subparsers.add_parser("update-ip-v2", help="Register a machine ip through the v2 API")
    uip_subparsers = parser_uip.add_subparsers(dest="action", required=True)

    u_send = uip_subparsers.add_parser("send", help="Send the register-ip command to a reg-my-ip server")
    u_send.add_argument("host", help="Server base url, e.g. https://reg.example.com")
    u_send.add_argument("ip", help="The ip address to register")
    u_send.add_argument("--group", "-g", help="Group name", required=True)
    u_send.add_argument("--machine", "-m", help="Machine name", required=True)
    u_send.add_argument("--secret", "-s", help="Machine secret (falls back to the machine_secret environment variable; prefer the env variable on shared hosts, command lines leak into shell history)")

    u_payload = uip_subparsers.add_parser("payload", help="Generate the signed request payload (expires after the 30s message TTL)")
    u_payload.add_argument("ip", help="The ip address to register")
    u_payload.add_argument("--group", "-g", help="Group name", required=True)
    u_payload.add_argument("--machine", "-m", help="Machine name", required=True)
    u_payload.add_argument("--secret", "-s", help="Machine secret (falls back to the machine_secret environment variable; prefer the env variable on shared hosts, command lines leak into shell history)")
    u_payload.add_argument("--curl", action="store_true", help="Wrap the payload in a curl calling template")
    u_payload.add_argument("--host", default="{host}", help="Server base url used in the curl template (defaults to a {host} placeholder)")

    args = parser.parse_args()

    if args.top_command == "token":
        # 32 random bytes, url-safe base64 encoded; no database access needed
        print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
        return

    if args.top_command == "update-ip-v2":
        _update_ip_v2(args)
        return

    reg = RegMyIP.from_connection_str(os.getenv("mongo_conn_str"), "reg-my-ip", os.getenv("ENCRYPT_TOKEN"))

    try:
        if args.command == "groups":
            _print_json(reg.list_groups())
        elif args.command == "group":
            if args.action == "create":
                group = reg.reg_group(args.name, args.description)
                _print_json(group.view())
            elif args.action == "delete":
                reg.delete_group(args.name)
                print(f"Group '{args.name}' deleted.")
            elif args.action == "show":
                _print_json(reg.group(args.name).view())
            elif args.action == "edit-desc":
                group = reg.group(args.name).edit_description(args.description)
                _print_json(group.view())
            elif args.action == "upgrade-from-v1":
                group = reg.group(args.name).upgrade_from_v1()
                _print_json(group.view())
        
        elif args.command == "machines":
                group = reg.group(args.group)
                machines = [m.view()['name'] for m in group.machines()]
                _print_json(machines)
        elif args.command == "machine":
            group = reg.group(args.group)
            if args.action == "create":
                machine = group.add_machine(args.name, args.description, args.tags)
                _print_json(machine.view())
            elif args.action == "delete":
                group.remove_machine(args.name)
                print(f"Machine '{args.name}' from group '{args.group}' deleted.")
            elif args.action == "show":
                _print_json(group.machine(args.name).view())
            elif args.action == "edit-desc":
                machine = group.machine(args.name).edit_description(args.description)
                _print_json(machine.view())
            elif args.action == "update-ip":
                machine = group.machine(args.name).edit_machine_ip(args.ip)
                _print_json(machine.view())
            elif args.action == "add-tags":
                machine = group.machine(args.name).edit_machine_tags(to_be_added=args.tags, to_be_removed=[])
                _print_json(machine.view())
            elif args.action == "remove-tags":
                machine = group.machine(args.name).edit_machine_tags(to_be_added=[], to_be_removed=args.tags)
                _print_json(machine.view())
            elif args.action == "refresh-secret":
                machine = group.machine(args.name).refresh_secret()
                _print_json(machine.view())
        elif args.command == "apps":
            group = reg.group(args.group)
            _print_json(group.apps())
        elif args.command == "app":
            group = reg.group(args.group)
            if args.action == "create":
                app = group.add_app(args.name, args.description)
                _print_json(app.view())
            elif args.action == "delete":
                group.remove_app(args.name)
                print(f"Application '{args.name}' from group '{args.group}' deleted.")
            elif args.action == "show":
                _print_json(group.app(args.name).view())
            elif args.action == "show-ips":
                _print_json(group.app(args.name).ips().view())
            elif args.action == "edit-desc":
                app = group.app(args.name).edit_description(args.description)
                _print_json(app.view())
            elif args.action == "refresh-ips":
                _print_json(group.app(args.name).update_app_ips().view())
            elif args.action == "refresh-secret":
                app = group.app(args.name).refresh_secret()
                _print_json(app.view())
            elif args.action == "link-to-machine":
                _print_json(group.machine(args.machine).edit_machine_tags(to_be_added=[f"used-by: {args.name}"], to_be_removed=[]).view())

    except Exception as e:
        print(f"Error: {e}")
        exit(1)
    finally:
        reg.get_client().close()