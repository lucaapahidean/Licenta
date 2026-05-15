# OpenStack Deployment Runbook

End-to-end runbook to deploy the full stack (Kubernetes cluster + private registry
+ vscode-server manager + learning platform) on the FSISC OpenStack tenant.

Topology chosen: **1 control plane + 2 workers**, all **Ubuntu 24.04 LTS**, on a
private project network `10.10.10.0/24`. Access from your laptop is via the
OpenVPN tunnel (`client.ovpn`) — no floating IPs are required as long as the VPN
routes the tenant network. If it does not, see
[Appendix A](#appendix-a-floating-ip-fallback).

| Node          | Flavor       | vCPU / RAM / Disk     | Fixed IP       |
|---------------|--------------|------------------------|----------------|
| `k8s-cp`      | `c1.2xlarge` | 16 / 16 GB / 160 GB   | `10.10.10.10`  |
| `k8s-w1`      | `m1.large`   | 4 / 8 GB / 80 GB      | `10.10.10.20`  |
| `k8s-w2`      | `m1.large`   | 4 / 8 GB / 80 GB      | `10.10.10.30`  |

Total quota use: 24 vCPU / 32 GB RAM / 320 GB — well inside the 32 vCPU / 160 GB
project cap.

> The local-libvirt guide (`setup.md`) used a 10.10.10.0/24 network with MetalLB
> advertising 10.10.10.50–10.10.10.59 as service IPs. We deliberately keep the
> **same** addressing on OpenStack so every certificate (`registry.k8s.local`
> 10.10.10.50, etc.) and every manifest (`metallb-config.yaml`) works unchanged.

> **Why Ubuntu and not Fedora**: The Fedora 42 cloud image on this OpenStack
> ships with an sshd that does not reliably listen on the tenant interface
> after first boot. Ubuntu 24.04 is the battle-tested image for this cloud
> and avoids that whole class of problems. All package names below assume
> Ubuntu/`apt`; if you ever swap distro, every section under "Prepare every
> node" needs to be revisited.

---

## 0. Prerequisites on your laptop

```bash
# OpenStack CLI
pip install --user python-openstackclient

# Source the credentials
cd ~/Documents/DEMO
source app-cred-cli-access-openrc.sh
openstack token issue          # smoke test — must succeed
```

**TLS to internal endpoints**: Keystone has a public FQDN cert, but Nova/Neutron/
Glance use an internal CA you don't trust. Every command below uses
`--insecure`. If you'd rather not, persist the flag for the session:

```bash
alias openstack='openstack --insecure'
```

Bring the VPN tunnel up in another terminal and keep it up:

```bash
sudo openvpn --config client.ovpn
```

Once the VPN is up, confirm it gives you a route into the tenant. After
step 1.5 you should be able to `ping 10.10.10.10` from your laptop.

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

# Allocation pool leaves .10/.20/.30 free for static node ports and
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

### 1.3 Security group

```bash
openstack --insecure security group create k8s-sg \
  --description "K8s cluster + MetalLB + Ingress"

# East-west: open everything within the SG
openstack --insecure security group rule create k8s-sg --remote-group k8s-sg --protocol tcp --dst-port 1:65535
openstack --insecure security group rule create k8s-sg --remote-group k8s-sg --protocol udp --dst-port 1:65535
openstack --insecure security group rule create k8s-sg --remote-group k8s-sg --protocol icmp

# Ingress from anywhere reachable via the VPN
for port in 22 80 443 6443 8472; do
  openstack --insecure security group rule create k8s-sg \
    --protocol tcp --dst-port ${port}:${port} --remote-ip 0.0.0.0/0
done
openstack --insecure security group rule create k8s-sg --protocol icmp --remote-ip 0.0.0.0/0
openstack --insecure security group rule create k8s-sg \
  --protocol tcp --dst-port 30000:32767 --remote-ip 0.0.0.0/0
```

### 1.4 Pre-create ports — pinned IPs **and** allowed-address-pairs

Neutron's port-security drops packets sourced from any IP not bound to a port,
so MetalLB's ARP-announced pool IPs would be silently dropped. We solve it by
adding `allowed-address-pairs` covering the entire `.50–.59` range on every
node port.

```bash
for n in cp w1 w2; do
  case $n in
    cp) ip=10.10.10.10 ;;
    w1) ip=10.10.10.20 ;;
    w2) ip=10.10.10.30 ;;
  esac
  openstack --insecure port create \
    --network k8s-net \
    --fixed-ip subnet=k8s-subnet,ip-address=${ip} \
    --security-group k8s-sg \
    --allowed-address ip-address=10.10.10.50/29 \
    --allowed-address ip-address=10.10.10.56/30 \
    k8s-${n}-port
done
```

(`10.10.10.50/29` covers `.48-.55`; `10.10.10.56/30` covers `.56-.59`. Together
they cover the entire `.50-.59` MetalLB pool.)

> **Note**: On this cloud, `--allowed-address` at port-create time appears to
> set `port_security_enabled: False`. That's fine for our purposes (and even
> safer than relying on SGs alone, because nothing is filtered), but be aware
> the SG rules in 1.3 are belt-and-braces, not load-bearing. Verify with
> `openstack --insecure port show k8s-cp-port -c port_security_enabled` if
> you want to be sure.

### 1.5 Boot the three VMs

```bash
IMG=$(openstack --insecure image show "Ubuntu 24.04 LTS" -f value -c id)

# Userdata files — keeping them on disk is much more reliable than process
# substitution, which some shells/locales mangle.
for n in cp w1 w2; do
  cat > /tmp/userdata-${n}.yaml <<EOF
#cloud-config
hostname: k8s-${n}
manage_etc_hosts: true
package_update: true
EOF
done

openstack --insecure server create k8s-cp \
  --flavor c1.2xlarge --image "$IMG" --port k8s-cp-port --key-name k8s-key \
  --user-data /tmp/userdata-cp.yaml

openstack --insecure server create k8s-w1 \
  --flavor m1.large --image "$IMG" --port k8s-w1-port --key-name k8s-key \
  --user-data /tmp/userdata-w1.yaml

openstack --insecure server create k8s-w2 \
  --flavor m1.large --image "$IMG" --port k8s-w2-port --key-name k8s-key \
  --user-data /tmp/userdata-w2.yaml

# Wait for ACTIVE
watch -n 3 openstack --insecure server list
```

### 1.6 SSH in over the VPN

Default user on the Ubuntu 24.04 cloud image is `ubuntu`.

```bash
ssh -i ~/.ssh/k8s_openstack ubuntu@10.10.10.10   # cp
ssh -i ~/.ssh/k8s_openstack ubuntu@10.10.10.20   # w1
ssh -i ~/.ssh/k8s_openstack ubuntu@10.10.10.30   # w2
```

Optional — add to `~/.ssh/config` on your laptop so you don't have to type the
flags every time:

```
Host 10.10.10.10 10.10.10.20 10.10.10.30 k8s-cp k8s-w1 k8s-w2
    User ubuntu
    IdentityFile ~/.ssh/k8s_openstack
    StrictHostKeyChecking accept-new
```

If a VM stays unreachable, see the serial console:

```bash
openstack --insecure console log show k8s-cp | tail -40
```

---

## 2. Prepare every node (cp, w1, w2)

Run this whole block on **all three** nodes. It installs CRI-O 1.34, kubeadm
1.34, and the few utilities the platform-side scripts assume. The block ends
in a reboot — do `k8s-cp` last (or run all three in parallel).

```bash
sudo apt-get update
sudo apt-get install -y vim curl wget git htop dnsutils iptables \
                        software-properties-common ca-certificates gpg \
                        socat conntrack ebtables ethtool \
                        buildah skopeo

# /etc/hosts — every node resolves the others and the service hostnames
sudo tee -a /etc/hosts <<'EOF'
10.10.10.10 k8s-cp
10.10.10.20 k8s-w1
10.10.10.30 k8s-w2
10.10.10.50 registry.k8s.local vscode.k8s.local platform.k8s.local
EOF

# Swap (Ubuntu cloud image already has none, but be explicit)
sudo swapoff -a
sudo sed -i '/ swap / s/^/#/' /etc/fstab

# Firewall (not running by default on Ubuntu Cloud — disable for good measure)
sudo systemctl disable --now ufw 2>/dev/null || true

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

# APT keyrings for the official Kubernetes and CRI-O community repos
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.34/deb/Release.key \
  | sudo gpg --dearmor -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
curl -fsSL https://pkgs.k8s.io/addons:/cri-o:/stable:/v1.34/deb/Release.key \
  | sudo gpg --dearmor -o /etc/apt/keyrings/cri-o-apt-keyring.gpg

echo "deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.34/deb/ /" \
  | sudo tee /etc/apt/sources.list.d/kubernetes.list
echo "deb [signed-by=/etc/apt/keyrings/cri-o-apt-keyring.gpg] https://pkgs.k8s.io/addons:/cri-o:/stable:/v1.34/deb/ /" \
  | sudo tee /etc/apt/sources.list.d/cri-o.list

sudo apt-get update
sudo apt-get install -y cri-o kubelet kubeadm kubectl

# Pin versions — the apt-equivalent of dnf versionlock
sudo apt-mark hold cri-o kubelet kubeadm kubectl

sudo systemctl enable --now crio
sudo systemctl enable --now kubelet

sudo reboot
```

Wait for all three nodes to come back up, then SSH in again. `crictl version`
should now report CRI-O 1.34, and `systemctl status kubelet` will show it in a
crash loop — that's expected until step 3.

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

# Print the worker join command and copy it for step 4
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

Paste the join command printed at the end of step 3 on **each worker**:

```bash
sudo kubeadm join 10.10.10.10:6443 --token <...> \
  --discovery-token-ca-cert-hash sha256:<...>
```

Back on `k8s-cp`:

```bash
kubectl get nodes -o wide
# Expected:
#   k8s-cp   Ready   control-plane
#   k8s-w1   Ready   <none>
#   k8s-w2   Ready   <none>

# Allow MetalLB / ingress to schedule on the workers
kubectl label node k8s-w1 node.kubernetes.io/exclude-from-external-load-balancers-
kubectl label node k8s-w2 node.kubernetes.io/exclude-from-external-load-balancers-
```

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

### 5.3 MetalLB

```bash
kubectl apply -f https://raw.githubusercontent.com/metallb/metallb/v0.15.2/config/manifests/metallb-native.yaml
kubectl wait --namespace metallb-system --for=condition=ready pod \
  --selector=app=metallb --timeout=120s

# Clone the repo onto k8s-cp first
git clone https://github.com/lucaapahidean/Licenta.git ~/Licenta
cd ~/Licenta/server

kubectl apply -f k8s-manifests/metallb-config.yaml
kubectl get ipaddresspools,l2advertisements -n metallb-system
```

> **OpenStack gotcha — verify this works**:
> The `allowed-address-pairs` set on the Neutron ports in step 1.4 is what
> lets MetalLB's gratuitous ARPs leave the hypervisor. If `EXTERNAL-IP` on
> the ingress service in step 5.4 stays `<pending>`, or shows but is
> unreachable from your laptop, the most likely cause is a missing
> address-pair entry. Re-check:
> ```bash
> openstack --insecure port show k8s-w1-port -c allowed_address_pairs
> ```

### 5.4 NGINX Ingress

```bash
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.13.3/deploy/static/provider/baremetal/deploy.yaml
kubectl patch svc ingress-nginx-controller -n ingress-nginx \
  -p '{"spec":{"type":"LoadBalancer"}}'
kubectl get svc -n ingress-nginx ingress-nginx-controller -w
# Wait for EXTERNAL-IP=10.10.10.50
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

# Registry PV is a hostPath at /mnt/registry. With multiple worker nodes the
# registry pod lands on ONE of them and the PV is local to that node — so
# pre-create the directory on every worker AND pin the pod with a nodeSelector.
for h in k8s-w1 k8s-w2; do
  ssh ubuntu@$h "sudo mkdir -p /mnt/registry && sudo chmod 777 /mnt/registry"
done

kubectl apply -f k8s-manifests/registry-storage.yaml
kubectl apply -f k8s-manifests/registry-deployment.yaml
kubectl apply -f k8s-manifests/registry-ingress.yaml

# Pin the registry to k8s-w1 so its hostPath PV stays put across restarts
kubectl patch deployment docker-registry -n registry \
  -p '{"spec":{"template":{"spec":{"nodeSelector":{"kubernetes.io/hostname":"k8s-w1"}}}}}'

kubectl get all,pv,pvc,ingress -n registry
```

### 6.1 Trust the registry cert on every node — **Ubuntu paths**

Run on **all three** nodes. The cert was generated on `k8s-cp`; copy it to the
workers first.

```bash
# On k8s-cp — distribute
scp ~/Licenta/server/registry-setup/registry.crt ubuntu@k8s-w1:/tmp/
scp ~/Licenta/server/registry-setup/registry.crt ubuntu@k8s-w2:/tmp/

# Then, on EACH node (cp uses its local copy, workers use /tmp/registry.crt):
CRT=/tmp/registry.crt   # on cp use: CRT=~/Licenta/server/registry-setup/registry.crt

# Ubuntu system trust store
sudo cp $CRT /usr/local/share/ca-certificates/registry.crt
sudo update-ca-certificates

# CRI-O / buildah / podman trust (same path on both distros)
sudo mkdir -p /etc/containers/certs.d/registry.k8s.local
sudo mkdir -p /etc/containers/certs.d/docker-registry.registry.svc.cluster.local:5000
sudo mkdir -p /etc/containers/certs.d/docker-registry.registry.svc:5000
sudo cp $CRT /etc/containers/certs.d/registry.k8s.local/ca.crt
sudo cp $CRT /etc/containers/certs.d/docker-registry.registry.svc.cluster.local:5000/ca.crt
sudo cp $CRT /etc/containers/certs.d/docker-registry.registry.svc:5000/ca.crt

sudo mkdir -p /etc/containers/registries.conf.d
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

# Trust on the node (Ubuntu)
sudo cp vscode.crt /usr/local/share/ca-certificates/vscode.crt
sudo update-ca-certificates

# Build & push the manager image(s)
cd ~/Licenta/server
bash build-vscode-manager.sh
bash build-moss-runner.sh   # only if you need the MOSS plagiarism runner

# Deploy
kubectl apply -f k8s-manifests/vscode-manager.yaml
kubectl apply -f k8s-manifests/evaluations-storage.yaml
kubectl get deploy,svc,ingress -l app=vscode-manager
```

---

## 8. Deploy the learning platform (on `k8s-cp`)

Make sure `uv` and `bun` are present on `k8s-cp`:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# Node.js LTS via NodeSource
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt-get install -y nodejs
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

# Trust on the node (Ubuntu)
sudo cp platform.crt /usr/local/share/ca-certificates/platform.crt
sudo update-ca-certificates
```

### 8.2 App secrets

```bash
kubectl create secret generic platform-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -base64 24)" \
  --from-literal=SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  --from-literal=FIRST_SUPERUSER='admin@example.com' \
  --from-literal=FIRST_SUPERUSER_PASSWORD="$(openssl rand -base64 18)" \
  --dry-run=client -o yaml | kubectl apply -f -

# Save the generated superuser password so you can actually log in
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
# Expected steady state:
#   platform-backend-...    1/1  Running
#   platform-db-...         1/1  Running
#   platform-frontend-...   1/1  Running
```

> **Postgres on multi-node**: `platform-db` uses a PVC backed by local-path,
> so its data lives on whichever worker the pod first lands on. The PVC
> binding keeps the pod pinned across reboots, but if that worker is
> **destroyed** the data is gone. Acceptable for coursework; swap the
> StorageClass for Cinder/NFS if this matters.

---

## 9. Laptop-side wiring

On your **Fedora** laptop (with the VPN up):

```bash
sudo tee -a /etc/hosts <<'EOF'
10.10.10.50 registry.k8s.local vscode.k8s.local platform.k8s.local
EOF

# Trust the three certs so the browser stops complaining (Fedora paths)
scp -i ~/.ssh/k8s_openstack ubuntu@10.10.10.10:~/Licenta/server/registry-setup/registry.crt /tmp/
scp -i ~/.ssh/k8s_openstack ubuntu@10.10.10.10:~/Licenta/server/vscode-manager-src/vscode.crt /tmp/
scp -i ~/.ssh/k8s_openstack ubuntu@10.10.10.10:~/Licenta/server/learning-platform/platform.crt /tmp/
sudo cp /tmp/{registry,vscode,platform}.crt /etc/pki/ca-trust/source/anchors/
sudo update-ca-trust
```

Smoke tests from the laptop:

```bash
curl https://registry.k8s.local/v2/_catalog
curl -k https://vscode.k8s.local/             # vscode-manager UI
curl -k https://platform.k8s.local/           # learning platform
```

Open `https://platform.k8s.local` in a browser and log in as
`admin@example.com` with the password printed back in step 8.2.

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

# Tear it all down (keeps the cluster, removes the apps)
kubectl delete -f k8s-manifests/platform.yaml
kubectl delete secret platform-tls platform-secrets

# Tear OpenStack resources down (laptop)
for s in k8s-cp k8s-w1 k8s-w2; do openstack --insecure server delete $s; done
for p in k8s-cp-port k8s-w1-port k8s-w2-port; do openstack --insecure port delete $p; done
openstack --insecure router remove subnet k8s-router k8s-subnet
openstack --insecure router delete k8s-router
openstack --insecure subnet delete k8s-subnet
openstack --insecure network delete k8s-net
openstack --insecure security group delete k8s-sg
openstack --insecure keypair delete k8s-key
```

---

## Appendix A — Floating IP fallback

If the VPN does **not** route 10.10.10.0/24 (test with
`ping 10.10.10.10` from the laptop after step 1.5; if it fails, you need
this), attach a floating IP to the control-plane node:

```bash
FIP=$(openstack --insecure floating ip create ext-net -f value -c floating_ip_address)
openstack --insecure server add floating ip k8s-cp $FIP
echo "Floating IP: $FIP"
```

Then:

- SSH to the cp via `$FIP` instead of `10.10.10.10`.
- Allocate a second floating IP and attach it to `k8s-w1`, then add
  `${FIP_w1} registry.k8s.local vscode.k8s.local platform.k8s.local` to
  the laptop's `/etc/hosts` instead of `10.10.10.50`.
- Note this only works if the ingress controller pod is also pinned to
  `k8s-w1`:
  ```bash
  kubectl -n ingress-nginx patch deploy ingress-nginx-controller \
    -p '{"spec":{"template":{"spec":{"nodeSelector":{"kubernetes.io/hostname":"k8s-w1"}}}}}'
  ```

---

## Appendix B — Things that commonly go wrong

| Symptom                                                              | Fix                                                                                                        |
|----------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|
| `openstack ... SSL: CERTIFICATE_VERIFY_FAILED`                       | Internal CA on non-keystone endpoints — use `--insecure` or trust `/etc/pki/ca-trust/source/anchors/<ca>.crt`. |
| `EXTERNAL-IP` of ingress stuck on `<pending>`                        | MetalLB speaker logs will say "no addresses available" → wrong namespace, or `allowed-address-pairs` missing on the Neutron ports (step 1.4). |
| Ingress IP shows but laptop can't reach it                           | Port-security: re-verify `openstack --insecure port show k8s-w1-port -c allowed_address_pairs` contains the .50–.59 range. |
| Pod stuck in `ImagePullBackOff` from `registry.k8s.local`            | Cert not trusted on the node the pod landed on — re-run step 6.1 there and `sudo systemctl restart crio`. |
| CoreDNS pods `CrashLoopBackOff`                                      | Re-check step 5.2 was applied; on Ubuntu cloud images systemd-resolved is **not** running by default so the original `/etc/systemd/resolved.conf.d/stub-listener.conf` workaround from setup.md is unnecessary. |
| `kubeadm join` fails with "connection refused" on 6443               | Workers couldn't reach `k8s-cp:6443` — check the SG east-west rules from step 1.3.                          |
| `platform-db` pod `Pending` forever                                  | Default StorageClass not set (`kubectl get sc`) — re-run §5.1.                                             |
| vscode-server build job OOMs                                         | Workers are 8 GB. Edit the Job to set memory limits, or use a nodeSelector to pin builds to the cp (16 GB).|
| Cloud-init `runcmd` doesn't fire                                     | First-boot only: `sudo cloud-init clean --logs && sudo cloud-init init && sudo cloud-init modules --mode=final`. |
