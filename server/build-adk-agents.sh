#!/bin/bash
set -e

echo "=== Building AI Learning ADK agents (using Buildah) ==="

# The image source lives in the separate ai-learning repo (agents/Dockerfile,
# built with the repo ROOT as context so it can package the extension VSIX).
# Override with AI_LEARNING_DIR if it isn't a sibling of this repo.
AI_LEARNING_DIR="${AI_LEARNING_DIR:-$(cd "$(dirname "$0")/../../ai-learning" 2>/dev/null && pwd)}"

if [ -z "$AI_LEARNING_DIR" ] || [ ! -f "$AI_LEARNING_DIR/agents/Dockerfile" ]; then
    echo "ERROR: could not find the ai-learning repo (agents/Dockerfile)."
    echo "Set AI_LEARNING_DIR=/path/to/ai-learning and re-run."
    exit 1
fi

echo "Using ai-learning repo at: $AI_LEARNING_DIR"

# 1. Build the image (context = ai-learning repo root)
pushd "$AI_LEARNING_DIR"
buildah bud -f agents/Dockerfile -t adk-agents:latest .
popd

# 2. Push to the local registry
echo "Pushing to registry.k8s.local..."
buildah push adk-agents:latest docker://registry.k8s.local/adk-agents:latest

# 3. Apply Kubernetes manifests
#    NOTE: create the OpenAI key secret first (one-time):
#      kubectl create secret generic adk-agents-secrets \
#        --from-literal=OPENAI_API_KEY=sk-... --from-literal=GEMMA_API_KEY=EMPTY
echo "Deploying to Kubernetes..."
kubectl apply -f "$(dirname "$0")/k8s-manifests/adk-agents.yaml"

echo "=== Deployment Complete ==="
echo "ADK Agents Image: registry.k8s.local/adk-agents:latest"
