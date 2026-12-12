# reg-my-ip

A small suite of Python projects for tracking machines with dynamic IP addresses.

Machines periodically report their current IP to a central HTTP server. Applications can then query an always-up-to-date list of the IPs of the machines they depend on (e.g. for firewall rules, backup targets, reverse proxies, etc.). All state is persisted in MongoDB.

## Concepts

- **Group** – a namespace that owns machines and applications. Each group has a description, a generated secret and a schema `version` (currently only version 1 is supported).
- **Machine** – a host inside a group. It has a description, tags, a secret (token used when registering its IP) and its last known IP.
- **Application** – a consumer inside a group. It has a secret (token used when querying) and an associated **IP list**.
- **IP list** – the set of IPs of all machines tagged `used-by: <app-name>` for a given application. It carries an `etag` and `last_update` timestamp so clients can poll cheaply (HTTP `304 Not Modified`).

Linking is done through machine tags: tagging a machine with `used-by: my-app` adds that machine's IP to `my-app`'s IP list, and the list is automatically refreshed whenever the machine's IP or tags change.

## Repository structure

This repository is a single project composed of three Python sub-projects:

```
reg-my-ip/
├── core/                       # reg-my-ip-core — shared domain library
│   └── src/reg_my_ip_core/
│       ├── _core/reg_my_ip.py  # RegMyIP, Group, Machine, Application, IPList (MongoDB-backed)
│       ├── tx_tools/           # @do_tx decorator — MongoDB transaction handling
│       ├── totp_tools/         # secret generation / TOTP helpers (pyotp)
│       └── digest_tools/       # md5 digest helpers (used for ETags)
├── cli/                        # reg_my_ip_cli — management command-line tool
│   └── src/reg_my_ip_cli/
│       └── _module_reg_my_ip.py  # argparse CLI (`reg-my-ip` entry point)
└── server/                     # reg_my_ip_server — FastAPI registration/query server
    ├── src/reg_my_ip_server/
    │   └── _module_server.py   # HTTP API (`reg-my-ip-server` entry point)
    └── Dockerfile              # container image for the server
```

Dependency relationship:

```
cli ──┐
      ├──▶ core ──▶ MongoDB
server┘
```

| Project | Package | Entry point | Purpose |
|---|---|---|---|
| [core](./core) | `reg-my-ip-core` | (library) | Domain model, MongoDB persistence, transactions, secrets, digests |
| [cli](./cli) | `reg_my_ip_cli` | `reg-my-ip` | Administer groups, machines and applications |
| [server](./server) | `reg_my_ip_server` | `reg-my-ip-server` | HTTP API for machines to register IPs and apps to fetch IP lists |

Each sub-project is an independent `pyproject.toml` (hatchling) package with the same tooling scripts:

| Script | Description |
|---|---|
| `install-dependencies.sh` | Install `dev-requirements.txt` (build/deploy tools) and `requirements.txt` (runtime deps) |
| `build.sh` | Run tests (core only) and build the wheel/sdist with `python -m build` |
| `build-and-deploy.sh` | Build then upload to PyPI with `twine` |

## Requirements

- Python **3.11+**
- A reachable **MongoDB** instance. Note: the core library wraps every operation in a transaction (`@do_tx`), so MongoDB must run as a **replica set** (a single-node replica set is fine).

## Installation

### From source (recommended for development)

Install the sub-projects in dependency order — `core` first:

```shell
python -m venv .venv && source .venv/bin/activate

pip install ./core
pip install ./cli      # installs the `reg-my-ip` command
pip install ./server   # installs the `reg-my-ip-server` command
```

Or per project, using the provided scripts:

```shell
./core/install-dependencies.sh
./cli/install-dependencies.sh
./server/install-dependencies.sh
```

### From PyPI

The packages are published individually (`reg-my-ip-core`, `reg_my_ip_cli`, `reg_my_ip_server`):

```shell
pip install reg_my_ip_cli      # pulls in reg-my-ip-core
pip install reg_my_ip_server
```

### Server via Docker

```shell
cd server
docker build -t reg-my-ip-server .
docker run -p 8000:8000 \
  -e mongo_conn_str="mongodb://user:pass@host:27017/?replicaSet=rs0" \
  -e db_name="reg-my-ip" \
  -e TRUSTED_HOSTS="*" \
  reg-my-ip-server
```

## Configuration

All components read configuration from environment variables (the CLI and server entry points also support loading them via `j-vault-http-client-xethhung12`'s `client.load_to_env()`):

| Variable | Used by | Description |
|---|---|---|
| `mongo_conn_str` | cli, server | MongoDB connection string |
| `db_name` | server | MongoDB database name (the CLI uses the fixed name `reg-my-ip`) |
| `TRUSTED_HOSTS` | server | Comma-separated trusted proxy IPs for `X-Forwarded-For` handling (default `*`) |

## Usage

### CLI (`reg-my-ip`)

```shell
export mongo_conn_str="mongodb://user:pass@host:27017/?replicaSet=rs0"

# Groups
reg-my-ip groups                                      # list all groups
reg-my-ip group my-group create -d "My first group"   # create a group (version 1 by default)
reg-my-ip group my-group create -d "..." --version 1  # explicit group version (only 1 is supported for now)
reg-my-ip group my-group show                         # show group details (incl. secret)
reg-my-ip group my-group edit-desc "New description"
reg-my-ip group my-group delete                       # delete group + its machines/apps

# Machines
reg-my-ip machines -g my-group                        # list machines in a group
reg-my-ip machine -g my-group web01 create -d "Web server" --tags web prod
reg-my-ip machine -g my-group web01 show              # show details (incl. secret/token)
reg-my-ip machine -g my-group web01 update-ip --ip 1.2.3.4
reg-my-ip machine -g my-group web01 add-tags --tags "used-by: backup-app"
reg-my-ip machine -g my-group web01 remove-tags --tags prod
reg-my-ip machine -g my-group web01 refresh-secret
reg-my-ip machine -g my-group web01 delete

# Applications
reg-my-ip apps -g my-group                            # list applications in a group
reg-my-ip app -g my-group backup-app create -d "Backup application"
reg-my-ip app -g my-group backup-app show             # show details (incl. secret/token)
reg-my-ip app -g my-group backup-app show-ips         # show the app's current IP list
reg-my-ip app -g my-group backup-app link-to-machine -m web01   # tag web01 as used-by backup-app
reg-my-ip app -g my-group backup-app refresh-ips
reg-my-ip app -g my-group backup-app delete
```

It can also be run without installing the console script:

```shell
python -m reg_my_ip_cli -h
```

### Server (`reg-my-ip-server`)

```shell
export mongo_conn_str="mongodb://user:pass@host:27017/?replicaSet=rs0"
export db_name="reg-my-ip"
reg-my-ip-server          # serves on 0.0.0.0:8000
# or: python -m reg_my_ip_server
# or: uvicorn reg_my_ip_server._module_server:app --host 0.0.0.0 --port 8000
```

#### HTTP API

All endpoints are served under `/api/v1/...`; the un-prefixed `/api/...` paths are kept as legacy aliases for existing programs (same handlers). `/api/v2/...` is planned.

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/my-ip` | Return the caller's IP as seen by the server |
| GET | `/api/v1/group/{group}/machine/{machine}/token/{token}/ip/{ip}` | Register an explicit IP for a machine (token = machine secret) |
| GET | `/api/v1/group/{group}/machine/{machine}/token/{token}/my-ip` | Register the caller's own IP for a machine |
| GET | `/api/v1/group/{group}/app/{app}/token/{token}` | Fetch the application's IP list (token = application secret); supports `If-None-Match`/`ETag` for cheap polling |

Typical flow:

```shell
# On each machine, e.g. from cron — self-register the current public IP
curl "https://reg.example.com/api/v1/group/my-group/machine/web01/token/<machine-secret>/my-ip"

# From an application — fetch the current machine IPs (cache with ETag)
curl "https://reg.example.com/api/v1/group/my-group/app/backup-app/token/<app-secret>"
```

Example IP-list response:

```json
{
  "data": [{"name": "web01", "ip": "1.2.3.4"}],
  "last_update": "2025-01-01T12:00:00+08:00",
  "etag": "d41d8cd98f00b204e9800998ecf8427e"
}
```

### Core as a library

```python
from reg_my_ip_core import RegMyIP

reg = RegMyIP.from_connection_str("mongodb://...", "reg-my-ip")
group = reg.reg_group("my-group", "My first group")
machine = group.add_machine("web01", "Web server", ["used-by: backup-app"])
app = group.add_app("backup-app", "Backup application")
machine.edit_machine_ip("1.2.3.4")
print(app.ips().view())
```

## Development

Each sub-project has its own `README.md` with build/versioning details ([core](./core/README.md), [cli](./cli/README.md), [server](./server/README.md)).

- Run core tests: `python core/test/test_module.py` (also executed by `core/build.sh`)
- Build a package: `./<project>/build.sh`
- Build and publish to PyPI: `./<project>/build-and-deploy.sh`
- Version bumps are managed with [`xh-py-project-versioning`](https://github.com/xh-dev/xh-py-project-versioning)

### Migrations

| Script | Description |
|---|---|
| [`scripts/migrate_add_group_version.py`](./scripts/migrate_add_group_version.py) | Adds the `version` field (default `1`) to existing groups in the `conf` collection. Idempotent. Uses the same `mongo_conn_str`/`db_name` environment variables as the cli/server. |

```shell
export mongo_conn_str="mongodb://user:pass@host:27017/?replicaSet=rs0"
python scripts/migrate_add_group_version.py
```

## License

GPL-3.0-only — see the `LICENSE` file in each sub-project.
