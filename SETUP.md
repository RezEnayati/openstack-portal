# Setup Guide

End-to-end instructions for reproducing the deployment from a clean Mac. Total time: ~30 minutes of active work plus ~20 minutes of unattended waiting on DevStack.

## What you'll end up with

- An Ubuntu 22.04 ARM64 VM running on your Mac
- A single-node OpenStack deployment (Nova, Neutron, Glance, Keystone, Cinder, Horizon) inside that VM
- A Flask portal on your Mac that talks to OpenStack and provisions inner VMs
- A SQLite audit log of every action

## Prerequisites

- Apple Silicon Mac with **M3 chip or newer** (M1/M2 cannot do nested virtualization)
- **macOS 15 Sequoia or newer** (required for nested virt support)
- ~20 GB free disk space
- A reasonable internet connection (DevStack downloads several GB of source)

## Step 1 — Install UTM

Download UTM 4.6 or later from https://mac.getutm.app and drag it to Applications. The free download from the website is identical to the App Store version.

## Step 2 — Download Ubuntu 22.04 ARM64 Server

Get `ubuntu-22.04.5-live-server-arm64.iso` from:
https://cdimage.ubuntu.com/releases/22.04/release/

Make sure you grab the **server** ISO (not desktop) and the **arm64** variant.

## Step 3 — Create the outer VM

In UTM:

1. Click **+** → **Virtualize** → **Linux**
2. Check **Use Apple Virtualization** (this enables nested virt by default on M3+/macOS 15+)
3. **Boot ISO Image**: browse to the Ubuntu ARM64 ISO
4. Continue → Hardware:
   - Memory: **12288 MiB** (12 GB)
   - CPU Cores: **4**
5. Continue → Storage: **80 GB**
6. Continue → Shared Directory: skip
7. Summary → Name: `openstack-host` → Save

## Step 4 — Install Ubuntu

Boot the VM. Walk through the installer:

- Language / keyboard: defaults
- Install type: **Ubuntu Server**
- Network: accept DHCP defaults (note the IP it gets, e.g., `192.168.64.5`)
- Proxy: blank
- Mirror: default
- Storage: **Use entire disk**, **uncheck "Set up this disk as an LVM group"**
- Profile:
  - Server name: `openstack-host`
  - Username: **`stack`** (must match this convention for DevStack)
  - Password: anything memorable
- SSH: **Install OpenSSH server** ✅
- Snaps: skip all

After install, reboot. If it boots back into the installer, shut it down, edit the VM in UTM, clear the ISO from the drives section, and start it again so it boots from disk.

## Step 5 — SSH in from your Mac

Get the VM's IP from the Ubuntu console:

```bash
ip a
```

Then from your Mac terminal:

```bash
ssh stack@<vm-ip>
```

## Step 6 — Verify nested virtualization

This is the moment of truth. Inside the VM:

```bash
ls /dev/kvm
```

The file **must** exist. If it doesn't, OpenStack will install but inner VMs will be unusable.

## Step 7 — Update the system

```bash
sudo apt update && sudo apt upgrade -y
```

Accept defaults on any service-restart prompts.

## Step 8 — Install DevStack

```bash
git clone https://opendev.org/openstack/devstack
cd devstack

cat > local.conf <<EOF_INNER
[[local|localrc]]
ADMIN_PASSWORD=secret
DATABASE_PASSWORD=\$ADMIN_PASSWORD
RABBIT_PASSWORD=\$ADMIN_PASSWORD
SERVICE_PASSWORD=\$ADMIN_PASSWORD
HOST_IP=<your-vm-ip>
EOF_INNER

FORCE=yes ./stack.sh
```

Replace `<your-vm-ip>` with the actual IP. The `FORCE=yes` is needed because DevStack's master branch officially targets Ubuntu 24.04 — it works fine on 22.04 but flags it as untested.

Wait 15–60 minutes. Successful completion prints:

```
Horizon is now available at http://<vm-ip>/dashboard
Keystone is serving at http://<vm-ip>/identity/
The default users are: admin and demo
The password: secret
stack.sh completed in XXXX seconds.
```

## Step 9 — Verify OpenStack

```bash
source openrc demo demo
openstack image list
openstack flavor list
openstack network list
```

You should see a CirrOS image, several flavors, and three networks (`private`, `public`, `shared`).

## Step 10 — Open security groups

So instances can be pinged and SSH'd:

```bash
openstack security group rule create --proto icmp default
openstack security group rule create --proto tcp --dst-port 22 default
```

If either says "rule already exists," that's fine.

## Step 11 — Set up the portal on your Mac

In a separate terminal on your Mac:

```bash
git clone <portal-repo>
cd openstack-portal
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Edit `.env` so `OS_AUTH_URL` matches your VM's IP:

```
OS_AUTH_URL=http://<vm-ip>/identity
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
```

## Step 12 — Run the portal

```bash
python app.py
```

Open http://localhost:5050 in a browser.

## Step 13 — Test end-to-end

1. Log in with any username
2. Launch an instance:
   - Name: `web-01`
   - Image: `cirros-0.6.3-aarch64-disk`
   - Flavor: `m1.tiny`
   - Network: `private`
3. Watch it transition `BUILD` → `ACTIVE` (takes ~30–60 seconds)
4. Confirm via the OpenStack CLI in the VM:

```bash
   openstack server list
```

5. Open the **Audit Log** in the portal — every action should be recorded

## Troubleshooting

**`/dev/kvm` doesn't exist after install.**
You're not on M3+ or macOS 15+, or UTM isn't using Apple Virtualization. Recheck the VM creation flow in Step 3.

**`stack.sh` fails partway through.**
Check `/opt/stack/logs/` for the failing service. The most common cause is running out of disk — DevStack wants ~25 GB. The cleanest recovery is to revert to a pre-install snapshot and rerun.

**Portal shows "OpenStack unreachable."**

- `curl http://<vm-ip>/identity` from your Mac — if this fails, the VM is unreachable from the host
- Check that `.env` has the correct IP
- Check the Flask terminal for the actual exception

**Instance stuck in BUILD forever.**

- `journalctl -u devstack@n-cpu -n 100` in the VM shows Nova logs
- Confirm `/dev/kvm` exists — without nested virt, instances effectively never boot
- For ARM64 hosts, only ARM64 images will boot; make sure you're using `cirros-0.6.3-aarch64-disk`

**Port 5000 in use on the Mac.**
The portal uses 5050. AirPlay Receiver hogs 5000 by default.
