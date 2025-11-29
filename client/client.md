# Client script

The client.py script is meant to be a command-line interface for managing on-demand VS Code Server instances on Kubernetes.

## Quick Start

```bash
# 1. Build a custom environment
python client.py build --base-image python:3.11

# 2. Launch an instance
python client.py create --user-id luca --base-image python:3.11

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
python client.py create --user-id <user> --base-image <image> [--storage <size>]
```

  * **--storage**: Size of the persistent workspace (default: `2Gi`). This only applies the **first** time a user creates an instance.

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

  * **Behavior**: Terminates the Deployment, Service, and Ingress. **Automatically deletes** the instance-specific data volume (1Gi).

### 7\. Delete Shared Workspace

Deletes the shared project storage for a user.

```bash
python client.py delete-workspace --user-id <user>
```

  * **Constraint**: Fails if the user has any active instances running. You must delete all instances first.

## Storage Architecture

The system uses a **Two-PVC Strategy**:

1.  **Shared Workspace (`{user}-workspace`)**

      * **Role**: Stores source code and projects (mounted at `/workspaces`).
      * **Persistence**: Persists across all instances. Deleted only via `delete-workspace`.
      * **Sharing**: Mounted to every instance created by the user.

2.  **Instance Data (`{instance_id}-data`)**

      * **Role**: Stores VS Code extensions and settings (mounted at `/root/.vscode`).
      * **Persistence**: **Transient**. Created with the instance and destroyed automatically when the instance is deleted.
      * **Isolation**: Specific to a single instance.

## Full Cleanup

To completely wipe a user from the system:

1.  **Delete Instances**: Remove all running environments and their private data.

    ```bash
    python client.py delete <instance_id>
    ```

2.  **Delete Workspace**: Remove the shared project files.

    ```bash
    python client.py delete-workspace --user-id <user>
    ```