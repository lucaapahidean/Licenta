"""
MOSS Plagiarism Check API — FastAPI router for the vscode-manager.

Endpoints:
    POST   /moss/{assignment_id}                 Run MOSS check on all submissions
    GET    /moss/{assignment_id}                  Get latest MOSS results
    GET    /moss/{assignment_id}/logs             Get MOSS job logs
    DELETE /moss/{assignment_id}                  Delete MOSS results

    POST   /snapshots/{submission_id}             Store a submission source snapshot
    GET    /snapshots/{assignment_id}             List stored snapshots for an assignment

The MOSS check collects all stored submission snapshots for an assignment,
extracts them into per-student directories, and runs mosspy in a K8s Job.
"""

from fastapi import APIRouter, HTTPException, Form
from kubernetes import client
from pydantic import BaseModel
from typing import Optional
import uuid
import os
import io
import json
import base64
import shutil
import logging
import re
import tarfile
from pathlib import Path
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

router = APIRouter(tags=["moss"])

# Shared K8s clients — set by init_moss_router()
core_v1_api = None
batch_v1_api = None

NAMESPACE = os.environ.get("KUBERNETES_NAMESPACE", "default")
EXTERNAL_REGISTRY = os.environ.get("EXTERNAL_REGISTRY", "registry.k8s.local")
EVALUATIONS_BASE = os.environ.get("EVALUATIONS_PATH", "/data/evaluations")

# Submission snapshots are stored under the evaluations PVC
SNAPSHOTS_BASE = os.path.join(EVALUATIONS_BASE, "_snapshots")

# Path to the moss_runner script baked into the manager image
MOSS_RUNNER_PATH = os.path.join(os.path.dirname(__file__), "moss_runner.py")

MOSS_RESULT_DELIM_START = "===MOSS_RESULT_START==="
MOSS_RESULT_DELIM_END = "===MOSS_RESULT_END==="


def init_moss_router(core_api, batch_api):
    """Called from main.py to inject the shared K8s API clients."""
    global core_v1_api, batch_v1_api
    core_v1_api = core_api
    batch_v1_api = batch_api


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


# ── Snapshot Storage ────────────────────────────────────────────────────

def _snapshot_dir(assignment_id: str) -> Path:
    return Path(SNAPSHOTS_BASE) / sanitize_name(assignment_id)


@router.post("/snapshots/{submission_id}")
def store_snapshot(
    submission_id: str,
    assignment_id: str = Form(...),
    user_id: str = Form(...),
    source_b64: str = Form(..., description="Base64-encoded tar.gz of the workspace"),
):
    """
    Store a submission's source snapshot for later MOSS analysis.

    Called by the evaluation pipeline after snapshotting the workspace.
    The snapshot is stored on the evaluations PVC.
    """
    safe_assignment = sanitize_name(assignment_id)
    safe_user = sanitize_name(user_id)
    dest = _snapshot_dir(assignment_id) / safe_user

    # Only keep the latest snapshot per student per assignment
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    try:
        tar_bytes = base64.b64decode(source_b64)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid base64 data: {e}")

    # Save the raw tar.gz
    tar_path = dest / "source.tar.gz"
    tar_path.write_bytes(tar_bytes)

    # Also save metadata
    meta = {
        "submission_id": submission_id,
        "assignment_id": assignment_id,
        "user_id": user_id,
        "stored_at": datetime.now(timezone.utc).isoformat(),
        "size_bytes": len(tar_bytes),
    }
    (dest / "metadata.json").write_text(json.dumps(meta, indent=2))

    logger.info(
        f"Stored snapshot for {submission_id}: "
        f"user={user_id}, assignment={assignment_id}, {len(tar_bytes)} bytes"
    )

    return {"status": "Snapshot stored", "submission_id": submission_id}


@router.get("/snapshots/{assignment_id}")
def list_snapshots(assignment_id: str):
    """List all stored submission snapshots for an assignment."""
    snap_dir = _snapshot_dir(assignment_id)
    if not snap_dir.exists():
        return []

    results = []
    for student_dir in sorted(snap_dir.iterdir()):
        if not student_dir.is_dir():
            continue
        meta_file = student_dir / "metadata.json"
        if meta_file.exists():
            with open(meta_file) as f:
                meta = json.load(f)
            results.append(meta)
        else:
            results.append({
                "user_id": student_dir.name,
                "assignment_id": assignment_id,
            })
    return results


# ── MOSS Check Endpoints ───────────────────────────────────────────────

class MossConfig(BaseModel):
    moss_userid: int
    language: str = "c"
    ignore_limit: int = 10
    num_matching: int = 250
    directory_mode: bool = True
    comment: str = ""
    experimental: bool = False
    image_name: str = "c-basics"  # devcontainer image (has the right compilers)
    base_file_patterns: list[str] = []  # e.g. ["main_base.c"]


@router.post("/moss/{assignment_id}")
def run_moss_check(assignment_id: str, config: MossConfig):
    """
    Run a MOSS plagiarism check on all stored submission snapshots.

    Creates a K8s Job that:
    1. Extracts all student snapshots into per-student directories
    2. Optionally extracts base files from the evaluation bundle
    3. Runs moss_runner.py with the professor's MOSS config
    4. Emits the report as structured JSON in the pod logs
    """
    snap_dir = _snapshot_dir(assignment_id)
    if not snap_dir.exists() or not any(snap_dir.iterdir()):
        raise HTTPException(
            status_code=404,
            detail="No submission snapshots found for this assignment"
        )

    # Count students
    student_dirs = [d for d in snap_dir.iterdir() if d.is_dir()]
    if len(student_dirs) < 2:
        raise HTTPException(
            status_code=400,
            detail=f"Need at least 2 students, found {len(student_dirs)}"
        )

    # Check for existing running MOSS job
    safe_assignment = sanitize_name(assignment_id)
    existing_jobs = batch_v1_api.list_namespaced_job(
        NAMESPACE, label_selector=f"app=moss-check,assignment={safe_assignment}"
    )
    for job in existing_jobs.items:
        active = job.status.active or 0
        if active > 0:
            raise HTTPException(
                status_code=409,
                detail=f"MOSS check already running for this assignment (job: {job.metadata.name})"
            )

    # Create the MOSS job
    job_name = f"moss-{safe_assignment}-{uuid.uuid4().hex[:6]}"
    safe_image = sanitize_name(config.image_name)
    image_ref = f"{EXTERNAL_REGISTRY}/{safe_image}:latest"

    labels = {
        "app": "moss-check",
        "assignment": safe_assignment,
    }

    # ── ConfigMap: moss_runner.py script ───────────────────────────
    runner_cm_name = f"{job_name}-runner"
    with open(MOSS_RUNNER_PATH) as f:
        runner_code = f.read()

    runner_cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=runner_cm_name, labels=labels),
        data={"moss_runner.py": runner_code},
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, runner_cm)

    # ── ConfigMap: entrypoint script ──────────────────────────────
    entry_cm_name = f"{job_name}-entry"

    # Build base file args
    base_args = ""
    eval_path = Path(EVALUATIONS_BASE) / safe_assignment
    if eval_path.exists() and config.base_file_patterns:
        # We'll extract base files in the entrypoint
        base_args = " ".join(
            f"--base-files /submissions/base/{p}" for p in config.base_file_patterns
        )

    base_file_extraction = ""
    if eval_path.exists() and config.base_file_patterns:
        base_file_extraction = f"""
# Extract base files from evaluation bundle
echo "Extracting base files..."
mkdir -p /submissions/base
for pattern in {' '.join(config.base_file_patterns)}; do
    find /evaluation -name "$pattern" -exec cp {{}} /submissions/base/ \\;
done
ls -la /submissions/base/ 2>/dev/null || echo "No base files found"
"""

    entrypoint = f"""#!/bin/bash
set -e

echo "=== MOSS Plagiarism Check Job ==="
echo "Assignment: {assignment_id}"
echo "Language  : {config.language}"
echo "MOSS User : {config.moss_userid}"
echo ""

# 1. Install mosspy (lightweight, pure Python)
pip install --quiet mosspy 2>/dev/null || pip install --quiet --break-system-packages mosspy

# 2. Extract student snapshots into per-student directories
echo "Extracting student submissions..."
mkdir -p /submissions

SNAP_DIR="/snapshots/{safe_assignment}"
if [ ! -d "$SNAP_DIR" ]; then
    echo "ERROR: Snapshot directory not found: $SNAP_DIR"
    exit 1
fi

STUDENT_COUNT=0
for student_dir in "$SNAP_DIR"/*/; do
    student_id=$(basename "$student_dir")
    if [ "$student_id" = "base" ]; then continue; fi

    tar_file="$student_dir/source.tar.gz"
    if [ -f "$tar_file" ]; then
        mkdir -p "/submissions/$student_id"
        tar xzf "$tar_file" -C "/submissions/$student_id" 2>/dev/null || true
        STUDENT_COUNT=$((STUDENT_COUNT + 1))
        echo "  Extracted: $student_id"
    fi
done

echo "Extracted $STUDENT_COUNT student submissions"

if [ "$STUDENT_COUNT" -lt 2 ]; then
    echo "ERROR: Need at least 2 students, found $STUDENT_COUNT"
    exit 1
fi

{base_file_extraction}

# 3. Run MOSS
echo ""
echo "Running MOSS check..."
python3 /runner/moss_runner.py \\
    --submissions /submissions \\
    --output /output \\
    --userid {config.moss_userid} \\
    --language {config.language} \\
    --ignore-limit {config.ignore_limit} \\
    --num-matching {config.num_matching} \\
    {"--directory-mode" if config.directory_mode else ""} \\
    {"--experimental" if config.experimental else ""} \\
    {f'--comment "{config.comment}"' if config.comment else ""} \\
    {base_args}

echo ""
echo "=== MOSS Check Complete ==="
"""

    entry_cm = client.V1ConfigMap(
        metadata=client.V1ObjectMeta(name=entry_cm_name, labels=labels),
        data={"entrypoint.sh": entrypoint},
    )
    core_v1_api.create_namespaced_config_map(NAMESPACE, entry_cm)

    # ── Build the Job ──────────────────────────────────────────────
    job = client.V1Job(
        metadata=client.V1ObjectMeta(name=job_name, labels=labels),
        spec=client.V1JobSpec(
            ttl_seconds_after_finished=7200,  # keep for 2 hours
            backoff_limit=0,
            active_deadline_seconds=600,  # 10 min max
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels=labels),
                spec=client.V1PodSpec(
                    restart_policy="Never",
                    containers=[
                        client.V1Container(
                            name="moss",
                            image=image_ref,
                            image_pull_policy="Always",
                            command=["/bin/bash", "/entry/entrypoint.sh"],
                            volume_mounts=[
                                client.V1VolumeMount(
                                    name="snapshots",
                                    mount_path="/snapshots",
                                    sub_path="_snapshots",
                                    read_only=True,
                                ),
                                client.V1VolumeMount(
                                    name="evaluation",
                                    mount_path="/evaluation",
                                    sub_path=safe_assignment,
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
                                    name="output",
                                    mount_path="/output",
                                ),
                                client.V1VolumeMount(
                                    name="submissions",
                                    mount_path="/submissions",
                                ),
                            ],
                            resources=client.V1ResourceRequirements(
                                limits={"cpu": "1", "memory": "512Mi"},
                                requests={"cpu": "100m", "memory": "64Mi"},
                            ),
                        )
                    ],
                    volumes=[
                        client.V1Volume(
                            name="snapshots",
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                                claim_name="evaluations-pvc",
                            ),
                        ),
                        client.V1Volume(
                            name="evaluation",
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(
                                claim_name="evaluations-pvc",
                            ),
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
                                name=entry_cm_name, default_mode=0o755
                            ),
                        ),
                        client.V1Volume(
                            name="output",
                            empty_dir=client.V1EmptyDirVolumeSource(),
                        ),
                        client.V1Volume(
                            name="submissions",
                            empty_dir=client.V1EmptyDirVolumeSource(),
                        ),
                    ],
                ),
            ),
        ),
    )

    created_job = batch_v1_api.create_namespaced_job(NAMESPACE, job)

    # Set ownerReferences for automatic cleanup
    owner_ref = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "name": created_job.metadata.name,
        "uid": created_job.metadata.uid,
        "blockOwnerDeletion": True,
    }
    for cm_name in [runner_cm_name, entry_cm_name]:
        core_v1_api.patch_namespaced_config_map(
            cm_name, NAMESPACE,
            {"metadata": {"ownerReferences": [owner_ref]}}
        )

    logger.info(
        f"MOSS check started for assignment '{assignment_id}': "
        f"job={job_name}, students={len(student_dirs)}"
    )

    return {
        "status": "MOSS check started",
        "job_name": job_name,
        "assignment_id": assignment_id,
        "students": len(student_dirs),
        "language": config.language,
    }


def _get_moss_job(assignment_id: str):
    """Find the latest MOSS job for an assignment."""
    safe_assignment = sanitize_name(assignment_id)
    jobs = batch_v1_api.list_namespaced_job(
        NAMESPACE, label_selector=f"app=moss-check,assignment={safe_assignment}"
    )
    if not jobs.items:
        return None

    # Return the most recent job
    sorted_jobs = sorted(
        jobs.items,
        key=lambda j: j.metadata.creation_timestamp or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return sorted_jobs[0]


def _get_job_logs(job_name: str) -> Optional[str]:
    try:
        pods = core_v1_api.list_namespaced_pod(
            NAMESPACE, label_selector=f"job-name={job_name}"
        )
        if not pods.items:
            return None
        pod_name = pods.items[0].metadata.name
        return core_v1_api.read_namespaced_pod_log(
            pod_name, NAMESPACE, tail_lines=1000
        )
    except client.exceptions.ApiException:
        return None


def _parse_moss_report(logs: str) -> Optional[dict]:
    """Extract the JSON report from between delimiters in pod logs."""
    if not logs or MOSS_RESULT_DELIM_START not in logs:
        return None
    try:
        start = logs.index(MOSS_RESULT_DELIM_START) + len(MOSS_RESULT_DELIM_START)
        end = logs.index(MOSS_RESULT_DELIM_END, start)
        return json.loads(logs[start:end].strip())
    except (ValueError, json.JSONDecodeError) as e:
        logger.warning(f"Failed to parse MOSS report: {e}")
        return None


@router.get("/moss/{assignment_id}")
def get_moss_results(assignment_id: str):
    """Get the latest MOSS check results for an assignment."""
    job = _get_moss_job(assignment_id)
    if not job:
        raise HTTPException(status_code=404, detail="No MOSS check found for this assignment")

    succeeded = (job.status.succeeded or 0) > 0
    failed = (job.status.failed or 0) > 0
    active = (job.status.active or 0) > 0

    if succeeded:
        status = "Completed"
    elif failed:
        status = "Failed"
    elif active:
        status = "Running"
    else:
        status = "Pending"

    result = {
        "assignment_id": assignment_id,
        "job_name": job.metadata.name,
        "status": status,
        "created_at": get_time_ago(job.metadata.creation_timestamp),
        "started_at": job.metadata.creation_timestamp.isoformat()
        if job.metadata.creation_timestamp else None,
    }

    if status in ("Completed", "Failed"):
        logs = _get_job_logs(job.metadata.name)
        if logs:
            report = _parse_moss_report(logs)
            if report:
                result["report"] = report

    return result


@router.get("/moss/{assignment_id}/logs")
def get_moss_logs(assignment_id: str, lines: int = 500):
    """Get raw logs from the MOSS check job."""
    job = _get_moss_job(assignment_id)
    if not job:
        raise HTTPException(status_code=404, detail="No MOSS check found")

    try:
        pods = core_v1_api.list_namespaced_pod(
            NAMESPACE, label_selector=f"job-name={job.metadata.name}"
        )
    except client.exceptions.ApiException:
        raise HTTPException(status_code=404, detail="No pod found")

    if not pods.items:
        raise HTTPException(status_code=404, detail="No pod found for MOSS job")

    pod_name = pods.items[0].metadata.name
    try:
        logs = core_v1_api.read_namespaced_pod_log(
            pod_name, NAMESPACE, tail_lines=lines
        )
        return {"job_name": job.metadata.name, "pod": pod_name, "logs": logs}
    except client.exceptions.ApiException as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/moss/{assignment_id}")
def delete_moss_results(assignment_id: str):
    """Delete MOSS job(s) and optionally stored snapshots."""
    safe_assignment = sanitize_name(assignment_id)

    # Delete all MOSS jobs for this assignment
    jobs = batch_v1_api.list_namespaced_job(
        NAMESPACE, label_selector=f"app=moss-check,assignment={safe_assignment}"
    )
    deleted = 0
    for job in jobs.items:
        try:
            batch_v1_api.delete_namespaced_job(
                job.metadata.name, NAMESPACE,
                propagation_policy="Background",
            )
            deleted += 1
        except client.exceptions.ApiException:
            pass

    return {
        "status": "MOSS results deleted",
        "assignment_id": assignment_id,
        "jobs_deleted": deleted,
    }
