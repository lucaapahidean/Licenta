# Client Script

The client.py script is a command-line interface for managing on-demand VS Code Server instances on Kubernetes with devcontainer support.

## Quick Start

```bash
# 1. Build a custom devcontainer environment
python client.py build --workspace ./my-project --name my-app

# 2. Launch an instance
python client.py create --user-id alice --image-name my-app

# 3. Check status & get URL
python client.py list --user-id alice
```

## Command Reference

### 1. Build Image

Builds a devcontainer image from a workspace directory containing a `.devcontainer` configuration. The build process:
- Reads `.devcontainer/devcontainer.json` and `Dockerfile`
- Builds the base devcontainer using the devcontainer CLI
- Installs VS Code Server CLI and extensions
- Bakes the workspace source code into the image
- Pushes to the internal registry

```bash
python client.py build --workspace <path> [--name <image_name>]
```

**Arguments:**
- `--workspace`: Path to workspace directory containing `.devcontainer/` (required)
- `--name`: Name for the built image (optional, defaults to workspace directory name)

**Example:**
```bash
python client.py build --workspace ./my-project --name my-app
```

### 2. Create Instance

Deploys a new VS Code Server instance using a pre-built image.

```bash
python client.py create --user-id <user> --image-name <image> [--storage <size>]
```

**Arguments:**
- `--user-id`: Unique identifier for the user (required)
- `--image-name`: Name of the built image to use (required)
- `--storage`: Size of the shared storage (default: `2Gi`)

**Example:**
```bash
python client.py create --user-id alice --image-name my-app --storage 5Gi
```

### 3. List Instances

Shows a summary of all running instances, optionally filtered by user.

```bash
python client.py list [--user-id <user>]
```

**Example Output:**
```
INSTANCE ID                    USER            STATUS               CREATED
alice-a1b2c3                   alice           Running              5m ago
alice-d4e5f6                   alice           Running              2h ago
bob-g7h8i9                     bob             Running              1d ago
```

### 4. Instance Status

Retrieves detailed information about a specific instance, including Pod phase and connection URL/Token.

```bash
python client.py status <instance_id>
```

**Example Output:**
```
🔍 Status for alice-a1b2c3
  User       : alice
  App Status : Running
  Pod Phase  : Running
  Created    : 5m ago
  URL        : https://vscode.k8s.local/instances/alice-a1b2c3?tkn=abc123...
  Token      : abc123def456...
```

### 5. View Logs

Fetches the logs from the running container for debugging.

```bash
python client.py logs <instance_id> [--lines <num>]
```

**Arguments:**
- `instance_id`: The ID of the instance (required)
- `--lines`: Number of log lines to retrieve (default: 50)

**Example:**
```bash
python client.py logs alice-a1b2c3 --lines 100
```

### 6. Delete Instance

Stops the instance and removes all associated Kubernetes resources.

```bash
python client.py delete <instance_id>
```

**Behavior:**
- Terminates the Deployment, Service, and Ingress
- Removes ConfigMaps
- Does NOT delete the shared storage PVC (which persists across instances)

**Example:**
```bash
python client.py delete alice-a1b2c3
```

### 7. Delete Shared Storage

Deletes the shared storage PVC for a user. **WARNING:** This is destructive and permanent!

```bash
python client.py delete-shared --user-id <user>
```

**Constraints:**
- Fails if the user has any active instances running
- You must delete all instances first
- All data in `/shared` will be lost

**Example:**
```bash
python client.py delete-shared --user-id alice
```

## Storage Architecture

The system uses an **optimized single-PVC architecture** where workspace source code is baked into the Docker image.

### Shared Storage (`{user}-shared`)

- **Purpose**: Stores cross-instance persistent data
- **Mount Point**: `/shared`
- **Lifecycle**: Persists across all instances for the user
- **Size**: Configurable via `--storage` (default: 2Gi)
- **Deletion**: Manual via `delete-shared` command (only when no instances running)
- **Use Cases**: 
  - User configurations
  - Data files
  - Build artifacts
  - Anything that needs to persist across instance recreations

### Workspace in Image

- **Purpose**: Source code and project files
- **Location**: Baked into the Docker image at `/workspace`
- **Lifecycle**: Immutable, part of the image
- **Size**: Included in the image size
- **Benefits**:
  - No extraction overhead at runtime
  - Faster instance startup
  - Consistent environment
  - Version controlled via image tags

## Workflow Example

### Complete Development Flow

```bash
# 1. Build your devcontainer image
cd ~/projects/my-app
python client.py build --workspace . --name my-app

# 2. Create an instance
python client.py create --user-id alice --image-name my-app

# Output:
# ✅ Instance Created Successfully!
#   Instance ID : alice-a1b2c3
#   URL         : https://vscode.k8s.local/instances/alice-a1b2c3?tkn=abc123...
#   Token       : abc123...

# 3. Open the URL in your browser and start coding!

# 4. List all your instances
python client.py list --user-id alice

# 5. Check detailed status
python client.py status alice-a1b2c3

# 6. View logs if needed
python client.py logs alice-a1b2c3

# 7. When done, delete the instance
python client.py delete alice-a1b2c3

# 8. Update your code and rebuild
python client.py build --workspace . --name my-app

# 9. Create a new instance with the updated code
python client.py create --user-id alice --image-name my-app
```

## Devcontainer Configuration

Your workspace must contain a `.devcontainer/` directory with at minimum:

### Required Files

1. **`.devcontainer/devcontainer.json`** - Devcontainer configuration
2. **`.devcontainer/Dockerfile`** - Base image and dependencies

### Example Structure

```
my-project/
├── .devcontainer/
│   ├── devcontainer.json
│   └── Dockerfile
├── src/
│   └── main.py
├── requirements.txt
└── README.md
```

### Sample devcontainer.json

```json
{
  "name": "My Python Project",
  "build": {
    "dockerfile": "Dockerfile"
  },
  "customizations": {
    "vscode": {
      "extensions": [
        "ms-python.python",
        "ms-python.vscode-pylance"
      ],
      "settings": {
        "python.defaultInterpreterPath": "/usr/local/bin/python"
      }
    }
  },
  "features": {
    "ghcr.io/devcontainers/features/python:1": {
      "version": "3.11"
    }
  },
  "remoteUser": "root"
}
```

### Sample Dockerfile

```dockerfile
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y \
    curl \
    git \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /root
```

## Tips & Best Practices

### Image Management

1. **Use descriptive names**: `python-ml`, `node-react`, `go-api`
2. **Version your images**: Rebuild when dependencies change
3. **Keep workspaces focused**: Smaller workspaces = faster builds
4. **Clean up old images**: Use the registry cleanup script periodically

### Instance Management

1. **Delete unused instances**: They consume cluster resources
2. **Use shared storage wisely**: For data that persists across instances
3. **Monitor storage usage**: Check PVC sizes regularly
4. **One instance per task**: Better resource isolation

### Development Workflow

1. **Develop locally first**: Test devcontainer configuration locally
2. **Build once, launch many**: Rebuild only when code/dependencies change
3. **Use version control**: Track devcontainer configs in git
4. **Document dependencies**: Keep README updated with build requirements

## Troubleshooting

### Build Fails

```bash
# Check build job logs
kubectl logs -n default job/build-devcontainer-<name>-<hash>

# Common issues:
# - Invalid devcontainer.json syntax
# - Missing .devcontainer directory
# - Network issues downloading dependencies
```

### Instance Won't Start

```bash
# Check pod status
python client.py status <instance_id>

# View pod logs
python client.py logs <instance_id>

# Common issues:
# - Image pull errors (check registry access)
# - VS Code Server download failures (check DNS)
# - Permission issues (should run as root)
```

### Can't Access URL

```bash
# Verify ingress
kubectl get ingress

# Check if URL is correct
python client.py status <instance_id>

# Common issues:
# - Browser doesn't trust certificate (add to trust store)
# - Wrong URL (copy from status output)
# - Token expired (get fresh token from status)
```

### Shared Storage Issues

```bash
# List all PVCs
kubectl get pvc

# Check PVC status
kubectl describe pvc <user>-shared

# Common issues:
# - PVC not bound (check storage class)
# - Out of space (increase storage size)
# - Permission denied (check mount permissions)
```

## Advanced Usage

### Custom Storage Sizes

```bash
# Large shared storage for data science work
python client.py create --user-id alice --image-name ml-project --storage 50Gi
```

### Multiple Environments

```bash
# Build different environments
python client.py build --workspace ./python-project --name python-env
python client.py build --workspace ./node-project --name node-env
python client.py build --workspace ./go-project --name go-env

# Switch between them
python client.py create --user-id alice --image-name python-env
python client.py create --user-id alice --image-name node-env
```