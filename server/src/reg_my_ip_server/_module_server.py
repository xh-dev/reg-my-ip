import datetime as dt
import hmac
import json
import logging
import uvicorn
from bson.objectid import ObjectId
from fastapi import FastAPI, Response, status, Request
from pydantic import BaseModel
import os
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from reg_my_ip_core import RegMyIP, Machine, ip_data_status
from reg_my_ip_core.message_tools import decrypt_message, encrypt_message, InvalidMessage, MESSAGE_TTL_SECONDS

logger = logging.getLogger("reg_my_ip_server")

# Encryption token used to encrypt and decrypt the database data (machine/app
# secrets of version-2 groups). Generate one with: reg-my-ip token
ENCRYPT_TOKEN = os.getenv("ENCRYPT_TOKEN")

app = FastAPI()
reg = RegMyIP.from_connection_str(os.getenv("mongo_conn_str"), os.getenv("db_name"), ENCRYPT_TOKEN)

# Add middleware to handle proxy headers and get the correct client IP.
# TRUSTED_HOSTS should be a comma-separated string of trusted proxy IPs.
# The default only trusts a local proxy; deployments behind a trusted edge
# proxy (e.g. Railway) must set TRUSTED_HOSTS explicitly, otherwise clients
# could spoof their IP via X-Forwarded-For.
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=os.getenv("TRUSTED_HOSTS", "127.0.0.1"))

# A machine ip older than this is flagged stale when served. A DB-level replay
# of an old record cannot forge the signed last_update forward, so a rolled-back
# ip surfaces as stale at most this many seconds after the fact.
MACHINE_IP_MAX_AGE_SECONDS = int(os.getenv("MACHINE_IP_MAX_AGE_SECONDS", "86400"))


def _is_stale(last_update):
    """None = freshness unknown (machine not migrated to signed ip data yet)."""
    if last_update is None:
        return None
    try:
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last_update)
    except ValueError:
        return None
    return age.total_seconds() > MACHINE_IP_MAX_AGE_SECONDS


def _machine_ip_meta(group, machine_id):
    """Integrity status and last_update of the machine backing an ip-list entry."""
    try:
        view = Machine(group, ObjectId(machine_id)).view()
    except Exception:
        return 'missing', None
    return ip_data_status(view), view.get('last_update')


def _token_matches(secret: str, token: str) -> bool:
    """Constant-time token comparison (avoids timing side channel)."""
    return hmac.compare_digest(secret.encode("utf-8"), token.encode("utf-8"))


# v1 API. The un-prefixed /api/... paths are kept as legacy aliases of /api/v1/...
# (same handler registered on both routes). The v2 API is defined further below.
@app.get("/api/v1/group/{group_name}/machine/{machine_name}/token/{token}/ip/{ip}")
@app.get("/api/group/{group_name}/machine/{machine_name}/token/{token}/ip/{ip}")
def register_machine_ip(group_name: str, machine_name: str, token: str, ip: str, response: Response):
    if reg.group_exists(group_name) == False:
        logger.warning("not found group")
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    else:
        group = reg.group(group_name)
        if group.machine_exists(machine_name) == False:
            logger.warning("not found machine")
            return Response(status_code=status.HTTP_400_BAD_REQUEST)
        else:
            machine = group.machine(machine_name)
            # Verify the token before mutating anything
            if not _token_matches(machine.view()['secret'], token):
                logger.warning("invalid token")
                return Response(status_code=status.HTTP_400_BAD_REQUEST)
            try:
                view = machine.edit_machine_ip(ip).view()
            except Exception:
                logger.warning("invalid ip")
                return Response(status_code=status.HTTP_400_BAD_REQUEST)
            return {"machine": view['name'], "group": view['group'], "ip": view['ip']}

@app.get("/api/v1/group/{group_name}/machine/{machine_name}/token/{token}/my-ip")
@app.get("/api/group/{group_name}/machine/{machine_name}/token/{token}/my-ip")
def register_machine_ip_with_request_ip(group_name: str, machine_name: str, token: str, request: Request):
    client_ip = request.client.host
    return register_machine_ip(group_name, machine_name, token, client_ip, response=Response())

@app.get("/api/v1/my-ip")
@app.get("/api/my-ip")
def get_my_ip(request: Request):
    client_ip = request.client.host
    return {"ip": client_ip}

@app.get("/api/v1/group/{group_name}/app/{app_name}/token/{token}")
@app.get("/api/group/{group_name}/app/{app_name}/token/{token}")
def get_app_info(group_name: str, app_name: str, token: str, request: Request):
    if reg.group_exists(group_name) == False:
        logger.warning("not found group")
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    else:
        group = reg.group(group_name)
        if group.app_exists(app_name) == False:
            logger.warning("not found app")
            return Response(status_code=status.HTTP_400_BAD_REQUEST)
        else:
            app =group.app(app_name)
            view = app.view()
            if not _token_matches(view['secret'], token):
                logger.warning("invalid token")
                return Response(status_code=status.HTTP_400_BAD_REQUEST)
            else:
                ip_list_view = app.ips().view()
                etag = ip_list_view['etag']

                # Check against client's ETag
                if request.headers.get("if-none-match") == f'"{etag}"':
                    return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": f'"{etag}"'})

                ips = ip_list_view['ips']
                data = []
                for key in ips:
                    # freshness and integrity are evaluated against the machine
                    # document at serve time, not the ip-list snapshot
                    machine_status, machine_last_update = _machine_ip_meta(group, key)
                    if machine_status == 'invalid':
                        logger.warning("machine %r ip data signature invalid, dropped from app %r response (possible tampering)", ips[key]['name'], app_name)
                        continue
                    data.append({
                        "name": ips[key]['name'],
                        "ip": ips[key]['ip'],
                        "last_update": machine_last_update,
                        "stale": _is_stale(machine_last_update),
                    })
                response_data = {"data": data, "last_update": ip_list_view['last_update'], "etag": f'{etag}'}
                # Use Response to set headers
                return Response(content=json.dumps(response_data), media_type="application/json", headers={"ETag": f'"{etag}"'})


# ---------------------------------------------------------------------------
# v2 API
#
# Upgrade of the v1 RESTful interface: the resource secret is NEVER sent over
# the network. All commands are wrapped into a single endpoint:
#
#   POST /api/v2/command
#   request body:
#     {"target": {"group": "<group>", "kind": "machine"|"app", "name": "<name>"},
#      "message": "<payload encrypted+signed with the secret of the target>"}
#
# The plaintext `target` is used ONLY to look up the decryption secret. The
# whole command content lives inside the encrypted+signed payload, so nothing
# actionable can be modified in transit:
#
#   payload (JSON, before encryption):
#     {"data": {"command": "<command>",
#               "target": {"group": ..., "kind": ..., "name": ...},
#               "args": {...command specific fields...}},
#      "sent_at": "<ISO-8601 send time>"}
#
# The signed inner `target` must match the plaintext routing target, and the
# command must be valid for the target kind. Playback attack resistance:
# `sent_at` is part of the signed payload and messages older than
# MESSAGE_TTL_SECONDS (30s) are rejected.
#
# All validation failures (unknown target, bad signature, expired message,
# unknown command) answer a uniform 401 with an empty body, so responses do
# not reveal whether a group/machine/app exists (enumeration resistance).
#
# Successful command responses are encrypted and signed with the same resource
# secret: {"message": "<payload>"}; clients open them with
# reg_my_ip_core.message_tools.decrypt_message(secret, message).
#
# Works for version-1 and version-2 groups alike: the secret resolvers read
# through the core layer, which checks the group conf version and decrypts
# the stored secret for v2 groups (v1 secrets are stored in plaintext).
#
# v1 -> v2 command mapping:
#   GET /api/v1/my-ip                                   -> GET /api/v2/my-ip (public helper, see below)
#   GET .../machine/{m}/token/{t}/ip/{ip}               -> command "register-ip" (kind=machine), args: {"ip": "<ip>"}
#   GET .../machine/{m}/token/{t}/my-ip                 -> two-step: GET /api/v2/my-ip, then command "register-ip"
#                                                          (the acted-on IP is always signed by the client)
#   GET .../app/{a}/token/{t}                           -> command "list-ips" (kind=app), args: {} (optional {"etag": "<etag>"})
# ---------------------------------------------------------------------------

class CommandTarget(BaseModel):
    """Plaintext routing target, used only to look up the decryption secret."""
    group: str
    kind: str  # "machine" | "app"
    name: str


class CommandRequest(BaseModel):
    """v2 request body: routing target + encrypted/signed command payload."""
    target: CommandTarget
    message: str


def _machine_secret(group_name: str, machine_name: str):
    """Resolve the secret of a machine, or None if group/machine not exists."""
    if reg.group_exists(group_name) == False:
        return None
    group = reg.group(group_name)
    if group.machine_exists(machine_name) == False:
        return None
    return group.machine(machine_name).view()['secret']


def _app_secret(group_name: str, app_name: str):
    """Resolve the secret of an application, or None if group/app not exists."""
    if reg.group_exists(group_name) == False:
        return None
    group = reg.group(group_name)
    if group.app_exists(app_name) == False:
        return None
    return group.app(app_name).view()['secret']


_SECRET_RESOLVERS = {
    "machine": _machine_secret,
    "app": _app_secret,
}


def _encrypted_response(secret: str, data: dict):
    """Encrypt and sign a command response with the resource secret."""
    return {"message": encrypt_message(secret, data)}


def _cmd_machine_register_ip(target: CommandTarget, args: dict, request: Request, secret: str):
    ip = args.get("ip")
    if not isinstance(ip, str) or ip == "":
        logger.warning("register-ip for machine %r without a valid 'ip' argument", target.name)
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    try:
        view = reg.group(target.group).machine(target.name).edit_machine_ip(ip).view()
    except Exception as e:
        logger.warning("register-ip failed for machine %r: %s", target.name, e)
        return Response(status_code=status.HTTP_400_BAD_REQUEST)
    return _encrypted_response(secret, {
        "group": view['group'],
        "machine": view['name'],
        "ip": view['ip'],
        "last_update": view['last_update'],
    })


def _cmd_app_list_ips(target: CommandTarget, args: dict, request: Request, secret: str):
    group = reg.group(target.group)
    ip_list_view = group.app(target.name).ips().view()
    etag = ip_list_view['etag']

    # client already holds the current list (etag travels inside the signed args)
    if args.get("etag") == etag:
        return _encrypted_response(secret, {"etag": etag, "not_modified": True})

    ips = ip_list_view['ips']
    data = []
    for key in ips:
        # freshness and integrity are evaluated against the machine document
        # at serve time, not the ip-list snapshot
        machine_status, machine_last_update = _machine_ip_meta(group, key)
        if machine_status == 'invalid':
            logger.warning("machine %r ip data signature invalid, dropped from app %r response (possible tampering)", ips[key]['name'], target.name)
            continue
        data.append({
            "name": ips[key]['name'],
            "ip": ips[key]['ip'],
            "last_update": machine_last_update,
            "stale": _is_stale(machine_last_update),
        })
    return _encrypted_response(secret, {
        "data": data,
        "last_update": ip_list_view['last_update'],
        "etag": etag,
        "not_modified": False,
    })


_COMMANDS = {
    ("machine", "register-ip"): _cmd_machine_register_ip,
    ("app", "list-ips"): _cmd_app_list_ips,
}

# Secret used to decrypt messages for unknown targets, so the not-found path
# takes a comparable amount of work to the normal path (timing uniformity)
_DECOY_SECRET = "DECOYSECRETDECOYSECRETDECOYSECRE"


def _reject(reason: str, *reason_args) -> Response:
    """Uniform rejection: log the real reason server-side, reveal nothing to the client."""
    logger.warning(reason, *reason_args)
    return Response(status_code=status.HTTP_401_UNAUTHORIZED)


def _open_v2_command(body: CommandRequest):
    """Centralized v2 command validation.

    1. resolves the secret of the plaintext routing target
    2. decrypts the message, verifies its signature and rejects messages older
       than MESSAGE_TTL_SECONDS (playback attack resistance)
    3. verifies the signed inner target matches the plaintext routing target,
       so the routing part cannot be swapped either
    4. verifies the command is valid for the target kind
    Returns (command, args, secret, None) on success,
    (None, None, None, uniform 401) on failure.
    """
    resolver = _SECRET_RESOLVERS.get(body.target.kind)
    secret = resolver(body.target.group, body.target.name) if resolver else None

    try:
        data = decrypt_message(secret or _DECOY_SECRET, body.message, ttl_seconds=MESSAGE_TTL_SECONDS)
    except InvalidMessage as e:
        return None, None, None, _reject("invalid message: %s", e)
    if secret is None:
        # decoy decryption succeeding is practically impossible; reject regardless
        return None, None, None, _reject("target not found: %r", body.target)

    signed_target = data.get("target")
    plain_target = {"group": body.target.group, "kind": body.target.kind, "name": body.target.name}
    if signed_target != plain_target:
        return None, None, None, _reject("signed target does not match routing target")

    command = data.get("command")
    if (body.target.kind, command) not in _COMMANDS:
        return None, None, None, _reject("unknown command %r for kind %r", command, body.target.kind)

    return command, data.get("args") or {}, secret, None


@app.get("/api/v2/my-ip")
def v2_get_my_ip(request: Request):
    """Public helper: step 1 of registering the caller's own IP. The client asks
    for its IP as seen by the server, then sends it in a signed `register-ip`
    command so the acted-on value is always signed."""
    return {"ip": request.client.host}


@app.post("/api/v2/command")
def v2_command(body: CommandRequest, request: Request):
    command, args, secret, err = _open_v2_command(body)
    if err is not None:
        return err
    return _COMMANDS[(body.target.kind, command)](body.target, args, request, secret)


def launch():
    uvicorn.run(app, host="0.0.0.0", port=8000)