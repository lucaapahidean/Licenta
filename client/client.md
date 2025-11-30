# Client script

The client.py script is meant to be a command-line interface for managing on-demand VS Code Server instances on Kubernetes.

## Quick Start

```bash
# 1. Build a custom environment
python client.py build --base-image python:3.11

# 2. Launch an instance
python client.py create --user-id luca --base-image python:3.11 --instance-storage 2Gi

# 3. Check status & get URL
python client.py list --user-id luca
```

## Command Reference

### 1\. Build Image

Prepares a Docker image with the VS Code Server CLI installed. Triggers a Kubernetes Job on the server.

```bash
python client.py build --base-image <image_name>
```

### 2\. Create Instance

Deploys a new VS Code Server instance.

```bash
python client.py create --user-id <user> --base-image <image> [--shared-storage <size>] [--instance-storage <size>]
```

  * **--shared-storage**: Size of the persistent shared storage (default: `2Gi`). This volume is mounted at `/root/shared` and persists across all instances for the user.
  * **--instance-storage**: Size of the isolated instance data (default: `1Gi`). This volume is mounted at `/root/workspace` and is deleted when the instance is destroyed.

### 3\. List Instances

Shows a summary of all running instances for a user.

```bash
python client.py list --user-id <user>
```

### 4\. Instance Status

Retrieves detailed information, including the Pod phase and the connection **URL/Token**.

```bash
python client.py status <instance_id>
```

### 5\. View Logs

Fetches the logs from the running container for debugging.

```bash
python client.py logs <instance_id> [--lines <num>]
```

### 6\. Delete Instance

Stops the instance and removes computing resources.

```bash
python client.py delete <instance_id>
```

  * **Behavior**: Terminates the Deployment, Service, and Ingress. **Automatically deletes** the instance-specific data volume (`--instance-storage`).

### 7\. Delete Shared Storage

Deletes the shared project storage for a user.

```bash
python client.py delete-shared --user-id <user>
```

  * **Constraint**: Fails if the user has any active instances running. You must delete all instances first.

## Storage Architecture

The system uses a **Two-PVC Strategy** with naming consistent with their mount points:

1.  **Shared Storage (`{user}-shared`)**

      * **Role**: Stores cross-instance data.
      * **Mount Point**: `/root/shared`
      * **Persistence**: Persists across all instances. Deleted only via `delete-shared`.

2.  **Instance Workspace (`{instance_id}-workspace`)**

      * **Role**: Stores instance-specific data (VS Code extensions, settings, server logs etc.)
      * **Mount Point**: `/root/workspace`
      * **Persistence**: **Transient**. Created with the instance and destroyed automatically when the instance is deleted.