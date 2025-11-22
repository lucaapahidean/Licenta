from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from kubernetes import client, config
from pydantic import BaseModel
import uuid
import os
import logging
import re
from typing import Optional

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
class ImageBuildRequest(BaseModel):
    base_image: str

class VSCodeServerRequest(BaseModel):
    user_id: str
    base_image: str
    storage_size: Optional[str] = "2Gi"

class VSCodeServerResponse(BaseModel):
    instance_id: str
    url: str
    access_token: str
    status: str

def sanitize_name(name: str) -> str:
    # python:3.11 -> python-3-11
    clean = re.sub(r'[^a-z0-9]', '-', name.lower())
    return clean.strip('-')

# --- Image Building Logic ---
def create_build_job(base_image: str):
    safe_name = sanitize_name(base_image)
    job_name = f"build-vscode-{safe_name}-{uuid.uuid4().hex[:4]}"
    target_image = f"{INTERNAL_REGISTRY}/vscode-{safe_name}:latest"
    
    dockerfile = f"""
    FROM {base_image}
    USER root
    RUN if command -v apt-get; then apt-get update && apt-get install -y curl wget git ca-certificates; \
        elif command -v apk; then apk add --no-cache curl wget git ca-certificates; \
        elif command -v yum; then yum install -y curl wget git ca-certificates; fi
    
    # Install VS Code CLI (x64)
    RUN curl -Lk 'https://code.visualstudio.com/sha/download?build=stable&os=cli-alpine-x64' --output vscode_cli.tar.gz && \
        tar -xf vscode_cli.tar.gz -C /usr/bin/ && \
        rm vscode_cli.tar.gz && \
        chmod +x /usr/bin/code
    RUN mkdir -p /root/.vscode
    """

    # ConfigMap with Dockerfile
    cm_name = f"{job_name}-dockerfile"
    cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=cm_name, labels={"app": "vscode-builder"}),
        data={"Dockerfile": dockerfile}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, cm)

    # Kaniko Job
    job = client.V1Job(
        metadata=client.V1ObjectMeta(name=job_name, labels={"app": "vscode-builder"}),
        spec=client.V1JobSpec(
            ttl_seconds_after_finished=300,
            backoff_limit=1,
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels={"app": "vscode-builder"}),
                spec=client.V1PodSpec(
                    restart_policy="Never",
                    containers=[
                        client.V1Container(
                            name="kaniko",
                            image="gcr.io/kaniko-project/executor:latest",
                            args=[
                                "--dockerfile=/workspace/Dockerfile",
                                f"--destination={target_image}",
                                "--insecure",
                                "--skip-tls-verify"
                            ],
                            volume_mounts=[
                                client.V1VolumeMount(name="dockerfile", mount_path="/workspace")
                            ]
                        )
                    ],
                    volumes=[
                        client.V1Volume(
                            name="dockerfile",
                            config_map=client.V1ConfigMapVolumeSource(name=cm_name)
                        )
                    ]
                )
            )
        )
    )
    batch_v1_api.create_namespaced_job(NAMESPACE, job)
    return target_image, job_name

@app.post("/images/build")
def build_image(request: ImageBuildRequest, background_tasks: BackgroundTasks):
    try:
        target_image, job_name = create_build_job(request.base_image)
        return {"status": "Build Started", "job": job_name, "target_image": target_image}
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
def create_instance(request: VSCodeServerRequest):
    instance_id = f"{request.user_id}-{uuid.uuid4().hex[:6]}"
    token = uuid.uuid4().hex
    
    ensure_pvc(f"{request.user_id}-workspace", request.storage_size, {"app": "vscode-server", "type": "workspace"})
    ensure_pvc(f"{instance_id}-data", "1Gi", {"app": "vscode-server", "instance": instance_id})
    
    safe_name = sanitize_name(request.base_image)
    image_to_run = f"{EXTERNAL_REGISTRY}/vscode-{safe_name}:latest"

    # ConfigMap
    cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=f"{instance_id}-config", labels={"instance": instance_id}),
        data={"TOKEN": token}
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, cm)
    
    # Deployment
    cmd = [
        "code", "serve-web",
        "--accept-server-license-terms",
        "--host", "0.0.0.0", "--port", "8000",
        "--connection-token", token,
        "--server-data-dir", "/root/.vscode/server-data",
        "--server-base-path", f"/instances/{instance_id}"
    ]
    
    deployment = client.V1Deployment(
        metadata=client.V1ObjectMeta(name=instance_id, labels={"app": "vscode-server", "instance": instance_id, "user": request.user_id}),
        spec=client.V1DeploymentSpec(
            replicas=1,
            selector=client.V1LabelSelector(match_labels={"app": "vscode-server", "instance": instance_id}),
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels={"app": "vscode-server", "instance": instance_id}),
                spec=client.V1PodSpec(
                    containers=[
                        client.V1Container(
                            name="main",
                            image=image_to_run,
                            image_pull_policy="Always",
                            command=cmd,
                            ports=[client.V1ContainerPort(container_port=8000)],
                            volume_mounts=[
                                client.V1VolumeMount(name="data", mount_path="/root/.vscode"),
                                client.V1VolumeMount(name="workspace", mount_path="/workspaces")
                            ]
                        )
                    ],
                    volumes=[
                        client.V1Volume(name="data", persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name=f"{instance_id}-data")),
                        client.V1Volume(name="workspace", persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name=f"{request.user_id}-workspace"))
                    ]
                )
            )
        )
    )
    apps_v1_api.create_namespaced_deployment(NAMESPACE, deployment)
    
    # Service
    svc = client.V1Service(
        metadata=client.V1ObjectMeta(name=f"{instance_id}-service", labels={"instance": instance_id}),
        spec=client.V1ServiceSpec(
            selector={"app": "vscode-server", "instance": instance_id},
            ports=[client.V1ServicePort(port=8000, target_port=8000)],
            type="ClusterIP"
        )
    )
    core_v1_api.create_namespaced_service(NAMESPACE, svc)
    
    # Ingress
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

@app.get("/health")
def health():
    return {"status": "ok"}