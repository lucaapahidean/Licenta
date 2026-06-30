#!/usr/bin/env bash
#
# setup-forti-tunnel.sh — run ON k8s-cp (as the `fedora` user; uses sudo).
#
# Brings up a FortiSSL-VPN + keep-alive SSH port-forward so that in-cluster
# pods can reach 10.13.0.101:8003 via the cluster Service forti-tunnel:8003.
#
# Design (see ../vpn-tunnel-setup.md for the full rationale):
#   * openfortivpn holds the SSL-VPN to the FortiGate (needs the kernel ppp
#     module — provided by kernel-modules-extra on Fedora).
#   * It is configured with set-routes=0 / set-dns=0 so it CANNOT hijack this
#     node's default route or DNS (which would blackhole the API server and
#     Flannel). A pppd ip-up hook adds ONLY the single /32 route we need.
#   * autossh keeps `ssh -L 10.10.10.10:8003:localhost:8003` alive with SSH
#     keepalives + ExitOnForwardFailure, so an idle-dropped tunnel is rebuilt.
#   * Both run as systemd services (Restart=always) — no privileged pods.
#   * A headless Service + EndpointSlice (k8s-manifests/forti-tunnel.yaml)
#     publishes 10.10.10.10:8003 to pods as forti-tunnel.default.svc:8003.
#
# Re-runnable (idempotent). Secrets are read from the environment and written
# root-only on the node; nothing secret is committed to git.
#
# Usage:
#   export FORTI_PASSWORD='********'          # FortiGate VPN password (required)
#   export SSH_PASSWORD="$FORTI_PASSWORD"     # optional; defaults to FORTI_PASSWORD
#   ./setup-forti-tunnel.sh                   # password (sshpass) auth  [default]
#   AUTH=key ./setup-forti-tunnel.sh          # SSH public-key auth instead
#
set -euo pipefail

# ----------------------------------------------------------------------------
# Configuration (override any of these via the environment)
# ----------------------------------------------------------------------------
FORTI_HOST="${FORTI_HOST:-213.177.4.166}"     # FortiGate SSL-VPN gateway
FORTI_PORT="${FORTI_PORT:-4443}"
FORTI_USER="${FORTI_USER:-luca.apahidean}"

SSH_HOST="${SSH_HOST:-10.13.0.101}"           # host reachable only over the VPN
SSH_USER="${SSH_USER:-luca.apahidean}"
REMOTE_TARGET="${REMOTE_TARGET:-localhost}"   # where -L forwards to ON SSH_HOST
FWD_PORT="${FWD_PORT:-8003}"

LISTEN_ADDR="${LISTEN_ADDR:-10.10.10.10}"     # k8s-cp fixed IP (cluster-facing)
# ROUTE_TARGET is the ONLY route we push over ppp0 (everything else stays local).
ROUTE_TARGET="${ROUTE_TARGET:-${SSH_HOST}/32}"

AUTH="${AUTH:-password}"                       # password | key
KEY_FILE="/root/.ssh/forti_tunnel"

: "${FORTI_PASSWORD:?Set FORTI_PASSWORD (the FortiGate VPN password) in the environment}"
SSH_PASSWORD="${SSH_PASSWORD:-$FORTI_PASSWORD}"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

# ----------------------------------------------------------------------------
say "1/8  Packages"
# ----------------------------------------------------------------------------
sudo dnf install -y kernel-modules-extra openfortivpn autossh sshpass \
                    openssh-clients nmap-ncat

# ----------------------------------------------------------------------------
say "2/8  Enable the kernel PPP module (required by openfortivpn)"
# ----------------------------------------------------------------------------
echo ppp_generic | sudo tee /etc/modules-load.d/ppp.conf >/dev/null
if ! sudo modprobe ppp_generic 2>/dev/null; then
  running="$(uname -r)"
  # kernel-modules-extra is version-locked to a kernel. If the module exists for
  # a DIFFERENT installed kernel than the one we're booted on, the fix is just a
  # reboot onto that kernel — not a reinstall (the running kernel's -extra may no
  # longer even be in the repos).
  newest_with_mod="$(find /lib/modules -name 'ppp_generic*' 2>/dev/null \
                     | awk -F/ '{print $4}' | sort -V | tail -1)"
  if [ -n "${newest_with_mod}" ] && [ "${newest_with_mod}" != "${running}" ]; then
    cat >&2 <<EOF

ERROR: ppp_generic is not available for the RUNNING kernel (${running}), but it
IS installed for ${newest_with_mod}. You are booted on an older kernel.

Fix — boot the newest installed kernel, then re-run this script:
    sudo grubby --set-default /boot/vmlinuz-${newest_with_mod}
    sudo reboot
EOF
    exit 1
  fi
  cat >&2 <<'EOF'

ERROR: ppp_generic could not be loaded even after installing kernel-modules-extra.

  * Confirm the package matches the running kernel:
        rpm -q kernel-core kernel-modules-extra ; uname -r
    If they differ, reboot onto the newest kernel (grubby --set-default + reboot),
    or `sudo dnf install kernel-modules-extra-$(uname -r)` then reboot.
  * Confirm the module file exists:
        find /lib/modules/$(uname -r) -name 'ppp_generic*'

If PPP is genuinely unavailable on this kernel, run the VPN on a small
non-Fedora bastion VM instead — see ../vpn-tunnel-setup.md, "PPP fallback".
EOF
  exit 1
fi
[ -e /dev/ppp ] || sudo mknod /dev/ppp c 108 0
echo "ppp_generic loaded; /dev/ppp present."

# ----------------------------------------------------------------------------
say "3/8  Compute the FortiGate trusted-cert digest (non-interactive)"
# ----------------------------------------------------------------------------
# openfortivpn pins the gateway by the SHA-256 of its DER certificate. We
# compute it up front so the systemd service never blocks on an interactive
# "do you trust this certificate?" prompt.
DIGEST="$(echo | openssl s_client -connect "${FORTI_HOST}:${FORTI_PORT}" \
            -servername "${FORTI_HOST}" 2>/dev/null \
          | openssl x509 -outform der 2>/dev/null \
          | openssl dgst -sha256 2>/dev/null | awk '{print $NF}')"
if [ -z "${DIGEST}" ]; then
  cat >&2 <<EOF
ERROR: could not fetch the gateway certificate from ${FORTI_HOST}:${FORTI_PORT}.
Get the digest manually (it prints on the first connection attempt):
    openfortivpn ${FORTI_HOST}:${FORTI_PORT} --username='${FORTI_USER}'
then set it:  TRUSTED_CERT=<digest> ./setup-forti-tunnel.sh
EOF
  [ -n "${TRUSTED_CERT:-}" ] && DIGEST="${TRUSTED_CERT}" || exit 1
fi
echo "trusted-cert = ${DIGEST}"

# ----------------------------------------------------------------------------
say "4/8  Write openfortivpn config (root-only)"
# ----------------------------------------------------------------------------
sudo install -d -m 700 /etc/openfortivpn
sudo tee /etc/openfortivpn/forti.conf >/dev/null <<EOF
host = ${FORTI_HOST}
port = ${FORTI_PORT}
username = ${FORTI_USER}
password = ${FORTI_PASSWORD}
trusted-cert = ${DIGEST}
# --- SAFETY: never let the VPN touch this node's default route or DNS. ---
# Full-tunnel routes/DNS from the FortiGate would blackhole the API server and
# Flannel. We push exactly one host route ourselves, in the ip-up hook below.
set-routes = 0
set-dns = 0
# Reconnect on its own every 10s if the SSL link drops.
persistent = 10
EOF
sudo chmod 600 /etc/openfortivpn/forti.conf

# ----------------------------------------------------------------------------
say "5/8  pppd ip-up hook: pin the gateway + route ${ROUTE_TARGET} over the tunnel"
# ----------------------------------------------------------------------------
# Fedora's ppp package runs /etc/ppp/ip-up.local when a ppp link comes up
# ($1 = interface, e.g. ppp0). We add exactly two routes, NEITHER of which is
# a default route, so this can never cut the node off:
#
#   1) GATEWAY PIN — ${FORTI_HOST}/32 out the PHYSICAL NIC. This is essential.
#      When ppp0 comes up its peer is the gateway's public IP, which makes the
#      kernel want to route gateway traffic via ppp0. openfortivpn normally
#      pins the gateway to the real NIC itself, but set-routes=0 (our default-
#      route safety) suppresses that — so the outer SSL connection loops back
#      into the tunnel and the data plane black-holes. We re-add the pin here.
#   2) TARGET ROUTE — ${ROUTE_TARGET} via ppp0, so only the one host we need
#      goes over the VPN; everything else keeps the node's normal routes.
sudo tee /etc/ppp/ip-up.local >/dev/null <<EOF
#!/bin/sh
# Managed by setup-forti-tunnel.sh. Two routes, never the default route.
case "\$1" in ppp*) ;; *) exit 0 ;; esac
# physical default gateway/iface (ignore any ppp default route)
PGW=\$(ip route list exact 0.0.0.0/0 | grep -v ' dev ppp' | awk '{print \$3; exit}')
PDEV=\$(ip route list exact 0.0.0.0/0 | grep -v ' dev ppp' | awk '{print \$5; exit}')
[ -n "\$PGW" ] && ip route replace ${FORTI_HOST}/32 via "\$PGW" dev "\$PDEV"
ip route replace ${ROUTE_TARGET} dev "\$1"
EOF
sudo chmod 755 /etc/ppp/ip-up.local

# ----------------------------------------------------------------------------
say "6/8  SSH auth for the tunnel (mode: ${AUTH})"
# ----------------------------------------------------------------------------
if [ "${AUTH}" = "key" ]; then
  sudo install -d -m 700 /root/.ssh
  sudo test -f "${KEY_FILE}" || sudo ssh-keygen -t ed25519 -N '' -f "${KEY_FILE}" -C forti-tunnel
  SSH_BIN="/usr/bin/ssh"
  SSH_KEY_OPT="-i ${KEY_FILE}"
  echo "Public key (install it into ${SSH_USER}@${SSH_HOST}:~/.ssh/authorized_keys):"
  sudo cat "${KEY_FILE}.pub"
  # Best-effort automatic install once the VPN is up (step 8 starts it first).
  INSTALL_KEY=1
else
  printf '%s' "${SSH_PASSWORD}" | sudo tee /etc/openfortivpn/ssh.pass >/dev/null
  sudo chmod 600 /etc/openfortivpn/ssh.pass
  sudo tee /usr/local/bin/forti-ssh >/dev/null <<'EOF'
#!/bin/sh
# autossh execs this in place of ssh (via AUTOSSH_PATH) so the password is
# supplied non-interactively from a root-only file.
exec sshpass -f /etc/openfortivpn/ssh.pass ssh "$@"
EOF
  sudo chmod 755 /usr/local/bin/forti-ssh
  SSH_BIN="/usr/local/bin/forti-ssh"
  SSH_KEY_OPT=""
  INSTALL_KEY=0
fi

# ----------------------------------------------------------------------------
say "7/8  systemd units"
# ----------------------------------------------------------------------------
sudo tee /etc/systemd/system/openfortivpn-forti.service >/dev/null <<EOF
[Unit]
Description=FortiSSL VPN (${FORTI_HOST}) — cluster egress to ${SSH_HOST}
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/openfortivpn -c /etc/openfortivpn/forti.conf
Restart=always
RestartSec=5
KillMode=mixed

[Install]
WantedBy=multi-user.target
EOF

sudo tee /etc/systemd/system/forti-ssh-tunnel.service >/dev/null <<EOF
[Unit]
Description=Keep-alive SSH forward ${LISTEN_ADDR}:${FWD_PORT} -> ${SSH_HOST}:${REMOTE_TARGET}:${FWD_PORT}
After=openfortivpn-forti.service network-online.target
Wants=openfortivpn-forti.service

[Service]
Type=simple
# Keep retrying even if the first connect fails (VPN still settling).
Environment=AUTOSSH_GATETIME=0
Environment=AUTOSSH_PATH=${SSH_BIN}
ExecStart=/usr/bin/autossh -M 0 -N \\
  -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \\
  -o ExitOnForwardFailure=yes -o TCPKeepAlive=yes \\
  -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 \\
  ${SSH_KEY_OPT} \\
  -L ${LISTEN_ADDR}:${FWD_PORT}:${REMOTE_TARGET}:${FWD_PORT} \\
  ${SSH_USER}@${SSH_HOST}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload

# ----------------------------------------------------------------------------
say "8/8  Start the VPN, (optionally install the key), start the tunnel"
# ----------------------------------------------------------------------------
sudo systemctl enable --now openfortivpn-forti.service

echo "Waiting for ${SSH_HOST}:22 to become reachable over the VPN..."
ok=0
for _ in $(seq 1 30); do
  if nc -z -w3 "${SSH_HOST}" 22 2>/dev/null; then ok=1; break; fi
  sleep 2
done
[ "${ok}" = 1 ] && echo "  reachable." || echo "  WARNING: not reachable yet; autossh will keep retrying."

if [ "${INSTALL_KEY:-0}" = 1 ] && [ "${ok}" = 1 ]; then
  echo "Installing public key into ${SSH_USER}@${SSH_HOST} (one-time, uses the password)..."
  SSHPASS="${SSH_PASSWORD}" sshpass -e ssh-copy-id -i "${KEY_FILE}.pub" \
    -o StrictHostKeyChecking=accept-new "${SSH_USER}@${SSH_HOST}" \
    && echo "  key installed." \
    || echo "  WARNING: automatic key install failed — install ${KEY_FILE}.pub manually."
fi

sudo systemctl enable --now forti-ssh-tunnel.service

echo
echo "Verifying local listener on ${LISTEN_ADDR}:${FWD_PORT} ..."
sleep 4
if nc -z -w3 "${LISTEN_ADDR}" "${FWD_PORT}" 2>/dev/null; then
  echo "OK — ${LISTEN_ADDR}:${FWD_PORT} is listening."
else
  echo "Not listening yet. Check:  journalctl -u forti-ssh-tunnel -u openfortivpn-forti -f"
fi

cat <<EOF

Done on the node. Now publish it to the cluster (run where kubectl works):

    kubectl apply -f ~/Licenta/server/k8s-manifests/forti-tunnel.yaml

Then point your app at  forti-tunnel.default.svc.cluster.local:${FWD_PORT}
(or just  forti-tunnel:${FWD_PORT}  for pods in the default namespace).
EOF
