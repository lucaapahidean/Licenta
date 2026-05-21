# Backup and Recovery — Setup & Operations Guide

This guide stands up a backup-and-recovery layer for the Learning Platform on
top of the existing Kubernetes cluster (`../setup.md`, `../openstack-setup.md`).
It is **portable**: nothing in this guide depends on OpenStack, Cinder, or any
other vendor-specific feature, so the same manifests and commands work on the
local libvirt cluster from `../setup.md` and on the OpenStack cluster from
`../openstack-setup.md`.

## What this guide protects

The supervisor's requirement — *"persistența datelor și soluții de backup și
recuperare a configurațiilor și a datelor critice"* — splits into two
concerns. Persistence (data survives pod and node restarts) is already
provided by `local-path-provisioner`. This guide adds the second:
**point-in-time backups of configurations and critical data, plus a
documented recovery path.**

| Asset                                  | Where it lives                       | Why it matters                                  |
|----------------------------------------|--------------------------------------|-------------------------------------------------|
| Cluster manifests + Secrets + RBAC     | etcd, in every covered namespace     | Recovery without these is bytes without context |
| `platform-db` PV                       | PostgreSQL volume on a worker        | Users, courses, submissions, grades             |
| `evaluations-pvc`                      | Shared PV (RWX through hostPath)     | Professor-uploaded evaluation bundles           |
| `registry-pv`                          | `/mnt/registry` on `k8s-w1`          | Workspace images per assignment                 |
| Per-user `*-shared` PVCs               | One PV per student                   | Student session files                           |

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
  Velero backup completes and copies MinIO's `velero` bucket to a remote
  target you control (SFTP host, second S3, WebDAV — your choice). Even a
  total cluster loss is recoverable because the most recent Velero archive
  is sitting on a system independent of the cluster.

```
   ┌──────────────────────────────────────────────────────────┐
   │ k8s cluster                                              │
   │                                                          │
   │   Schedule(velero)                                       │
   │       │ 02:00 UTC daily                                  │
   │       ▼                                                  │
   │   velero-server  ──── backs up manifests + PV data ──►   │
   │       │                                              │   │
   │       └──── kopia file-level copies ─────────────►   │   │
   │                                                      ▼   │
   │                                              ┌───────────┐
   │                                              │  MinIO    │
   │                                              │  bucket:  │
   │                                              │  velero   │
   │                                              └─────┬─────┘
   │   CronJob(backup-mirror)                           │     │
   │       │ 03:30 UTC daily                            │     │
   │       ▼                                            │     │
   │   rclone sync src→dst ─────────────────────────────┘     │
   └─────────────────────────────────────────────│────────────┘
                                                 │
                                                 ▼
                                ┌────────────────────────────────┐
                                │  Off-cluster target            │
                                │  (SFTP / S3 / B2 / WebDAV / …) │
                                └────────────────────────────────┘
```

---

## 1. Prerequisites

- A running cluster from `../setup.md` or `../openstack-setup.md`.
- `kubectl` and `helm` on `k8s-cp` (or whichever node you operate from).
- About 30 Gi free on whichever worker `minio-data` lands on.
- An off-cluster destination of your choice. See §5 for options.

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

The bucket can be created via the MinIO console or, more simply, with
`mc` (the MinIO client) running as a one-shot pod:

```bash
kubectl run mc -n minio --rm -i --restart=Never \
  --image=minio/mc:latest --command -- /bin/sh -c "
    mc alias set local http://minio:9000 minioadmin '${MINIO_PASSWORD}' &&
    mc mb -p local/velero &&
    mc ls local/
  "
```

You should see `velero/` listed.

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
  --plugins velero/velero-plugin-for-aws:v1.13.0 \
  --bucket velero \
  --secret-file ./credentials-velero \
  --use-volume-snapshots=false \
  --use-node-agent \
  --uploader-type=kopia \
  --default-volumes-to-fs-backup \
  --backup-location-config region=us-east-1,s3ForcePathStyle=true,s3Url=http://minio.minio.svc:9000
```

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
Cross-check by listing the MinIO bucket:

```bash
kubectl run mc -n minio --rm -i --restart=Never \
  --image=minio/mc:latest --command -- /bin/sh -c "
    mc alias set local http://minio:9000 minioadmin '${MINIO_PASSWORD}' >/dev/null &&
    mc ls --recursive local/velero/ | head -40
  "
```

You should see `backups/initial-verify/...` and `kopia/...` keys.

---

## 5. Configure the off-cluster mirror

The mirror CronJob pushes MinIO's `velero` bucket to a destination you control.
Pick one of the three patterns below — they all use the same manifest, the
only difference is what `rclone.conf` says.

### 5.1 Author your rclone.conf

```bash
cd ~/Licenta/server/backup-setup
cp rclone.conf.example rclone.conf
${EDITOR:-vi} rclone.conf
```

The file has three `[dst]` templates — keep ONE and delete the others.

| Option | When to use it                                                         | Extra Secret needed?       |
|--------|------------------------------------------------------------------------|----------------------------|
| A — SFTP   | You have a separate VM (or your laptop with inbound 22) that holds the archive | Yes, the SSH private key |
| B — S3     | You have any S3-compatible service (AWS, B2, R2, Wasabi, another MinIO) | No (creds live in rclone.conf) |
| C — WebDAV | You're pushing to Nextcloud / ownCloud                                 | No                         |

Always replace `REPLACE_ME_WITH_MINIO_ROOT_PASSWORD` in the `[src]` block with
the same `MINIO_PASSWORD` from §3.1.

### 5.2 Create the Secret(s)

```bash
kubectl create secret generic rclone-config -n minio \
  --from-file=rclone.conf=./rclone.conf

# Only if you chose option A (SFTP):
kubectl create secret generic rclone-credentials -n minio \
  --from-file=id_ed25519=/path/to/your/private_key
```

Make sure the destination host already has the matching public key in
`~/.ssh/authorized_keys` for the `user` named in `rclone.conf`.

### 5.3 Apply the CronJob and smoke-test it

```bash
cd ~/Licenta/server
kubectl apply -f k8s-manifests/backup-mirror-cronjob.yaml

# Don't wait for 03:30 — kick it off now
kubectl create job -n minio backup-mirror-manual --from=cronjob/backup-mirror
kubectl -n minio logs -f -l job-name=backup-mirror-manual
kubectl -n minio get jobs
```

Last log line should report a successful sync. SSH into the destination host
(or browse the destination S3 bucket / WebDAV folder) and confirm a
`velero-mirror/` tree appeared.

---

## 6. Recovery procedures

### 6.1 Selective restore — single namespace or PVC

Use this when a deployment is corrupted or a PVC got wiped but the rest of
the cluster is fine.

```bash
# List recent successful backups
velero backup get | head

# Restore *only* the platform-db PVC from the most recent backup
LATEST=$(velero backup get -o name | head -1 | cut -d/ -f2)

# Scale the consumer down so it doesn't hold an old PVC handle
kubectl scale deploy/platform-backend --replicas=0
kubectl scale deploy/platform-db      --replicas=0
kubectl delete pvc platform-db-pvc

velero restore create db-restore-$(date +%s) \
  --from-backup ${LATEST} \
  --include-namespaces default \
  --include-resources persistentvolumeclaims,persistentvolumes \
  --selector 'app=learning-platform,component=db' \
  --wait

# Bring everything back up
kubectl scale deploy/platform-db      --replicas=1
kubectl rollout status deploy/platform-db
kubectl scale deploy/platform-backend --replicas=1
kubectl rollout status deploy/platform-backend
```

### 6.2 Full disaster recovery — fresh cluster from off-cluster archive

Use this after a total loss of the original cluster.

1. **Stand up a new cluster** following `../openstack-setup.md` (or
   `../setup.md` for libvirt) through the end of section 5 — i.e. you have
   a Kubernetes cluster with networking, ingress, local-path storage, but
   none of the platform apps deployed.

2. **Restore the MinIO archive from the off-cluster mirror**:

   ```bash
   # On any machine that already has rclone configured for the mirror
   # destination, copy the archive somewhere accessible from k8s-cp:
   rclone --config rclone.conf sync dst:velero-mirror /tmp/velero-archive

   # Then push it back into a fresh MinIO instance on the new cluster.
   # Deploy MinIO on the new cluster (§3), then:
   kubectl run mc -n minio --rm -i --restart=Never \
     --image=minio/mc:latest \
     --command -- /bin/sh -c "
       mc alias set local http://minio:9000 minioadmin '${MINIO_PASSWORD}' &&
       mc mirror /local-archive local/velero
     " \
     --overrides='{"spec":{"containers":[{"name":"mc","image":"minio/mc:latest","command":["..."],"volumeMounts":[{"name":"a","mountPath":"/local-archive"}]}],"volumes":[{"name":"a","hostPath":{"path":"/tmp/velero-archive"}}]}}'
   ```

   (The one-liner above is workable but inelegant; in practice
   `kubectl cp` the archive into a temporary pod with the bucket
   mounted, or run a fresh `rclone` Job whose `[src]` is the off-cluster
   archive and `[dst]` is the fresh MinIO. Either way the goal is the
   same: the new MinIO ends up holding the same backup objects the lost
   cluster's MinIO had.)

3. **Install Velero on the new cluster** (§4) pointing at the freshly
   populated MinIO.

4. **Restore everything**:

   ```bash
   LATEST=$(velero backup get -o name | head -1 | cut -d/ -f2)
   velero restore create disaster-$(date +%s) \
     --from-backup ${LATEST} \
     --wait
   ```

5. **Verify**:

   ```bash
   kubectl get pods -A | grep -v Running
   curl -sk https://platform.k8s.local/ -o /dev/null -w "%{http_code}\n"
   ```

   Both should be empty / `200` respectively. Log in to the platform with
   the admin credentials that were active at the time of the backup — they
   were restored along with the `platform-secrets` Secret.

### 6.3 Validating restores periodically

A backup that has never been restored is not a backup. Run a quarterly
drill:

```bash
# Spin up an ephemeral kind cluster, install MinIO + Velero, restore the
# latest backup into it, run `kubectl get pods -A`, then destroy the kind
# cluster. ~15 minutes end-to-end.
```

---

## 7. Day-2 operations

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

## 8. Troubleshooting

| Symptom                                                                          | Fix                                                                                                                              |
|----------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------|
| `velero backup-location get` shows `PHASE: Unavailable`                          | MinIO is down or unreachable from the velero pod. `kubectl -n minio get pods` and `kubectl -n velero logs deploy/velero`.        |
| Backup status is `PartiallyFailed`                                               | `velero backup describe <name> --details` and `velero backup logs <name>`. Usual cause is a PV whose pod was missing when the snapshot ran. |
| Restore lands a PVC but the pod stays Pending                                    | The PV's `nodeAffinity` may not match any current node (local-path stamps the original hostname). Edit the PV or delete it and let the restore recreate it on the new cluster. |
| `mc` complains "Access Denied" creating the bucket                               | The `MINIO_ROOT_PASSWORD` env var didn't reach the pod. `kubectl -n minio describe pod -l app=minio` and confirm `envFrom: minio-root` is wired up. |
| Mirror CronJob log: `failed to open `/credentials/id_ed25519`: permission denied`| Ensure the SSH key Secret was created with the default mode 0400 (the manifest sets this) and that `key_file` in `rclone.conf` points at the right filename. |
| Mirror CronJob log: `couldn't connect SSH: ssh: handshake failed`                | Test the SSH connection manually from a pod: `kubectl run -it --rm probe -n minio --image=rclone/rclone --command -- sh -c "rclone --config /config/rclone.conf lsd dst:"`. Usually a missing entry in the destination's `authorized_keys`, or `StrictHostKeyChecking`. |
| Restore says "namespace already exists" and refuses to overwrite                 | By design — pass `--existing-resource-policy=update` if you really want to overwrite live resources, but for in-place recovery the safe pattern is to delete the broken resource first.|
