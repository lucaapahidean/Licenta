FROM ubuntu:22.04

# Avoid warnings by switching to noninteractive
ENV DEBIAN_FRONTEND=noninteractive

# Install basic utilities and dependencies required by VS Code Server and devcontainer features
RUN apt-get update && apt-get -y install --no-install-recommends \
	# Basic utilities
	ca-certificates \
	curl \
	wget \
	git \
	locales \
	# SSL/TLS support
	openssl \
	# VS Code Server dependencies
	libstdc++6 \
	libc6 \
	libgcc-s1 \
	# Required for devcontainer features
	tar \
	jq \
	unzip \
	file \
	gzip \
	# Build essentials for some features
	build-essential \
	# Process management
	procps \
	lsb-release \
	# Shell and common utilities
	bash \
	# Network tools
	gnupg2 \
	# Common development tools
	software-properties-common \
	&& apt-get clean \
	&& rm -rf /var/lib/apt/lists/*

# Update CA certificates
RUN update-ca-certificates

# Generate locale
RUN locale-gen en_US.UTF-8
ENV LANG=en_US.UTF-8
ENV LANGUAGE=en_US:en
ENV LC_ALL=en_US.UTF-8

# Set up basic shell configuration for root
RUN echo 'export PS1="\[\e[31m\]\u@\h\[\e[0m\]:\[\e[34m\]\w\[\e[0m\]\$ "' >> /root/.bashrc \
	&& echo 'export PATH="$HOME/.local/bin:$PATH"' >> /root/.bashrc \
	&& mkdir -p /root/.local/bin

# Switch back to dialog for any ad-hoc use of apt-get
ENV DEBIAN_FRONTEND=dialog

# Set the default shell to bash
SHELL ["/bin/bash", "-c"]

# Run as root
WORKDIR /root
