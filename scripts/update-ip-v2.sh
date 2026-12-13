#!/usr/bin/env bash
# update-ip-v2.sh — register a machine ip against a reg-my-ip server through
# the v2 encrypted command API, using nothing but bash, curl and openssl
# (no python needed on the machine).
#
# It builds the same signed payload as `reg-my-ip update-ip-v2` /
# reg_my_ip_core.message_tools: the JSON
#   {"data": {"command": "register-ip", "target": {...}, "args": {"ip": ...}},
#    "sent_at": "<utc now>", "nonce": "<random>"}
# is encrypted and signed with the machine secret as a Fernet token
# (AES-128-CBC + HMAC-SHA256, key = sha256(secret)), POSTed to
# /api/v2/command, and the encrypted response is verified, decrypted and
# printed. The machine secret never travels over the network.
# The message timestamp is taken from the SERVER clock (Date response header)
# when available, so local clock drift cannot expire the 30s message TTL.
#
# usage:
#   update-ip-v2.sh <host> <group> <machine> <ip|my-ip> [secret]
#
#   <ip|my-ip>  the ip address to register, or the literal `my-ip` to first
#               ask the server what the caller's ip looks like (two-step flow)
#   [secret]    machine secret; falls back to the machine_secret environment
#               variable (preferred: keeps the secret out of shell history)
#
# examples:
#   machine_secret=XXXX update-ip-v2.sh https://reg.example.com my-group web01 my-ip
#   update-ip-v2.sh https://reg.example.com my-group web01 1.2.3.4 XXXX
#
# requires: bash, curl, openssl, xxd
set -euo pipefail

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ] || [ $# -lt 4 ]; then
    sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
fi

for tool in curl openssl xxd; do
    command -v "$tool" >/dev/null || { echo "Error: required tool [$tool] not found" >&2; exit 1; }
done

HOST=${1%/}
GROUP=$2
MACHINE=$3
IP=$4
SECRET=${5:-${machine_secret:-}}
[ -n "$SECRET" ] || { echo "Error: no machine secret, pass it as the 5th argument or set the [machine_secret] environment variable" >&2; exit 1; }

# -- two-step flow: discover the caller's ip as seen by the server -----------
if [ "$IP" = "my-ip" ]; then
    IP=$(curl -fsS "$HOST/api/v2/my-ip" | sed -n 's/.*"ip"[: ]*"\([^"]*\)".*/\1/p')
    [ -n "$IP" ] || { echo "Error: could not discover the ip from $HOST/api/v2/my-ip" >&2; exit 1; }
    echo "[info] discovered ip: $IP" >&2
fi

# -- fernet keys: sha256(secret), first half signs, second half encrypts -----
KEY_HEX=$(printf '%s' "$SECRET" | openssl dgst -sha256 -binary | xxd -p -c 64)
SIGN_KEY=${KEY_HEX:0:32}
ENC_KEY=${KEY_HEX:32:32}

# -- time source: prefer the SERVER clock (Date response header) so that local
#    clock drift cannot expire the 30s message TTL ----------------------------
LOCAL_EPOCH=$(date +%s)
SERVER_DATE=$(curl -fsSI "$HOST/api/v2/my-ip" 2>/dev/null | tr -d '\r' | sed -n 's/^[Dd]ate: //p' | head -n 1 || true)
EPOCH=""
if [ -n "$SERVER_DATE" ]; then
    EPOCH=$(date -d "$SERVER_DATE" +%s 2>/dev/null || true)   # GNU date; falls back below on BSD
fi
SKEW="unknown"
if [ -n "$EPOCH" ]; then
    SKEW=$((LOCAL_EPOCH - EPOCH))
    if [ "${SKEW#-}" -gt 20 ]; then
        echo "[warn] local clock is ${SKEW}s ahead of the server clock, using server time" >&2
    fi
else
    EPOCH=$LOCAL_EPOCH
    echo "[warn] could not read the server clock, using local time (needs NTP sync within 30s of the server)" >&2
fi
SENT_AT=$(date -u -d "@$EPOCH" +%Y-%m-%dT%H:%M:%S+00:00 2>/dev/null || date -u -r "$EPOCH" +%Y-%m-%dT%H:%M:%S+00:00)

fernet_encrypt() {  # stdin: plaintext -> stdout: fernet token
    local ts iv ct signed mac
    ts=$(printf '%016x' "$EPOCH")
    iv=$(openssl rand -hex 16)
    ct=$(openssl enc -aes-128-cbc -K "$ENC_KEY" -iv "$iv" | xxd -p | tr -d '\n')
    signed="80${ts}${iv}${ct}"
    mac=$(printf '%s' "$signed" | xxd -r -p | openssl dgst -sha256 -mac HMAC -macopt "hexkey:$SIGN_KEY" -binary | xxd -p -c 64)
    printf '%s' "${signed}${mac}" | xxd -r -p | openssl base64 -A | tr '+/' '-_'
}

fernet_decrypt() {  # stdin: fernet token -> stdout: plaintext (verifies the signature)
    local hex n body mac expect iv ct
    hex=$(tr '_-' '/+' | openssl base64 -d -A | xxd -p | tr -d '\n')
    n=${#hex}
    body=${hex:0:n-64}
    mac=${hex:n-64:64}
    expect=$(printf '%s' "$body" | xxd -r -p | openssl dgst -sha256 -mac HMAC -macopt "hexkey:$SIGN_KEY" -binary | xxd -p -c 64)
    [ "$mac" = "$expect" ] || { echo "Error: response signature invalid" >&2; return 1; }
    iv=${hex:18:32}
    ct=${hex:50:$((n - 50 - 64))}
    printf '%s' "$ct" | xxd -r -p | openssl enc -d -aes-128-cbc -K "$ENC_KEY" -iv "$iv"
}

# -- build the signed command payload and send it -----------------------------
TARGET=$(printf '{"group": "%s", "kind": "machine", "name": "%s"}' "$GROUP" "$MACHINE")
PAYLOAD=$(printf '{"data": {"command": "register-ip", "target": %s, "args": {"ip": "%s"}}, "sent_at": "%s", "nonce": "%s"}' \
    "$TARGET" "$IP" "$SENT_AT" "$(openssl rand -hex 16)")
MESSAGE=$(printf '%s' "$PAYLOAD" | fernet_encrypt)

RESPONSE=$(curl -sS -w '\n%{http_code}' -X POST -H 'Content-Type: application/json' \
    -d "{\"target\": $TARGET, \"message\": \"$MESSAGE\"}" "$HOST/api/v2/command")
STATUS=${RESPONSE##*$'\n'}
BODY=${RESPONSE%$'\n'*}
if [ "$STATUS" != "200" ]; then
    echo "Error: server responded with status $STATUS" >&2
    if [ "$STATUS" = "401" ]; then
        cat >&2 <<HINTS
hints:
  - the secret must be the machine's PLAINTEXT secret, as printed by:
      reg-my-ip db machine -g $GROUP $MACHINE show
    (never the encrypted gAAAA... value stored in the database)
  - group and machine names are case sensitive and must match the registry exactly
  - messages expire after 30s; measured clock skew against the server: ${SKEW}s
HINTS
    fi
    exit 1
fi

# -- the response is encrypted with the same machine secret -------------------
printf '%s' "$BODY" | sed -n 's/.*"message"[: ]*"\([^"]*\)".*/\1/p' | fernet_decrypt
echo
