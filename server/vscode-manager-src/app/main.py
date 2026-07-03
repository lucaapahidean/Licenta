from fastapi import FastAPI, HTTPException, BackgroundTasks, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from kubernetes import client, config
from pydantic import BaseModel
import uuid
import os
import logging
import re
import tarfile
import tempfile
import shutil
import base64
from pathlib import Path
from typing import Optional, List
from datetime import datetime, timezone
from evaluation import router as evaluation_router, init_evaluation_router
from moss import router as moss_router, init_moss_router
import storage

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

app = FastAPI(title="VS Code Server Manager", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(evaluation_router)
app.include_router(moss_router)

# K8s Setup
configuration = client.Configuration()
try:
    config.load_incluster_config(client_configuration=configuration)
except config.ConfigException:
    config.load_kube_config(client_configuration=configuration)
client.Configuration.set_default(configuration)

api_client = client.ApiClient(configuration=configuration)

def build_firewall_init_container() -> "client.V1Container":
    """Init container that blocks the pod's internet (external) egress.

    Runs before the main container in the SHARED pod network namespace, so the
    iptables rules it installs persist for the lifetime of the pod. The main
    container is NOT granted NET_ADMIN, so the student (who runs as root inside
    the workspace) cannot flush or modify these rules.

    Allowed egress: loopback, established/related return traffic, the cluster
    pod CIDR and service CIDR (which covers in-cluster DNS via CoreDNS).
    Everything else — i.e. the internet — is rejected.
    """
    firewall_script = """set -e
echo "Applying egress firewall (deny internet)"
echo "  allow: loopback, established, ${POD_CIDR}, ${SERVICE_CIDR}"

iptables -F OUTPUT
iptables -A OUTPUT -o lo -j ACCEPT
iptables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -d "${POD_CIDR}" -j ACCEPT
iptables -A OUTPUT -d "${SERVICE_CIDR}" -j ACCEPT
iptables -A OUTPUT -j REJECT --reject-with icmp-port-unreachable

# Cluster is IPv4-only; drop all IPv6 egress (best-effort).
ip6tables -F OUTPUT 2>/dev/null || true
ip6tables -A OUTPUT -o lo -j ACCEPT 2>/dev/null || true
ip6tables -P OUTPUT DROP 2>/dev/null || true

echo "Egress firewall applied:"
iptables -L OUTPUT -n
"""
    return client.V1Container(
        name="netfilter-init",
        image=FIREWALL_IMAGE,
        image_pull_policy="IfNotPresent",
        command=["/bin/sh", "-c", firewall_script],
        env=[
            client.V1EnvVar(name="POD_CIDR", value=POD_CIDR),
            client.V1EnvVar(name="SERVICE_CIDR", value=SERVICE_CIDR),
        ],
        security_context=client.V1SecurityContext(
            # NET_ADMIN is sufficient to manage iptables; no full privilege.
            capabilities=client.V1Capabilities(add=["NET_ADMIN"]),
            run_as_user=0,
        ),
        resources=client.V1ResourceRequirements(
            limits={"cpu": "200m", "memory": "64Mi"},
            requests={"cpu": "50m", "memory": "32Mi"},
        ),
    )


# Some kubernetes-client versions (notably 36.x) generate APIs that drop the
# bearer token from auth_settings(), leaving requests unauthenticated. Pin
# Authorization on the ApiClient directly so every call carries the token
# regardless of generated-code regressions.
_token = configuration.api_key.get("authorization") if configuration.api_key else None
if _token:
    _scheme, _, _rest = _token.partition(" ")
    _auth_header = _token if _scheme.lower() == "bearer" and _rest else f"Bearer {_token}"
    api_client.set_default_header("Authorization", _auth_header)

core_v1_api = client.CoreV1Api(api_client)
apps_v1_api = client.AppsV1Api(api_client)
networking_v1_api = client.NetworkingV1Api(api_client)
batch_v1_api = client.BatchV1Api(api_client)
init_evaluation_router(core_v1_api, apps_v1_api, batch_v1_api, networking_v1_api)
init_moss_router(core_v1_api, batch_v1_api)

# Constants
NAMESPACE = os.environ.get("KUBERNETES_NAMESPACE", "default")
BASE_DOMAIN = os.environ.get("BASE_DOMAIN", "vscode.k8s.local")
INTERNAL_REGISTRY = "docker-registry.registry.svc.cluster.local:5000"
EXTERNAL_REGISTRY = "registry.k8s.local"
TLS_SECRET_NAME = "vscode-server-tls"

# Cluster CIDRs the firewall init container must keep reachable when a pod's
# internet access is denied. Defaults match the kubeadm/Flannel setup
# (pod CIDR 10.244.0.0/16, service CIDR 10.96.0.0/12).
POD_CIDR = os.environ.get("POD_CIDR", "10.244.0.0/16")
SERVICE_CIDR = os.environ.get("SERVICE_CIDR", "10.96.0.0/12")
# Tiny alpine+iptables image used to apply egress rules in the pod netns.
FIREWALL_IMAGE = f"{EXTERNAL_REGISTRY}/pod-firewall:latest"

# Evaluations PVC mount (shared with the evaluation router). Used to stage
# submission tarballs for review pods.
EVALUATIONS_BASE = os.environ.get("EVALUATIONS_PATH", "/data/evaluations")

# AI Learning tutor integration. When an assignment enables the tutor, the
# workspace pod downloads + installs the ai-learning extension from the ADK
# agents service (in-cluster, so it works even when internet egress is denied)
# and is configured to reach the agents there. The FIM code-fill is proxied
# through the same service so the OpenAI key never enters the student pod.
ADK_AGENTS_URL = os.environ.get(
    "ADK_AGENTS_URL", "http://adk-agents-service.default.svc.cluster.local:80"
).rstrip("/")
AI_LEARNING_MODEL = os.environ.get("AI_LEARNING_MODEL", "gpt-4.1-mini")
AI_LEARNING_FIM_BASE = os.environ.get(
    "AI_LEARNING_FIM_BASE", f"{ADK_AGENTS_URL}/openai/v1"
)
# Browser-reachable base URL for the ingested course PDFs, exposed via the
# nginx ingress (adk-agents.yaml → /ai-course on BASE_DOMAIN). Injected into the
# workspace so clicking a course reference opens the PDF in a new browser tab.
AI_LEARNING_COURSE_BASE = os.environ.get(
    "AI_LEARNING_COURSE_BASE", f"https://{BASE_DOMAIN}/ai-course"
)
# Shared token for the private course-PDF route (same value the adk-agents pod
# enforces). Injected into the workspace so the browser can open a course
# reference without an interactive login. Empty = no token (open access).
AI_LEARNING_COURSE_TOKEN = os.environ.get("COURSE_ACCESS_TOKEN", "")


def build_ai_learning_init_block(course_scope: str) -> str:
    """Bash injected into a workspace pod's init.sh (before the extensions.json
    step) to install + configure the ai-learning tutor extension at launch.

    Downloads the VSIX from the in-cluster ADK agents service, unpacks it into
    the extensions dir (same layout the image build uses), and merges the
    `aiLearning.*` machine settings without clobbering the image's own settings.
    Values are substituted via placeholders to avoid brace conflicts with the
    surrounding f-string and the embedded Python heredoc.
    """
    # The whole block runs in a `set +e` subshell so an install hiccup (VSIX
    # fetch, unzip, settings merge) can NEVER abort the surrounding `set -e`
    # init.sh and leave the student without a workspace.
    template = r'''
# ── AI Learning tutor extension (per-assignment) ──────────────────────────
( set +e
echo "Installing ai-learning tutor extension..."
AIL_ADK_URL="__AIL_ADK_URL__"
AIL_FIM_BASE="__AIL_FIM_BASE__"
AIL_MODEL="__AIL_MODEL__"
AIL_SCOPE="__AIL_SCOPE__"
AIL_COURSE_BASE="__AIL_COURSE_BASE__"
AIL_COURSE_TOKEN="__AIL_COURSE_TOKEN__"
EXT_BASE="/root/.vscode-server/extensions"
mkdir -p "$EXT_BASE"
if command -v unzip >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1 && \
   curl -fsSL "$AIL_ADK_URL/extension/ai-learning.vsix" -o /tmp/ai-learning.vsix; then
    rm -rf /tmp/ail-staging && mkdir -p /tmp/ail-staging
    if unzip -q /tmp/ai-learning.vsix -d /tmp/ail-staging; then
        AIL_VER=$(python3 -c "import json;print(json.load(open('/tmp/ail-staging/extension/package.json'))['version'])" 2>/dev/null || echo "0.0.1")
        AIL_TARGET="$EXT_BASE/ai-learning.ai-learning-$AIL_VER"
        rm -rf "$AIL_TARGET" && mkdir -p "$AIL_TARGET"
        cp -r /tmp/ail-staging/extension/* "$AIL_TARGET/"
        rm -rf /tmp/ai-learning.vsix /tmp/ail-staging
        echo "  installed ai-learning v$AIL_VER"

        # Dummy OPENAI_API_KEY file the extension reads — the real key lives only
        # in the ADK agents service, which proxies the FIM call. The OpenAI SDK
        # just needs a non-empty key locally.
        mkdir -p /root/.ai-learning
        echo "OPENAI_API_KEY=platform-proxy" > /root/.ai-learning/.env

        # Merge aiLearning.* into the machine settings (keep the image's settings).
        mkdir -p /root/.vscode-server/data/Machine
        AIL_ADK_URL="$AIL_ADK_URL" AIL_FIM_BASE="$AIL_FIM_BASE" AIL_MODEL="$AIL_MODEL" AIL_SCOPE="$AIL_SCOPE" AIL_COURSE_BASE="$AIL_COURSE_BASE" AIL_COURSE_TOKEN="$AIL_COURSE_TOKEN" python3 - <<'PYEOF'
import json, os
p = "/root/.vscode-server/data/Machine/settings.json"
try:
    with open(p) as f:
        settings = json.load(f)
    if not isinstance(settings, dict):
        settings = {}
except Exception:
    settings = {}
settings["aiLearning.adkUrl"] = os.environ["AIL_ADK_URL"]
settings["aiLearning.baseUrl"] = os.environ["AIL_FIM_BASE"]
settings["aiLearning.model"] = os.environ["AIL_MODEL"]
settings["aiLearning.courseScope"] = os.environ["AIL_SCOPE"]
settings["aiLearning.courseBaseUrl"] = os.environ["AIL_COURSE_BASE"]
settings["aiLearning.courseToken"] = os.environ["AIL_COURSE_TOKEN"]
settings["aiLearning.envFile"] = "/root/.ai-learning/.env"
with open(p, "w") as f:
    json.dump(settings, f, indent=2)
print("  aiLearning settings written")
PYEOF
    else
        echo "  WARNING: ai-learning VSIX unzip failed"
    fi
else
    echo "  WARNING: ai-learning install skipped (need unzip+python3; VSIX fetch from $AIL_ADK_URL may have failed)"
fi
) || echo "ai-learning tutor install encountered a non-fatal error"
'''
    return (
        template
        .replace("__AIL_ADK_URL__", ADK_AGENTS_URL)
        .replace("__AIL_FIM_BASE__", AI_LEARNING_FIM_BASE)
        .replace("__AIL_MODEL__", AI_LEARNING_MODEL)
        .replace("__AIL_COURSE_BASE__", AI_LEARNING_COURSE_BASE)
        .replace("__AIL_COURSE_TOKEN__", AI_LEARNING_COURSE_TOKEN)
        .replace("__AIL_SCOPE__", course_scope or "")
    )

# Models
class VSCodeServerResponse(BaseModel):
    instance_id: str
    url: str
    access_token: str
    status: str

class InstanceSummary(BaseModel):
    instance_id: str
    user_id: str
    image_name: Optional[str] = None
    assignment_id: Optional[str] = None
    created_at: str
    status: str

class InstanceDetail(BaseModel):
    instance_id: str
    user_id: str
    url: str
    access_token: str
    status: str
    pod_status: str
    pod_name: Optional[str]
    created_at: str

def sanitize_name(name: str) -> str:
    clean = re.sub(r'[^a-z0-9]', '-', name.lower())
    return clean.strip('-')

def get_time_ago(creation_timestamp):
    if not creation_timestamp:
        return "Unknown"
    now = datetime.now(timezone.utc)
    diff = now - creation_timestamp
    if diff.days > 0:
        return f"{diff.days}d ago"
    hours = diff.seconds // 3600
    if hours > 0:
        return f"{hours}h ago"
    minutes = (diff.seconds % 3600) // 60
    return f"{minutes}m ago"

# --- Image Building Logic with devcontainer CLI ---
def create_devcontainer_build_job(image_name: str, workspace_tar: bytes):
    """
    Creates a Kubernetes Job that:
    1. Extracts the workspace tarball
    2. Uses devcontainer CLI to build the base image
    3. Manually installs VS Code Server components (CLI + Extensions)
    4. Bakes the workspace source code into the image at /workspace
    5. Pushes to the internal registry
    """
    safe_name = sanitize_name(image_name)
    job_name = f"build-devcontainer-{safe_name}-{uuid.uuid4().hex[:6]}"
    target_image = f"{INTERNAL_REGISTRY}/{safe_name}:latest"
    
    # Create ConfigMap with workspace tarball
    cm_name = f"{job_name}-workspace"
    workspace_tar_b64 = base64.b64encode(workspace_tar).decode('utf-8')
    cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=cm_name, labels={"app": "devcontainer-builder"}),
        binary_data={"workspace.tar.gz": workspace_tar_b64}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, cm)
    
    # Updated Build Script
    build_script = f"""#!/bin/bash
set -e

echo "=== DevContainer Build Job ==="
echo "Target image: {target_image}"

# Start Docker daemon
dockerd &
DOCKERD_PID=$!
timeout 30 sh -c 'until docker info >/dev/null 2>&1; do sleep 1; done'

# Setup workspace
mkdir -p /workspace-build/workspace
cp /workspace-source/workspace.tar.gz /workspace-build/
cd /workspace-build
tar -xzf workspace.tar.gz -C workspace --strip-components=1
cd workspace

# 1. Build Base DevContainer Image
echo "Building base devcontainer..."
devcontainer build \\
    --workspace-folder . \\
    --image-name {target_image} \\
    --platform linux/amd64

# 2. Inject VS Code CLI, Extensions, Settings, and Workspace
echo "Injecting VS Code components and workspace (Headless Build Mode)..."

# Helper to strip JSONC comments
clean_json() {{
    sed 's/^[ \\t]*\\/\\/.*$//' "$1" | sed 's/[ \\t]\\/\\/.*$//'
}}

# Extract config from devcontainer.json
EXTENSIONS=$(clean_json .devcontainer/devcontainer.json | jq -r '.customizations?.vscode?.extensions[]? // empty' 2>/dev/null || echo "")
SETTINGS=$(clean_json .devcontainer/devcontainer.json | jq -r '.customizations?.vscode?.settings // empty' 2>/dev/null || echo "")

# Prepare settings file if exists
COPY_SETTINGS=""
if [ -n "$SETTINGS" ] && [ "$SETTINGS" != "null" ]; then
    mkdir -p machine-settings
    echo "$SETTINGS" > machine-settings/settings.json
    COPY_SETTINGS="COPY machine-settings/settings.json /root/.vscode-server/data/Machine/settings.json"
fi

# Create a Dockerfile to layer on top
cat <<EOF > Dockerfile.vscode
FROM {target_image}
USER root

# 1. Install Dependencies
RUN apt-get update && apt-get install -y curl unzip jq && rm -rf /var/lib/apt/lists/*

# 2. Install VS Code CLI (Exact URL pattern from script)
RUN mkdir -p /root/.local/bin && \\
    curl -L "https://update.code.visualstudio.com/1.106.3/cli-linux-x64/stable" | tar xz -C /root/.local/bin && \\
    chmod +x /root/.local/bin/code

# 3. Pre-download VS Code Server binary (let CLI fetch it during build)
RUN /root/.local/bin/code serve-web --accept-server-license-terms \\
    --host 127.0.0.1 --port 58000 --without-connection-token & \\
    for i in \\$(seq 1 30); do curl -s http://127.0.0.1:58000/ >/dev/null 2>&1 && break; sleep 1; done; \\
    curl -s http://127.0.0.1:58000/ >/dev/null 2>&1; \\
    for i in \\$(seq 1 180); do \\
        ls -d /root/.vscode/cli/serve-web/*/node 2>/dev/null | grep -qv staging && break; \\
        sleep 1; \\
    done; \\
    kill %1 2>/dev/null; wait 2>/dev/null; \\
    ls /root/.vscode/cli/serve-web/*/node && echo "Pre-download complete!"

# 4. Apply Settings
RUN mkdir -p /root/.vscode-server/data/Machine
$COPY_SETTINGS

# 5. Install Extensions (VSIX download with version-named directories)
RUN mkdir -p /root/.vscode-server/extensions
EOF

# Append extension installation commands
for ext in $EXTENSIONS; do
    PUB=$(echo "$ext" | cut -d. -f1)
    NAME=$(echo "$ext" | cut -d. -f2)
    URL="https://${{PUB}}.gallery.vsassets.io/_apis/public/gallery/publisher/${{PUB}}/extension/${{NAME}}/latest/assetbyname/Microsoft.VisualStudio.Services.VSIXPackage"

    echo "Adding build step for extension: $ext"

    cat <<EOF >> Dockerfile.vscode
RUN echo "Installing $ext..." && \\
    curl -L -f -o /tmp/ext.vsix "$URL" && \\
    mkdir -p /tmp/ext-staging && \\
    unzip -q /tmp/ext.vsix -d /tmp/ext-staging && \\
    EXT_VER=\\$(jq -r '.version' /tmp/ext-staging/extension/package.json) && \\
    EXT_DIR="/root/.vscode-server/extensions/$ext-\\$EXT_VER" && \\
    mkdir -p "\\$EXT_DIR" && \\
    cp -r /tmp/ext-staging/extension/* "\\$EXT_DIR/" && \\
    rm -rf /tmp/ext.vsix /tmp/ext-staging && \\
    echo "  Installed $ext v\\$EXT_VER"
EOF
done

# 6. Bake workspace into image
cat <<'EOF_DOCKERFILE' >> Dockerfile.vscode

# Copy workspace source code into the image
COPY . /workspace

# Remove build artifacts that shouldn't be in the workspace
RUN rm -f /workspace/Dockerfile.vscode && rm -rf /workspace/machine-settings

# Set proper permissions
RUN find /workspace -type d -exec chmod 755 {{}} \\; && find /workspace -type f -exec chmod 644 {{}} \\; && if [ -d /workspace/scripts ]; then find /workspace/scripts -type f -name "*.sh" -exec chmod 755 {{}} \\; ; fi

WORKDIR /workspace
EOF_DOCKERFILE

# Build the final image
echo "Building final image with workspace..."
docker build -t {target_image} -f Dockerfile.vscode .

# 3. Push to Registry
echo "Pushing to registry..."
docker push {target_image}

echo "Build complete!"
kill $DOCKERD_PID 2>/dev/null || true
"""
    
    # Create ConfigMap with build script
    script_cm_name = f"{job_name}-script"
    script_cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=script_cm_name, labels={"app": "devcontainer-builder"}),
        data={"build.sh": build_script}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, script_cm)
    
    # Create the Job
    job = client.V1Job(
        metadata=client.V1ObjectMeta(name=job_name, labels={"app": "devcontainer-builder"}),
        spec=client.V1JobSpec(
            ttl_seconds_after_finished=600,
            backoff_limit=1,
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels={"app": "devcontainer-builder"}),
                spec=client.V1PodSpec(
                    restart_policy="Never",
                    containers=[
                        client.V1Container(
                            name="builder",
                            image="registry.k8s.local/devcontainer-builder:latest",
                            command=["/bin/bash", "/scripts/build.sh"],
                            volume_mounts=[
                                client.V1VolumeMount(name="workspace-source", mount_path="/workspace-source", read_only=True),
                                client.V1VolumeMount(name="workspace-build", mount_path="/workspace-build"),
                                client.V1VolumeMount(name="script", mount_path="/scripts"),
                                client.V1VolumeMount(name="docker-data", mount_path="/var/lib/docker"),
                            ],
                            security_context=client.V1SecurityContext(privileged=True),
                            resources=client.V1ResourceRequirements(
                                requests={"ephemeral-storage": "5Gi"},
                                limits={"ephemeral-storage": "10Gi"},
                            ),
                        )
                    ],
                    volumes=[
                        client.V1Volume(name="workspace-source", config_map=client.V1ConfigMapVolumeSource(name=cm_name)),
                        client.V1Volume(name="workspace-build", empty_dir=client.V1EmptyDirVolumeSource()),
                        client.V1Volume(name="docker-data", empty_dir=client.V1EmptyDirVolumeSource()),
                        client.V1Volume(name="script", config_map=client.V1ConfigMapVolumeSource(name=script_cm_name, default_mode=0o755))
                    ]
                )
            )
        )
    )
    batch_v1_api.create_namespaced_job(NAMESPACE, job)
    return target_image, job_name

@app.post("/images/build")
async def build_image(
    workspace: UploadFile = File(...),
    image_name: str = Form(...)
):
    """Build a devcontainer image from uploaded workspace"""
    try:
        # Read workspace tarball
        workspace_content = await workspace.read()
        
        logger.info(f"Building image '{image_name}' from workspace ({len(workspace_content)} bytes)")
        
        target_image, job_name = create_devcontainer_build_job(image_name, workspace_content)
        
        return {
            "status": "Build Started",
            "job": job_name,
            "image_name": image_name,
            "target_image": target_image
        }
    except Exception as e:
        logger.error(f"Build failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# --- Instance Logic ---
def ensure_pvc(name: str, storage: str, labels: dict):
    try:
        core_v1_api.read_namespaced_persistent_volume_claim(name, NAMESPACE)
    except client.exceptions.ApiException as e:
        if e.status == 404:
            pvc = client.V1PersistentVolumeClaim(
                metadata=client.V1ObjectMeta(name=name, labels=labels),
                spec=client.V1PersistentVolumeClaimSpec(
                    access_modes=["ReadWriteOnce"],
                    resources=client.V1ResourceRequirements(requests={"storage": storage})
                )
            )
            core_v1_api.create_namespaced_persistent_volume_claim(NAMESPACE, pvc)

def _provision_instance(
    *,
    user_id: str,
    image_name: str,
    storage_size: str = "2Gi",
    internet_allowed: bool = True,
    snapshot_source: Optional[str] = None,
    app_label: str = "vscode-server",
    extra_labels: Optional[dict] = None,
    instance_id: Optional[str] = None,
    clean_workspace: bool = False,
    strategy: Optional[str] = None,
    termination_grace: Optional[int] = None,
    shared_dir: bool = True,
    ai_tutor: bool = False,
    course_scope: Optional[str] = None,
) -> "VSCodeServerResponse":
    """Provision a VS Code Server instance (Deployment + Service + Ingress).

    Shared by the student workspace path (`create_instance`) and the
    professor review path (`create_review_instance`).

    `snapshot_source`, when given, is a path *relative to the evaluations PVC*
    (e.g. ``_snapshots/<assign>/<user>/source.tar.gz`` for a student's last
    submission, or ``_review/<instance>/source.tar.gz`` for a professor review
    pod). An init container copies it into an emptyDir which init.sh restores
    over /workspace.

    `app_label` distinguishes student workspaces (``vscode-server``) from
    review pods (``vscode-review``) so each can be listed and torn down
    independently.
    """
    if instance_id is None:
        instance_id = f"{user_id}-{uuid.uuid4().hex[:6]}"
    token = uuid.uuid4().hex

    # Create the per-user shared PVC only when the shared directory is enabled.
    if shared_dir:
        ensure_pvc(
            f"{user_id}-shared",
            storage_size,
            {"app": app_label, "type": "shared", "user": user_id}
        )

    safe_name = sanitize_name(image_name)
    image_to_run = f"{EXTERNAL_REGISTRY}/{safe_name}:latest"
    
    # Create ConfigMap with token only (no workspace needed)
    cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(
            name=f"{instance_id}-config",
            labels={"instance": instance_id}
        ),
        data={"TOKEN": token}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, cm)
    
    # Init script to start VS Code Server (workspace already in image at /workspace)
    _clean_line = (
        'echo "Clearing workspace for review..."; '
        'rm -rf /workspace/* /workspace/.[!.]* 2>/dev/null || true'
        if clean_workspace else "true"
    )
    ai_learning_block = (
        build_ai_learning_init_block(course_scope or "") if ai_tutor else ""
    )
    init_script = f"""#!/bin/bash
set -e

echo "=== VS Code Server Instance Startup (Root Mode) ==="

# 1. Setup Permissions for mounted volumes (only if the shared dir is mounted)
if [ -d /shared ]; then
    chown -R root:root /shared
    find /shared -type d -exec chmod 755 {{}} \\;
    find /shared -type f -exec chmod 644 {{}} \\;
fi

# Workspace is already baked into the image at /workspace with correct permissions.
# If the init container copied a snapshot, restore it now.
SNAP="/snapshot-staging/source.tar.gz"
if [ -f "$SNAP" ]; then
    {_clean_line}
    echo "Restoring submission snapshot over workspace..."
    tar xzf "$SNAP" -C /workspace 2>/dev/null || true
    echo "Snapshot restored."
fi

# 2. Start Server
echo "Starting VS Code Server..."
echo "User: $(whoami)"
echo "Workspace: /workspace"

# Define the location where the builder installed the CLI
CODE_BIN="/root/.local/bin/code"

if [ ! -f "$CODE_BIN" ]; then
    echo "WARNING: Binary not found at $CODE_BIN. Checking PATH..."
    if command -v code &> /dev/null; then
        CODE_BIN="code"
    else
        echo "ERROR: 'code' binary not found!"
        exit 1
    fi
fi

{ai_learning_block}
# 3. Generate extensions.json for pre-installed extensions
if [ -d "/root/.vscode-server/extensions" ] && command -v python3 &> /dev/null; then
    echo "Generating extensions.json for pre-installed extensions..."
    python3 -c "
import json, os, glob
base = '/root/.vscode-server/extensions'
entries = []
for p in sorted(glob.glob(base + '/*/package.json')):
    d = json.load(open(p))
    rel = os.path.basename(os.path.dirname(p))
    entries.append(dict(
        identifier=dict(id=d.get('publisher','') + '.' + d.get('name','')),
        version=d.get('version',''),
        location=dict(path=os.path.dirname(p), scheme='file'),
        relativeLocation=rel
    ))
json.dump(entries, open(base + '/extensions.json', 'w'), indent=2)
print('Generated extensions.json with', len(entries), 'extensions')
"
fi

exec "$CODE_BIN" serve-web \\
    --accept-server-license-terms \\
    --host 0.0.0.0 \\
    --port 8000 \\
    --connection-token {token} \\
    --server-base-path /instances/{instance_id}
"""
    
    # Create script ConfigMap
    script_cm_name = f"{instance_id}-init"
    script_cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(
            name=script_cm_name,
            labels={"instance": instance_id}
        ),
        data={"init.sh": init_script}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, script_cm)
    
    # Build volume mounts and volumes for the main container
    container_volume_mounts = [
        client.V1VolumeMount(
            name="init-script",
            mount_path="/init"
        ),
        client.V1VolumeMount(
            name="snapshot-staging",
            mount_path="/snapshot-staging",
            read_only=True,
        ),
    ]
    pod_volumes = [
        client.V1Volume(
            name="init-script",
            config_map=client.V1ConfigMapVolumeSource(
                name=script_cm_name,
                default_mode=0o755
            )
        ),
        client.V1Volume(
            name="snapshot-staging",
            empty_dir=client.V1EmptyDirVolumeSource(),
        ),
    ]

    # The per-user shared directory is optional per assignment.
    if shared_dir:
        container_volume_mounts.append(
            client.V1VolumeMount(name="shared", mount_path="/shared")
        )
        pod_volumes.append(
            client.V1Volume(
                name="shared",
                persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                    claim_name=f"{user_id}-shared"
                )
            )
        )

    # Build init containers list. When internet access is denied for this
    # assignment, the firewall init container runs first to install egress
    # rules in the shared pod network namespace (CNI-independent — works with
    # Flannel, which does not enforce NetworkPolicy).
    init_containers = []
    if not internet_allowed:
        init_containers.append(build_firewall_init_container())

    # If a snapshot source is provided, add an init container that mounts the
    # evaluations PVC, copies the snapshot to the emptyDir, then exits.  The
    # PVC is only held for the few seconds the init container runs.
    if snapshot_source:
        snapshot_src = f"/evaluations/{snapshot_source.lstrip('/')}"

        pod_volumes.append(
            client.V1Volume(
                name="evaluations",
                persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                    claim_name="evaluations-pvc",
                    read_only=True,
                )
            )
        )
        init_containers.append(
            client.V1Container(
                name="snapshot-copy",
                image="registry.k8s.local/alpine:latest",
                image_pull_policy="IfNotPresent",
                command=[
                    "sh", "-c",
                    f'if [ -f "{snapshot_src}" ]; then '
                    f'cp "{snapshot_src}" /staging/source.tar.gz && '
                    f'echo "Snapshot copied to staging"; '
                    f'else echo "No snapshot found"; fi'
                ],
                volume_mounts=[
                    client.V1VolumeMount(
                        name="evaluations",
                        mount_path="/evaluations",
                        read_only=True,
                    ),
                    client.V1VolumeMount(
                        name="snapshot-staging",
                        mount_path="/staging",
                    ),
                ],
                resources=client.V1ResourceRequirements(
                    limits={"cpu": "200m", "memory": "64Mi"},
                    requests={"cpu": "50m", "memory": "32Mi"},
                ),
            )
        )

    # Create Deployment
    deployment_labels = {
        "app": app_label,
        "instance": instance_id,
        "user": user_id,
        "image": safe_name,
    }
    if extra_labels:
        deployment_labels.update(extra_labels)
    deployment = client.V1Deployment(
        metadata=client.V1ObjectMeta(
            name=instance_id,
            labels=deployment_labels,
        ),
        spec=client.V1DeploymentSpec(
            replicas=1,
            strategy=(
                client.V1DeploymentStrategy(type=strategy)
                if strategy else None
            ),
            selector=client.V1LabelSelector(
                match_labels={"app": app_label, "instance": instance_id}
            ),
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(
                    labels={"app": app_label, "instance": instance_id}
                ),
                spec=client.V1PodSpec(
                    init_containers=init_containers or None,
                    termination_grace_period_seconds=termination_grace,
                    host_aliases=[
                        client.V1HostAlias(
                            ip="127.0.0.1",
                            hostnames=["update.code.visualstudio.com"],
                        ),
                    ],
                    containers=[
                        client.V1Container(
                            name="main",
                            image=image_to_run,
                            image_pull_policy="Always",
                            command=["/bin/bash", "/init/init.sh"],
                            ports=[client.V1ContainerPort(container_port=8000)],
                            security_context=client.V1SecurityContext(
                                run_as_user=0,
                                run_as_group=0
                            ),
                            volume_mounts=container_volume_mounts,
                        )
                    ],
                    volumes=pod_volumes,
                )
            )
        )
    )
    apps_v1_api.create_namespaced_deployment(NAMESPACE, deployment)
    
    # Create Service
    svc = client.V1Service(
        metadata=client.V1ObjectMeta(
            name=f"{instance_id}-service",
            labels={"instance": instance_id}
        ),
        spec=client.V1ServiceSpec(
            selector={"app": app_label, "instance": instance_id},
            ports=[client.V1ServicePort(port=8000, target_port=8000)],
            type="ClusterIP"
        )
    )
    core_v1_api.create_namespaced_service(NAMESPACE, svc)
    
    # Create Ingress
    path = f"/instances/{instance_id}"
    ingress = client.V1Ingress(
        metadata=client.V1ObjectMeta(
            name=f"{instance_id}-ingress",
            labels={"instance": instance_id},
            annotations={
                "nginx.ingress.kubernetes.io/websocket-services": f"{instance_id}-service"
            }
        ),
        spec=client.V1IngressSpec(
            ingress_class_name="nginx",
            tls=[client.V1IngressTLS(hosts=[BASE_DOMAIN], secret_name=TLS_SECRET_NAME)],
            rules=[
                client.V1IngressRule(
                    host=BASE_DOMAIN,
                    http=client.V1HTTPIngressRuleValue(
                        paths=[
                            client.V1HTTPIngressPath(
                                path=path,
                                path_type="Prefix",
                                backend=client.V1IngressBackend(
                                    service=client.V1IngressServiceBackend(
                                        name=f"{instance_id}-service",
                                        port=client.V1ServiceBackendPort(number=8000)
                                    )
                                )
                            )
                        ]
                    )
                )
            ]
        )
    )
    networking_v1_api.create_namespaced_ingress(NAMESPACE, ingress)

    return VSCodeServerResponse(
        instance_id=instance_id,
        url=f"https://{BASE_DOMAIN}{path}?tkn={token}&folder=/workspace",
        access_token=token,
        status="Created"
    )


@app.post("/instances", response_model=VSCodeServerResponse)
async def create_instance(
    user_id: str = Form(...),
    image_name: str = Form(...),
    storage_size: str = Form("2Gi"),
    assignment_id: Optional[str] = Form(None),
    internet_allowed: bool = Form(True),
    shared_dir: bool = Form(True),
    ai_tutor: bool = Form(False),
    course_scope: Optional[str] = Form(None),
):
    """Create a VS Code Server instance for a student workspace."""
    extra_labels = {}
    snapshot_source = None
    if assignment_id:
        safe_assign = sanitize_name(assignment_id)
        safe_user = sanitize_name(user_id)
        extra_labels["assignment"] = safe_assign
        snapshot_source = f"_snapshots/{safe_assign}/{safe_user}/source.tar.gz"

    return _provision_instance(
        user_id=user_id,
        image_name=image_name,
        storage_size=storage_size,
        internet_allowed=internet_allowed,
        snapshot_source=snapshot_source,
        app_label="vscode-server",
        extra_labels=extra_labels or None,
        shared_dir=shared_dir,
        ai_tutor=ai_tutor,
        course_scope=course_scope,
    )


@app.get("/captures/{assignment_id}/{student_id}")
def get_capture_status(assignment_id: str, student_id: str):
    """Report whether an on-close workspace capture exists for a student."""
    if not storage.is_configured():
        return {"onclose": False}
    key = storage.onclose_key(assignment_id, student_id)
    try:
        return {"onclose": storage.object_exists(key)}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Capture status check failed: {e}")
        return {"onclose": False}


def _review_source_key(assignment_id: str, student_id: str, submission_id: str) -> str:
    if submission_id == "onclose":
        return storage.onclose_key(assignment_id, student_id)
    return storage.submission_key(assignment_id, student_id, submission_id)


def _stage_review_source(instance_id: str, source_key: str) -> None:
    """Download a stored submission and (over)write the review pod's staged
    source on the evaluations PVC, where its snapshot-copy init container reads
    it on (re)start."""
    try:
        source_bytes = storage.download_bytes(source_key)
    except Exception as e:
        logger.error(f"Failed to fetch submission {source_key} from storage: {e}")
        raise HTTPException(
            status_code=404, detail=f"Stored submission not found: {source_key}"
        )
    stage_dir = Path(EVALUATIONS_BASE) / "_review" / instance_id
    stage_dir.mkdir(parents=True, exist_ok=True)
    (stage_dir / "source.tar.gz").write_bytes(source_bytes)


def _review_runtime(instance_id: str):
    """Return (url, token, pod_status) for a review instance."""
    token = "unknown"
    try:
        cm = core_v1_api.read_namespaced_config_map(f"{instance_id}-config", NAMESPACE)
        token = cm.data.get("TOKEN", "unknown")
    except client.exceptions.ApiException:
        pass
    pod_status = "Unknown"
    pods = core_v1_api.list_namespaced_pod(
        NAMESPACE, label_selector=f"instance={instance_id},app=vscode-review"
    )
    if pods.items:
        running = [p for p in pods.items if p.status.phase == "Running"]
        pod_status = (running[0] if running else pods.items[0]).status.phase
    url = f"https://{BASE_DOMAIN}/instances/{instance_id}?tkn={token}&folder=/workspace"
    return url, token, pod_status


@app.post("/review-instances", response_model=VSCodeServerResponse)
async def create_review_instance(
    reviewer_id: str = Form(...),
    student_id: str = Form(...),
    assignment_id: str = Form(...),
    image_name: str = Form(...),
    submission_id: str = Form(...),
    mounted_ref: str = Form(""),
    storage_size: str = Form("2Gi"),
):
    """Provision a review pod for a professor, restoring a stored submission.

    The source tarball is resolved from the MinIO submissions bucket by
    `submission_id` (the vm submission id, or the literal "onclose" for the
    on-close workspace capture), staged onto the evaluations PVC, and restored
    into the review pod's /workspace. Labelled `app=vscode-review` so it is
    never affected by the student-workspace teardown on assignment close.

    `mounted_ref` is an opaque token the platform uses to track which of its
    submissions is currently shown (stored as the `mounted` label).
    """
    if not storage.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Submission storage (MinIO) is not configured",
        )

    source_key = _review_source_key(assignment_id, student_id, submission_id)
    instance_id = f"review-{sanitize_name(reviewer_id)}-{uuid.uuid4().hex[:6]}"
    _stage_review_source(instance_id, source_key)

    return _provision_instance(
        user_id=sanitize_name(reviewer_id),
        image_name=image_name,
        storage_size=storage_size,
        internet_allowed=True,
        snapshot_source=f"_review/{instance_id}/source.tar.gz",
        app_label="vscode-review",
        clean_workspace=True,
        strategy="Recreate",
        termination_grace=2,
        extra_labels={
            "assignment": sanitize_name(assignment_id),
            "student": sanitize_name(student_id),
            "reviewer": sanitize_name(reviewer_id),
            "submission": sanitize_name(submission_id),
            "mounted": sanitize_name(mounted_ref) or "none",
        },
        instance_id=instance_id,
    )


@app.get("/review-instances")
def list_review_instances(
    reviewer_id: Optional[str] = None,
    assignment_id: Optional[str] = None,
):
    """List review pods, filtered by reviewer and/or assignment, with the
    submission each currently has mounted."""
    selector = "app=vscode-review"
    if reviewer_id:
        selector += f",reviewer={sanitize_name(reviewer_id)}"
    if assignment_id:
        selector += f",assignment={sanitize_name(assignment_id)}"

    deps = apps_v1_api.list_namespaced_deployment(NAMESPACE, label_selector=selector)
    out = []
    for dep in deps.items:
        labels = dep.metadata.labels or {}
        iid = labels.get("instance", dep.metadata.name)
        url, token, pod_status = _review_runtime(iid)
        out.append({
            "instance_id": iid,
            "reviewer": labels.get("reviewer"),
            "assignment_id": labels.get("assignment"),
            "student": labels.get("student"),
            "submission": labels.get("submission"),
            "mounted": labels.get("mounted"),
            "url": url,
            "access_token": token,
            "pod_status": pod_status,
            "created_at": get_time_ago(dep.metadata.creation_timestamp),
        })
    return out


@app.post("/review-instances/{instance_id}/swap", response_model=VSCodeServerResponse)
async def swap_review_instance(
    instance_id: str,
    assignment_id: str = Form(...),
    student_id: str = Form(...),
    submission_id: str = Form(...),
    mounted_ref: str = Form(""),
):
    """Swap the submission shown in an existing review pod in place.

    Re-stages the new submission onto the PVC and restarts the pod (Recreate),
    so its init container clears /workspace and restores the new submission —
    reusing the same Deployment/Service/Ingress/URL/token. The pod is briefly
    unavailable during the restart, then returns with the new contents.
    """
    if not storage.is_configured():
        raise HTTPException(status_code=503, detail="Submission storage not configured")

    try:
        dep = apps_v1_api.read_namespaced_deployment(instance_id, NAMESPACE)
    except client.exceptions.ApiException as e:
        if e.status == 404:
            raise HTTPException(status_code=404, detail="Review pod not found")
        raise
    if (dep.metadata.labels or {}).get("app") != "vscode-review":
        raise HTTPException(status_code=400, detail="Not a review pod")

    source_key = _review_source_key(assignment_id, student_id, submission_id)
    _stage_review_source(instance_id, source_key)

    now = datetime.now(timezone.utc).isoformat()
    patch = {
        "metadata": {
            "labels": {
                "student": sanitize_name(student_id),
                "submission": sanitize_name(submission_id),
                "mounted": sanitize_name(mounted_ref) or "none",
            }
        },
        "spec": {
            "template": {
                "metadata": {
                    "annotations": {"vscode-manager/swapped-at": now}
                }
            }
        },
    }
    apps_v1_api.patch_namespaced_deployment(instance_id, NAMESPACE, patch)

    url, token, pod_status = _review_runtime(instance_id)
    return VSCodeServerResponse(
        instance_id=instance_id,
        url=url,
        access_token=token,
        status="Swapping",
    )


@app.get("/instances", response_model=List[InstanceSummary])
def list_instances(
    user_id: Optional[str] = None,
    assignment_id: Optional[str] = None,
):
    label_selector = "app=vscode-server"
    if user_id:
        label_selector += f",user={user_id}"
    if assignment_id:
        label_selector += f",assignment={sanitize_name(assignment_id)}"

    deployments = apps_v1_api.list_namespaced_deployment(NAMESPACE, label_selector=label_selector)
    results = []
    for dep in deployments.items:
        meta = dep.metadata
        status = "Running" if dep.spec.replicas > 0 else "Stopped"
        if dep.status.ready_replicas != dep.spec.replicas:
            status = "Unhealthy/Starting"

        # Prefer the label set at creation; fall back to parsing the container
        # image reference for older deployments that predate the label.
        image_name = meta.labels.get("image")
        if not image_name:
            try:
                container_image = dep.spec.template.spec.containers[0].image or ""
                ref = container_image.rsplit("/", 1)[-1]
                image_name = ref.split(":", 1)[0] or None
            except (AttributeError, IndexError):
                image_name = None

        results.append(InstanceSummary(
            instance_id=meta.labels.get("instance"),
            user_id=meta.labels.get("user"),
            image_name=image_name,
            assignment_id=meta.labels.get("assignment"),
            created_at=get_time_ago(meta.creation_timestamp),
            status=status
        ))
    return results

@app.get("/instances/{instance_id}", response_model=InstanceDetail)
def get_instance(instance_id: str):
    try:
        dep = apps_v1_api.read_namespaced_deployment(instance_id, NAMESPACE)
    except client.exceptions.ApiException as e:
        if e.status == 404:
            raise HTTPException(status_code=404, detail="Instance not found")
        raise e

    user_id = dep.metadata.labels.get("user")

    token = "unknown"
    try:
        cm = core_v1_api.read_namespaced_config_map(f"{instance_id}-config", NAMESPACE)
        token = cm.data.get("TOKEN", "unknown")
    except:
        pass

    # FIX: exclude evaluation-job pods which also carry the instance label
    pod_status = "Unknown"
    pod_name = None
    pods = core_v1_api.list_namespaced_pod(
        NAMESPACE, label_selector=f"instance={instance_id},app!=evaluation-job"
    )
    if pods.items:
        # Prefer the Running pod if multiple exist (e.g. during rollouts)
        running_pods = [p for p in pods.items if p.status.phase == "Running"]
        pod = running_pods[0] if running_pods else pods.items[0]
        pod_name = pod.metadata.name
        pod_status = pod.status.phase

    path = f"/instances/{instance_id}"
    return InstanceDetail(
        instance_id=instance_id,
        user_id=user_id,
        url=f"https://{BASE_DOMAIN}{path}?tkn={token}&folder=/workspace",
        access_token=token,
        status="Running" if dep.spec.replicas > 0 else "Stopped",
        pod_status=pod_status,
        pod_name=pod_name,
        created_at=get_time_ago(dep.metadata.creation_timestamp)
    )

def _delete_instance_resources(instance_id: str):
    """Delete every Kubernetes resource backing an instance plus any review
    staging files. Used by both delete_instance and the close teardown."""
    def delete_ignore_404(func, name, **kwargs):
        try:
            func(name, NAMESPACE, **kwargs)
        except client.exceptions.ApiException as e:
            if e.status != 404:
                logger.warning(f"Error deleting {name}: {e}")

    # Cleanup resources (no instance-workspace PVC anymore)
    delete_ignore_404(networking_v1_api.delete_namespaced_ingress, f"{instance_id}-ingress")
    delete_ignore_404(core_v1_api.delete_namespaced_service, f"{instance_id}-service")
    delete_ignore_404(apps_v1_api.delete_namespaced_deployment, instance_id)
    delete_ignore_404(core_v1_api.delete_namespaced_config_map, f"{instance_id}-config")
    delete_ignore_404(core_v1_api.delete_namespaced_config_map, f"{instance_id}-init")

    # Review pods stage a submission tarball on the evaluations PVC — clean it.
    review_stage = Path(EVALUATIONS_BASE) / "_review" / instance_id
    if review_stage.exists():
        shutil.rmtree(review_stage, ignore_errors=True)


@app.delete("/instances/{instance_id}")
def delete_instance(instance_id: str):
    _delete_instance_resources(instance_id)
    return {"status": "Instance deleted", "instance_id": instance_id}


@app.post("/instances/{instance_id}/capture-close")
def capture_close_instance(
    instance_id: str,
    assignment_id: str = Form(...),
    user_id: str = Form(...),
):
    """Snapshot a single student workspace to its on-close capture key, then
    delete it — the per-student equivalent of close-teardown.

    Used when a student finishes a Safe Exam Browser exam: their final
    /workspace is captured exactly like a normal close would, so the professor
    can review a finished student's work the same way (same `onclose` key the
    close teardown and review flow already use). Runs inline (not as a
    background task) so the snapshot is durably stored before we return and the
    student leaves the exam.
    """
    _capture_and_delete_instance(assignment_id, instance_id, user_id)
    return {"status": "Instance captured and deleted", "instance_id": instance_id}


def _capture_and_delete_instance(
    assignment_id: str, instance_id: str, user_id: str
) -> None:
    """Snapshot one workspace's /workspace to its on-close capture key
    (best-effort — never blocks teardown) then delete the instance's resources.

    The single source of truth shared by the assignment-wide close teardown
    and the per-student finish path, so a finished student's capture is
    byte-for-byte the same operation as one iteration of a normal close."""
    if storage.is_configured():
        from evaluation import _find_instance_pod, _snapshot_workspace
        try:
            pod_name = _find_instance_pod(instance_id)
            source_tar = _snapshot_workspace(pod_name)
            storage.upload_bytes(
                storage.onclose_key(assignment_id, user_id), source_tar
            )
        except Exception as e:  # noqa: BLE001 - never block teardown
            logger.warning(
                f"On-close capture failed for instance {instance_id}: {e}"
            )
    _delete_instance_resources(instance_id)


def _run_close_teardown(assignment_id: str, instances: list):
    """Background worker: for each student instance, snapshot its /workspace to
    MinIO (so in-progress work is preserved and reviewable) then delete the
    instance's resources. Runs off the request path so closing returns fast."""
    for instance_id, user_id in instances:
        _capture_and_delete_instance(assignment_id, instance_id, user_id)

    logger.info(
        f"Close teardown finished for {assignment_id}: {len(instances)} instance(s)"
    )


@app.post("/assignments/{assignment_id}/close-teardown")
def close_teardown(assignment_id: str, background_tasks: BackgroundTasks):
    """Schedule capture-then-delete of every student workspace for a closed
    assignment, then return immediately.

    The snapshot + delete loop runs as a background task: each student pod's
    current /workspace is captured to MinIO before its Deployment / Service /
    Ingress are deleted, so the workspace URL stops working and the student can
    no longer connect. Review pods (``app=vscode-review``) are excluded.
    """
    safe_assign = sanitize_name(assignment_id)
    deployments = apps_v1_api.list_namespaced_deployment(
        NAMESPACE, label_selector=f"app=vscode-server,assignment={safe_assign}"
    )
    instances = [
        (
            (d.metadata.labels or {}).get("instance", d.metadata.name),
            (d.metadata.labels or {}).get("user", "unknown"),
        )
        for d in deployments.items
    ]

    background_tasks.add_task(_run_close_teardown, assignment_id, instances)
    return {"assignment_id": assignment_id, "scheduled": len(instances)}

@app.delete("/shared/{user_id}")
def delete_shared_storage(user_id: str):
    deployments = apps_v1_api.list_namespaced_deployment(NAMESPACE, label_selector=f"user={user_id}")
    if len(deployments.items) > 0:
        raise HTTPException(
            status_code=409, 
            detail=f"Cannot delete workspace. User {user_id} has {len(deployments.items)} active instance(s). Delete them first."
        )

    try:
        core_v1_api.delete_namespaced_persistent_volume_claim(f"{user_id}-shared", NAMESPACE)
        return {"status": "Shared storage deleted", "user_id": user_id}
    except client.exceptions.ApiException as e:
        if e.status == 404:
            raise HTTPException(status_code=404, detail="Shared storage not found")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/instances/{instance_id}/logs")
def get_instance_logs(instance_id: str, lines: int = 100):
    # FIX: exclude evaluation-job pods which also carry the instance label
    pods = core_v1_api.list_namespaced_pod(
        NAMESPACE, label_selector=f"instance={instance_id},app!=evaluation-job"
    )
    if not pods.items:
        raise HTTPException(status_code=404, detail="No active pod found for instance")
    
    # Prefer the Running pod if multiple exist
    running_pods = [p for p in pods.items if p.status.phase == "Running"]
    pod = running_pods[0] if running_pods else pods.items[0]
    pod_name = pod.metadata.name

    try:
        logs = core_v1_api.read_namespaced_pod_log(pod_name, NAMESPACE, tail_lines=lines)
        return {"instance_id": instance_id, "pod": pod_name, "logs": logs}
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))

# --- Build Job Tracking ---
@app.get("/builds")
def list_builds():
    """List all devcontainer build jobs with their current status."""
    try:
        jobs = batch_v1_api.list_namespaced_job(
            NAMESPACE, label_selector="app=devcontainer-builder"
        )
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))

    results = []
    for job in sorted(jobs.items, key=lambda j: j.metadata.creation_timestamp or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
        succeeded = job.status.succeeded or 0
        failed = job.status.failed or 0
        active = job.status.active or 0

        if succeeded > 0:
            status = "Completed"
        elif failed > 0:
            status = "Failed"
        elif active > 0:
            status = "Running"
        else:
            status = "Pending"

        job_name = job.metadata.name
        parts = job_name.split("-")
        if len(parts) > 3:
            image_name = "-".join(parts[2:-1])
        else:
            image_name = "unknown"

        result = {
            "job_name": job_name,
            "image_name": image_name,
            "status": status,
            "created_at": get_time_ago(job.metadata.creation_timestamp),
            "started_at": job.metadata.creation_timestamp.isoformat() if job.metadata.creation_timestamp else None,
        }

        if status == "Failed":
            try:
                pods = core_v1_api.list_namespaced_pod(
                    NAMESPACE, label_selector=f"job-name={job_name}"
                )
                if pods.items:
                    pod = pods.items[0]
                    if pod.status.container_statuses:
                        cs = pod.status.container_statuses[0]
                        if cs.state.terminated:
                            result["exit_code"] = cs.state.terminated.exit_code
                            result["reason"] = cs.state.terminated.reason or "Error"
            except Exception:
                pass

        results.append(result)

    return results

@app.get("/builds/{job_name}/logs")
def get_build_logs(job_name: str, lines: int = 100):
    """Get logs from a build job's pod."""
    try:
        pods = core_v1_api.list_namespaced_pod(
            NAMESPACE, label_selector=f"job-name={job_name}"
        )
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))

    if not pods.items:
        raise HTTPException(status_code=404, detail="No pod found for this build job")

    pod_name = pods.items[0].metadata.name
    try:
        logs = core_v1_api.read_namespaced_pod_log(
            pod_name, NAMESPACE, tail_lines=lines
        )
        return {"job_name": job_name, "pod": pod_name, "logs": logs}
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/health")
def health():
    return {"status": "ok"}

# --- Workspace/Image Management ---
import urllib.request
import urllib.error

# Platform-internal images — hidden from ws-list, protected from ws-delete
INTERNAL_IMAGES = {"vscode-manager", "devcontainer-builder", "alpine", "platform-backend", "platform-frontend", "moss-runner", "pod-firewall", "adk-agents"}

def _registry_get(path: str):
    """Make a GET request to the internal Docker registry API."""
    url = f"http://{INTERNAL_REGISTRY}/v2{path}"
    try:
        req = urllib.request.Request(url)
        req.add_header("Accept",
            "application/vnd.docker.distribution.manifest.v2+json, "
            "application/vnd.oci.image.manifest.v1+json, "
            "application/vnd.oci.image.index.v1+json"
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            import json as _json
            return _json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    except urllib.error.URLError as e:
        logger.error(f"Registry unreachable: {e}")
        raise HTTPException(status_code=502, detail=f"Registry unreachable: {e}")

@app.get("/images")
def list_images():
    """List all workspace images in the internal registry (excludes platform images)."""
    data = _registry_get("/_catalog")
    if not data or "repositories" not in data:
        return []

    results = []
    for repo in sorted(data["repositories"]):
        if repo in INTERNAL_IMAGES:
            continue
        try:
            tags_data = _registry_get(f"/{repo}/tags/list")
            tags = (tags_data.get("tags") or []) if tags_data else []
        except Exception:
            continue  # Skip repos that error out (deleted/gc pending)
        # Skip repos that appear in catalog but have no tags (deleted/gc pending)
        if not tags:
            continue
        results.append({
            "image_name": repo,
            "tags": tags,
            "tag_count": len(tags),
        })
    return results

@app.get("/images/{image_name}")
def get_image(image_name: str):
    """Get details about a specific image in the registry."""
    safe_name = sanitize_name(image_name)
    tags_data = _registry_get(f"/{safe_name}/tags/list")
    if not tags_data:
        raise HTTPException(status_code=404, detail=f"Image '{image_name}' not found in registry")

    tags = tags_data.get("tags", [])

    # Check for active build jobs
    build_jobs = batch_v1_api.list_namespaced_job(
        NAMESPACE, label_selector="app=devcontainer-builder"
    )
    active_builds = []
    for job in build_jobs.items:
        if safe_name in job.metadata.name:
            status = "Completed" if (job.status.succeeded or 0) > 0 else \
                     "Failed" if (job.status.failed or 0) > 0 else \
                     "Running" if (job.status.active or 0) > 0 else "Pending"
            active_builds.append({
                "job_name": job.metadata.name,
                "status": status,
                "created_at": get_time_ago(job.metadata.creation_timestamp),
            })

    # Count instances using this image
    deployments = apps_v1_api.list_namespaced_deployment(NAMESPACE, label_selector="app=vscode-server")
    instance_count = 0
    for dep in deployments.items:
        containers = dep.spec.template.spec.containers
        if containers and safe_name in (containers[0].image or ""):
            instance_count += 1

    return {
        "image_name": image_name,
        "registry_path": f"{EXTERNAL_REGISTRY}/{safe_name}",
        "tags": tags,
        "active_instances": instance_count,
        "builds": active_builds,
    }

@app.delete("/images/{image_name}")
def delete_image(image_name: str):
    """Delete an image from the registry (all tags)."""
    safe_name = sanitize_name(image_name)

    # Block deletion of platform-internal images
    if safe_name in INTERNAL_IMAGES:
        raise HTTPException(
            status_code=403,
            detail=f"Cannot delete '{image_name}': this is a platform-internal image"
        )

    # Safety check: don't delete if instances are using it
    deployments = apps_v1_api.list_namespaced_deployment(NAMESPACE, label_selector="app=vscode-server")
    using_instances = []
    for dep in deployments.items:
        containers = dep.spec.template.spec.containers
        if containers and safe_name in (containers[0].image or ""):
            using_instances.append(dep.metadata.labels.get("instance", "unknown"))

    if using_instances:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete image '{image_name}': used by active instances: {', '.join(using_instances)}"
        )

    # Get tags
    tags_data = _registry_get(f"/{safe_name}/tags/list")
    if not tags_data or not tags_data.get("tags"):
        raise HTTPException(status_code=404, detail=f"Image '{image_name}' not found in registry")

    # Delete each tag's manifest
    deleted_tags = []
    errors = []
    for tag in tags_data["tags"]:
        try:
            # Get the manifest digest
            url = f"http://{INTERNAL_REGISTRY}/v2/{safe_name}/manifests/{tag}"
            req = urllib.request.Request(url, method="GET")
            req.add_header("Accept",
                "application/vnd.docker.distribution.manifest.v2+json, "
                "application/vnd.oci.image.manifest.v1+json, "
                "application/vnd.oci.image.index.v1+json"
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                digest = resp.headers.get("Docker-Content-Digest")

            if digest:
                # Delete by digest
                del_url = f"http://{INTERNAL_REGISTRY}/v2/{safe_name}/manifests/{digest}"
                del_req = urllib.request.Request(del_url, method="DELETE")
                del_req.add_header("Accept", "application/vnd.docker.distribution.manifest.v2+json")
                urllib.request.urlopen(del_req, timeout=5)
                deleted_tags.append(tag)
            else:
                errors.append(f"No digest for tag '{tag}'")
        except urllib.error.HTTPError as e:
            if e.code == 405:
                errors.append(f"Registry does not allow deletion (enable REGISTRY_STORAGE_DELETE_ENABLED)")
            else:
                errors.append(f"Failed to delete tag '{tag}': HTTP {e.code}")
        except Exception as e:
            errors.append(f"Failed to delete tag '{tag}': {e}")

    result = {
        "status": "Image deleted" if deleted_tags else "Deletion failed",
        "image_name": image_name,
        "deleted_tags": deleted_tags,
    }
    if errors:
        result["errors"] = errors
    return result
