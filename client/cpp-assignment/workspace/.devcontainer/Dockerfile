FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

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
	# Process management
	procps \
	lsb-release \
	bash \
	gnupg2 \
	software-properties-common \
	# Needed by the platform to install the AI tutor extension at launch
	python3 \
	# ── C++ Development ──
	build-essential \
	g++ \
	gdb \
	valgrind \
	make \
	# ── clangd: IntelliSense engine (works fully offline) ──
	clangd \
	clang-format \
	&& apt-get clean \
	&& rm -rf /var/lib/apt/lists/*

RUN update-ca-certificates

# Generate locale
RUN locale-gen en_US.UTF-8
ENV LANG=en_US.UTF-8
ENV LANGUAGE=en_US:en
ENV LC_ALL=en_US.UTF-8

# Shell prompt
RUN echo 'export PS1="\[\e[31m\]\u@\h\[\e[0m\]:\[\e[34m\]\w\[\e[0m\]\$ "' >> /root/.bashrc \
	&& echo 'export PATH="$HOME/.local/bin:$PATH"' >> /root/.bashrc \
	&& mkdir -p /root/.local/bin

ENV DEBIAN_FRONTEND=dialog
SHELL ["/bin/bash", "-c"]
WORKDIR /root
