"""
MinIO object storage helper for student submissions.

Submissions are archived to a dedicated MinIO bucket (default ``submissions``)
so the professor review flow can later restore any individual submission into a
review pod. This reuses the same in-cluster MinIO deployment described in
``server/backup-setup.md``; see ``server/submissions-storage-setup.md`` for the
bucket + credentials setup.

Object key layout (under the submissions bucket):

    <assignment>/<user>/<submission_id>/source.tar.gz   graded submission
    <assignment>/<user>/_onclose/source.tar.gz          workspace captured on
                                                        assignment close
"""

import io
import logging
import os
import re

logger = logging.getLogger(__name__)


def _norm(value: str) -> str:
    """Normalize an id for use in an object key. Kept identical on the upload
    and review sides so keys always match regardless of which module builds
    them (the callers' own sanitize_name helpers differ slightly)."""
    return re.sub(r"[^a-z0-9]", "-", str(value).lower()).strip("-")

# Connection settings. Endpoint is host:port without scheme (the minio SDK
# takes `secure` separately).
MINIO_ENDPOINT = os.environ.get("MINIO_ENDPOINT", "minio.minio.svc:9000")
MINIO_BUCKET = os.environ.get("MINIO_SUBMISSIONS_BUCKET", "submissions")
MINIO_ACCESS_KEY = os.environ.get("MINIO_ACCESS_KEY", "")
MINIO_SECRET_KEY = os.environ.get("MINIO_SECRET_KEY", "")
MINIO_SECURE = os.environ.get("MINIO_SECURE", "false").lower() == "true"

_client = None


def is_configured() -> bool:
    """True when MinIO credentials are present in the environment."""
    return bool(MINIO_ACCESS_KEY and MINIO_SECRET_KEY)


def get_client():
    """Lazily build and cache the MinIO client."""
    global _client
    if _client is None:
        if not is_configured():
            raise RuntimeError("MinIO credentials are not configured")
        from minio import Minio  # imported lazily so the module loads without the dep

        _client = Minio(
            MINIO_ENDPOINT,
            access_key=MINIO_ACCESS_KEY,
            secret_key=MINIO_SECRET_KEY,
            secure=MINIO_SECURE,
        )
    return _client


def ensure_bucket() -> None:
    """Create the submissions bucket if it does not already exist."""
    client = get_client()
    if not client.bucket_exists(MINIO_BUCKET):
        client.make_bucket(MINIO_BUCKET)
        logger.info(f"Created MinIO bucket '{MINIO_BUCKET}'")


def submission_key(assignment_id: str, user_id: str, submission_id: str) -> str:
    """Object key for a graded submission's source archive."""
    return f"{_norm(assignment_id)}/{_norm(user_id)}/{_norm(submission_id)}/source.tar.gz"


def onclose_key(assignment_id: str, user_id: str) -> str:
    """Object key for the on-close workspace capture (latest per user)."""
    return f"{_norm(assignment_id)}/{_norm(user_id)}/_onclose/source.tar.gz"


def upload_bytes(key: str, data: bytes, content_type: str = "application/gzip") -> None:
    """Upload raw bytes to the submissions bucket under `key`."""
    client = get_client()
    ensure_bucket()
    client.put_object(
        MINIO_BUCKET,
        key,
        io.BytesIO(data),
        length=len(data),
        content_type=content_type,
    )
    logger.info(f"Uploaded {len(data)} bytes to s3://{MINIO_BUCKET}/{key}")


def download_bytes(key: str) -> bytes:
    """Download an object from the submissions bucket."""
    client = get_client()
    resp = client.get_object(MINIO_BUCKET, key)
    try:
        return resp.read()
    finally:
        resp.close()
        resp.release_conn()


def object_exists(key: str) -> bool:
    """True if `key` exists in the submissions bucket."""
    client = get_client()
    try:
        from minio.error import S3Error

        client.stat_object(MINIO_BUCKET, key)
        return True
    except S3Error:
        return False


def delete_prefix(prefix: str) -> int:
    """Delete every object under `prefix`. Returns the count removed."""
    client = get_client()
    removed = 0
    try:
        objects = client.list_objects(MINIO_BUCKET, prefix=prefix, recursive=True)
        for obj in objects:
            client.remove_object(MINIO_BUCKET, obj.object_name)
            removed += 1
    except Exception as e:  # noqa: BLE001 - best-effort cleanup
        logger.warning(f"Failed deleting prefix '{prefix}': {e}")
    return removed
