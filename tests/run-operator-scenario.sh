#!/usr/bin/env bash
# Operator scenario test runner (see tests/README.md).
#
# Starts a TEMPORARY MongoDB container (single-node replica set) and a
# throwaway virtualenv, runs tests/operator_scenario_test.py against them,
# then stops and removes the container and the virtualenv — also on failure.
#
# Environment overrides:
#   DOCKER_CMD   docker command to use (default: docker; e.g. "sudo docker")
#   MONGO_PORT   host port for the temporary mongodb (default: 27117)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DOCKER_CMD=${DOCKER_CMD:-docker}
MONGO_PORT=${MONGO_PORT:-27117}
CONTAINER="reg-my-ip-test-mongo-$$"
WORK_DIR="$(mktemp -d)"
VENV="$WORK_DIR/venv"

cleanup() {
    echo "[cleanup] stopping and removing the temporary mongodb container"
    $DOCKER_CMD stop "$CONTAINER" >/dev/null 2>&1 || true
    $DOCKER_CMD rm "$CONTAINER" >/dev/null 2>&1 || true
    rm -rf "$WORK_DIR"
}
trap cleanup EXIT

echo "[setup] starting temporary mongodb container [$CONTAINER] on port $MONGO_PORT"
$DOCKER_CMD run -d --rm --name "$CONTAINER" -p "$MONGO_PORT:27017" mongo:7 --replSet rs0 --bind_ip_all >/dev/null

echo "[setup] creating python environment"
python3 -m venv "$VENV"
"$VENV/bin/pip" -q install "pymongo>=3.12" "pyotp>=2.3.0" cryptography fastapi "uvicorn[standard]" j-vault-http-client-xethhung12

export mongo_conn_str="mongodb://localhost:$MONGO_PORT/?replicaSet=rs0&directConnection=true"

echo "[setup] initiating the replica set"
# the init step connects WITHOUT replicaSet in the URI: server selection for a
# named replica set cannot succeed before the set is initiated
MONGO_INIT_URL="mongodb://localhost:$MONGO_PORT/?directConnection=true" "$VENV/bin/python" - <<'EOF'
import os, time
from pymongo import MongoClient
client = MongoClient(os.environ["MONGO_INIT_URL"], serverSelectionTimeoutMS=2000)
deadline = time.time() + 120
while True:
    try:
        client.admin.command("replSetInitiate", {"_id": "rs0", "members": [{"_id": 0, "host": "localhost:27017"}]})
        break
    except Exception as e:
        if "already initialized" in str(e):
            break
        if time.time() > deadline:
            raise SystemExit(f"replSetInitiate failed: {e}")
        time.sleep(1)
while True:
    try:
        if client.admin.command("replSetGetStatus")["myState"] == 1:
            print("replica set PRIMARY ready")
            break
    except Exception:
        pass
    if time.time() > deadline:
        raise SystemExit("replica set did not become ready")
    time.sleep(1)
EOF

echo "[test] running the operator scenario"
"$VENV/bin/python" "$SCRIPT_DIR/operator_scenario_test.py"
