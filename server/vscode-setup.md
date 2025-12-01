# VS Code Server On-Demand Setup Guide

This guide documents the implementation of the "VS Code Server On-Demand" system on the Fedora Kubernetes cluster established in `setup.md`.

## Overview

The system provides on-demand VS Code Server instances with full devcontainer support:

1. **Client** uploads a workspace with `.devcontainer` configuration
2. **Manager** triggers a Kubernetes Job to build the devcontainer image
3. **Build Job** uses devcontainer CLI to:
   - Build the base environment from the Dockerfile
   - Apply devcontainer features (Python, Node.js, Docker-in-Docker, etc.)
   - Install VS Code Server CLI
   - Install VS Code extensions
   - Bake the workspace source code into the image
4. **Image** is pushed to the internal private registry
5. **Manager** deploys a Pod using that image, accessible via HTTPS with a unique token

## 1. Infrastructure Configuration

These steps were required to fix specific Kubeadm/Fedora/CRI-O issues and configure secure access.

### 1.1 Storage Provisioner

Kubeadm does not include a default storage class. We used `local-path-provisioner`.

```bash
# Install Provisioner
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/master/deploy/local-path-storage.yaml

# Fix CRI-O Image Pull Error (short name enforcement)
kubectl set image deployment/local-path-provisioner \
  local-path-provisioner=docker.io/rancher/local-path-provisioner:v0.0.32 \
  -n local-path-storage

# Set as Default Storage Class
kubectl patch storageclass local-path -p '{"metadata": {"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
````

### 1.2 DNS Resolution (Server Side)

Fixes pods being unable to resolve external domains (like Microsoft updates) via CoreDNS.

```bash
# Edit CoreDNS config
kubectl edit cm coredns -n kube-system
```

Change the line `forward . /etc/resolv.conf` to **`forward . 8.8.8.8`**.

```bash
# Restart CoreDNS
kubectl -n kube-system rollout restart deployment coredns
```

### 1.3 Client Host Resolution (Client Side)

Map the Ingress IP to the new domain.

```bash
# On k8s-client
echo "10.10.10.50 vscode.k8s.local" | sudo tee -a /etc/hosts
```

### 1.4 TLS Configuration

To ensure secure HTTPS access without browser warnings, we generate a certificate using the configuration in `vscode-manager-src` and trust it on both Server and Client.

**On Server VM:**

```bash
pushd vscode-manager-src

# 1. Generate the Certificate
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout vscode.key \
  -out vscode.crt \
  -config vscode-cert.conf \
  -extensions v3_req

# 2. Create Kubernetes Secret (so Ingress can use it)
kubectl create secret tls vscode-server-tls \
  --key=vscode.key \
  --cert=vscode.crt

# 3. Trust the Certificate on the Server (Optional)
sudo cp vscode.crt /etc/pki/ca-trust/source/anchors/vscode.crt
sudo update-ca-trust

popd
```

**On Client VM:**

```bash
# On server, display the certificate:
cat vscode-manager-src/vscode.crt

# 1. Create a file for the cert
vim vscode.crt
# Paste the content of vscode.crt from the server

# 2. Add to System Trust Store
sudo cp vscode.crt /etc/pki/ca-trust/source/anchors/vscode.crt
sudo update-ca-trust
```