# OpenStack Self-Service Portal

A Flask-based self-service portal for provisioning VMs on a single-node OpenStack deployment. Users log in, pick an image / flavor / network, and launch instances. Every action is logged to a SQLite audit trail.

The portal is the user-facing layer. The cloud underneath is OpenStack deployed via DevStack on a single Ubuntu VM.

## Architecture

```
Mac (host)
├── UTM
│   └── Ubuntu 22.04 ARM64 VM (outer VM)
│       ├── DevStack → OpenStack services (Nova, Neutron, Glance, Keystone, Cinder, Horizon)
│       └── Inner VMs ← provisioned on demand by the portal
└── Flask portal ← talks to OpenStack APIs over the network
    └── audit.db (SQLite)
```

The Flask app runs on the host Mac and calls OpenStack at `http://<vm-ip>/identity` using `openstacksdk`. Inner VMs are real KVM guests running inside the outer VM via nested virtualization.

## Features

- Browse available images, flavors, and networks pulled live from OpenStack
- Launch instances with a name, image, flavor, and network
- List instances with live status (BUILD / ACTIVE / ERROR) and IP addresses
- Delete instances
- Per-user soft quota (default 3 instances) enforced via the audit log
- Input validation (alphanumeric + hyphen/underscore names only)
- Full audit trail: who did what, when, with which parameters, and the result
- Graceful degradation when OpenStack is unreachable (UI stays usable, banner shows the error)
- JSON API endpoint at `/api/instances` for programmatic access

## Requirements

- Python 3.9+
- A reachable OpenStack deployment (DevStack on Ubuntu works)
- Network connectivity from the machine running Flask to the OpenStack API

## Setup

```bash
git clone <this-repo>
cd openstack-portal
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Edit `.env` so `OS_AUTH_URL` points at your OpenStack deployment:
OS_AUTH_URL=http://192.168.64.5/identity
OS_PROJECT_NAME=demo
OS_USERNAME=demo
OS_PASSWORD=secret
OS_USER_DOMAIN_NAME=Default
OS_PROJECT_DOMAIN_NAME=Default
OS_REGION_NAME=RegionOne
OS_INTERFACE=public
OS_IDENTITY_API_VERSION=3
FLASK_SECRET=change-me
MAX_INSTANCES_PER_USER=3

The `demo` user and `secret` password are DevStack defaults — match them to whatever you configured in `local.conf`.

## Run

```bash
python app.py
```

Open http://localhost:5050 in a browser.

> Note: The app runs on port 5050 (not 5000) to avoid conflicts with macOS AirPlay Receiver.

## Usage

1. **Log in** with any username (the portal uses session-based identity for audit purposes — there's no real password check).
2. **Launch an instance:**
   - Enter a name (letters, numbers, `-`, `_` only)
   - Pick an image (CirrOS is the default DevStack image)
   - Pick a flavor (m1.tiny is fine for testing)
   - Pick a network (use `private` for internal instances)
   - Click **Launch**
3. The instance appears as `BUILD`, transitions to `ACTIVE` within ~60 seconds, and gets an IP.
4. **Audit Log** in the nav shows the complete action history.

## Project structure

openstack-portal/
├── app.py # Flask routes, OpenStack client, audit logging
├── requirements.txt # flask, openstacksdk, python-dotenv
├── .env # OpenStack credentials and config (not committed)
├── audit.db # SQLite audit log (created on first run)
└── templates/
├── base.html # Layout, styles, nav
├── login.html # Username entry
├── index.html # Dashboard: launch form + instance list
└── audit.html # Audit log view

## Routes

| Method | Path                  | Purpose                                 |
| ------ | --------------------- | --------------------------------------- |
| GET    | `/login`              | Login page                              |
| POST   | `/login`              | Set session user                        |
| GET    | `/logout`             | Clear session                           |
| GET    | `/`                   | Dashboard (launch form + instance list) |
| POST   | `/launch`             | Provision a new instance                |
| POST   | `/delete/<server_id>` | Delete an instance                      |
| GET    | `/audit`              | Render the audit log                    |
| GET    | `/api/instances`      | JSON list of current instances          |

## Audit log schema

The `audit` table in `audit.db`:

| Column      | Type    | Description                           |
| ----------- | ------- | ------------------------------------- |
| id          | INTEGER | Auto-incrementing primary key         |
| ts          | TEXT    | UTC ISO 8601 timestamp                |
| username    | TEXT    | Session username                      |
| action      | TEXT    | `login`, `logout`, `launch`, `delete` |
| params      | TEXT    | Stringified request parameters        |
| instance_id | TEXT    | OpenStack server UUID (when relevant) |
| result      | TEXT    | `ok`, `error: ...`, `quota_exceeded`  |

Inspect it directly:

```bash
sqlite3 audit.db "SELECT * FROM audit ORDER BY id DESC LIMIT 20;"
```

## Validation and quota

- Instance names must match `[A-Za-z0-9_-]+`. Anything else is rejected with a flash message and logged with `result=error`.
- Image, flavor, and network are required. Empty selections are rejected.
- The portal counts successful `launch` events in the audit log per username. If the count is at or above `MAX_INSTANCES_PER_USER` (default 3), further launches are blocked with `result=quota_exceeded` without contacting OpenStack.

This is a portal-level soft quota. Real isolation comes from OpenStack project-level quotas managed via Keystone.

## Troubleshooting

**"OpenStack unreachable" banner stays up after refresh.**

- Confirm OpenStack is running: `curl http://<vm-ip>/identity` should return JSON
- Confirm `.env` has the right `OS_AUTH_URL`
- Check the Flask terminal for the actual error (usually a connection timeout or auth failure)

**Port 5000 is in use.**
The app uses 5050 by default. If you change it back to 5000, disable macOS AirPlay Receiver in System Settings.

**Instance stuck in BUILD.**

- libvirt may have failed to schedule. Check the Nova logs in the VM: `journalctl -u devstack@n-cpu -n 100`
- Confirm `/dev/kvm` exists in the outer VM — without nested virtualization, instance boots take 10+ minutes or fail.

**Launch fails with "No valid host was found".**

- Usually means the flavor doesn't fit. Try `m1.tiny` or `cirros256`.
- For ARM64 hosts, only ARM64 images will boot — make sure you're using `cirros-0.6.3-aarch64-disk`.

## Notes

- Auth is intentionally trivial — the portal uses session-based identity to attribute actions in the audit log, not to enforce access control.
- The portal trusts the OpenStack endpoint completely. In production you'd terminate TLS, validate certificates, and avoid putting service passwords in a `.env` file.
- ARM64 OpenStack is supported but less battle-tested than x86. Most online troubleshooting assumes x86.
