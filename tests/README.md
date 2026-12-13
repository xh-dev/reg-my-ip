# Operator scenario test

End-to-end test of the whole reg-my-ip flow from the point of view of an
**operator managing a range of distributed machines**, covering the
coexistence of version-1 (legacy) and version-2 (encrypted) groups on the
same server.

## The story

The operator runs a reg-my-ip deployment that predates group versioning.
The database contains two groups, both created by the old system (no
`version` field, plaintext secrets, no signed ip data):

| Group | Machines | Apps | Plan |
|---|---|---|---|
| `grp-legacy` | `m-legacy-1` | `app-legacy` | stays version 1 — an existing application consumes it through the v1 API and must not notice anything |
| `grp-upgrade` | `m-up-1` | `app-up` | upgraded to version 2 (secrets encrypted at rest) |

The new version of reg-my-ip (cli + server) is deployed on top of that
database.

## What each step verifies

| Step | Aspect | Expectation |
|---|---|---|
| 1 | **App running, legacy group, v1 API** | machine ip update through the legacy un-prefixed URL and `/api/v1/...` keeps working with the same token; the app's ip-list view (incl. ETag/304) keeps working; the backend transparently stamps the signed ip data on the first update — invisible to the client |
| 2 | **Migration script** | `scripts/migrate_add_machine_ip_signature.py` stamps signed ip data on machines that never updated; idempotent |
| 3 | **Upgrade to v2** | `reg-my-ip db group grp-upgrade upgrade-from-v1` flips the version, encrypts group/machine/app secrets at rest, stamps signed ip data — and the secret *values* are unchanged, so nothing has to be redistributed to machines/apps |
| 4 | **Machine ip update, both groups × both APIs** | v1 group via the v2 command API; v2 group via the v1 token API (old clients keep working after the upgrade); v2 group via `reg-my-ip update-ip-v2 send` against the live server |
| 5 | **Group ip list view, v2 API** | `list-ips` returns the encrypted list with per-machine freshness; echoing the etag inside the signed args returns `not_modified` |
| 6 | **Adding a new machine and app** | CLI `db machine/app create` on the v1 group → plaintext secret at rest (group stays consistent), signed ip data from birth, usable on both APIs; on the v2 group → secret encrypted at rest, `show` still prints the distributable plaintext secret, usable on both APIs |
| 7 | **Integrity** | a DB-tampered machine ip is dropped from both the v1 response and the v2 `list-ips`; the machine's next heartbeat heals the record |

Step 6 is the answer to "how do cli and server work together when adding a
machine/app": **creation is always an operator CLI action** (the server has
no creation endpoint) — the CLI writes the record (encrypting per the group
version), the operator reads the secret once via `db machine ... show` /
`db app ... show` and installs it on the machine/app, and from then on the
server serves it on both API generations with no further coordination.

## Running

Requirements: `docker` (or set `DOCKER_CMD`, e.g. `sudo docker`), `python3`,
network access for `pip`.

```shell
./tests/run-operator-scenario.sh
```

The script:
1. starts a **temporary MongoDB container** (single-node replica set,
   published on `MONGO_PORT`, default 27117) — nothing touches your real DB
2. creates a throwaway virtualenv with the project dependencies
3. runs `operator_scenario_test.py`, which boots a **live uvicorn server**
   on a free port and drives it over real HTTP
4. **stops and removes the container** and the virtualenv afterwards, also
   on failure (trap on EXIT)

Overridable environment variables: `DOCKER_CMD` (default `docker`),
`MONGO_PORT` (default `27117`).
