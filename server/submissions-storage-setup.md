# Student Submission Storage — Setup Guide

This guide adds a dedicated MinIO bucket that archives **student submission
source code**, separate from the `velero` backup bucket described in
`backup-setup.md`. The `vscode-manager` writes each submission's workspace
tarball to this bucket, and the professor **review** flow restores any stored
submission into a throwaway review pod.

It reuses the same in-cluster MinIO deployment from `backup-setup.md §3` — we
only add a new bucket and a scoped credential. If you have not deployed MinIO
yet, do `backup-setup.md §3` first.

## What this stores

| Object key (under the `submissions` bucket)            | Written when                                  |
|--------------------------------------------------------|-----------------------------------------------|
| `<assignment>/<user>/<submission_id>/source.tar.gz`    | a student submits for evaluation              |
| `<assignment>/<user>/_onclose/source.tar.gz`           | the professor closes the assignment (capture) |

`<assignment>` is the assignment's `vm_assignment_id` slug and `<user>` is the
student's email local-part slug — the same identifiers the manager already uses
for snapshots.

---

## 1. Prerequisites

- MinIO deployed and reachable in-cluster at `minio.minio.svc:9000`
  (`backup-setup.md §3`).
- The MinIO root password you saved as `MINIO_PASSWORD` in `backup-setup.md §3.1`.
- `kubectl` on `k8s-cp`.

If `MINIO_PASSWORD` is no longer in your shell, read it back from the Secret:

```bash
MINIO_PASSWORD="$(kubectl -n minio get secret minio-root \
  -o jsonpath='{.data.MINIO_ROOT_PASSWORD}' | base64 -d)"
```

---

## 2. Create the `submissions` bucket and a scoped user

We use a short-lived Job running `mc` (same pattern as `backup-setup.md §3.3`).
It creates the bucket, a dedicated `submissions-writer` user with access limited
to that bucket, and prints the result.

```bash
SUBMISSIONS_SECRET="$(openssl rand -base64 24)"

kubectl apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: minio-init-submissions
  namespace: minio
spec:
  ttlSecondsAfterFinished: 60
  template:
    spec:
      restartPolicy: Never
      containers:
      - name: mc
        image: quay.io/minio/mc:latest
        command:
        - /bin/sh
        - -c
        - |
          set -e
          mc alias set local http://minio:9000 minioadmin '${MINIO_PASSWORD}'
          mc mb -p local/submissions
          cat > /tmp/policy.json <<'POLICY'
          {
            "Version": "2012-10-17",
            "Statement": [
              {
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                "Resource": ["arn:aws:s3:::submissions/*"]
              },
              {
                "Effect": "Allow",
                "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
                "Resource": ["arn:aws:s3:::submissions"]
              }
            ]
          }
          POLICY
          mc admin policy create local submissions-rw /tmp/policy.json || true
          mc admin user add local submissions-writer '${SUBMISSIONS_SECRET}'
          mc admin policy attach local submissions-rw --user submissions-writer || true
          mc ls local/
EOF

kubectl -n minio wait --for=condition=complete --timeout=120s job/minio-init-submissions
kubectl -n minio logs job/minio-init-submissions
```

The last log lines should list `submissions/`.

> Quick alternative: if you don't want a scoped user, skip the user/policy
> commands and use the MinIO root credentials (`minioadmin` /
> `${MINIO_PASSWORD}`) in §3. The scoped user is preferred — its blast radius is
> a single bucket.

---

## 3. Create the credentials Secret for the manager

The `vscode-manager` runs in the `default` namespace and reads its MinIO
credentials from a Secret named `minio-submissions-creds` (keys `ACCESS` /
`SECRET`). Create it with the scoped user from §2:

```bash
kubectl create secret generic minio-submissions-creds -n default \
  --from-literal=ACCESS=submissions-writer \
  --from-literal=SECRET="${SUBMISSIONS_SECRET}"
```

(For the root-credential alternative, use `ACCESS=minioadmin` and
`SECRET="${MINIO_PASSWORD}"`.)

The endpoint, bucket name, and TLS flag are set as plain env in
`k8s-manifests/vscode-manager.yaml` (`MINIO_ENDPOINT`,
`MINIO_SUBMISSIONS_BUCKET`, `MINIO_SECURE`) and need no Secret.

---

## 4. Rebuild and redeploy the manager

The manager image gained the `minio` Python client, so rebuild it and re-apply
the manifest (which now wires the Secret in). From `k8s-cp`:

```bash
cd ~/Licenta/server
bash build-vscode-manager.sh          # rebuilds + pushes vscode-manager:latest
kubectl apply -f k8s-manifests/vscode-manager.yaml
kubectl rollout restart deployment/vscode-manager
kubectl rollout status deployment/vscode-manager
```

> The Secret refs in the manifest are marked `optional: true`, so the manager
> still starts if the Secret is missing — it just disables the archive and logs
> a warning. Create the Secret (§3) before relying on submission storage.

---

## 5. Verify

Submit once as a student (or re-run an existing submission), then confirm the
object landed:

```bash
kubectl -n minio delete job minio-ls-subs --ignore-not-found
kubectl apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: minio-ls-subs
  namespace: minio
spec:
  ttlSecondsAfterFinished: 60
  template:
    spec:
      restartPolicy: Never
      containers:
      - name: mc
        image: quay.io/minio/mc:latest
        command:
        - /bin/sh
        - -c
        - |
          mc alias set local http://minio:9000 minioadmin '${MINIO_PASSWORD}' >/dev/null &&
          mc ls --recursive local/submissions/ | head -40
EOF
kubectl -n minio wait --for=condition=complete --timeout=120s job/minio-ls-subs
kubectl -n minio logs job/minio-ls-subs
```

You should see `…/source.tar.gz` keys. You can also check the manager logs:

```bash
kubectl logs deploy/vscode-manager | grep -i 'Uploaded .* submissions'
```

---

## 6. Including submissions in off-cluster backups (optional)

The `submissions` bucket lives in the same MinIO as `velero`. If you want it
mirrored to S3 alongside the backups, add it to the rclone mirror from
`backup-setup.md §5` by syncing `src:submissions` to a prefix under your S3
bucket (e.g. `s3:<bucket>/submissions`). It is otherwise independent of the
Velero/backup pipeline.

---

## 7. Troubleshooting

| Symptom | Fix |
|---------|-----|
| Manager log: `MinIO credentials are not configured` | The `minio-submissions-creds` Secret is missing or empty. Create it (§3) and restart the manager. |
| Manager log: `Failed to archive submission … to MinIO` | Check the Secret values and that `minio.minio.svc:9000` is reachable from `default`. The submission/grading still succeeds; only the archive failed. |
| Review pod errors with `Stored submission not found` | The submission predates this feature (never archived), or the bucket/user is wrong. Only submissions made after enabling storage are reviewable from MinIO. |
| `mc admin user add` fails: user exists | Safe to ignore on re-runs; the `|| true` guards already handle policy create/attach. |
