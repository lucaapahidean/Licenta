# Two-VM Setup Guide: Kubernetes Registry Server & Client

**Table of Contents**
1. Virtual Network Configuration
2. Fedora K8s Server Setup (Kubernetes Cluster + Registry)
3. Fedora K8s Clinet Setup
4. Testing & Verification

## 1. Virtual Network Configuration

### XML Configuration for virt-manager

Create a new virtual network with this configuration:

```xml
<network>
  <name>k8s-network</name>
  <forward mode='nat'>
    <nat>
      <port start='1024' end='65535'/>
    </nat>
  </forward>
  <bridge name='virbr1' stp='on' delay='0'/>
  <domain name='k8s.local'/>
  <ip address='10.10.10.1' netmask='255.255.255.0'>
    <dhcp>
      <range start='10.10.10.100' end='10.10.10.200'/>
      <host mac='<k8s-server-mac>' name='k8s-server' ip='10.10.10.10'/>
      <host mac='<k8s-client-mac>' name='k8s-client' ip='10.10.10.20'/>
    </dhcp>
  </ip>
</network>
```

## 2. Fedora K8s Server Setup (Kubernetes Cluster + Registry)

### 2.1 VM Configuration

**VM Specifications:**
- Name: `k8s-server`
- OS: Fedora Workstation 42
- RAM: 8 GB
- CPU: 4 cores
- Disk: 70 GB
- Network: 
  - NIC 1: k8s-network
  - IP: 10.10.10.10 (static via DHCP reservation)

### 2.2 Initial System Setup

```bash
# Move into the server directory
cd server

# Update system
sudo dnf update -y

# Set hostname
sudo hostnamectl set-hostname k8s-server

# Verify network configuration
ip a
# Should show 10.10.10.10 on the k8s-network interface

# Install basic tools
sudo dnf install -y vim curl wget git htop bind-utils

# Add client to /etc/hosts for convenience
echo "10.10.10.20 k8s-client" | sudo tee -a /etc/hosts
```

### 2.3 Disable Swap and Configure System

```bash
# Disable swap (required for Kubernetes)
sudo systemctl stop swap-create@zram0
sudo dnf remove -y zram-generator-defaults

# Disable SELinux
sudo sed -i 's/^SELINUX=enforcing/SELINUX=disabled/' /etc/selinux/config

# Disable firewall
sudo systemctl disable --now firewalld

# Reboot to apply changes
sudo reboot
```

### 2.4 Configure Kernel Parameters

```bash
# Load required kernel modules
sudo tee /etc/modules-load.d/k8s.conf <<EOF
overlay
br_netfilter
EOF

sudo modprobe overlay
sudo modprobe br_netfilter

# Configure sysctl parameters
sudo tee /etc/sysctl.d/k8s.conf <<EOF
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF

# Apply sysctl parameters
sudo sysctl --system

# Verify
lsmod | grep br_netfilter
lsmod | grep overlay
sysctl net.bridge.bridge-nf-call-iptables net.bridge.bridge-nf-call-ip6tables net.ipv4.ip_forward
```

### 2.5 Install Container Runtime (CRI-O)

```bash
# Install CRI-O 1.34 (matching Kubernetes 1.34)
sudo dnf install -y cri-o1.34 containernetworking-plugins

# Enable and start CRI-O
sudo systemctl enable --now crio

# Verify
sudo systemctl status crio
sudo crictl version
```

### 2.6 Install Kubernetes Components

```bash
# Install iptables and iproute-tc
sudo dnf install -y iptables iproute-tc

# Check available Kubernetes versions
sudo dnf list kubernetes1.??

# Install Kubernetes 1.34 (or latest available)
sudo dnf install -y kubernetes1.34 kubernetes1.34-kubeadm kubernetes1.34-client

# Enable kubelet (will be in crash loop until cluster init)
sudo systemctl enable --now kubelet
```

### 2.7 Initialize Kubernetes Cluster

```bash
# Pull container images (optional, init will do this automatically)
sudo kubeadm config images pull

# Initialize the cluster
sudo kubeadm init --pod-network-cidr=10.244.0.0/16

# Configure kubectl for regular user
mkdir -p $HOME/.kube
sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config
sudo chown $(id -u):$(id -g) $HOME/.kube/config

# Allow control plane to run workload pods (single-node cluster)
kubectl taint nodes --all node-role.kubernetes.io/control-plane-

# Control-plane node has the label node.kubernetes.io/exclude-from-external-load-balancers, 
# which tells MetalLB "don't use this node for external load balancing." 
# This is automatically added to control-plane nodes in Kubernetes 1.20+.
kubectl label node k8s-server node.kubernetes.io/exclude-from-external-load-balancers-

# Verify cluster
kubectl get nodes
kubectl get pods --all-namespaces

# The DNF Versionlock plugin is useful in blocking unplanned updates to Kubernetes rpms
sudo dnf versionlock add kubernetes*-1.34.* cri-o1.34.*

# Troubleshooting CrashLoopBackOff
sudo mkdir -p /etc/systemd/resolved.conf.d/
sudo cat <<EOF | sudo tee /etc/systemd/resolved.conf.d/stub-listener.conf
[Resolve]
DNSStubListener=no
EOF
```

### 2.8 Install Flannel Network Plugin

```bash
# Install Flannel
kubectl apply -f https://github.com/coreos/flannel/raw/master/Documentation/kube-flannel.yml

# Wait for all pods to be running
kubectl get pods --all-namespaces -w
# Press Ctrl+C when all pods show Running
```

### 2.9 Install MetalLB

```bash
# Install MetalLB
kubectl apply -f https://raw.githubusercontent.com/metallb/metallb/v0.15.2/config/manifests/metallb-native.yaml

# Wait for MetalLB pods to be ready
kubectl wait --namespace metallb-system \
  --for=condition=ready pod \
  --selector=app=metallb \
  --timeout=90s

pushd k8s-manifests

# Apply MetalLB configuration
kubectl apply -f metallb-config.yaml

# Verify
kubectl get ipaddresspools -n metallb-system
kubectl get l2advertisements -n metallb-system

popd
```

### 2.10 Install NGINX Ingress Controller

```bash
# Install NGINX Ingress Controller
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.13.3/deploy/static/provider/baremetal/deploy.yaml

# Patch to use LoadBalancer instead of NodePort
kubectl patch svc ingress-nginx-controller -n ingress-nginx -p '{"spec": {"type": "LoadBalancer"}}'

# Wait for external IP
kubectl get svc -n ingress-nginx -w
# Press Ctrl+C when EXTERNAL-IP shows (should be 10.10.10.50)

# Verify
kubectl get svc -n ingress-nginx ingress-nginx-controller
```

### 2.11 Install buildah and skopeo

```bash
# Install build tools
sudo dnf install -y buildah skopeo

# Verify
buildah --version
skopeo --version
```

### 2.12 Generate self-signed TLS Certificate with SANs

```bash
pushd registry-setup

# Generate certificate
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout registry.key \
  -out registry.crt \
  -config registry-cert.conf \
  -extensions v3_req

popd
```

### 2.13 Deploy Private Registry

```bash
pushd registry-setup

# Create registry namespace
kubectl create namespace registry

# Create Kubernetes TLS secret
kubectl create secret tls registry-tls -n registry \
  --cert=registry.crt \
  --key=registry.key

popd

pushd k8s-manifests

# Create storage directory
sudo mkdir -p /mnt/registry
sudo chmod 777 /mnt/registry

# Apply all manifests
kubectl apply -f registry-storage.yaml
kubectl apply -f registry-deployment.yaml
kubectl apply -f registry-ingress.yaml

popd

# Verify deployment
kubectl get all -n registry
kubectl get ingress -n registry
kubectl get pv,pvc -n registry
```

### 2.14 Configure Server to Use Registry

```bash
# Add registry to /etc/hosts
echo "10.10.10.50 registry.k8s.local" | sudo tee -a /etc/hosts

pushd registry-setup

# Install certificate in system trust store
sudo cp registry.crt /etc/pki/ca-trust/source/anchors/registry.crt
sudo update-ca-trust

# Configure CRI-O to trust the registry
sudo mkdir -p /etc/containers/certs.d/registry.k8s.local
sudo mkdir -p /etc/containers/certs.d/docker-registry.registry.svc.cluster.local:5000
sudo mkdir -p /etc/containers/certs.d/docker-registry.registry.svc:5000

sudo cp registry.crt /etc/containers/certs.d/registry.k8s.local/ca.crt
sudo cp registry.crt /etc/containers/certs.d/docker-registry.registry.svc.cluster.local:5000/ca.crt
sudo cp registry.crt /etc/containers/certs.d/docker-registry.registry.svc:5000/ca.crt

popd

# Create registry configuration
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

# Restart CRI-O
sudo systemctl restart crio

# Verify CRI-O status
sudo systemctl status crio
```

### 2.15 Test Registry from Server

```bash
# Test registry API
curl https://registry.k8s.local/v2/

# Should return: {}

# Pull and push test image
buildah pull alpine:latest
buildah tag alpine:latest registry.k8s.local/alpine:latest
buildah push alpine:latest docker://registry.k8s.local/alpine:latest

# Verify in registry
curl https://registry.k8s.local/v2/_catalog
curl https://registry.k8s.local/v2/alpine/tags/list

# Test with CRI-O
sudo crictl pull registry.k8s.local/alpine:latest

# Verify images
sudo crictl images | grep registry.k8s.local

# Test with Kubernetes
kubectl run test-alpine \
  --image=registry.k8s.local/alpine:latest \
  --restart=Never \
  --command -- sleep 3600

# Check pod status
kubectl get pod test-alpine

# Check events
kubectl describe pod test-alpine

# Clean up test pod
kubectl delete pod test-alpine
```

## 3. Fedora K8s Clinet Setup

### 3.1 VM Configuration

**VM Specifications:**
- Name: `k8s-client`
- OS: Fedora Workstation 42
- RAM: 4 GB
- CPU: 2 cores
- Disk: 30 GB
- Network: 
  - NIC 1: k8s-network
  - IP: 10.10.10.20 (static via DHCP reservation)

### 3.2 Initial System Setup

```bash
# Move into the client directory
cd client

# Update system
sudo dnf update -y

# Set hostname
sudo hostnamectl set-hostname k8s-client

# Verify network configuration
ip a
# Should show 10.10.10.20 on the k8s-network interface

# Test connectivity to server
ping -c 4 10.10.10.10

# Add server and registry to /etc/hosts
sudo tee -a /etc/hosts <<'EOF'
10.10.10.10 k8s-server
10.10.10.50 registry.k8s.local
EOF

# Install basic tools
sudo dnf install -y vim curl wget git htop bind-utils
```

### 3.3 Install Container Tools

```bash
# Install buildah, podman, and skopeo
sudo dnf install -y buildah podman skopeo

# Verify installation
buildah --version
podman --version
skopeo --version
```

### 3.4 Obtain Registry Certificate

```bash
# On server, display the certificate:
cat registry-setup/registry.crt

# On client, save it to a file
vim registry.crt
# Paste the certificate content and save
```

### 3.5 Install Certificate on Client

```bash
# Install in system trust store
sudo cp registry.crt /etc/pki/ca-trust/source/anchors/registry.crt
sudo update-ca-trust

# Verify certificate is trusted
trust list | grep registry

# Configure for buildah/podman/skopeo
sudo mkdir -p /etc/containers/certs.d/registry.k8s.local
sudo cp ~/registry.crt /etc/containers/certs.d/registry.k8s.local/ca.crt

# Create registry configuration
sudo tee /etc/containers/registries.conf.d/private-registry.conf <<'EOF'
[[registry]]
location = "registry.k8s.local"
insecure = false
EOF

# Verify configuration
cat /etc/containers/registries.conf.d/private-registry.conf
ls -la /etc/containers/certs.d/registry.k8s.local/
```

### 3.6 Test Registry Access from Client

```bash
# Test API access
curl https://registry.k8s.local/v2/

# Should return: {}

# Test catalog
curl https://registry.k8s.local/v2/_catalog

# Should show: {"repositories":["alpine"]}

# Test with skopeo
skopeo inspect docker://registry.k8s.local/alpine:latest

# Test pull with podman
podman pull registry.k8s.local/alpine:latest

# Verify
podman images | grep registry.k8s.local
```

### 3.7 Test Push to Registry from Client

```bash
# Create a test application
mkdir -p ~/test-app
pushd ~/test-app

# Create Dockerfile
cat > Dockerfile <<'EOF'
FROM alpine:latest
RUN apk add --no-cache curl
CMD ["sh", "-c", "echo 'Hello from client!'; sleep 3600"]
EOF

# Build with buildah
buildah build -t test-app:v1 .

popd

# Tag for registry
buildah tag test-app:v1 registry.k8s.local/test-app:v1

# Push to registry
buildah push test-app:v1 docker://registry.k8s.local/test-app:v1

# Verify in registry
curl https://registry.k8s.local/v2/_catalog
curl https://registry.k8s.local/v2/test-app/tags/list

# Should show the new image
```

### 3.8 Enable deletion in the registry

By default, the registry does not allow deleting images. To enable this:

```bash
kubectl patch deployment docker-registry -n registry --type='json' -p='[
  {
    "op": "add",
    "path": "/spec/template/spec/containers/0/env/-",
    "value": {
      "name": "REGISTRY_STORAGE_DELETE_ENABLED",
      "value": "true"
    }
  }
]'
```

## 4. AI Learning tutor integration (optional)

The `ai-learning` VS Code extension adds a Gemma-backed Socratic tutor that a
professor can enable **per assignment**. The agents run as a single in-cluster
`adk-agents` service; enabled assignments install the extension into each student
workspace at launch and scope its course-material citations to that assignment.

**Architecture:** student workspace pods reach the in-cluster `adk-agents`
service for the planner/provocateur/feedback agents, the FIM code-fill (proxied,
so the OpenAI key never enters a student pod and it works even when the
assignment blocks internet egress), and to download the extension VSIX. The
agents service reaches the Gemma vLLM endpoint from
[`../ai-learning/GEMMA.md`](../ai-learning/GEMMA.md).

### 4.1 Prerequisites

1. **Gemma reachability** — the Gemma vLLM endpoint lives on `10.13.0.101`, bound
   to that host's `127.0.0.1:8003`, and is reached over a VPN. It is exposed to
   the cluster through a small tunnel chain (see *How traffic flows* below), and
   the `adk-agents` pod reaches it via the in-cluster **`forti-tunnel` ClusterIP
   Service**. `k8s-manifests/adk-agents.yaml` already sets
   `GEMMA_API_BASE: http://forti-tunnel.default.svc.cluster.local:8003/v1` — do
   **not** point it at `10.13.0.101` directly (only `k8s-cp` can reach that).

   Smoke-test from the control plane (the ssh `-L` listener is bound to
   `10.10.10.10`, not loopback, so use the node IP):

   ```bash
   curl http://10.10.10.10:8003/v1/chat/completions \
     -H "Content-Type: application/json" \
     -d '{"model":"google/gemma-4-31B-it",
          "messages":[{"role":"user","content":"ping"}],"max_tokens":8}'
   ```
2. **OpenAI key secret** (FIM proxy + PDF embeddings):
   ```bash
   kubectl create secret generic adk-agents-secrets \
     --from-literal=OPENAI_API_KEY=sk-... \
     --from-literal=GEMMA_API_KEY=EMPTY
   ```

### 4.2 Build & deploy

The image is built from the **sibling `ai-learning` repo** (its `agents/Dockerfile`
also packages the extension VSIX). Clone it next to this repo, then:

```bash
cd server
# builds registry.k8s.local/adk-agents:latest (override AI_LEARNING_DIR if needed)
./build-adk-agents.sh
# the vscode-manager ConfigMap now also carries ADK_AGENTS_URL / AI_LEARNING_MODEL:
./build-vscode-manager.sh
```

Apply the backend DB migration (adds `ai_tutor_enabled` /
`course_materials_uploaded` to assignments) the usual way (`alembic upgrade head`
via the backend prestart).

### 4.3 Per-assignment usage (professor)

1. In the assignment's **Settings → Edit**, tick **Enable AI tutor**.
2. Upload a course-material archive (`.zip`/`.tar.gz` of PDFs, or a single
   `.pdf`) in the same dialog — it is forwarded to `adk-agents` and indexed under
   the assignment's scope.
3. Students who launch a workspace for that assignment get the tutor
   pre-installed and configured.

### 4.4 How traffic flows (Gemma tunnel)

The Gemma stream is wrapped in three nested tunnels on its way out of the
cluster. There are three components in play:

| Where | What's listening | Notes |
|---|---|---|
| `10.13.0.101` | the real vLLM service, bound to `127.0.0.1:8003` | why the manual flow needs `ssh -L …:localhost:8003` |
| `k8s-cp` | `ssh`/`autossh` listening on `10.10.10.10:8003` | bound to the node IP, **not** `0.0.0.0` |
| cluster | `Service forti-tunnel` (ClusterIP) + a hand-written EndpointSlice → `10.10.10.10:8003` | what pods resolve |

From a worker pod (e.g. the `adk-agents` pod on `k8s-w1`):

```
pod ──TCP──> forti-tunnel ClusterIP:8003
        (1) CoreDNS resolves forti-tunnel.default.svc → ClusterIP
        (2) kube-proxy DNATs ClusterIP:8003 → 10.10.10.10:8003 (+ masquerade src)
        ▼
   k8s-cp:10.10.10.10:8003   (the ssh -L listener)
        (3) ssh forwards the bytes through the SSH channel, riding ppp0 (VPN)
        ▼
   sshd on 10.13.0.101 ──> 127.0.0.1:8003   (the real service)
```

The 8003 stream is therefore: **your TCP** inside an **SSH channel**
(`ssh -L → 10.13.0.101:22`) inside the **PPP-over-TLS VPN**
(`ppp0 → 213.177.4.166:4443`) out `ens3`. The gateway pin matters: the SSH route
to `10.13.0.101` goes over `ppp0`, but the VPN's own encrypted packets to
`213.177.4.166:4443` must go out `ens3` — otherwise the outer layer loops back
into the middle layer and the stack stalls.

From `k8s-cp` itself, just connect to `10.10.10.10:8003` directly (not
`localhost:8003` — the listener isn't bound to loopback).

## 5. Summary

### Network Architecture

```
┌────────────────────────────────────────────────────────────┐
│ Virtual Network: k8s-network (10.10.10.0/24)               │
│ NAT Mode - Bridge: virbr1                                  │
├────────────────────────────────────────────────────────────┤
│                                                            │
│  ┌────────────────────────┐       ┌─────────────────────┐  │
│  │  Fedora Server         │       │ Fedora Workstation  │  │
│  │  k8s-server            │       │ k8s-client          │  │
│  │  10.10.10.10           │◄──────┤ 10.10.10.20         │  │
│  │                        │       │                     │  │
│  │ Components:            │       │ Components:         │  │
│  │ - Kubernetes 1.34      │       │ - buildah           │  │
│  │ - CRI-O 1.34           │       │ - podman            │  │
│  │ - Flannel CNI          │       │ - skopeo            │  │
│  │ - MetalLB              │       │                     │  │
│  │   Pool: .50-.59        │       │ Actions:            │  │
│  │ - NGINX Ingress        │       │ - Build images      │  │
│  │   IP: 10.10.10.50      │       │ - Push to registry  │  │
│  │ - Private Registry     │       │ - Test access       │  │
│  │   registry.k8s.local   │       │                     │  │
│  └────────────────────────┘       └─────────────────────┘  │
│                                                            │
└────────────────────────────────────────────────────────────┘
```

### Key Information

**Network Configuration:**
- Network: 10.10.10.0/24
- Gateway: 10.10.10.1
- Server: 10.10.10.10
- Client: 10.10.10.20
- MetalLB Pool: 10.10.10.50 - 10.10.10.59
- Ingress IP: 10.10.10.50 (first from pool)
- Registry URL: https://registry.k8s.local (10.10.10.50)

This setup provides a complete, production-like environment for developing and testing Kubernetes-based educational platforms with proper separation between server and client roles!