"""
Evaluation API — FastAPI router for the submission & auto-evaluation pipeline.

Endpoints:
    POST   /evaluations/{assignment_id}         Upload evaluation bundle
    GET    /evaluations/{assignment_id}          Get evaluation metadata
    GET    /evaluations                          List all evaluations
    DELETE /evaluations/{assignment_id}          Delete evaluation bundle
    POST   /submissions                          Submit from a running instance
    GET    /submissions/{submission_id}           Get submission results
    GET    /submissions/{submission_id}/status    Quick status check
    GET    /submissions/{submission_id}/logs      Raw evaluation logs
    GET    /submissions                           List submissions

Integrates with the existing Kubernetes setup — uses the same API clients,
naming conventions, and Job patterns as the instance manager.
"""

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from kubernetes import client
from kubernetes.stream import stream as k8s_stream
from pydantic import BaseModel
from typing import Optional, List
import uuid
import os
import json
import tarfile
import io
import base64
import logging
import re
import shutil
from pathlib import Path
from datetime import datetime, timezone

import storage

logger = logging.getLogger(__name__)

router = APIRouter(tags=["evaluation"])

# ── Shared K8s clients (imported from main at include time) ─────────────
# These are set by init_evaluation_router() called from main.py
core_v1_api = None
apps_v1_api = None
batch_v1_api = None
networking_v1_api = None

NAMESPACE = os.environ.get("KUBERNETES_NAMESPACE", "default")
BASE_DOMAIN = os.environ.get("BASE_DOMAIN", "vscode.k8s.local")
EXTERNAL_REGISTRY = os.environ.get("EXTERNAL_REGISTRY", "registry.k8s.local")
TLS_SECRET_NAME = "vscode-server-tls"

# Where evaluation bundles are stored (mounted PVC)
EVALUATIONS_BASE = os.environ.get("EVALUATIONS_PATH", "/data/evaluations")

# Path to the runner script inside *this* container (baked into manager image)
RUNNER_SCRIPT_PATH = os.path.join(os.path.dirname(__file__), "evaluate_runner.py")

# Delimiters matching the runner's output (kept as a fallback when the
# report file can't be read; the primary transport is a file on the PVC).
RESULT_DELIM_START = "===EVALUATION_RESULT_START==="
RESULT_DELIM_END = "===EVALUATION_RESULT_END==="

# Per-submission directory on the evaluations PVC, holding the student
# source tarball and the runner's report.json. Owned by the manager;
# mounted into the eval Job via subPath.
SUBMISSIONS_SUBDIR = "_submissions"

# Image used for the lightweight init container that stages hidden tests
# into the sandboxed emptyDir.
INIT_IMAGE = os.environ.get("EVALUATION_INIT_IMAGE", f"{EXTERNAL_REGISTRY}/alpine:latest")

# Non-root user the runner drops to before executing student-controlled
# commands inside the eval Job. UID is high enough to avoid clashing with
# default devcontainer users like "vscode" (1000) or "node" (1000).
SANDBOX_USER = "student"
SANDBOX_UID = 2000


def _submission_dir(submission_id: str) -> Path:
    """Path on the manager's filesystem (PVC mounted at EVALUATIONS_BASE)."""
    return Path(EVALUATIONS_BASE) / SUBMISSIONS_SUBDIR / submission_id


def init_evaluation_router(core_api, apps_api, batch_api, net_api):
    """Called from main.py to inject the shared K8s API clients."""
    global core_v1_api, apps_v1_api, batch_v1_api, networking_v1_api
    core_v1_api = core_api
    apps_v1_api = apps_api
    batch_v1_api = batch_api
    networking_v1_api = net_api


# ── Helpers ─────────────────────────────────────────────────────────────

def sanitize_name(name: str) -> str:
    clean = re.sub(r'[^a-z0-9]', '-', name.lower())
    return clean.strip('-')[:50]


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


def get_assignment_path(assignment_id: str) -> Path:
    return Path(EVALUATIONS_BASE) / sanitize_name(assignment_id)


# ── Response Models ─────────────────────────────────────────────────────

class EvaluationInfo(BaseModel):
    assignment_id: str
    image_name: str
    pipeline_summary: dict
    created_at: str


class SubmissionResponse(BaseModel):
    submission_id: str
    assignment_id: str
    user_id: str
    instance_id: str
    job_name: str
    status: str


class SubmissionDetail(BaseModel):
    submission_id: str
    assignment_id: str
    user_id: str
    instance_id: str
    status: str  # Pending, Running, Completed, Failed
    job_name: str
    created_at: str
    report: Optional[dict] = None


class SubmissionSummary(BaseModel):
    submission_id: str
    assignment_id: str
    user_id: str
    instance_id: str
    status: str
    created_at: str
    score: Optional[str] = None


# ── Evaluation Bundle Endpoints ─────────────────────────────────────────

@router.post("/evaluations/{assignment_id}")
async def upload_evaluation(
    assignment_id: str,
    bundle: UploadFile = File(..., description="tar.gz archive of the evaluation directory"),
    image_name: str = Form(..., description="Devcontainer image to use for evaluation"),
):
    """
    Professor uploads an evaluation bundle for an assignment.

    The bundle is a tar.gz containing:
        pipeline.json           — stage definitions
        tests/                  — .in / .expected pairs (optional)
        scripts/                — custom scripts (optional)

    The image_name must reference a previously built devcontainer image.
    """
    safe_id = sanitize_name(assignment_id)
    dest = get_assignment_path(assignment_id)

    # Ensure base directory exists
    Path(EVALUATIONS_BASE).mkdir(parents=True, exist_ok=True)

    # Clean previous upload if exists
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    # Extract bundle
    try:
        bundle_bytes = await bundle.read()
        tar_buf = io.BytesIO(bundle_bytes)
        with tarfile.open(fileobj=tar_buf, mode="r:gz") as tar:
            # Security: prevent path traversal
            for member in tar.getmembers():
                if member.name.startswith("/") or ".." in member.name:
                    raise HTTPException(status_code=400, detail=f"Invalid path in archive: {member.name}")
            tar.extractall(path=str(dest))
    except tarfile.TarError as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"Invalid tar.gz archive: {e}")

    # Find pipeline.json (might be nested one level if tarball has a root dir)
    pipeline_file = None
    for candidate in [dest / "pipeline.json", *dest.rglob("pipeline.json")]:
        if candidate.exists():
            pipeline_file = candidate
            break

    if pipeline_file is None:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(status_code=400, detail="pipeline.json not found in bundle")

    # If pipeline.json is nested, flatten to dest root
    if pipeline_file.parent != dest:
        nested_root = pipeline_file.parent
        for item in nested_root.iterdir():
            target = dest / item.name
            if target.exists() and target != item:
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            shutil.move(str(item), str(target))
        if nested_root != dest and nested_root.exists():
            shutil.rmtree(nested_root, ignore_errors=True)

    # Validate pipeline.json
    try:
        with open(dest / "pipeline.json") as f:
            pipeline = json.load(f)
    except json.JSONDecodeError as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"Invalid pipeline.json: {e}")

    if "stages" not in pipeline:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(status_code=400, detail="pipeline.json must contain a 'stages' array")

    # Store metadata
    metadata = {
        "assignment_id": assignment_id,
        "image_name": image_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "total_points": pipeline.get("total_points", 100),
        "stage_count": len(pipeline["stages"]),
        "stage_names": [s.get("name", "unnamed") for s in pipeline["stages"]],
    }
    with open(dest / "metadata.json", "w") as f:
        json.dump(metadata, f, indent=2)

    logger.info(f"Evaluation bundle uploaded for assignment '{assignment_id}' (image: {image_name})")

    return {
        "status": "Evaluation bundle uploaded",
        "assignment_id": assignment_id,
        "image_name": image_name,
        "stages": len(pipeline["stages"]),
        "total_points": pipeline.get("total_points", 100),
    }


@router.get("/evaluations/{assignment_id}", response_model=EvaluationInfo)
def get_evaluation(assignment_id: str):
    """Get metadata about an uploaded evaluation bundle."""
    dest = get_assignment_path(assignment_id)
    meta_file = dest / "metadata.json"

    if not meta_file.exists():
        raise HTTPException(status_code=404, detail=f"No evaluation found for assignment '{assignment_id}'")

    with open(meta_file) as f:
        metadata = json.load(f)

    with open(dest / "pipeline.json") as f:
        pipeline = json.load(f)

    return EvaluationInfo(
        assignment_id=metadata["assignment_id"],
        image_name=metadata["image_name"],
        pipeline_summary={
            "total_points": pipeline.get("total_points", 100),
            "stages": [
                {"name": s.get("name"), "type": s.get("type"), "points": s.get("points", 0)}
                for s in pipeline.get("stages", [])
            ],
        },
        created_at=metadata["created_at"],
    )


@router.get("/evaluations")
def list_evaluations():
    """List all uploaded evaluation bundles."""
    base = Path(EVALUATIONS_BASE)
    if not base.exists():
        return []

    results = []
    for entry in sorted(base.iterdir()):
        meta_file = entry / "metadata.json"
        if meta_file.exists():
            with open(meta_file) as f:
                meta = json.load(f)
            results.append({
                "assignment_id": meta.get("assignment_id"),
                "image_name": meta.get("image_name"),
                "total_points": meta.get("total_points"),
                "stage_count": meta.get("stage_count"),
                "created_at": meta.get("created_at"),
            })
    return results


@router.delete("/evaluations/{assignment_id}")
def delete_evaluation(assignment_id: str):
    """Delete an evaluation bundle."""
    dest = get_assignment_path(assignment_id)
    if not dest.exists():
        raise HTTPException(status_code=404, detail="Evaluation not found")

    shutil.rmtree(dest)
    logger.info(f"Evaluation bundle deleted for assignment '{assignment_id}'")
    return {"status": "Evaluation deleted", "assignment_id": assignment_id}


# ── Instance Workspace Snapshotting ─────────────────────────────────────

def _find_instance_pod(instance_id: str) -> str:
    """Find the running pod for an instance. Returns pod name or raises."""
    # Exclude evaluation job pods which also carry the instance label
    pods = core_v1_api.list_namespaced_pod(
        NAMESPACE, label_selector=f"instance={instance_id},app!=evaluation-job"
    )

    if not pods.items:
        raise HTTPException(
            status_code=404,
            detail=f"No running pod found for instance '{instance_id}'"
        )

    # Find the pod that is actually Running (skip Succeeded/Failed/Pending)
    for pod in pods.items:
        if pod.status.phase == "Running":
            return pod.metadata.name

    # No running pod found — report the phase of the first one
    phase = pods.items[0].status.phase
    raise HTTPException(
        status_code=409,
        detail=f"Instance pod is not running (current phase: {phase})"
    )


def _get_instance_user(instance_id: str) -> str:
    """Get the user_id from an instance's deployment labels."""
    try:
        dep = apps_v1_api.read_namespaced_deployment(instance_id, NAMESPACE)
        return dep.metadata.labels.get("user", "unknown")
    except client.exceptions.ApiException as e:
        if e.status == 404:
            raise HTTPException(status_code=404, detail=f"Instance '{instance_id}' not found")
        raise


def _snapshot_workspace(pod_name: str) -> bytes:
    """
    Exec into a running instance pod and tar the /workspace directory.

    Uses base64 encoding over the exec channel to safely transfer binary
    data through the K8s websocket API.

    Returns the raw tar.gz bytes.
    """
    logger.info(f"Snapshotting workspace from pod {pod_name}")

    # Tar the workspace, base64-encode it so it survives the text-based
    # websocket channel without corruption
    exec_command = [
        "bash", "-c",
        "tar czf - -C /workspace . 2>/dev/null | base64 -w0"
    ]

    try:
        resp = k8s_stream(
            core_v1_api.connect_get_namespaced_pod_exec,
            pod_name,
            NAMESPACE,
            command=exec_command,
            stderr=True,
            stdin=False,
            stdout=True,
            tty=False,
        )
    except client.exceptions.ApiException as e:
        logger.error(f"Failed to exec into pod {pod_name}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to snapshot workspace: {e.reason}"
        )

    if not resp or not resp.strip():
        raise HTTPException(
            status_code=500,
            detail="Workspace snapshot returned empty — is /workspace populated?"
        )

    try:
        source_tar = base64.b64decode(resp.strip())
    except Exception as e:
        logger.error(f"Failed to decode workspace snapshot: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to decode workspace snapshot: {e}"
        )

    logger.info(f"Workspace snapshot: {len(source_tar)} bytes from pod {pod_name}")

    if len(source_tar) > 10 * 1024 * 1024:  # 10MB limit
        raise HTTPException(
            status_code=400,
            detail=f"Workspace snapshot too large ({len(source_tar)} bytes, max 10MB)"
        )

    return source_tar


# ── Submission Endpoints ────────────────────────────────────────────────

@router.post("/submissions", response_model=SubmissionResponse)
def create_submission(
    assignment_id: str = Form(...),
    instance_id: str = Form(...),
    preview: bool = Form(False),
):
    """
    Submit code from a running instance for evaluation.

    The API will:
    1. Find the running pod for the given instance
    2. Exec into it and tar the /workspace directory
    3. Create an evaluation K8s Job with the snapshot
    4. Return the submission ID for tracking

    The user_id is inferred from the instance — no need to specify it.

    When `preview` is True (a professor testing the pipeline from a draft's
    preview workspace), the run is throwaway: the source is staged only so the
    eval Job can read it, and the MinIO archive + MOSS snapshot are skipped.
    """
    # Validate evaluation exists
    eval_path = get_assignment_path(assignment_id)
    meta_file = eval_path / "metadata.json"
    if not meta_file.exists():
        raise HTTPException(
            status_code=404,
            detail=f"No evaluation found for assignment '{assignment_id}'"
        )

    with open(meta_file) as f:
        metadata = json.load(f)

    image_name = metadata["image_name"]

    # Resolve instance → pod → user
    user_id = _get_instance_user(instance_id)
    pod_name = _find_instance_pod(instance_id)

    # Snapshot the workspace from the running pod
    source_tar = _snapshot_workspace(pod_name)

    # Generate submission ID
    prefix = "preview" if preview else "sub"
    submission_id = f"{prefix}-{sanitize_name(user_id)}-{uuid.uuid4().hex[:8]}"

    # Persist the source tarball on the PVC: this is what the eval Job
    # reads (mounted at /source via subPath) and what MOSS analyses later.
    # Using the PVC instead of a ConfigMap removes the 1 MiB cap.
    sub_dir = _submission_dir(submission_id)
    sub_dir.mkdir(parents=True, exist_ok=True)
    (sub_dir / "source.tar.gz").write_bytes(source_tar)

    # Preview runs are throwaway: skip the durable archive and MOSS snapshot.
    if not preview:
        # Archive the submission source to the MinIO submissions bucket — this is
        # the durable per-submission store the professor review flow restores from.
        # Non-fatal: a storage outage must not break grading (the PVC copy above
        # still drives the eval Job, and the DB keeps the graded record).
        if storage.is_configured():
            try:
                storage.upload_bytes(
                    storage.submission_key(assignment_id, user_id, submission_id),
                    source_tar,
                )
            except Exception as e:
                logger.warning(f"Failed to archive submission {submission_id} to MinIO: {e}")

        # Store the snapshot for later MOSS analysis (latest submission per user)
        try:
            from moss import sanitize_name as _san
            safe_assignment = _san(assignment_id)
            safe_user = _san(user_id)
            dest = Path(EVALUATIONS_BASE) / "_snapshots" / safe_assignment / safe_user

            if dest.exists():
                shutil.rmtree(dest)
            dest.mkdir(parents=True, exist_ok=True)

            (dest / "source.tar.gz").write_bytes(source_tar)
            meta = {
                "submission_id": submission_id,
                "assignment_id": assignment_id,
                "user_id": user_id,
                "stored_at": datetime.now(timezone.utc).isoformat(),
                "size_bytes": len(source_tar),
            }
            (dest / "metadata.json").write_text(json.dumps(meta, indent=2))
            logger.info(f"Stored MOSS snapshot for {submission_id}")
        except Exception as e:
            # Non-fatal — don't break the submission if snapshot storage fails
            logger.warning(f"Failed to store MOSS snapshot: {e}")

    try:
        job_name = _create_evaluation_job(
            submission_id=submission_id,
            assignment_id=assignment_id,
            user_id=user_id,
            instance_id=instance_id,
            image_name=image_name,
        )
    except Exception as e:
        logger.error(f"Failed to create evaluation job: {e}")
        # Clean up the source tarball we just wrote so it doesn't accumulate
        shutil.rmtree(sub_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Failed to create evaluation job: {e}")

    logger.info(
        f"Submission {submission_id} created: user={user_id}, "
        f"instance={instance_id}, assignment={assignment_id}, job={job_name}"
    )

    return SubmissionResponse(
        submission_id=submission_id,
        assignment_id=assignment_id,
        user_id=user_id,
        instance_id=instance_id,
        job_name=job_name,
        status="Pending",
    )


# ── Evaluation Job Creation ─────────────────────────────────────────────

def _create_evaluation_job(
    submission_id: str,
    assignment_id: str,
    user_id: str,
    instance_id: str,
    image_name: str,
) -> str:
    """Create the K8s Job that runs the evaluation pipeline.

    Volume layout:
      - evaluations PVC, subPath=<assignment>          → /eval-src  (init only, ro)
      - evaluations PVC, subPath=_submissions/<sub_id> → /source    (main, ro: source.tar.gz)
                                                       → /reports   (main, rw: report.json)
      - emptyDir                                       → /eval-private (root-owned 0700)
      - emptyDir                                       → /workspace
      - runner / entry ConfigMaps                      → /runner, /entry
    """
    safe_image = sanitize_name(image_name)
    job_name = f"eval-{submission_id}"
    image_ref = f"{EXTERNAL_REGISTRY}/{safe_image}:latest"

    labels = {
        "app": "evaluation-job",
        "submission": submission_id,
        "assignment": sanitize_name(assignment_id),
        "user": sanitize_name(user_id),
        "instance": instance_id,
    }

    # ── ConfigMap: evaluation runner script ─────────────────────────
    runner_cm_name = f"{submission_id}-runner"
    with open(RUNNER_SCRIPT_PATH) as f:
        runner_code = f.read()

    runner_cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=runner_cm_name, labels=labels),
        data={"evaluate_runner.py": runner_code},
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, runner_cm)

    # ── ConfigMap: entrypoint script ────────────────────────────────
    entrypoint_cm_name = f"{submission_id}-entry"
    entrypoint_script = f"""#!/bin/bash
set -e

echo "=== Evaluation Job: {submission_id} ==="
echo "Assignment : {assignment_id}"
echo "User       : {user_id}"
echo "Instance   : {instance_id}"
echo "Image      : {image_ref}"
echo ""

# 1. Extract student source code into /workspace
echo "Extracting student workspace snapshot..."
mkdir -p /workspace
cd /workspace
tar xzf /source/source.tar.gz
echo "Workspace contents:"
find /workspace -type f | head -50

# 2. Create the sandbox user and hand /workspace to it. The hidden tests
#    live in /eval-private (root:root 0700, staged by the init container),
#    so a misbehaving student binary can't read them.
if ! id -u {SANDBOX_USER} >/dev/null 2>&1; then
    if command -v useradd >/dev/null 2>&1; then
        useradd -m -u {SANDBOX_UID} -s /bin/bash {SANDBOX_USER}
    elif command -v adduser >/dev/null 2>&1; then
        adduser -D -u {SANDBOX_UID} -s /bin/sh {SANDBOX_USER}
    else
        echo "ERROR: cannot create sandbox user — image lacks useradd/adduser" >&2
        exit 1
    fi
fi
chown -R {SANDBOX_USER}:{SANDBOX_USER} /workspace

# 3. Run the evaluation pipeline as root. The runner uses runuser to
#    drop privileges per-command for build/lint/test-suite stages.
echo ""
echo "Starting evaluation..."
export SANDBOX_USER={SANDBOX_USER}
export REPORT_PATH=/reports/report.json
python3 /runner/evaluate_runner.py \\
    --pipeline /eval-private/pipeline.json \\
    --workspace /workspace \\
    --evaluation /eval-private

echo ""
echo "=== Evaluation Job Complete ==="
"""
    entry_cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=entrypoint_cm_name, labels=labels),
        data={"entrypoint.sh": entrypoint_script},
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, entry_cm)

    # ── Build the Job spec ──────────────────────────────────────────
    eval_subpath = sanitize_name(assignment_id)
    submission_subpath = f"{SUBMISSIONS_SUBDIR}/{submission_id}"

    # initContainer: copy the evaluation bundle from the PVC into a
    # private emptyDir owned by root with 0700 permissions. The main
    # container then never sees the PVC path directly, so the unprivileged
    # student user can't read hidden tests via /evaluation.
    init_container = client.V1Container(
        name="stage-evaluation",
        image=INIT_IMAGE,
        image_pull_policy="IfNotPresent",
        command=[
            "sh", "-c",
            "set -e; "
            "cp -R /eval-src/. /eval-private/; "
            "chown -R 0:0 /eval-private; "
            "chmod -R go-rwx /eval-private; "
            "chmod 700 /eval-private; "
            "echo 'Evaluation bundle staged to /eval-private'"
        ],
        volume_mounts=[
            client.V1VolumeMount(
                name="evaluations",
                mount_path="/eval-src",
                read_only=True,
                sub_path=eval_subpath,
            ),
            client.V1VolumeMount(
                name="eval-private",
                mount_path="/eval-private",
            ),
        ],
        resources=client.V1ResourceRequirements(
            limits={"cpu": "200m", "memory": "64Mi"},
            requests={"cpu": "50m", "memory": "32Mi"},
        ),
    )

    job = client.V1Job(
        metadata=client.V1ObjectMeta(name=job_name, labels=labels),
        spec=client.V1JobSpec(
            ttl_seconds_after_finished=3600,
            backoff_limit=0,
            active_deadline_seconds=600,
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels=labels),
                spec=client.V1PodSpec(
                    restart_policy="Never",
                    init_containers=[init_container],
                    containers=[
                        client.V1Container(
                            name="evaluator",
                            image=image_ref,
                            image_pull_policy="Always",
                            command=["/bin/bash", "/entry/entrypoint.sh"],
                            security_context=client.V1SecurityContext(
                                run_as_user=0,
                                run_as_group=0,
                            ),
                            volume_mounts=[
                                client.V1VolumeMount(
                                    name="evaluations",
                                    mount_path="/source",
                                    read_only=True,
                                    sub_path=f"{submission_subpath}",
                                ),
                                client.V1VolumeMount(
                                    name="evaluations",
                                    mount_path="/reports",
                                    sub_path=f"{submission_subpath}",
                                ),
                                client.V1VolumeMount(
                                    name="eval-private",
                                    mount_path="/eval-private",
                                    read_only=True,
                                ),
                                client.V1VolumeMount(
                                    name="runner",
                                    mount_path="/runner",
                                    read_only=True,
                                ),
                                client.V1VolumeMount(
                                    name="entry",
                                    mount_path="/entry",
                                    read_only=True,
                                ),
                                client.V1VolumeMount(
                                    name="workspace",
                                    mount_path="/workspace",
                                ),
                            ],
                            resources=client.V1ResourceRequirements(
                                limits={"cpu": "2", "memory": "1Gi"},
                                requests={"cpu": "250m", "memory": "128Mi"},
                            ),
                        )
                    ],
                    volumes=[
                        client.V1Volume(
                            name="evaluations",
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                                claim_name="evaluations-pvc",
                            ),
                        ),
                        client.V1Volume(
                            name="eval-private",
                            empty_dir=client.V1EmptyDirVolumeSource(),
                        ),
                        client.V1Volume(
                            name="runner",
                            config_map=client.V1ConfigMapVolumeSource(
                                name=runner_cm_name, default_mode=0o755
                            ),
                        ),
                        client.V1Volume(
                            name="entry",
                            config_map=client.V1ConfigMapVolumeSource(
                                name=entrypoint_cm_name, default_mode=0o755
                            ),
                        ),
                        client.V1Volume(
                            name="workspace",
                            empty_dir=client.V1EmptyDirVolumeSource(),
                        ),
                    ],
                ),
            ),
        ),
    )

    created_job = batch_v1_api.create_namespaced_job(NAMESPACE, job)

    # Set ownerReferences on ConfigMaps so they are garbage-collected
    # when the Job is deleted (by ttlSecondsAfterFinished). The PVC
    # source/report files are cleaned up separately — see _cleanup_submission_dir.
    owner_ref = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "name": created_job.metadata.name,
        "uid": created_job.metadata.uid,
        "blockOwnerDeletion": True,
    }
    for cm_name in [runner_cm_name, entrypoint_cm_name]:
        core_v1_api.patch_namespaced_config_map(
            cm_name, NAMESPACE,
            {"metadata": {"ownerReferences": [owner_ref]}}
        )
    return job_name


# ── Submission Query Endpoints ──────────────────────────────────────────

def _get_job_status(job_name: str) -> str:
    """Determine job status from K8s."""
    try:
        job = batch_v1_api.read_namespaced_job(job_name, NAMESPACE)
    except client.exceptions.ApiException as e:
        if e.status == 404:
            return "NotFound"
        raise

    if job.status.succeeded and job.status.succeeded > 0:
        return "Completed"
    if job.status.failed and job.status.failed > 0:
        return "Failed"
    if job.status.active and job.status.active > 0:
        return "Running"
    return "Pending"


def _get_job_logs(job_name: str) -> Optional[str]:
    """Get logs from the job's pod."""
    try:
        pods = core_v1_api.list_namespaced_pod(
            NAMESPACE, label_selector=f"job-name={job_name}"
        )
        if not pods.items:
            return None

        pod_name = pods.items[0].metadata.name
        logs = core_v1_api.read_namespaced_pod_log(
            pod_name, NAMESPACE, tail_lines=500
        )
        return logs
    except client.exceptions.ApiException:
        return None


def _parse_report_from_logs(logs: str) -> Optional[dict]:
    """Extract the JSON report from between the delimiters in pod logs."""
    if not logs or RESULT_DELIM_START not in logs:
        return None

    try:
        start = logs.index(RESULT_DELIM_START) + len(RESULT_DELIM_START)
        end = logs.index(RESULT_DELIM_END, start)
        json_str = logs[start:end].strip()
        return json.loads(json_str)
    except (ValueError, json.JSONDecodeError) as e:
        logger.warning(f"Failed to parse evaluation report: {e}")
        return None


def _read_report(submission_id: str, job_name: str) -> Optional[dict]:
    """Prefer the report.json the runner writes to the PVC; fall back to
    parsing it out of pod logs if the file isn't there (older jobs, or
    the runner died before writing it)."""
    report_file = _submission_dir(submission_id) / "report.json"
    if report_file.exists():
        try:
            with open(report_file) as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning(f"Failed to read report file for {submission_id}: {e}")

    logs = _get_job_logs(job_name)
    if logs:
        return _parse_report_from_logs(logs)
    return None


@router.get("/submissions/{submission_id}", response_model=SubmissionDetail)
def get_submission(submission_id: str):
    """Get detailed submission results including the evaluation report."""
    job_name = f"eval-{submission_id}"

    try:
        job = batch_v1_api.read_namespaced_job(job_name, NAMESPACE)
    except client.exceptions.ApiException as e:
        if e.status == 404:
            raise HTTPException(status_code=404, detail="Submission not found")
        raise

    labels = job.metadata.labels or {}
    status = _get_job_status(job_name)

    report = None
    if status in ("Completed", "Failed"):
        report = _read_report(submission_id, job_name)

    return SubmissionDetail(
        submission_id=submission_id,
        assignment_id=labels.get("assignment", "unknown"),
        user_id=labels.get("user", "unknown"),
        instance_id=labels.get("instance", "unknown"),
        status=status,
        job_name=job_name,
        created_at=get_time_ago(job.metadata.creation_timestamp),
        report=report,
    )


@router.get("/submissions/{submission_id}/status")
def get_submission_status(submission_id: str):
    """Quick status check without fetching full report."""
    job_name = f"eval-{submission_id}"
    status = _get_job_status(job_name)

    if status == "NotFound":
        raise HTTPException(status_code=404, detail="Submission not found")

    result = {"submission_id": submission_id, "status": status}

    if status in ("Completed", "Failed"):
        report = _read_report(submission_id, job_name)
        if report:
            result["earned_points"] = report.get("earned_points")
            result["total_points"] = report.get("total_points")
            result["percentage"] = report.get("percentage")

    return result


@router.get("/submissions/{submission_id}/logs")
def get_submission_logs(submission_id: str, lines: int = 200):
    """Get raw logs from the evaluation job."""
    job_name = f"eval-{submission_id}"

    try:
        pods = core_v1_api.list_namespaced_pod(
            NAMESPACE, label_selector=f"job-name={job_name}"
        )
    except client.exceptions.ApiException:
        raise HTTPException(status_code=404, detail="Submission not found")

    if not pods.items:
        raise HTTPException(status_code=404, detail="No pod found for this submission")

    pod_name = pods.items[0].metadata.name
    try:
        logs = core_v1_api.read_namespaced_pod_log(
            pod_name, NAMESPACE, tail_lines=lines
        )
        return {"submission_id": submission_id, "pod": pod_name, "logs": logs}
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/submissions", response_model=List[SubmissionSummary])
def list_submissions(user_id: Optional[str] = None, assignment_id: Optional[str] = None):
    """List submissions, optionally filtered by user or assignment."""
    label_parts = ["app=evaluation-job"]
    if user_id:
        label_parts.append(f"user={sanitize_name(user_id)}")
    if assignment_id:
        label_parts.append(f"assignment={sanitize_name(assignment_id)}")
    label_selector = ",".join(label_parts)

    try:
        jobs = batch_v1_api.list_namespaced_job(NAMESPACE, label_selector=label_selector)
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))

    results = []
    for job in jobs.items:
        labels = job.metadata.labels or {}
        submission_id = labels.get("submission", "unknown")
        status = "Completed" if (job.status.succeeded or 0) > 0 else \
                 "Failed" if (job.status.failed or 0) > 0 else \
                 "Running" if (job.status.active or 0) > 0 else "Pending"

        score = None
        if status == "Completed":
            report = _read_report(submission_id, job.metadata.name)
            if report:
                score = f"{report['earned_points']}/{report['total_points']}"

        results.append(SubmissionSummary(
            submission_id=submission_id,
            assignment_id=labels.get("assignment", "unknown"),
            user_id=labels.get("user", "unknown"),
            instance_id=labels.get("instance", "unknown"),
            status=status,
            created_at=get_time_ago(job.metadata.creation_timestamp),
            score=score,
        ))

    return results
