FROM docker:27-dind

# Install Node.js and other dependencies
RUN apk add --no-cache \
    nodejs \
    npm \
    curl \
    git \
    jq \
    bash \
    ca-certificates

# Install devcontainer CLI
RUN npm install -g @devcontainers/cli

# Configure Docker to skip TLS verification for local registry
# and clamp the daemon MTU so DinD doesn't break egress on OpenStack
# (Neutron VXLAN + Flannel VXLAN double-encap eats ~110 bytes).
RUN mkdir -p /etc/docker && \
    echo '{' > /etc/docker/daemon.json && \
    echo '  "insecure-registries": ["docker-registry.registry.svc.cluster.local:5000", "registry.k8s.local"],' >> /etc/docker/daemon.json && \
    echo '  "mtu": 1340' >> /etc/docker/daemon.json && \
    echo '}' >> /etc/docker/daemon.json

WORKDIR /workspace-build

CMD ["/bin/bash"]
