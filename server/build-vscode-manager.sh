#!/bin/bash
set -e

echo "=== Building VS Code Manager (using Buildah) ==="

# 1. Build the images using Buildah
pushd vscode-manager-src
# 'buildah bud' (build-using-dockerfile) is the equivalent of 'docker build'
buildah bud -f Dockerfile -t vscode-manager:latest .
buildah bud -f Dockerfile.builder -t devcontainer-builder:latest .
buildah bud -f Dockerfile.firewall -t pod-firewall:latest .

# 2. Push to your local registry
echo "Pushing to registry.k8s.local..."
# Buildah requires the 'docker://' prefix to push to a registry
buildah push vscode-manager:latest docker://registry.k8s.local/vscode-manager:latest
buildah push devcontainer-builder:latest docker://registry.k8s.local/devcontainer-builder:latest
buildah push pod-firewall:latest docker://registry.k8s.local/pod-firewall:latest

popd

# 3. Apply Kubernetes Manifests
echo "Deploying to Kubernetes..."
kubectl apply -f k8s-manifests/vscode-manager.yaml

echo "=== Deployment Complete ==="
echo "Manager Image: registry.k8s.local/vscode-manager:latest"
