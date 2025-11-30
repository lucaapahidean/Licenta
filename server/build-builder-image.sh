#!/bin/bash
set -e

echo "=== Building DevContainer Builder Image ==="

# Build the builder image
buildah bud -f Dockerfile.builder -t devcontainer-builder:latest .

# Push to registry
echo "Pushing to registry.k8s.local..."
buildah push devcontainer-builder:latest docker://registry.k8s.local/devcontainer-builder:latest

echo "DevContainer builder image ready!"
echo "Image: registry.k8s.local/devcontainer-builder:latest"
