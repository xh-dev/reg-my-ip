import hmac
import hashlib

from cryptography.fernet import Fernet, InvalidToken


def encrypt_secret(encrypt_token: str, secret: str) -> str:
    """Encrypt a resource secret for storage at rest with the server encrypt token."""
    return Fernet(encrypt_token).encrypt(secret.encode("utf-8")).decode("utf-8")


def decrypt_secret(encrypt_token: str, secret: str) -> str:
    """Decrypt a resource secret read from storage."""
    try:
        return Fernet(encrypt_token).decrypt(secret.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        raise Exception("Fail to decrypt secret: wrong encrypt token or corrupted data")


def sign_machine_ip(secret: str, group: str, name: str, ip: str, last_update: str, seq: int) -> str:
    """Sign the stored machine ip data with the machine secret.

    The group, machine name, ip address, last update date and update sequence
    number are joined and HMAC-SHA256 signed, so tampering with the stored ip
    data is detectable and every update is bound to a monotonic sequence.
    """
    payload = "|".join([group, name, ip, last_update, str(seq)])
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_machine_ip_signature(secret: str, group: str, name: str, ip: str, last_update: str, seq: int, signature: str) -> bool:
    """Verify the integrity signature of stored machine ip data (constant time)."""
    return hmac.compare_digest(sign_machine_ip(secret, group, name, ip, last_update, seq), signature)
