#!/bin/bash
set -e

echo "=== Building VS Code Manager on Fedora (using Buildah) ==="

# 1. Build the image using Buildah
pushd vscode-manager-src
# 'buildah bud' (build-using-dockerfile) is the equivalent of 'docker build'
buildah bud -t vscode-manager:latest .

# 2. Push to your local registry
echo "Pushing to registry.k8s.local..."
# Buildah requires the 'docker://' prefix to push to a registry
buildah push vscode-manager:latest docker://registry.k8s.local/vscode-manager:latest

popd

# 3. Apply Kubernetes Manifests
echo "Deploying to Kubernetes..."
kubectl apply -f k8s-manifests/vscode-manager.yaml

echo "=== Deployment Complete ==="
echo "Manager Image: registry.k8s.local/vscode-manager:latest"