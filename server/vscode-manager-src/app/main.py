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
from typing import Optional, List
from datetime import datetime, timezone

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

# K8s Setup
try:
    config.load_incluster_config()
except config.ConfigException:
    config.load_kube_config()

core_v1_api = client.CoreV1Api()
apps_v1_api = client.AppsV1Api()
networking_v1_api = client.NetworkingV1Api()
batch_v1_api = client.BatchV1Api()

# Constants
NAMESPACE = os.environ.get("KUBERNETES_NAMESPACE", "default")
BASE_DOMAIN = os.environ.get("BASE_DOMAIN", "vscode.k8s.local")
INTERNAL_REGISTRY = "docker-registry.registry.svc.cluster.local:5000"
EXTERNAL_REGISTRY = "registry.k8s.local"
TLS_SECRET_NAME = "vscode-server-tls"

# Models
class VSCodeServerResponse(BaseModel):
    instance_id: str
    url: str
    access_token: str
    status: str

class InstanceSummary(BaseModel):
    instance_id: str
    user_id: str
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
    2. Uses devcontainer CLI to build the image
    3. Pushes to the internal registry
    """
    safe_name = sanitize_name(image_name)
    job_name = f"build-devcontainer-{safe_name}-{uuid.uuid4().hex[:6]}"
    target_image = f"{INTERNAL_REGISTRY}/{safe_name}:latest"
    
    # Create ConfigMap with workspace tarball (base64 encode for binary_data)
    cm_name = f"{job_name}-workspace"
    workspace_tar_b64 = base64.b64encode(workspace_tar).decode('utf-8')
    cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=cm_name, labels={"app": "devcontainer-builder"}),
        binary_data={"workspace.tar.gz": workspace_tar_b64}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, cm)
    
    # Build script that will run in the Job
    build_script = f"""#!/bin/bash
set -e

echo "=== DevContainer Build Job ==="
echo "Target image: {target_image}"

# Start Docker daemon in background
echo "Starting Docker daemon..."
dockerd &
DOCKERD_PID=$!

# Wait for Docker to be ready
echo "Waiting for Docker to start..."
timeout 30 sh -c 'until docker info >/dev/null 2>&1; do sleep 1; done' || {{
    echo "ERROR: Docker daemon failed to start"
    exit 1
}}
echo "Docker daemon ready"

# Copy workspace tarball to writable location
echo "Copying workspace to writable directory..."
cp /workspace-source/workspace.tar.gz /workspace-build/

# Extract workspace
cd /workspace-build
echo "Extracting workspace..."
tar -xzf workspace.tar.gz
cd workspace

# Verify .devcontainer exists
if [ ! -d ".devcontainer" ]; then
    echo "ERROR: No .devcontainer directory found!"
    exit 1
fi

echo "Found .devcontainer configuration"
ls -la .devcontainer/

# Build using devcontainer CLI
echo "Building devcontainer..."
devcontainer build \\
    --workspace-folder . \\
    --image-name {target_image} \\
    --platform linux/amd64

# Tag for registry
echo "Tagging image for registry..."
docker tag {target_image} {target_image}

# Push to registry
echo "Pushing to registry..."
docker push {target_image}

echo "Build complete!"
docker images | grep {safe_name} || echo "Image built: {target_image}"

# Cleanup: Stop Docker daemon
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
                                client.V1VolumeMount(
                                    name="workspace-source",
                                    mount_path="/workspace-source",
                                    read_only=True
                                ),
                                client.V1VolumeMount(
                                    name="workspace-build",
                                    mount_path="/workspace-build"
                                ),
                                client.V1VolumeMount(
                                    name="script",
                                    mount_path="/scripts"
                                )
                            ],
                            security_context=client.V1SecurityContext(
                                privileged=True  # Required for buildah
                            )
                        )
                    ],
                    volumes=[
                        client.V1Volume(
                            name="workspace-source",
                            config_map=client.V1ConfigMapVolumeSource(name=cm_name)
                        ),
                        client.V1Volume(
                            name="workspace-build",
                            empty_dir=client.V1EmptyDirVolumeSource()
                        ),
                        client.V1Volume(
                            name="script",
                            config_map=client.V1ConfigMapVolumeSource(
                                name=script_cm_name,
                                default_mode=0o755
                            )
                        )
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

@app.post("/instances", response_model=VSCodeServerResponse)
async def create_instance(
    workspace: UploadFile = File(...),
    user_id: str = Form(...),
    image_name: str = Form(...),
    storage_size: str = Form("2Gi"),
    instance_storage_size: str = Form("1Gi")
):
    """Create a VS Code Server instance"""
    instance_id = f"{user_id}-{uuid.uuid4().hex[:6]}"
    token = uuid.uuid4().hex
    
    # Read workspace content
    workspace_content = await workspace.read()
    
    # Create PVCs
    ensure_pvc(
        f"{user_id}-shared", 
        storage_size, 
        {"app": "vscode-server", "type": "shared", "user": user_id}
    )
    ensure_pvc(
        f"{instance_id}-workspace", 
        instance_storage_size, 
        {"app": "vscode-server", "instance": instance_id}
    )
    
    safe_name = sanitize_name(image_name)
    image_to_run = f"{EXTERNAL_REGISTRY}/{safe_name}:latest"
    
    # Create ConfigMap with token and workspace (base64 encode for binary_data)
    workspace_content_b64 = base64.b64encode(workspace_content).decode('utf-8')
    cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(
            name=f"{instance_id}-config",
            labels={"instance": instance_id}
        ),
        data={"TOKEN": token},
        binary_data={"workspace.tar.gz": workspace_content_b64}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, cm)
    
    # Init script to extract workspace and start VS Code Server
    init_script = f"""#!/bin/bash
set -e

echo "=== VS Code Server Instance Startup ==="

# Set proper permissions on mounted volumes
# Make them owned by root but writable by everyone
echo "Setting permissions on mounted volumes..."
chown -R root:root /workspace /shared
chmod -R 777 /workspace /shared

# Extract workspace to instance storage
if [ -f /config/workspace.tar.gz ]; then
    echo "Extracting workspace to /workspace..."
    cd /workspace
    tar -xzf /config/workspace.tar.gz --strip-components=1
    
    # Ensure extracted files are accessible to all users
    chmod -R 777 /workspace
    
    echo "Workspace extracted successfully"
    ls -la /workspace/
fi

# Read devcontainer.json configuration
echo "Reading devcontainer configuration..."
CONFIG_JSON="/workspace/.devcontainer/devcontainer.json"

# Detect which user should run VS Code Server
# Priority: remoteUser from devcontainer.json > existing non-root user > root
RUN_AS_USER="root"

if [ -f "$CONFIG_JSON" ] && command -v jq > /dev/null 2>&1; then
    # Try to get remoteUser from devcontainer.json
    REMOTE_USER=$(jq -r '.remoteUser // empty' "$CONFIG_JSON" 2>/dev/null || echo "")
    
    if [ -n "$REMOTE_USER" ] && [ "$REMOTE_USER" != "null" ]; then
        if id "$REMOTE_USER" &>/dev/null; then
            RUN_AS_USER="$REMOTE_USER"
            echo "Using remoteUser from devcontainer.json: $RUN_AS_USER"
        else
            echo "Warning: remoteUser '$REMOTE_USER' not found, falling back to detection"
        fi
    fi
fi

# If still root, try to detect a non-root user
if [ "$RUN_AS_USER" = "root" ]; then
    # Look for common non-root users
    for user in vscode node ubuntu debian alpine; do
        if id "$user" &>/dev/null 2>&1; then
            RUN_AS_USER="$user"
            echo "Detected non-root user: $RUN_AS_USER"
            break
        fi
    done
fi

echo "Will run VS Code Server as: $RUN_AS_USER"

# Determine home directory for the user
if [ "$RUN_AS_USER" = "root" ]; then
    USER_HOME="/root"
else
    USER_HOME=$(eval echo ~$RUN_AS_USER)
fi

echo "User home directory: $USER_HOME"

# Install VS Code extensions and apply settings
if [ -f "$CONFIG_JSON" ] && command -v jq > /dev/null 2>&1; then
    echo "Processing VS Code customizations..."
    
    # Get extensions
    extensions=$(jq -r '.customizations?.vscode?.extensions[]? // empty' "$CONFIG_JSON" 2>/dev/null || echo "")
    
    # Get settings
    settings=$(jq -r '.customizations?.vscode?.settings // {{}}' "$CONFIG_JSON" 2>/dev/null || echo "{{}}")
    
    # Determine VS Code Server data directory
    VSCODE_DIR="$USER_HOME/.vscode-server"
    
    # Install extensions if any
    if [ -n "$extensions" ]; then
        echo "Installing VS Code extensions..."
        echo "$extensions" | while read -r ext; do
            if [ -n "$ext" ] && [ "$ext" != "null" ]; then
                echo "Installing: $ext"
                if [ "$RUN_AS_USER" = "root" ]; then
                    code --install-extension "$ext" || echo "  Warning: Failed to install $ext"
                else
                    su - "$RUN_AS_USER" -c "code --install-extension $ext" || echo "  Warning: Failed to install $ext"
                fi
            fi
        done
    fi
    
    # Apply settings if any
    if [ "$settings" != "{{}}" ] && [ "$settings" != "null" ]; then
        echo "Applying VS Code settings..."
        mkdir -p "$VSCODE_DIR/data/Machine"
        echo "$settings" > "$VSCODE_DIR/data/Machine/settings.json"
        
        # Make sure the user can access their VS Code config
        if [ "$RUN_AS_USER" != "root" ]; then
            chown -R "$RUN_AS_USER:$RUN_AS_USER" "$VSCODE_DIR" 2>/dev/null || true
        fi
        chmod -R 755 "$VSCODE_DIR"
    fi
fi

# Start VS Code Server
echo "Starting VS Code Server on port 8000..."
echo "Workspace: /workspace"
echo "Shared storage: /shared"

if [ "$RUN_AS_USER" = "root" ]; then
    # Run as root
    cd /workspace
    exec code serve-web \\
        --accept-server-license-terms \\
        --host 0.0.0.0 \\
        --port 8000 \\
        --connection-token {token} \\
        --server-base-path /instances/{instance_id}
else
    # Run as detected user
    exec su - "$RUN_AS_USER" -c "cd /workspace && code serve-web \\
        --accept-server-license-terms \\
        --host 0.0.0.0 \\
        --port 8000 \\
        --connection-token {token} \\
        --server-base-path /instances/{instance_id}"
fi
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
    
    # Create Deployment
    deployment = client.V1Deployment(
        metadata=client.V1ObjectMeta(
            name=instance_id,
            labels={
                "app": "vscode-server",
                "instance": instance_id,
                "user": user_id
            }
        ),
        spec=client.V1DeploymentSpec(
            replicas=1,
            selector=client.V1LabelSelector(
                match_labels={"app": "vscode-server", "instance": instance_id}
            ),
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(
                    labels={"app": "vscode-server", "instance": instance_id}
                ),
                spec=client.V1PodSpec(
                    containers=[
                        client.V1Container(
                            name="main",
                            image=image_to_run,
                            image_pull_policy="Always",
                            command=["/bin/bash", "/init/init.sh"],
                            ports=[client.V1ContainerPort(container_port=8000)],
                            security_context=client.V1SecurityContext(
                                run_as_user=0,  # Run as root to fix permissions
                                run_as_group=0
                            ),
                            volume_mounts=[
                                client.V1VolumeMount(
                                    name="workspace",
                                    mount_path="/workspace"
                                ),
                                client.V1VolumeMount(
                                    name="shared",
                                    mount_path="/shared"
                                ),
                                client.V1VolumeMount(
                                    name="config",
                                    mount_path="/config"
                                ),
                                client.V1VolumeMount(
                                    name="init-script",
                                    mount_path="/init"
                                )
                            ]
                        )
                    ],
                    volumes=[
                        client.V1Volume(
                            name="workspace",
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                                claim_name=f"{instance_id}-workspace"
                            )
                        ),
                        client.V1Volume(
                            name="shared",
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                                claim_name=f"{user_id}-shared"
                            )
                        ),
                        client.V1Volume(
                            name="config",
                            config_map=client.V1ConfigMapVolumeSource(
                                name=f"{instance_id}-config"
                            )
                        ),
                        client.V1Volume(
                            name="init-script",
                            config_map=client.V1ConfigMapVolumeSource(
                                name=script_cm_name,
                                default_mode=0o755
                            )
                        )
                    ]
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
            selector={"app": "vscode-server", "instance": instance_id},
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
        url=f"https://{BASE_DOMAIN}{path}?tkn={token}",
        access_token=token,
        status="Created"
    )

@app.get("/instances", response_model=List[InstanceSummary])
def list_instances(user_id: Optional[str] = None):
    label_selector = "app=vscode-server"
    if user_id:
        label_selector += f",user={user_id}"
    
    deployments = apps_v1_api.list_namespaced_deployment(NAMESPACE, label_selector=label_selector)
    results = []
    for dep in deployments.items:
        meta = dep.metadata
        status = "Running" if dep.spec.replicas > 0 else "Stopped"
        if dep.status.ready_replicas != dep.spec.replicas:
            status = "Unhealthy/Starting"

        results.append(InstanceSummary(
            instance_id=meta.labels.get("instance"),
            user_id=meta.labels.get("user"),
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

    pod_status = "Unknown"
    pod_name = None
    pods = core_v1_api.list_namespaced_pod(NAMESPACE, label_selector=f"instance={instance_id}")
    if pods.items:
        pod = pods.items[0]
        pod_name = pod.metadata.name
        pod_status = pod.status.phase

    path = f"/instances/{instance_id}"
    return InstanceDetail(
        instance_id=instance_id,
        user_id=user_id,
        url=f"https://{BASE_DOMAIN}{path}?tkn={token}",
        access_token=token,
        status="Running" if dep.spec.replicas > 0 else "Stopped",
        pod_status=pod_status,
        pod_name=pod_name,
        created_at=get_time_ago(dep.metadata.creation_timestamp)
    )

@app.delete("/instances/{instance_id}")
def delete_instance(instance_id: str):
    def delete_ignore_404(func, name, **kwargs):
        try:
            func(name, NAMESPACE, **kwargs)
        except client.exceptions.ApiException as e:
            if e.status != 404:
                logger.warning(f"Error deleting {name}: {e}")

    # Cleanup resources
    delete_ignore_404(networking_v1_api.delete_namespaced_ingress, f"{instance_id}-ingress")
    delete_ignore_404(core_v1_api.delete_namespaced_service, f"{instance_id}-service")
    delete_ignore_404(apps_v1_api.delete_namespaced_deployment, instance_id)
    delete_ignore_404(core_v1_api.delete_namespaced_config_map, f"{instance_id}-config")
    delete_ignore_404(core_v1_api.delete_namespaced_config_map, f"{instance_id}-init")
    delete_ignore_404(core_v1_api.delete_namespaced_persistent_volume_claim, f"{instance_id}-workspace")

    return {"status": "Instance and local data deleted", "instance_id": instance_id}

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
    pods = core_v1_api.list_namespaced_pod(NAMESPACE, label_selector=f"instance={instance_id}")
    if not pods.items:
        raise HTTPException(status_code=404, detail="No active pod found for instance")
    
    pod_name = pods.items[0].metadata.name
    try:
        logs = core_v1_api.read_namespaced_pod_log(pod_name, NAMESPACE, tail_lines=lines)
        return {"instance_id": instance_id, "pod": pod_name, "logs": logs}
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/health")
def health():
    return {"status": "ok"}