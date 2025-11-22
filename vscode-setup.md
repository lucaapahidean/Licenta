# VS Code Server On-Demand Setup Guide

This guide documents the implementation of the "VS Code Server On-Demand" system on the Fedora Kubernetes cluster established in `setup.md`.

**Overview:**

1.  **Client** requests a custom environment (e.g. Python 3.11).
2.  **Manager** triggers a Kubernetes Job (Kaniko) to build the image with VS Code CLI installed.
3.  **Kaniko** pushes the image to the internal private registry.
4.  **Manager** deploys a Pod using that image, accessible via a unique URL.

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

## 2\. Usage Workflow

### Step 1: Deploy the System (Server)

```bash
./build-vscode-manager.sh
```

### Step 2: Prepare an Image (Client)

The client requests an environment. The server builds it and pushes it to the internal registry.

```bash
python client.py build --base-image python:3.11
```

*(Wait for the Kubernetes Job to complete)*

### Step 3: Launch Instance (Client)

```bash
python client.py create --user-id luca --base-image python:3.11
```

### Step 4: Access

Open the URL provided by the client script in your browser.
`https://vscode.k8s.local/instances/luca-xxxxxx?tkn=...`