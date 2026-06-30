# Backup and Recovery — Setup & Operations Guide

This guide stands up a backup-and-recovery layer for the Learning Platform on
top of the existing Kubernetes cluster (`../setup.md`, `../openstack-setup.md`).
It is **portable**: nothing in this guide depends on OpenStack, Cinder, or any
other vendor-specific feature, so the same manifests and commands work on the
local libvirt cluster from `../setup.md` and on the OpenStack cluster from
`../openstack-setup.md`.

## What this guide protects

Persistence (data surviving pod and node restarts) is already provided by
`local-path-provisioner`. This guide adds the orthogonal concern:
**point-in-time backups of configurations and critical data, plus a
documented recovery path.**

| Asset                                  | Where it lives                       | How it gets backed up                            |
|----------------------------------------|--------------------------------------|--------------------------------------------------|
| Cluster manifests + Secrets + RBAC     | etcd, in every covered namespace     | Velero — full resource capture                   |
| `platform-db` PV (Postgres data)       | PostgreSQL volume on a worker        | **§7 — pg_dump CronJob** (Velero's PVB skips hostPath) |
| `evaluations-pvc` (professor bundles)  | Shared PV (RWO, local-path)          | **§7 — tar CronJob** (same reason)               |
| `registry-pv` (workspace images)       | `/mnt/registry` on `k8s-w1`          | Rebuildable from Dockerfiles in git              |
| Per-user `*-shared` PVCs               | One PV per student                   | Out of scope — session files, low value          |

## Architecture

Two cluster-internal components and one off-cluster store:

- **MinIO** — single-replica S3-compatible object store deployed in the
  cluster on a 30 Gi local-path PVC. Holds the Velero backup objects.
- **Velero** — installed via its CLI in the `velero` namespace, configured
  with the AWS plugin pointed at the in-cluster MinIO endpoint. A `Schedule`
  CR fires daily, capturing both K8s manifests and PV contents
  (Kopia file-level copies, so the storage class underneath does not
  matter).
- **Off-cluster mirror** — an `rclone`-based `CronJob` that runs after each
  Velero backup completes and copies MinIO's `velero` bucket to an Amazon
  S3 bucket. S3 is independent of any Kubernetes infrastructure we
  control, so a total cluster loss is recoverable from the archive that
  S3 retains.
- **Application-level dump CronJobs** — Velero's pod-volume-backup refuses
  to read hostPath volume sources, and `local-path-provisioner` materialises
  every PV as hostPath. A daily `pg_dump` Job and a daily `tar` Job over the
  evaluations bundle write into the same MinIO bucket Velero uses, so the
  rclone mirror picks them up automatically. See §7.

```
   ┌──────────────────────────────────────────────────────────┐
   │ k8s cluster                                              │
   │                                                          │
   │   CronJob(platform-db-dump)   01:00 UTC                  │
   │       │ pg_dump | mc pipe                                │
   │       └─────────────────────┐                            │
   │                             │                            │
   │   CronJob(evaluations-dump) 01:15 UTC                    │
   │       │ tar | mc pipe       │                            │
   │       └─────────────────────┤                            │
   │                             │                            │
   │   Schedule(velero)          │ 02:00 UTC                  │
   │       │ manifests + PV data │                            │
   │       └─────────────────────┤                            │
   │                             ▼                            │
   │                     ┌───────────────┐                    │
   │                     │  MinIO bucket │                    │
   │                     │   "velero"    │                    │
   │                     └───────┬───────┘                    │
   │                             │                            │
   │   CronJob(backup-mirror)    │ 03:30 UTC                  │
   │       │ rclone sync         │                            │
   │       ▼                     ▼                            │
   └─────────────────────────────│────────────────────────────┘
                                 │
                                 ▼
                  ┌──────────────────────────────┐
                  │  Amazon S3 bucket            │
                  │  (versioned, SSE-AES256)     │
                  └──────────────────────────────┘
```

---

## 1. Prerequisites

- A running cluster from `../setup.md` or `../openstack-setup.md`.
- `kubectl` on `k8s-cp` (or whichever node you operate from).
- About 30 Gi free on whichever worker `minio-data` lands on.
- An Amazon S3 bucket and a scoped IAM user (created in §5.1).

---

## 2. Install the Velero CLI on `k8s-cp`

```bash
VELERO_VER=v1.17.0
curl -L https://github.com/vmware-tanzu/velero/releases/download/${VELERO_VER}/velero-${VELERO_VER}-linux-amd64.tar.gz \
  | tar xz -C /tmp
sudo mv /tmp/velero-${VELERO_VER}-linux-amd64/velero /usr/local/bin/
velero version --client-only
```

---

## 3. Deploy MinIO

### 3.1 Create the namespace and root credentials

```bash
kubectl create namespace minio

MINIO_PASSWORD="$(openssl rand -base64 24)"
kubectl create secret generic minio-root -n minio \
  --from-literal=MINIO_ROOT_USER=minioadmin \
  --from-literal=MINIO_ROOT_PASSWORD="${MINIO_PASSWORD}"

# Save MINIO_PASSWORD for §4 — you'll need it in the Velero credentials file.
echo "MinIO root password (save this): ${MINIO_PASSWORD}"
```

### 3.2 Deploy

```bash
cd ~/Licenta/server
kubectl apply -f k8s-manifests/minio.yaml
kubectl -n minio rollout status deploy/minio
```

### 3.3 Create the `velero` bucket

We use a short-lived Kubernetes Job rather than `kubectl run -i`, because
the latter races on attach when the inner command is short-lived (mc
finishes in ~1 s, kubectl times out trying to attach to an already-gone
pod and prints a misleading error).

```bash
kubectl apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: minio-init-bucket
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
          mc alias set local http://minio:9000 minioadmin '${MINIO_PASSWORD}' &&
          mc mb -p local/velero &&
          mc ls local/
EOF

kubectl -n minio wait --for=condition=complete --timeout=300s job/minio-init-bucket
kubectl -n minio logs job/minio-init-bucket
```

Last log line should show `[…] velero/`.

---

## 4. Install Velero

### 4.1 Compose the credentials file

```bash
cd ~/Licenta/server/backup-setup
cp credentials-velero.example credentials-velero
# Edit credentials-velero and replace REPLACE_ME_WITH_MINIO_ROOT_PASSWORD with
# the value of $MINIO_PASSWORD from §3.1.
${EDITOR:-vi} credentials-velero
```

### 4.2 Install

```bash
velero install \
  --provider aws \
  --image docker.io/velero/velero:v1.17.0 \
  --plugins docker.io/velero/velero-plugin-for-aws:v1.13.0 \
  --bucket velero \
  --prefix velero \
  --secret-file ./credentials-velero \
  --use-volume-snapshots=false \
  --use-node-agent \
  --uploader-type=kopia \
  --default-volumes-to-fs-backup \
  --backup-location-config region=us-east-1,s3ForcePathStyle=true,s3Url=http://minio.minio.svc:9000
```

> `--prefix velero` scopes Velero to the `velero/` key prefix **inside** the
> `velero` bucket (so its objects live under `s3://velero/velero/...`). This is
> deliberate: the §7 application-level dump CronJobs write to `dumps/` at the
> root of the same bucket, and Velero validates its location by listing the
> bucket's top-level directories against a fixed allow-list (`backups`,
> `restores`, `kopia`, `restic`, `metadata`, `plugins`). Without the prefix,
> Velero sees the sibling `dumps/` directory, rejects it as an *"invalid
> top-level directory"*, and marks the BackupStorageLocation `Unavailable` —
> which fails every scheduled backup with `FailedValidation`. The prefix moves
> Velero's allow-listed dirs under `velero/`, so `dumps/` is no longer at the
> root Velero inspects. The off-cluster mirror still syncs the whole bucket, so
> both `velero/` and `dumps/` reach S3.

> The `--image` and `--plugins` flags carry fully-qualified registry
> references (`docker.io/...`). On Fedora-hosted clusters CRI-O enforces
> short-name resolution and rejects the velero CLI's default short
> references (`velero/velero:v1.17.0`) with `ImageInspectError`. Same
> trap as `local-path-provisioner` in `vscode-setup.md §1.1` and `mc` in
> §3.3 above.

Wait for the deployment and node agents to be ready:

```bash
kubectl -n velero rollout status deploy/velero
kubectl -n velero rollout status daemonset/node-agent
velero backup-location get
# Expected: NAME=default, PROVIDER=aws, BUCKET=velero, PHASE=Available
```

Once Velero is up, you can wipe the on-disk credentials file — Velero has
copied it into a Secret:

```bash
shred -u credentials-velero
```

### 4.3 Apply the schedule

```bash
cd ~/Licenta/server
kubectl apply -f k8s-manifests/velero-schedule.yaml
velero schedule get   # daily-platform should appear, next run shown
```

### 4.4 Trigger and verify a one-off backup

Don't wait until 02:00; prove it works now.

```bash
velero backup create initial-verify --from-schedule=daily-platform --wait
velero backup describe initial-verify --details
velero backup logs initial-verify | tail -40
```

`Phase: Completed` and a non-zero number of items backed up — you're good.
Cross-check by listing the MinIO bucket via another short-lived Job:

```bash
kubectl apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: minio-list-velero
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
          mc ls --recursive local/velero/ | head -40
EOF

kubectl -n minio wait --for=condition=complete --timeout=120s job/minio-list-velero
kubectl -n minio logs job/minio-list-velero
```

You should see `velero/backups/initial-verify/...` and `velero/kopia/...` keys
(everything Velero writes is under the `velero/` prefix from §4.2).

---

## 5. Configure the off-cluster mirror (Amazon S3)

The mirror CronJob pushes MinIO's `velero` bucket to an Amazon S3 bucket
on a schedule. S3 is the only target supported by this guide; it gives
us 99.999999999 % object durability and is the same product across
regions, so the runbook is identical for every deployment.

### 5.1 Create the S3 bucket and a scoped IAM user

On any machine with the AWS CLI configured against the target account:

```bash
BUCKET=licenta-platform-backup-$(date +%Y%m)   # pick something globally unique
REGION=eu-central-1                            # pick the region nearest your cluster

aws s3api create-bucket --bucket "${BUCKET}" --region "${REGION}" \
  --create-bucket-configuration LocationConstraint="${REGION}"

aws s3api put-public-access-block --bucket "${BUCKET}" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api put-bucket-versioning --bucket "${BUCKET}" \
  --versioning-configuration Status=Enabled

aws s3api put-bucket-encryption --bucket "${BUCKET}" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
```

Versioning gives you a defence against accidental deletes; default
encryption means objects are encrypted at rest even though TLS-in-flight
is already provided by AWS.

Then create a dedicated IAM user for the CronJob — credentials with
**only** the permissions this one workload needs:

```bash
aws iam create-user --user-name licenta-backup-writer

cat > /tmp/policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
      "Resource": "arn:aws:s3:::${BUCKET}"
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::${BUCKET}/*"
    }
  ]
}
EOF

aws iam put-user-policy --user-name licenta-backup-writer \
  --policy-name licenta-backup-writer-policy \
  --policy-document file:///tmp/policy.json

aws iam create-access-key --user-name licenta-backup-writer
# Note the AccessKeyId and SecretAccessKey from the output — they go
# into rclone.conf in §5.2.

rm /tmp/policy.json
```

### 5.2 Author rclone.conf

```bash
cd ~/Licenta/server/backup-setup
cp rclone.conf.example rclone.conf
${EDITOR:-vi} rclone.conf
```

Replace, in order:

1. `REPLACE_ME_WITH_MINIO_ROOT_PASSWORD` in the `[src]` block — same value
   you saved as `MINIO_PASSWORD` in §3.1.
2. `REPLACE_ME_WITH_AWS_ACCESS_KEY_ID` and `REPLACE_ME_WITH_AWS_SECRET_ACCESS_KEY`
   in the `[dst]` block — from the `aws iam create-access-key` output above.
3. The `region` line if your bucket is not in `eu-central-1`.

### 5.3 Create the Secret and ConfigMap

```bash
# The rclone.conf as a Secret
kubectl create secret generic rclone-config -n minio \
  --from-file=rclone.conf=./rclone.conf

# Tell the CronJob which bucket to write to
kubectl -n minio create configmap backup-mirror-config \
  --from-literal=DST="${BUCKET}" \
  --dry-run=client -o yaml | kubectl apply -f -

# Wipe the file from disk now that it's in a Secret
shred -u rclone.conf
```

### 5.4 Apply the CronJob and smoke-test it

```bash
cd ~/Licenta/server
kubectl apply -f k8s-manifests/backup-mirror-cronjob.yaml

# Don't wait for 03:30 — kick it off now
kubectl create job -n minio backup-mirror-manual --from=cronjob/backup-mirror
kubectl -n minio logs -f -l job-name=backup-mirror-manual
kubectl -n minio get jobs
```

Last log line should report a successful sync. Confirm from outside the
cluster:

```bash
aws s3 ls "s3://${BUCKET}/" --recursive | head -20
```

You should see `backups/initial-verify/...` and `kopia/...` keys mirrored
from MinIO.

---

## 6. Expose MinIO via Ingress for `velero` CLI ergonomics

After §5 the system backs up + mirrors as intended, but running
`velero backup logs` or `velero backup describe --details` from
`k8s-cp` produces `no such host` errors. The reason: Velero
generates presigned S3 URLs against the in-cluster Service hostname
(`http://minio.minio.svc:9000/...`), which only resolves from inside
the cluster. This section exposes MinIO at `https://minio.k8s.local`
through the existing NGINX Ingress controller and points Velero at
that public URL when it signs.

> Optional — the data path works without this. Only the CLI's log /
> describe fetches are affected. Skip if you only ever read backup
> activity via `kubectl -n velero logs deploy/velero`.

### 6.1 Generate the TLS certificate

```bash
cd ~/Licenta/server/backup-setup
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout minio.key -out minio.crt \
  -config minio-cert.conf -extensions v3_req
```

### 6.2 Create the TLS Secret in the `minio` namespace

```bash
kubectl create secret tls minio-tls -n minio \
  --cert=minio.crt --key=minio.key
```

### 6.3 Apply the Ingress

```bash
cd ~/Licenta/server
kubectl apply -f k8s-manifests/minio-ingress.yaml
kubectl -n minio get ingress minio
```

### 6.4 Resolve `minio.k8s.local` on `k8s-cp` and trust the cert

The Ingress controller runs in `hostNetwork` mode pinned to `k8s-w1`,
so the hostname resolves to that worker's IP. From `k8s-cp` we can
reach it via the tenant-internal address.

```bash
echo "10.10.10.20 minio.k8s.local" | sudo tee -a /etc/hosts

sudo cp ~/Licenta/server/backup-setup/minio.crt \
  /etc/pki/ca-trust/source/anchors/minio.crt
sudo update-ca-trust

# Smoke test the Ingress + cert chain
curl https://minio.k8s.local/minio/health/ready
# expect: HTTP 200, no body
```

If you also want to browse the MinIO console from your laptop,
repeat the `/etc/hosts` (pointing at `k8s-w1`'s **floating** IP) and
trust-store steps there.

### 6.5 Point the BackupStorageLocation at the public URL

```bash
kubectl -n velero patch backupstoragelocation default --type=merge \
  -p '{"spec":{"objectStorage":{"bucket":"velero","prefix":"velero"},"config":{"publicUrl":"https://minio.k8s.local"}}}'

# Confirm
kubectl -n velero get backupstoragelocation default \
  -o jsonpath='{.spec.config.publicUrl}'; echo
velero backup-location get
# PHASE should re-validate to Available
```

### 6.6 Test the CLI

```bash
velero backup describe initial-verify --details | head -40
velero backup logs    initial-verify | head -40
```

No more `no such host` — `Phase: Completed`, no errors. Wipe the
on-disk key now that it's in the Secret:

```bash
shred -u ~/Licenta/server/backup-setup/minio.key
```

The `minio.crt` can stay on disk under `backup-setup/` for re-use
(restore drills, trusting on additional clients); the `minio.key`
should not.

---

## 7. Application-level dumps for hostPath-backed volumes

Velero's pod-volume-backup explicitly skips `hostPath` volume sources. On
this cluster every `local-path-provisioner` PV is realised as hostPath
under the hood, so a default Velero backup captures the PVC and PV
manifests but **not the data inside**. The output of
`velero backup describe <name> --details` lists this honestly as
*"Volume X is a hostPath volume which is not supported for pod volume
backup, skipping"*.

We close the gap with two daily CronJobs that write portable, restorable
dump files into the same MinIO bucket Velero uses. The off-cluster
mirror (§5) picks them up automatically.

| CronJob                | Source                      | Output object                                   |
|------------------------|-----------------------------|-------------------------------------------------|
| `platform-db-dump`     | `platform-db` Service       | `dumps/postgres/platform-<ts>.dump` (pg_dump custom format) |
| `evaluations-dump`     | `evaluations-pvc` (RO mount) | `dumps/evaluations/evaluations-<ts>.tar.gz`     |

Both Jobs trim their own outputs older than 30 days, matching Velero's
TTL, so storage stays bounded.

### 7.1 Create the dedicated MinIO credentials Secret

The CronJobs live in the `default` namespace; the MinIO root credentials
live in `minio`. Replicate them as a scoped Secret in `default` rather
than reaching across namespaces.

```bash
kubectl create secret generic minio-dumps-creds -n default \
  --from-literal=ACCESS=minioadmin \
  --from-literal=SECRET="${MINIO_PASSWORD}"
```

> A production deployment would prefer a dedicated MinIO user with a
> policy scoped to `s3://velero/dumps/*`. For this prototype the root
> credentials are acceptable; the blast radius is contained to one
> cluster's backup store.

### 7.2 Apply the CronJobs

```bash
cd ~/Licenta/server
kubectl apply -f k8s-manifests/platform-db-dump-cronjob.yaml
kubectl apply -f k8s-manifests/evaluations-dump-cronjob.yaml
kubectl -n default get cronjob platform-db-dump evaluations-dump
```

### 7.3 Smoke-test each one

```bash
# Postgres dump
kubectl -n default create job platform-db-dump-manual --from=cronjob/platform-db-dump
kubectl -n default wait --for=condition=complete --timeout=300s job/platform-db-dump-manual
kubectl -n default logs job/platform-db-dump-manual

# Evaluations tar
kubectl -n default create job evaluations-dump-manual --from=cronjob/evaluations-dump
kubectl -n default wait --for=condition=complete --timeout=300s job/evaluations-dump-manual
kubectl -n default logs job/evaluations-dump-manual
```

Each log should end with `Name`, `Size`, `Date` lines from `mc stat`.
Confirm the objects landed in MinIO:

```bash
kubectl -n minio delete job minio-ls --ignore-not-found
kubectl apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: minio-ls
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
          mc ls --recursive local/velero/dumps/
EOF
kubectl -n minio wait --for=condition=complete --timeout=120s job/minio-ls
kubectl -n minio logs job/minio-ls
```

You should see `postgres/...dump` and `evaluations/...tar.gz` files.

### 7.4 Verify they reach S3

The 03:30 mirror picks them up on the next run. To verify immediately,
trigger the mirror by hand:

```bash
kubectl -n minio delete job backup-mirror-manual --ignore-not-found
kubectl create job -n minio backup-mirror-manual --from=cronjob/backup-mirror
kubectl -n minio wait --for=condition=complete --timeout=300s job/backup-mirror-manual

# On your laptop with AWS CLI configured:
aws s3 ls "s3://${BUCKET}/dumps/" --recursive | head
```

### 7.5 Postgres version note

Both CronJobs use `docker.io/postgres:17-alpine` as the base image:
`pg_dump` is bundled (correct major version), `tar` and `gzip` are in
the alpine base, and `mc` is downloaded as a single static binary at
run time. `pg_dump` is backward-compatible with older servers, so this
works for any Postgres ≤ 17 in `platform-db`. If you upgrade
`platform-db` past 17, bump the image tag in both
`platform-db-dump-cronjob.yaml` and the §8.1 restore Job to match.

---

## 8. Recovery procedures

### 8.1 Selective restore — platform-db from a pg_dump file

Velero cannot restore the contents of `platform-db-pvc` directly because
its PV is hostPath (§7). The supported path is to restore the data from
the most recent `pg_dump` file produced by the §7 CronJob.

```bash
# List available dumps
kubectl -n minio delete job minio-ls --ignore-not-found
kubectl apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: minio-ls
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
          mc ls local/velero/dumps/postgres/
EOF
kubectl -n minio wait --for=condition=complete --timeout=120s job/minio-ls
kubectl -n minio logs job/minio-ls
# Note the key of the dump you want to restore.

# Restore the most recent dump into the live platform-db. The Job uses a
# postgres-client image that streams the dump out of MinIO and pipes it
# straight into pg_restore inside platform-db's network namespace.
DUMP_KEY="$(kubectl -n minio logs job/minio-ls \
  | awk 'NF>1 {print $NF}' | sort | tail -1)"
echo "Restoring from: ${DUMP_KEY}"

kubectl -n default delete job platform-db-restore --ignore-not-found
kubectl apply -f - <<EOF
apiVersion: batch/v1
kind: Job
metadata:
  name: platform-db-restore
  namespace: default
spec:
  ttlSecondsAfterFinished: 300
  template:
    spec:
      restartPolicy: Never
      containers:
      - name: restore
        image: docker.io/postgres:17-alpine
        command:
        - /bin/sh
        - -ec
        - |
          # Install mc static binary
          apk add --no-cache curl ca-certificates >/dev/null
          curl -fsSL https://dl.min.io/client/mc/release/linux-amd64/mc \
            -o /usr/local/bin/mc
          chmod +x /usr/local/bin/mc

          mc alias set minio "\${MINIO_URL}" "\${MINIO_ACCESS}" "\${MINIO_SECRET}" >/dev/null

          # Drop and recreate the database to start from a known-clean state.
          # The backend Deployment must be scaled to 0 first so no client holds
          # a connection.
          psql "postgres://\${PGUSER}:\${PGPASSWORD}@\${PGHOST}:\${PGPORT}/postgres" -c \
            "DROP DATABASE IF EXISTS \"\${PGDATABASE}\";"
          psql "postgres://\${PGUSER}:\${PGPASSWORD}@\${PGHOST}:\${PGPORT}/postgres" -c \
            "CREATE DATABASE \"\${PGDATABASE}\" OWNER \"\${PGUSER}\";"

          mc cat "minio/velero/${DUMP_KEY}" \
            | pg_restore --no-owner --no-privileges \
                -d "postgres://\${PGUSER}:\${PGPASSWORD}@\${PGHOST}:\${PGPORT}/\${PGDATABASE}"
          echo "Restore complete."
        env:
        - name: PGHOST
          valueFrom: { configMapKeyRef: { name: platform-config, key: POSTGRES_SERVER } }
        - name: PGPORT
          valueFrom: { configMapKeyRef: { name: platform-config, key: POSTGRES_PORT } }
        - name: PGUSER
          valueFrom: { configMapKeyRef: { name: platform-config, key: POSTGRES_USER } }
        - name: PGDATABASE
          valueFrom: { configMapKeyRef: { name: platform-config, key: POSTGRES_DB } }
        - name: PGPASSWORD
          valueFrom: { secretKeyRef: { name: platform-secrets, key: POSTGRES_PASSWORD } }
        - name: MINIO_URL
          value: "http://minio.minio.svc:9000"
        - name: MINIO_ACCESS
          valueFrom: { secretKeyRef: { name: minio-dumps-creds, key: ACCESS } }
        - name: MINIO_SECRET
          valueFrom: { secretKeyRef: { name: minio-dumps-creds, key: SECRET } }
EOF

# Stop the backend so it doesn't hold connections during DROP DATABASE
kubectl scale deploy/platform-backend --replicas=0
kubectl -n default wait --for=condition=complete --timeout=600s job/platform-db-restore
kubectl -n default logs job/platform-db-restore | tail -20

# Bring the backend back up
kubectl scale deploy/platform-backend --replicas=1
kubectl rollout status deploy/platform-backend
```

For the evaluations bundle, the same idea but `tar -xzf` from MinIO into
the PVC. Easiest is a Job that mounts `evaluations-pvc` RW, downloads the
tarball, and extracts it; the manifest is small enough to write inline
when you need it.

The manifest-level state (Deployments, Services, Secrets, ConfigMaps,
Ingresses) — everything **other than** the hostPath PV contents — does
restore correctly from Velero. Selective restore example for that
non-data state:

```bash
LATEST=$(velero backup get -o name | head -1 | cut -d/ -f2)
velero restore create config-restore-$(date +%s) \
  --from-backup "${LATEST}" \
  --include-namespaces default \
  --include-resources deployments,services,ingresses,configmaps,secrets \
  --wait
```

### 8.2 Full disaster recovery — fresh cluster from S3 archive

Use this after a total loss of the original cluster. Because the archive
lives in S3 — which is independent of any Kubernetes you control — we
skip the MinIO indirection entirely on restore and point Velero
directly at the S3 bucket.

1. **Stand up a new cluster** following `../openstack-setup.md` (or
   `../setup.md` for libvirt) through the end of section 5 — i.e. you have
   a Kubernetes cluster with networking, ingress, local-path storage, but
   none of the platform apps deployed.

2. **Install the Velero CLI** on `k8s-cp` (§2 of this guide).

3. **Compose a Velero credentials file** that points at S3 instead of
   MinIO:

   ```bash
   cat > /tmp/credentials-velero-s3 <<EOF
   [default]
   aws_access_key_id=<licenta-backup-writer access key>
   aws_secret_access_key=<licenta-backup-writer secret>
   EOF
   ```

   The same IAM user that was writing the mirror has read access to the
   bucket, so it works as a restore credential too.

4. **Install Velero pointing at S3 directly**:

   ```bash
   BUCKET=<the bucket name from §5.1>
   REGION=<the region from §5.1>

   velero install \
     --provider aws \
     --image docker.io/velero/velero:v1.17.0 \
     --plugins docker.io/velero/velero-plugin-for-aws:v1.13.0 \
     --bucket "${BUCKET}" \
     --prefix velero \
     --secret-file /tmp/credentials-velero-s3 \
     --use-volume-snapshots=false \
     --use-node-agent \
     --uploader-type=kopia \
     --default-volumes-to-fs-backup \
     --backup-location-config region="${REGION}"
   shred -u /tmp/credentials-velero-s3

   kubectl -n velero rollout status deploy/velero
   kubectl -n velero rollout status daemonset/node-agent
   velero backup-location get        # PHASE=Available
   ```

5. **Restore cluster manifests, Secrets, RBAC, etc.** from the most
   recent Velero backup. This brings up empty Postgres + empty
   evaluations PVC — the data lives in the dump files (next step).

   ```bash
   velero backup get | head            # confirm the archive is visible
   LATEST=$(velero backup get -o name | head -1 | cut -d/ -f2)
   velero restore create disaster-$(date +%s) \
     --from-backup "${LATEST}" \
     --wait
   ```

6. **Restore Postgres data from the most recent pg_dump.** The dumps
   live in the S3 archive under `dumps/postgres/`. Easiest path is to
   re-establish the MinIO + dump pipeline on the new cluster (§§3, 7)
   first — that gives you back the in-cluster `mc` tooling — then
   restore using the §8.1 Job, pointing it at the most recent dump
   under `minio/velero/dumps/postgres/` once the mirror has rehydrated
   it. Alternatively, download the dump file directly from S3 with
   `aws s3 cp`, `kubectl cp` it into a one-off pod, and run
   `pg_restore` from there.

7. **Restore the evaluations bundle** similarly: extract the most
   recent `dumps/evaluations/*.tar.gz` into the `evaluations-pvc` PV
   via a one-shot Job (mount RW, `tar xzf`, exit).

8. **Verify**:

   ```bash
   kubectl get pods -A | grep -v Running
   curl -sk https://platform.k8s.local/ -o /dev/null -w "%{http_code}\n"
   ```

   Both should be empty / `200` respectively. Log in to the platform with
   the admin credentials that were active at the time of the backup —
   they were restored along with the `platform-secrets` Secret.

9. **(Optional) Re-establish the steady-state backup pipeline** on the
   new cluster by following §§3–7 again so the in-cluster MinIO is
   populated and the daily S3 mirror resumes from the new cluster.

### 8.3 Validating restores periodically

A backup that has never been restored is not a backup. Run a quarterly
drill:

```bash
# Spin up an ephemeral kind cluster, install MinIO + Velero, restore the
# latest backup into it, run `kubectl get pods -A`, then destroy the kind
# cluster. ~15 minutes end-to-end.
```

---

## 9. Day-2 operations

```bash
# How are backups doing?
velero backup get
velero schedule get
velero backup describe <name> --details | head -60

# How much space is MinIO using?
kubectl -n minio exec deploy/minio -- df -h /data

# Was the off-cluster mirror successful last night?
kubectl -n minio get jobs -l app=backup-mirror
kubectl -n minio logs $(kubectl -n minio get pods -l app=backup-mirror \
  --sort-by=.metadata.creationTimestamp -o name | tail -1)

# Force a one-off backup before a risky operation (DB migration, ingress change…):
velero backup create pre-change-$(date +%Y%m%d-%H%M) \
  --include-namespaces default,registry,ingress-nginx \
  --default-volumes-to-fs-backup --wait
```

### Adjusting retention

`ttl: "720h0m0s"` in `velero-schedule.yaml` is 30 days. Edit and re-apply
to change. Velero garbage-collects expired backups on its own; you don't
need to clean MinIO by hand.

### Adjusting what gets backed up

`includedNamespaces` in the same file controls scope. Add new namespaces
as you introduce them (e.g. `monitoring`, `cert-manager`). The default
backup excludes `kube-system`, `velero`, and `minio` and that is
deliberate — backing those up either contains no useful state or creates
a self-reference.

---

## 10. Troubleshooting

| Symptom                                                                          | Fix                                                                                                                              |
|----------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------|
| `velero backup-location get` shows `PHASE: Unavailable`                          | MinIO is down or unreachable from the velero pod. `kubectl -n minio get pods` and `kubectl -n velero logs deploy/velero`.        |
| BSL `Unavailable`, velero log says `Backup store contains invalid top-level directories: [dumps]`, all scheduled backups are `FailedValidation` | Velero is pointed at the bucket root instead of the `velero/` prefix, so it trips over the §7 `dumps/` directory. Confirm the prefix is set: `kubectl -n velero get bsl default -o jsonpath='{.spec.objectStorage.prefix}'` should print `velero`. If empty, you installed before this fix — `kubectl -n velero patch backupstoragelocation default --type=merge -p '{"spec":{"objectStorage":{"bucket":"velero","prefix":"velero"}}}'`. The location re-validates to `Available` within ~1 min. Pre-fix Velero objects sitting at the bucket root (`backups/`, `kopia/`) fall outside the new prefix and are abandoned — they only held manifests; the real data is the untouched `dumps/`. |
| Backup status is `PartiallyFailed`                                               | `velero backup describe <name> --details` and `velero backup logs <name>`. Usual cause is a PV whose pod was missing when the snapshot ran. |
| Restore lands a PVC but the pod stays Pending                                    | The PV's `nodeAffinity` may not match any current node (local-path stamps the original hostname). Edit the PV or delete it and let the restore recreate it on the new cluster. |
| `mc` complains "Access Denied" creating the bucket                               | The `MINIO_ROOT_PASSWORD` env var didn't reach the pod. `kubectl -n minio describe pod -l app=minio` and confirm `envFrom: minio-root` is wired up. |
| Mirror CronJob log: `AccessDenied` on `PutObject`                                | The IAM policy in §5.1 didn't apply, or the bucket name in `rclone.conf` / `backup-mirror-config` doesn't match the one in the policy `Resource` ARN. Re-check both. |
| Mirror CronJob log: `BucketRegionError`                                          | `region` in `[dst]` doesn't match where the bucket actually lives. `aws s3api get-bucket-location --bucket <name>` to find out, then update `rclone.conf` and re-create the Secret. |
| Mirror CronJob log: `IllegalLocationConstraintException` on every object        | rclone is attempting a `CreateBucket` probe; the IAM user denies that, and AWS rejects the probe payload because `LocationConstraint` isn't set. Confirm `no_check_bucket = true` is present in the `[dst]` block of `rclone.conf` (it's in `rclone.conf.example` by default), then re-create the Secret. |
| Mirror CronJob log header shows `dst:REPLACE_ME_WITH_S3_BUCKET_NAME`             | The `backup-mirror-config` ConfigMap holds the placeholder, not your bucket name. Re-run the `kubectl create configmap backup-mirror-config --from-literal=DST=…` from §5.2; the CronJob manifest no longer ships a ConfigMap so re-applying it cannot clobber yours. |
| Mirror CronJob log: `NoSuchBucket`                                               | Bucket name in the `backup-mirror-config` ConfigMap is wrong, or the bucket was never created. `aws s3 ls` from your workstation to verify. |
| Restore says "namespace already exists" and refuses to overwrite                 | By design — pass `--existing-resource-policy=update` if you really want to overwrite live resources, but for in-place recovery the safe pattern is to delete the broken resource first.|
