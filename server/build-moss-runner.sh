#!/bin/bash
set -e

echo "=== Building MOSS Runner Image (using Buildah) ==="

pushd vscode-manager-src/moss-runner
buildah bud -f Dockerfile -t moss-runner:latest .

echo "Pushing to registry.k8s.local..."
buildah push moss-runner:latest docker://registry.k8s.local/moss-runner:latest
popd

echo "=== MOSS Runner Image Build Complete ==="
echo "Image: registry.k8s.local/moss-runner:latest"
