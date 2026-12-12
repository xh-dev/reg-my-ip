import base64
import datetime as dt
import hashlib
import json
import secrets

from cryptography.fernet import Fernet, InvalidToken

# Maximum age of a v2 message; older messages are rejected (playback attack resistance)
MESSAGE_TTL_SECONDS = 30


class InvalidMessage(Exception):
    pass


class MessageExpired(InvalidMessage):
    pass


def derive_key(secret: str) -> bytes:
    """Derive a Fernet key from a resource secret (never sent over the network)."""
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())


def encrypt_message(secret: str, data: dict, sent_at: dt.datetime = None) -> str:
    """Encrypt and sign a v2 message with the resource secret.

    The payload is JSON (before encryption):
      {"data": {...endpoint specific fields...},
       "sent_at": "<ISO-8601 send time>",
       "nonce": "<random single-use value>"}

    The nonce is reserved for one-time message enforcement: servers may record
    seen nonces for the TTL window and reject duplicates, without any change to
    the wire format.
    """
    if sent_at is None:
        sent_at = dt.datetime.now(dt.timezone.utc)
    payload = {"data": data, "sent_at": sent_at.isoformat(), "nonce": secrets.token_hex(16)}
    return Fernet(derive_key(secret)).encrypt(json.dumps(payload).encode("utf-8")).decode("utf-8")


def decrypt_message(secret: str, message: str, ttl_seconds: int = MESSAGE_TTL_SECONDS) -> dict:
    """Decrypt a v2 message, verify its signature and reject messages older than ttl_seconds.

    Returns the `data` field of the payload.
    Raises InvalidMessage (bad signature/malformed) or MessageExpired (sent_at too old).
    """
    try:
        # Fernet verifies the HMAC signature and its own encrypt-time timestamp
        raw = Fernet(derive_key(secret)).decrypt(message.encode("utf-8"), ttl=ttl_seconds)
    except InvalidToken:
        raise InvalidMessage("Message signature invalid or message expired")

    try:
        payload = json.loads(raw)
        data = payload["data"]
        sent_at = dt.datetime.fromisoformat(payload["sent_at"])
    except Exception:
        raise InvalidMessage("Message payload malformed")
    if sent_at.tzinfo is None:
        raise InvalidMessage("Message sent_at must be timezone aware")

    # abs() also rejects messages claiming to be sent in the future (clock tampering)
    if abs((dt.datetime.now(dt.timezone.utc) - sent_at).total_seconds()) > ttl_seconds:
        raise MessageExpired(f"Message older than {ttl_seconds} seconds")
    return data


def encrypt_command(secret: str, command: str, target: dict, args: dict = None, sent_at: dt.datetime = None) -> str:
    """Build a v2 command message: the command name, target and args are all part
    of the encrypted+signed payload, so the command content cannot be modified.

    target: {"group": "<group>", "kind": "machine"|"app", "name": "<name>"}
    """
    return encrypt_message(secret, {"command": command, "target": target, "args": args or {}}, sent_at=sent_at)
