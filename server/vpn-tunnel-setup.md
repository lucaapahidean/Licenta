# FortiSSL-VPN egress tunnel for the cluster

How to let in-cluster pods reach **`10.13.0.101:8003`** — a service that is only
reachable after a **FortiClient SSL-VPN** to `213.177.4.166:4443` *and* an SSH
local-forward (`ssh -L 8003:localhost:8003 luca.apahidean@10.13.0.101`, because
the service is bound to that host's loopback).

Everything is CLI-only, survives idle periods, auto-reconnects, and is built so
it **cannot disturb the cluster's own networking**.

---

## The picture

```
pod (worker)
   │  forti-tunnel.default.svc:8003
   ▼
ClusterIP Service ── EndpointSlice ──▶ 10.10.10.10:8003   (k8s-cp host listener)
                                          │  autossh -L  (SSH keepalive + reconnect)
                                          ▼
                                   openfortivpn ppp0  ──▶  10.13.0.101 : localhost : 8003
                                   (FortiSSL-VPN to 213.177.4.166:4443)
```

Both the VPN and the SSH tunnel run as **systemd services on `k8s-cp` only**.
`k8s-cp` is already tainted `NoSchedule` (openstack-setup.md §3), so it runs no
student workloads — the privileged egress path stays isolated from the worker
nodes, and the worker nodes never need PPP, a VPN client, or any special config.

### Why this shape (the three hard parts)

| Problem | How it's handled |
|---|---|
| **Fedora kernel "has no PPP"** | `openfortivpn` needs the kernel `ppp_generic` module — there is no userspace-only mode, and a *container* can't have PPP if the host kernel doesn't (shared kernel). On Fedora the modules just aren't installed by default: they ship in **`kernel-modules-extra`**. Install it, `modprobe ppp_generic`, done. |
| **Idle SSH connections die** | SSH keepalives (`ServerAliveInterval=30`, `ServerAliveCountMax=3`) + `autossh` auto-reconnect + `ExitOnForwardFailure=yes` so a *silently* half-dead forward is detected and rebuilt, not just a fully-dropped TCP session. |
| **Safe for the cluster** | The VPN is configured `set-routes=0` / `set-dns=0` so the FortiGate can't rewrite the node's default route or DNS (a full-tunnel push would blackhole the API server and Flannel). The pppd `ip-up` hook then adds exactly two host routes, never a default route: a **gateway pin** and the **target route** (see below). |

### The gateway-pin gotcha (important)

`set-routes=0` keeps the VPN from hijacking the node's default route — but it
*also* suppresses the protective host route openfortivpn normally installs for
the gateway itself. Without that, when `ppp0` comes up (its peer is the
gateway's public IP `213.177.4.166`), the kernel starts routing the **outer SSL
connection back into the tunnel** — a loop that silently black-holes the data
plane (tunnel shows "up", but `ping`/`ssh` to `10.13.0.101` time out one-way).

The fix, applied automatically by the `ip-up` hook, is to **pin the gateway to
the physical NIC**:

```
ip route replace 213.177.4.166/32 via <physical-default-gw> dev <physical-nic>
ip route replace 10.13.0.101/32   dev ppp0
```

Both are host routes; neither touches the default route, so this stays safe for
the control plane. You can confirm a healthy tunnel with:

```
ip route get 213.177.4.166   # must be "dev ens3" (physical), NOT "dev ppp0"
ip route get 10.13.0.101     # must be "dev ppp0"
```

---

## 1. One command (on `k8s-cp`)

> **Boot the newest kernel first.** `kernel-modules-extra` (which carries
> `ppp_generic`) is version-locked to a specific kernel, and the package for an
> older, superseded kernel is no longer in the repos. If `uname -r` is older
> than the newest `/lib/modules/*` you have installed, reboot onto the newest
> one before running the script:
>
> ```bash
> ls /lib/modules ; uname -r          # compare: are you on the newest?
> sudo grubby --set-default /boot/vmlinuz-$(ls -1 /lib/modules | sort -V | tail -1)
> sudo reboot
> ```
>
> (The script detects this exact mismatch and tells you to reboot rather than
> failing cryptically.)

```bash
cd ~/Licenta/server/vpn-tunnel-setup

# The VPN password (your SSH password to 10.13.0.101 is the same, per your setup;
# override SSH_PASSWORD / SSH_USER etc. if they ever differ — see the script header).
export FORTI_PASSWORD='********'

./setup-forti-tunnel.sh
```

That script (idempotent, re-runnable) does all of:

1. `dnf install kernel-modules-extra openfortivpn autossh sshpass nmap-ncat`
2. loads `ppp_generic` and persists it (`/etc/modules-load.d/ppp.conf`)
3. computes the FortiGate **trusted-cert** SHA-256 so nothing ever blocks on an
   interactive "trust this cert?" prompt
4. writes `/etc/openfortivpn/forti.conf` (root-only, `set-routes/set-dns = 0`)
5. installs the `ip-up` hook that routes **only** `10.13.0.101/32` over `ppp0`
6. wires SSH auth (password via `sshpass` by default; `AUTH=key` for key auth)
7. installs + enables two systemd services (`openfortivpn-forti`, `forti-ssh-tunnel`)
8. starts them and verifies `10.10.10.10:8003` is listening

Then publish it to the cluster (run wherever `kubectl` works — i.e. `k8s-cp`):

```bash
kubectl apply -f ~/Licenta/server/k8s-manifests/forti-tunnel.yaml
```

### Point your app at it

Pods reach the service at **`forti-tunnel.default.svc.cluster.local:8003`**
(or just `forti-tunnel:8003` in the `default` namespace). Set whatever
env/config your backend uses for that endpoint, e.g.:

```bash
kubectl set env deploy/platform-backend \
  EXTERNAL_SERVICE_URL=http://forti-tunnel.default.svc.cluster.local:8003
```

> Pods **cannot** transparently dial the literal `10.13.0.101:8003` without
> pushing the VPN route onto every node (exactly the cluster-wide risk we're
> avoiding). Use the Service name — that's the whole point of the EndpointSlice.

---

## How traffic actually flows

The real service is bound to `10.13.0.101`'s **own loopback** (`127.0.0.1:8003`),
which is why a plain route isn't enough — you need the `ssh -L` to land on that
host and connect to its localhost. Three things listen/route:

| Where | What | Seen via |
|---|---|---|
| `10.13.0.101` | the service on `127.0.0.1:8003` | — |
| `k8s-cp` | `ssh -L` listener on `10.10.10.10:8003` | `ss -tlnp \| grep :8003` |
| cluster | `Service forti-tunnel` (ClusterIP) → EndpointSlice → `10.10.10.10:8003` | `kubectl get svc,endpointslice forti-tunnel` |

**From a pod (on any worker):**

```
pod ──> forti-tunnel ClusterIP:8003
   (1) CoreDNS: forti-tunnel.default.svc → ClusterIP
   (2) kube-proxy on the worker DNATs ClusterIP:8003 → 10.10.10.10:8003 (+ masquerade)
   (3) node net 10.10.10.0/24 ─> k8s-cp:10.10.10.10:8003  (ssh -L listener)
   (4) ssh forwards over the SSH connection ─(ppp0/VPN)─> sshd@10.13.0.101 ─> 127.0.0.1:8003
```

**From the `k8s-cp` host itself:** just connect to **`10.10.10.10:8003`** (its own
fixed IP) — that *is* the listener. Note it's bound to `10.10.10.10`, **not**
`0.0.0.0`, so `localhost:8003` on `k8s-cp` will not work; use `10.10.10.10:8003`
(or the Service ClusterIP/DNS, since kube-proxy runs on the control plane too).

**Three nested tunnels** wrap the stream on the way out — this is why the
gateway pin is load-bearing:

```
[ 8003 TCP stream ]
  └ inside an SSH channel            (ssh -L → 10.13.0.101:22, routed via ppp0)
      └ inside the PPP-over-TLS VPN  (ppp0 → encrypted to 213.177.4.166:4443)
          └ out ens3 to the internet (this layer MUST stay on ens3, not ppp0)
```

---

## 2. SSH-key auth (recommended hardening)

The default stores the password root-only in `/etc/openfortivpn/ssh.pass`
(matches what you do today, needs nothing on the remote host). To use a key
instead — no stored password — re-run with:

```bash
export FORTI_PASSWORD='********'
AUTH=key ./setup-forti-tunnel.sh
```

It generates `/root/.ssh/forti_tunnel`, and (while the VPN is up) installs the
public key into `luca.apahidean@10.13.0.101:~/.ssh/authorized_keys` once, using
the password. If automatic install fails (remote disallows it, etc.), copy
`/root/.ssh/forti_tunnel.pub` into that file by hand and re-run.

---

## 3. Verify

```bash
# On k8s-cp — services healthy and link up
systemctl status openfortivpn-forti forti-ssh-tunnel --no-pager
ip addr show ppp0                         # ppp0 exists with an address
ip route get 10.13.0.101                  # ... dev ppp0   (NOT the default route)
nc -z -v 10.10.10.10 8003                 # local listener up

# From a pod — end to end (busybox nc: connect, then report the exit code)
kubectl run nettest --rm -it --image=busybox --restart=Never -- \
  sh -c 'echo | nc -w5 forti-tunnel.default.svc.cluster.local 8003; echo "connect exit=$?"'
```

Live logs while testing:

```bash
journalctl -u forti-ssh-tunnel -u openfortivpn-forti -f
```

---

## 4. Day-2 operations

```bash
# Restart the whole path
sudo systemctl restart openfortivpn-forti forti-ssh-tunnel

# Rotate the VPN/SSH password
sudo sed -i 's/^password = .*/password = NEWPASS/' /etc/openfortivpn/forti.conf
printf '%s' 'NEWPASS' | sudo tee /etc/openfortivpn/ssh.pass >/dev/null   # if using sshpass
sudo systemctl restart openfortivpn-forti forti-ssh-tunnel

# Tear it down
sudo systemctl disable --now forti-ssh-tunnel openfortivpn-forti
kubectl delete -f ~/Licenta/server/k8s-manifests/forti-tunnel.yaml
```

> **After a kernel upgrade** (`dnf update` can bump the kernel — the runbook only
> version-locks kube/cri-o, not the kernel): `dnf` updates `kernel-modules-extra`
> in lock-step, and `/etc/modules-load.d/ppp.conf` reloads `ppp_generic` on the
> next boot — so the tunnel comes back automatically. If you ever see
> "kernel does not support PPP" after a reboot, run
> `sudo dnf install kernel-modules-extra-$(uname -r)` and reboot.

---

## 5. PPP fallback — a dedicated bastion VM

If `kernel-modules-extra` genuinely can't provide PPP on your kernel (a hardened
or locked-down build), keep PPP off the Fedora nodes entirely and run the VPN on
a tiny **non-Fedora** VM in the same OpenStack tenant. You have headroom: the
cluster uses 24/32 vCPU, so a 1-vCPU bastion fits.

```bash
# Laptop — boot a tiny Ubuntu bastion on the same k8s-net
IMG=$(openstack --insecure image show "Ubuntu 24.04" -f value -c id)
NET=$(openstack --insecure network show k8s-net -f value -c id)
openstack --insecure server create vpn-bastion \
  --flavor m1.small --image "$IMG" \
  --nic net-id="$NET",v4-fixed-ip=10.10.10.40 \
  --security-group default --key-name k8s-key
```

On the bastion, the same logic applies but PPP works out of the box:

```bash
sudo apt-get update && sudo apt-get install -y openfortivpn autossh sshpass nmap-netcat
# Reuse setup-forti-tunnel.sh, overriding the package step for apt, with:
LISTEN_ADDR=10.10.10.40 FORTI_PASSWORD='********' ./setup-forti-tunnel.sh
```

Then point the EndpointSlice in `k8s-manifests/forti-tunnel.yaml` at
`10.10.10.40` instead of `10.10.10.10` and re-apply. Everything else is identical.

---

## Appendix — what each safety knob does

| Setting | Why |
|---|---|
| `set-routes = 0` | FortiGate cannot install routes — most importantly cannot replace the **default** route. Without this a full-tunnel profile silently cuts the node off from the API server / internet. |
| `set-dns = 0` | FortiGate cannot overwrite `/etc/resolv.conf`; cluster DNS (CoreDNS forwarding to 8.8.8.8, per openstack-setup §5.2) keeps working. |
| `ip route replace 213.177.4.166/32 via <gw> dev ens3` | **Gateway pin.** Keeps openfortivpn's own SSL connection on the physical NIC so it doesn't loop into `ppp0`. Without it the tunnel comes up but passes no traffic. |
| `ip route replace 10.13.0.101/32 dev ppp0` | The *only* internal traffic sent over the VPN. Everything else uses the node's normal path. |
| `ServerAliveInterval=30` / `ServerAliveCountMax=3` | Detects an idle-killed SSH session in ~90s and forces a reconnect — fixes "the tunnel breaks if unused". |
| `ExitOnForwardFailure=yes` | If the forward can't be (re)established, ssh exits so autossh restarts it, instead of sitting on a dead connection. |
| `AUTOSSH_GATETIME=0` | autossh keeps retrying even when the first connection fails fast (e.g. while the VPN is still settling after a reboot). |
| `Restart=always` (both units) | systemd revives the process after any hard crash; pinned to `k8s-cp` so a worker reboot never affects it. |
| listener bound to `10.10.10.10` (not `0.0.0.0`) | The forwarded port is exposed only on the cluster-internal fixed IP, never on `k8s-cp`'s floating/public IP. |
