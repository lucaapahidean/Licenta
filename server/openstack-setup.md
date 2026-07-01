# OpenStack Deployment Runbook

End-to-end runbook to deploy the full stack (Kubernetes cluster + private registry
+ vscode-server manager + learning platform) on the FSISC OpenStack tenant.

Topology chosen: **1 control plane + 2 workers**, all **Fedora 42**, on a
private project network `10.10.10.0/24`. Each node gets a floating IP for
SSH and browser access; cluster-internal traffic still uses the fixed
10.10.10.x addresses.

| Node     | Flavor       | vCPU / RAM / Disk     | Fixed IP       | Floating IP   |
|----------|--------------|------------------------|----------------|---------------|
| `k8s-cp` | `c1.2xlarge` | 16 / 16 GB / 160 GB   | `10.10.10.10`  | allocated     |
| `k8s-w1` | `m1.large`   | 4 / 8 GB / 80 GB      | `10.10.10.20`  | allocated     |
| `k8s-w2` | `m1.large`   | 4 / 8 GB / 80 GB      | `10.10.10.30`  | allocated     |

Total quota use: 24 vCPU / 32 GB RAM / 320 GB — well inside the 32 vCPU /
160 GB project cap.

> **Why floating IPs and not direct VPN access**: Pre-creating Neutron ports
> with `--allowed-address` flips `port_security_enabled` to `False` on this
> cloud, and that combination silently breaks TCP ingress on the fixed IP
> (ICMP still works — confusing but consistent). The proven workaround,
> matching the WordPress reference setup, is to let Nova auto-create the
> port (which keeps port-security on and SG enforcement working) and add
> `allowed-address-pairs` afterwards with `openstack port set`. Floating IPs
> reach the VM through a different datapath that isn't affected.

> The local-libvirt guide (`setup.md`) used a 10.10.10.0/24 network with
> MetalLB advertising 10.10.10.50–10.10.10.59 as service IPs. We keep the
> same addressing here so every certificate (`registry.k8s.local` SAN
> 10.10.10.50, etc.) and every manifest works unchanged. From your laptop
> you reach those services via the floating IP attached to `k8s-w1`, mapped
> to the service hostnames in `/etc/hosts`.

---

## 0. Prerequisites on your laptop

```bash
# OpenStack CLI
pip install --user python-openstackclient

# Source the credentials
cd ~/Documents/DEMO
source app-cred-cli-access-openrc.sh
openstack --insecure token issue          # smoke test
```

Keystone has a public FQDN cert; Nova/Neutron/Glance use an internal CA you
don't trust. Every command below uses `--insecure`. Persist it if you like:

```bash
alias openstack='openstack --insecure'
```

Bring the VPN up in another terminal (you'll only need it if you later want
to reach the fixed-IP subnet directly; for everything in this runbook the
floating IPs are enough):

```bash
sudo openvpn --config client.ovpn
```

---

## 1. OpenStack infrastructure

### 1.1 SSH keypair

```bash
ssh-keygen -t ed25519 -f ~/.ssh/k8s_openstack -N ''
openstack --insecure keypair create --public-key ~/.ssh/k8s_openstack.pub k8s-key
```

### 1.2 Network, subnet, router

```bash
openstack --insecure network create k8s-net

# Allocation pool leaves .10/.20/.30 free for static node IPs and
# .50-.59 free for MetalLB.
openstack --insecure subnet create k8s-subnet \
  --network k8s-net \
  --subnet-range 10.10.10.0/24 \
  --gateway 10.10.10.1 \
  --allocation-pool start=10.10.10.100,end=10.10.10.200 \
  --dns-nameserver 8.8.8.8 \
  --dns-nameserver 1.1.1.1

openstack --insecure router create k8s-router
openstack --insecure router set k8s-router --external-gateway ext-net
openstack --insecure router add subnet k8s-router k8s-subnet
```

### 1.3 Security group rules

We keep the standard `default` SG but open the ports the cluster needs.
This mirrors the working WordPress reference setup.

```bash
# Helper: ignore "already exists" errors
add_rule() { openstack --insecure security group rule create default "$@" 2>/dev/null || true; }

# Inbound TCP — from anywhere reachable (laptop via FIP, ext-net DNAT)
for port in 22 80 443 6443 8472; do
  add_rule --protocol tcp --dst-port ${port}:${port} --remote-ip 0.0.0.0/0
done
add_rule --protocol tcp --dst-port 30000:32767 --remote-ip 0.0.0.0/0
add_rule --protocol icmp --remote-ip 0.0.0.0/0

# East-west between cluster nodes (default SG already allows same-SG ingress,
# but be explicit for VXLAN / kubelet / etcd / NodePort)
add_rule --remote-group default --protocol tcp --dst-port 1:65535
add_rule --remote-group default --protocol udp --dst-port 1:65535
add_rule --remote-group default --protocol icmp

openstack --insecure security group rule list default
```

### 1.4 Boot the three VMs — auto-created ports with fixed IPs

```bash
IMG=$(openstack --insecure image show "Fedora 42" -f value -c id)
NET=$(openstack --insecure network show k8s-net -f value -c id)

# Userdata — keep simple, on disk (process-substitution heredocs are fragile)
for n in cp w1 w2; do
  cat > /tmp/userdata-${n}.yaml <<EOF
#cloud-config
hostname: k8s-${n}
manage_etc_hosts: true
EOF
done

# --nic with v4-fixed-ip lets Nova create the port itself (port_security stays ON,
# SG enforcement works, TCP ingress works — unlike the pre-created-port path).
openstack --insecure server create k8s-cp \
  --flavor c1.2xlarge --image "$IMG" \
  --nic net-id="$NET",v4-fixed-ip=10.10.10.10 \
  --security-group default \
  --key-name k8s-key \
  --user-data /tmp/userdata-cp.yaml

openstack --insecure server create k8s-w1 \
  --flavor m1.large --image "$IMG" \
  --nic net-id="$NET",v4-fixed-ip=10.10.10.20 \
  --security-group default \
  --key-name k8s-key \
  --user-data /tmp/userdata-w1.yaml

openstack --insecure server create k8s-w2 \
  --flavor m1.large --image "$IMG" \
  --nic net-id="$NET",v4-fixed-ip=10.10.10.30 \
  --security-group default \
  --key-name k8s-key \
  --user-data /tmp/userdata-w2.yaml

# Wait for ACTIVE
until [ "$(openstack --insecure server list -f value -c Status | sort -u)" = "ACTIVE" ]; do
  openstack --insecure server list -c Name -c Status; echo '---'; sleep 5
done
```

### 1.5 Allowed-address-pairs — for MetalLB

Now that Nova has created the ports, add the MetalLB pool as allowed
address pairs on each one.

```bash
for n in cp w1 w2; do
  PORT_ID=$(openstack --insecure port list \
    --server k8s-${n} --network k8s-net -f value -c ID)
  openstack --insecure port set "$PORT_ID" \
    --allowed-address ip-address=10.10.10.50/29 \
    --allowed-address ip-address=10.10.10.56/30
done

# Verify the pairs are set
openstack --insecure port show \
  "$(openstack --insecure port list --server k8s-cp --network k8s-net -f value -c ID)" \
  -c port_security_enabled -c allowed_address_pairs
```

> **Note**: On this cloud, setting `allowed-address-pairs` flips
> `port_security_enabled` to `False` whether you do it at create time or
> after. We can't get the "port-security on AND custom pairs" combo —
> Neutron treats this implementation as mutually exclusive. That's fine:
> port-security off only matters for the *external → fixed-IP* TCP path
> (which is why SSH from your laptop must use the floating IP in §1.6
> instead of the fixed IP). East-west between nodes on the fixed IPs is
> unaffected, so kubeadm join, etcd, kubelet, and Flannel all work.

(`10.10.10.50/29` covers `.48-.55`; `10.10.10.56/30` covers `.56-.59`. Together
they cover the entire `.50-.59` MetalLB pool.)

### 1.6 Floating IPs + SSH

```bash
# Allocate three floating IPs
for n in cp w1 w2; do
  FIP=$(openstack --insecure floating ip create ext-net -f value -c floating_ip_address)
  openstack --insecure server add floating ip k8s-${n} "$FIP"
  echo "k8s-${n} → $FIP"
done

# Print them again in copy-paste form
openstack --insecure server list -c Name -c Networks
```

Default user on the Fedora 42 cloud image is `fedora`. Add to `~/.ssh/config`:

```
Host k8s-cp
    HostName <FIP_cp>
    User fedora
    IdentityFile ~/.ssh/k8s_openstack
    StrictHostKeyChecking accept-new
Host k8s-w1
    HostName <FIP_w1>
    User fedora
    IdentityFile ~/.ssh/k8s_openstack
    StrictHostKeyChecking accept-new
Host k8s-w2
    HostName <FIP_w2>
    User fedora
    IdentityFile ~/.ssh/k8s_openstack
    StrictHostKeyChecking accept-new
```

Then:

```bash
ssh k8s-cp ; ssh k8s-w1 ; ssh k8s-w2
```

If a VM stays unreachable, check the serial console:

```bash
openstack --insecure console log show k8s-cp | tail -40
```

---

## 2. Prepare every node (cp, w1, w2)

Run this whole block on **all three** nodes. Faithful re-run of sections
2.2–2.6 of `setup.md`. The block ends in a reboot — do `k8s-cp` last (or
run all three in parallel).

```bash
sudo dnf update -y
sudo dnf install -y vim curl wget git htop bind-utils iptables iproute-tc \
                    buildah skopeo

# /etc/hosts — every node resolves the others and the service hostnames.
# These `.local` names have NO real DNS (CoreDNS forwards to 8.8.8.8), so this
# file is the ONLY thing that resolves registry/vscode/platform.k8s.local on a
# node. cloud-init must never touch it.
#
# The instance user-data set `manage_etc_hosts: true`, which makes cloud-init's
# update_etc_hosts module rewrite /etc/hosts from a template on EVERY boot,
# wiping the lines below. A `manage_etc_hosts: false` drop-in in cloud.cfg.d is
# NOT enough — instance user-data outranks cloud.cfg.d in cloud-init's merge, so
# `true` wins again on the next reboot and the file is regenerated. Instead,
# remove the update_etc_hosts module entirely so cloud-init cannot manage the
# file regardless of the manage_etc_hosts value.
sudo sed -i '/^\s*-\s*update_etc_hosts\s*$/d' /etc/cloud/cloud.cfg
sudo tee /etc/cloud/cloud.cfg.d/99-disable-hosts.cfg <<'EOF'
manage_etc_hosts: false
EOF

sudo tee -a /etc/hosts <<'EOF'
10.10.10.10 k8s-cp
10.10.10.20 k8s-w1
10.10.10.30 k8s-w2
10.10.10.50 registry.k8s.local vscode.k8s.local platform.k8s.local
EOF

# Disable swap, SELinux, firewalld
sudo systemctl stop swap-create@zram0 2>/dev/null || true
sudo dnf remove -y zram-generator-defaults || true
sudo sed -i 's/^SELINUX=enforcing/SELINUX=disabled/' /etc/selinux/config
sudo setenforce 0 || true
sudo systemctl disable --now firewalld || true

# Kernel modules + sysctl
sudo tee /etc/modules-load.d/k8s.conf <<EOF
overlay
br_netfilter
EOF
sudo modprobe overlay && sudo modprobe br_netfilter

sudo tee /etc/sysctl.d/k8s.conf <<EOF
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF
sudo sysctl --system

# CRI-O 1.34
sudo dnf install -y cri-o1.34 containernetworking-plugins
sudo systemctl enable --now crio

# Kubernetes 1.34
sudo dnf install -y kubernetes1.34 kubernetes1.34-kubeadm kubernetes1.34-client
sudo systemctl enable --now kubelet
sudo dnf install -y python3-dnf-plugin-versionlock
sudo dnf versionlock add 'kubernetes*-1.34.*' 'cri-o1.34.*'

sudo reboot
```

Wait for all three nodes to come back up, then SSH in again. `crictl version`
should report CRI-O 1.34; `systemctl status kubelet` shows a crash loop
until step 3.

---

## 3. Initialise the cluster (on `k8s-cp` only)

```bash
sudo kubeadm config images pull
sudo kubeadm init \
  --pod-network-cidr=10.244.0.0/16 \
  --apiserver-advertise-address=10.10.10.10 \
  --control-plane-endpoint=10.10.10.10

mkdir -p $HOME/.kube
sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config
sudo chown $(id -u):$(id -g) $HOME/.kube/config

# Print the worker join command — copy it for step 4
kubeadm token create --print-join-command

# Flannel CNI
kubectl apply -f https://github.com/coreos/flannel/raw/master/Documentation/kube-flannel.yml

# Multi-node: keep the control-plane taint so only workers run application pods.
# Do NOT run the "kubectl taint ... control-plane-" command from setup.md.
```

Verify:

```bash
kubectl get nodes          # cp Ready, no workers yet
kubectl get pods -A        # flannel + system pods running
```

---

## 4. Join the workers (on `k8s-w1` and `k8s-w2`)

Paste the join command from step 3 on **each worker**:

```bash
sudo kubeadm join 10.10.10.10:6443 --token <...> \
  --discovery-token-ca-cert-hash sha256:<...>
```

Back on `k8s-cp`:

```bash
kubectl get nodes -o wide
# Expected (Nova appends .novalocal to the hostname, so node names will be FQDNs):
#   k8s-cp.novalocal   Ready   control-plane
#   k8s-w1.novalocal   Ready   <none>
#   k8s-w2.novalocal   Ready   <none>
```

The control-plane taint (NoSchedule) is already in place from `kubeadm init`,
and the `node.kubernetes.io/exclude-from-external-load-balancers` label only
exists on control-plane nodes, so MetalLB will naturally only pick worker
nodes to advertise from. Nothing to do here.

> **Node naming**: every later `nodeSelector: kubernetes.io/hostname` in this
> runbook needs the FQDN (`k8s-w1.novalocal`, not `k8s-w1`). If you'd rather
> have short names, set `KUBELET_EXTRA_ARGS="--hostname-override=k8s-w1"` in
> `/etc/sysconfig/kubelet` on each node before `kubeadm join`. We don't do
> that here — `.novalocal` is harmless.

---

## 5. Cluster add-ons (on `k8s-cp`)

### 5.1 local-path-provisioner (from `vscode-setup.md` §1.1)

```bash
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/master/deploy/local-path-storage.yaml
kubectl set image deployment/local-path-provisioner \
  local-path-provisioner=docker.io/rancher/local-path-provisioner:v0.0.32 \
  -n local-path-storage
kubectl patch storageclass local-path \
  -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
```

### 5.2 CoreDNS forward (from `vscode-setup.md` §1.2)

```bash
kubectl edit cm coredns -n kube-system
# replace:    forward . /etc/resolv.conf
# with   :    forward . 8.8.8.8
kubectl -n kube-system rollout restart deployment coredns
```

### 5.3 MetalLB — skipped on OpenStack

On this cloud we use `hostNetwork: true` on the ingress controller (§5.4)
because OpenStack floating IPs DNAT to the port's fixed IP, not to MetalLB's
advertised IP. That makes MetalLB unnecessary for ingress and there are no
other LoadBalancer services in the platform, so skip installing it.

Clone the repo onto `k8s-cp` (needed for the manifests later):

```bash
git clone https://github.com/lucaapahidean/Licenta.git ~/Licenta
cd ~/Licenta/server
git checkout claude/deploy-openstack-k8s-xae2M   # the runbook lives on this branch
```

> If you ever add a `type: LoadBalancer` service later and need MetalLB, the
> manifest is preserved at `k8s-manifests/metallb-config.yaml`; install
> MetalLB itself with the upstream `metallb-native.yaml` and apply that file.
> But it won't help the ingress controller for the reason above.

### 5.4 NGINX Ingress — hostNetwork on `k8s-w1`

OpenStack floating IPs DNAT to the **port's fixed IP**, not to whatever IP
MetalLB advertises. So if we left ingress on a MetalLB-assigned 10.10.10.50,
laptop traffic would arrive at the worker's 10.10.10.20 and find nothing
listening. The fix is `hostNetwork: true`: ingress binds directly to the
host's network interface, so it answers on whichever IP the floating IP
points to. MetalLB stops being load-bearing.

We still pin to `k8s-w1` so the floating IP attached to that node is the
single browser-facing entry point.

```bash
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.13.3/deploy/static/provider/baremetal/deploy.yaml

# Pin to k8s-w1 + switch to hostNetwork
kubectl -n ingress-nginx patch deploy ingress-nginx-controller --type='json' -p='[
  {"op": "add",     "path": "/spec/template/spec/hostNetwork", "value": true},
  {"op": "replace", "path": "/spec/template/spec/dnsPolicy",   "value": "ClusterFirstWithHostNet"},
  {"op": "add",     "path": "/spec/template/spec/nodeSelector", "value": {"kubernetes.io/hostname":"k8s-w1.novalocal"}}
]'

kubectl -n ingress-nginx rollout status deploy/ingress-nginx-controller
kubectl -n ingress-nginx get pods -o wide   # pod IP should equal k8s-w1's host IP (10.10.10.20)
```

---

## 6. Private registry (on `k8s-cp`)

```bash
cd ~/Licenta/server

# TLS — registry-cert.conf already has SAN registry.k8s.local + IP 10.10.10.50
pushd registry-setup
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout registry.key -out registry.crt \
  -config registry-cert.conf -extensions v3_req
popd

kubectl create namespace registry
kubectl create secret tls registry-tls -n registry \
  --cert=registry-setup/registry.crt --key=registry-setup/registry.key

# Registry PV is a hostPath at /mnt/registry. With multiple workers the pod
# lands on ONE of them and the PV is local to that node — pre-create the dir
# on every worker and pin the deployment to k8s-w1.
for h in k8s-w1 k8s-w2; do
  ssh fedora@$h "sudo mkdir -p /mnt/registry && sudo chmod 777 /mnt/registry"
done

kubectl apply -f k8s-manifests/registry-storage.yaml
kubectl apply -f k8s-manifests/registry-deployment.yaml
kubectl apply -f k8s-manifests/registry-ingress.yaml

kubectl patch deployment docker-registry -n registry \
  -p '{"spec":{"template":{"spec":{"nodeSelector":{"kubernetes.io/hostname":"k8s-w1.novalocal"}}}}}'

kubectl get all,pv,pvc,ingress -n registry
```

### 6.1 Trust the registry cert on every node

Run on **all three** nodes. Generated on `k8s-cp`; copy to workers first.

```bash
# On k8s-cp — distribute (use the floating-IP-resolved hostname from ~/.ssh/config)
scp ~/Licenta/server/registry-setup/registry.crt fedora@k8s-w1:/tmp/
scp ~/Licenta/server/registry-setup/registry.crt fedora@k8s-w2:/tmp/

# Then on EACH node (cp uses its local copy, workers use /tmp/registry.crt):
CRT=/tmp/registry.crt   # on cp use: CRT=~/Licenta/server/registry-setup/registry.crt

# Fedora system trust store
sudo cp $CRT /etc/pki/ca-trust/source/anchors/registry.crt
sudo update-ca-trust

# CRI-O / buildah / podman trust
sudo mkdir -p /etc/containers/certs.d/registry.k8s.local
sudo mkdir -p /etc/containers/certs.d/docker-registry.registry.svc.cluster.local:5000
sudo mkdir -p /etc/containers/certs.d/docker-registry.registry.svc:5000
sudo cp $CRT /etc/containers/certs.d/registry.k8s.local/ca.crt
sudo cp $CRT /etc/containers/certs.d/docker-registry.registry.svc.cluster.local:5000/ca.crt
sudo cp $CRT /etc/containers/certs.d/docker-registry.registry.svc:5000/ca.crt

sudo tee /etc/containers/registries.conf.d/private-registry.conf <<'EOF'
[[registry]]
location = "registry.k8s.local"
insecure = false

[[registry]]
location = "docker-registry.registry.svc.cluster.local:5000"
insecure = false

[[registry]]
location = "docker-registry.registry.svc:5000"
insecure = false
EOF

sudo systemctl restart crio
```

### 6.2 Smoke test

```bash
# On k8s-cp
curl https://registry.k8s.local/v2/                # → {}
buildah pull alpine:latest
buildah tag alpine:latest registry.k8s.local/alpine:latest
buildah push alpine:latest docker://registry.k8s.local/alpine:latest
curl https://registry.k8s.local/v2/_catalog        # → {"repositories":["alpine"]}
```

---

## 7. Deploy the vscode-server manager (on `k8s-cp`)

```bash
cd ~/Licenta/server/vscode-manager-src

# TLS
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout vscode.key -out vscode.crt \
  -config vscode-cert.conf -extensions v3_req
kubectl create secret tls vscode-server-tls --key=vscode.key --cert=vscode.crt

# Trust on the node
sudo cp vscode.crt /etc/pki/ca-trust/source/anchors/vscode.crt
sudo update-ca-trust

# Build & push the manager image(s)
cd ~/Licenta/server
bash build-vscode-manager.sh
bash build-moss-runner.sh   # only if you need the MOSS plagiarism runner

kubectl apply -f k8s-manifests/vscode-manager.yaml
kubectl apply -f k8s-manifests/evaluations-storage.yaml
kubectl get deploy,svc,ingress -l app=vscode-manager
```

---

## 8. Deploy the learning platform (on `k8s-cp`)

Make sure `uv` and `bun` are present:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
sudo dnf install -y nodejs npm
sudo npm install -g bun
```

### 8.1 TLS

```bash
cd ~/Licenta/server/learning-platform
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout platform.key -out platform.crt \
  -subj "/CN=platform.k8s.local/O=Learning Platform" \
  -addext "subjectAltName=DNS:platform.k8s.local,IP:10.10.10.50"
kubectl create secret tls platform-tls --key=platform.key --cert=platform.crt

sudo cp platform.crt /etc/pki/ca-trust/source/anchors/platform.crt
sudo update-ca-trust
```

### 8.2 App secrets

```bash
kubectl create secret generic platform-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -base64 24)" \
  --from-literal=SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  --from-literal=FIRST_SUPERUSER='admin@example.com' \
  --from-literal=FIRST_SUPERUSER_PASSWORD="$(openssl rand -base64 18)" \
  --dry-run=client -o yaml | kubectl apply -f -

# Save the generated superuser password
kubectl get secret platform-secrets -o jsonpath='{.data.FIRST_SUPERUSER_PASSWORD}' | base64 -d
echo
```

### 8.3 Build and push the images

```bash
cd ~/Licenta/server/learning-platform

buildah bud -f backend/Dockerfile -t platform-backend:latest .
buildah push platform-backend:latest docker://registry.k8s.local/platform-backend:latest

buildah bud -f frontend/Dockerfile \
  --build-arg VITE_API_URL=https://platform.k8s.local \
  -t platform-frontend:latest .
buildah push platform-frontend:latest docker://registry.k8s.local/platform-frontend:latest
```

### 8.4 Apply

```bash
kubectl apply -f k8s-manifests/platform.yaml
kubectl get pods -l app=learning-platform -w
# Expected:
#   platform-backend-...    1/1  Running
#   platform-db-...         1/1  Running
#   platform-frontend-...   1/1  Running
```

> **Postgres on multi-node**: `platform-db` uses a PVC backed by local-path,
> so data lives on whichever worker the pod first lands on. The PVC binding
> keeps the pod pinned across reboots; if that worker is **destroyed** the
> data is gone. Acceptable for coursework.

---

## 9. Laptop-side wiring

On your **Fedora** laptop. We map the service hostnames to **`k8s-w1`'s
floating IP** because that's where we pinned the ingress controller. Look it
up:

```bash
FIP_W1=$(openstack --insecure server show k8s-w1 \
  -f value -c addresses | awk -F"'" '{print $2}' | awk '{print $2}')
echo "k8s-w1 floating IP: $FIP_W1"
```

(If that one-liner gives an empty string, just grab it visually from
`openstack --insecure server list`.)

```bash
echo "$FIP_W1 registry.k8s.local vscode.k8s.local platform.k8s.local" | sudo tee -a /etc/hosts

# Trust the three certs (Fedora paths)
scp fedora@k8s-cp:~/Licenta/server/registry-setup/registry.crt /tmp/
scp fedora@k8s-cp:~/Licenta/server/vscode-manager-src/vscode.crt /tmp/
scp fedora@k8s-cp:~/Licenta/server/learning-platform/platform.crt /tmp/
sudo cp /tmp/{registry,vscode,platform}.crt /etc/pki/ca-trust/source/anchors/
sudo update-ca-trust
```

Smoke tests:

```bash
curl https://registry.k8s.local/v2/_catalog
curl -k https://vscode.k8s.local/
curl -k https://platform.k8s.local/
```

Then open `https://platform.k8s.local` in a browser. Log in as
`admin@example.com` with the password from §8.2.

> TLS hostname validation here is by **DNS SAN** (e.g.
> `DNS:registry.k8s.local`). The `IP:10.10.10.50` SAN in the cert won't
> match the floating IP, but it's not consulted — `/etc/hosts` maps the
> hostname to the floating IP, and the TLS handshake validates the DNS
> name, not the IP.

---

## 10. Daily ops cheat-sheet

```bash
# Re-deploy the backend after a code change
cd ~/Licenta/server/learning-platform
buildah bud -f backend/Dockerfile -t platform-backend:latest .
buildah push platform-backend:latest docker://registry.k8s.local/platform-backend:latest
kubectl rollout restart deployment/platform-backend

# Same for the frontend
buildah bud -f frontend/Dockerfile \
  --build-arg VITE_API_URL=https://platform.k8s.local \
  -t platform-frontend:latest .
buildah push platform-frontend:latest docker://registry.k8s.local/platform-frontend:latest
kubectl rollout restart deployment/platform-frontend

# Tear apps down (keeps the cluster)
kubectl delete -f k8s-manifests/platform.yaml
kubectl delete secret platform-tls platform-secrets

# Tear OpenStack resources down (laptop)
for s in k8s-cp k8s-w1 k8s-w2; do openstack --insecure server delete $s; done
openstack --insecure floating ip list -f value -c "Floating IP Address" \
  | xargs -n1 openstack --insecure floating ip delete
openstack --insecure router remove subnet k8s-router k8s-subnet
openstack --insecure router delete k8s-router
openstack --insecure subnet delete k8s-subnet
openstack --insecure network delete k8s-net
openstack --insecure keypair delete k8s-key
```

---

## Appendix A — Things that commonly go wrong

| Symptom                                                              | Fix                                                                                                        |
|----------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|
| `openstack ... SSL: CERTIFICATE_VERIFY_FAILED`                       | Internal CA on non-keystone endpoints — use `--insecure` or trust `/etc/pki/ca-trust/source/anchors/<ca>.crt`. |
| SSH to fixed IP gets "Connection refused" but ping works             | Don't go via the fixed IP at all on this cloud — use the floating IP attached in §1.6.                    |
| `EXTERNAL-IP` of ingress stuck on `<pending>`                        | MetalLB has no IPs from the pool to give — check `kubectl -n metallb-system get ipaddresspool default-pool`. |
| Ingress IP shows but laptop can't reach it through the FIP           | `port_security_enabled` got flipped to `False`, or the allowed-address-pairs are missing on `k8s-w1`'s port. Re-run §1.5 for that port. |
| Pod stuck in `ImagePullBackOff` from `registry.k8s.local`            | Cert not trusted on the node the pod landed on — re-run §6.1 there and `sudo systemctl restart crio`.     |
| `registry.k8s.local: Temporary failure in name resolution` after a node reboot (buildah push, ImagePullBackOff) | cloud-init's `update_etc_hosts` regenerated `/etc/hosts` and dropped the static lines. Re-append the §2 `/etc/hosts` block, then make it stick: `sudo sed -i '/^\s*-\s*update_etc_hosts\s*$/d' /etc/cloud/cloud.cfg` on every node. |
| CoreDNS pods `CrashLoopBackOff`                                      | Apply the `/etc/systemd/resolved.conf.d/stub-listener.conf` workaround from setup.md §2.7 on every node.   |
| `kubeadm join` fails with "connection refused" on 6443               | Workers couldn't reach `k8s-cp:6443` — east-west SG rule from §1.3 missing.                                |
| `platform-db` pod `Pending` forever                                  | Default StorageClass not set (`kubectl get sc`) — re-run §5.1.                                             |
| vscode-server build job OOMs                                         | Workers are 8 GB. Add a nodeSelector to pin builds to `k8s-cp` (16 GB).                                    |
