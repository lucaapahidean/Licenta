# Client Script

The `client.py` script is a command-line interface for managing on-demand VS Code Server instances on Kubernetes with devcontainer support, as well as automated code evaluation pipelines.

## Quick Start

```bash
# 1. Build a custom devcontainer environment
python client.py build --workspace ./my-project --name my-app

# 2. Upload the evaluation bundle (professor)
python client.py eval-upload --assignment-id homework-1 --evaluation-dir ./evaluation --image-name my-app

# 3. Launch an instance (student)
python client.py create --user-id alice --image-name my-app

# 4. Check status & get URL
python client.py list --user-id alice

# 5. Open VS Code in browser, write your code

# 6. Submit for evaluation
python client.py submit --assignment-id homework-1 --instance-id alice-a1b2c3

# 7. Check results
python client.py sub-result sub-alice-d4e5f6g7
```

## Command Reference

### Instance Commands

#### 1. Build Image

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

#### 2. Create Instance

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

#### 3. List Instances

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

#### 4. Instance Status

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

#### 5. View Logs

Fetches the logs from the running container for debugging.

```bash
python client.py logs <instance_id> [--lines <num>]
```

**Arguments:**
- `instance_id`: The ID of the instance (required)
- `--lines`: Number of log lines to retrieve (default: 50)

#### 6. Delete Instance

Stops the instance and removes all associated Kubernetes resources.

```bash
python client.py delete <instance_id>
```

**Behavior:**
- Terminates the Deployment, Service, and Ingress
- Removes ConfigMaps
- Does NOT delete the shared storage PVC (which persists across instances)

#### 7. Delete Shared Storage

Deletes the shared storage PVC for a user. **WARNING:** This is destructive and permanent!

```bash
python client.py delete-shared --user-id <user>
```

**Constraints:**
- Fails if the user has any active instances running
- You must delete all instances first
- All data in `/shared` will be lost

---

### Evaluation Commands

These commands are used by **professors** to manage evaluation pipelines for assignments.

#### 8. Upload Evaluation Bundle

Uploads an evaluation bundle (test suite, scoring rules, custom scripts) for an assignment. The bundle is a directory containing a `pipeline.json` and any associated test files or scripts.

```bash
python client.py eval-upload --assignment-id <id> --evaluation-dir <path> --image-name <image>
```

**Arguments:**
- `--assignment-id`: Unique identifier for the assignment (required)
- `--evaluation-dir`: Path to evaluation directory containing `pipeline.json` (required)
- `--image-name`: Devcontainer image to use for evaluation Jobs (required)

**Example:**
```bash
python client.py eval-upload \
    --assignment-id homework-1 \
    --evaluation-dir ./c-assignment/evaluation \
    --image-name c-basics
```

**Example Output:**
```
✅ Evaluation Bundle Uploaded!
  Assignment  : homework-1
  Image       : c-basics
  Stages      : 4
  Total Points: 100
```

**Evaluation Directory Structure:**
```
evaluation/
├── pipeline.json          # Stage definitions (required)
├── tests/                 # Input/expected output pairs
│   ├── 01_basic.in
│   ├── 01_basic.expected
│   ├── 02_edge.in
│   └── 02_edge.expected
└── scripts/               # Custom evaluation scripts
    └── check_memory.sh
```

**Pipeline Definition (`pipeline.json`):**
```json
{
    "version": 1,
    "total_points": 100,
    "stages": [
        {
            "name": "Compilation",
            "type": "build",
            "command": "gcc -Wall -Werror -o solution src/main.c -lm",
            "timeout": 30,
            "required": true,
            "points": 0
        },
        {
            "name": "Correctness",
            "type": "test-suite",
            "test_dir": "tests",
            "run": "./solution",
            "comparator": "exact_trimmed",
            "timeout_per_test": 5,
            "points": 70
        },
        {
            "name": "Code Style",
            "type": "lint",
            "command": "! grep -rn 'goto' src/",
            "timeout": 15,
            "points": 15
        },
        {
            "name": "Memory Check",
            "type": "custom",
            "script": "scripts/check_memory.sh",
            "timeout": 60,
            "points": 15
        }
    ]
}
```

**Stage Types:**

| Type | Description | Key Fields |
|------|-------------|------------|
| `build` | Compile or build step | `command` |
| `test-suite` | Run against `.in`/`.expected` pairs (proportional scoring) | `test_dir`, `run`, `comparator` |
| `lint` | Code quality check (pass/fail) | `command` |
| `custom` | Arbitrary script (exit 0 = pass; JSON stdout merged into result) | `script` |

**Common Stage Fields:**

| Field | Default | Description |
|-------|---------|-------------|
| `name` | — | Human-readable name (required) |
| `type` | — | Stage type (required) |
| `points` | 0 | Points awarded |
| `timeout` | 60 | Timeout in seconds |
| `required` | false | If true, failure aborts remaining stages |

#### 9. Get Evaluation Info

Retrieves metadata about an uploaded evaluation bundle.

```bash
python client.py eval-info <assignment_id>
```

**Example Output:**
```
📋 Evaluation: homework-1
  Image     : c-basics
  Created   : 2026-02-19T21:32:54.007281+00:00
  Points    : 100
  Stages:
    - Compilation (build) — 0 pts
    - Correctness (test-suite) — 70 pts
    - Code Style (lint) — 15 pts
    - Memory Check (custom) — 15 pts
```

#### 10. List Evaluations

Lists all uploaded evaluation bundles.

```bash
python client.py eval-list
```

**Example Output:**
```
ASSIGNMENT                IMAGE                POINTS     STAGES     CREATED
--------------------------------------------------------------------------------
homework-1                c-basics             100        4          2026-02-19T21:32:54...
homework-2                python-env           50         2          2026-03-01T10:00:00...
```

#### 11. Delete Evaluation

Deletes an evaluation bundle for an assignment.

```bash
python client.py eval-delete <assignment_id>
```

---

### Submission Commands

These commands handle **submitting code from running instances** and **viewing evaluation results**.

#### 12. Submit

Submits the current workspace from a running instance for automated evaluation. The API exec's into the instance pod, snapshots the `/workspace` directory, and creates an ephemeral Kubernetes Job that runs the evaluation pipeline.

```bash
python client.py submit --assignment-id <id> --instance-id <instance>
```

**Arguments:**
- `--assignment-id`: Assignment to submit for (required)
- `--instance-id`: Running instance to submit from (required)

**Note:** The user ID is inferred from the instance — no need to specify it. No files are transferred from the local machine; the code is pulled directly from the running container.

**Example:**
```bash
python client.py submit --assignment-id homework-1 --instance-id alice-a1b2c3
```

**Example Output:**
```
Submitting from instance alice-a1b2c3 for assignment homework-1...
  (Snapshotting workspace from running instance)

✅ Submission Created!
  Submission ID : sub-alice-8b163b9b
  Assignment    : homework-1
  User          : alice
  Instance      : alice-a1b2c3
  Job           : eval-sub-alice-8b163b9b
  Status        : Pending

Check results with:
  python client.py sub-status sub-alice-8b163b9b
  python client.py sub-result sub-alice-8b163b9b
```

#### 13. Submission Status

Quick status check showing whether the evaluation has completed, with the score if available.

```bash
python client.py sub-status <submission_id>
```

**Example Output:**
```
📊 Submission: sub-alice-8b163b9b
  Status : Completed
  Score  : 100.0/100 (100.0%)
```

#### 14. Submission Results

Retrieves the full evaluation report with per-stage breakdowns and individual test results.

```bash
python client.py sub-result <submission_id>
```

**Example Output:**
```
📊 Submission: sub-alice-8b163b9b
  Assignment : homework-1
  User       : alice
  Instance   : alice-a1b2c3
  Status     : Completed
  Created    : 0m ago

  ── Results ──
  Score: 100.0/100 (100.0%)

  ── Stages ──
  ✅ Compilation: 0/0 pts
  ✅ Correctness: 70.0/70 pts
     Tests: 3/3 passed
       ✓ 01_basic (0.002s)
       ✓ 02_sum (0.002s)
       ✓ 03_edge (0.002s)
  ✅ Code Style: 15/15 pts
  ✅ Memory Check: 15/15 pts
```

#### 15. Submission Logs

Fetches raw logs from the evaluation Job for debugging failed or unexpected evaluations.

```bash
python client.py sub-logs <submission_id> [--lines <num>]
```

**Arguments:**
- `submission_id`: The submission ID (required)
- `--lines`: Number of log lines to retrieve (default: 200)

#### 16. List Submissions

Lists submissions, optionally filtered by user or assignment.

```bash
python client.py sub-list [--user-id <user>] [--assignment-id <assignment>]
```

**Example Output:**
```
SUBMISSION ID                       ASSIGNMENT         USER         INSTANCE                  STATUS       SCORE        CREATED
----------------------------------------------------------------------------------------------------------------------------------
sub-alice-8b163b9b                  homework-1         alice        alice-a1b2c3              Completed    100.0/100    0m ago
sub-alice-c129feea                  homework-1         alice        alice-a1b2c3              Completed    53.33/100    15m ago
sub-bob-f4a2b1c0                    homework-1         bob          bob-d7e8f9                Completed    85.0/100     1h ago
```

---

## Storage Architecture

The system uses an **optimized single-PVC architecture** where workspace source code is baked into the Docker image.

### Shared Storage (`{user}-shared`)

- **Purpose**: Stores cross-instance persistent data
- **Mount Point**: `/shared`
- **Lifecycle**: Persists across all instances for the user
- **Size**: Configurable via `--storage` (default: 2Gi)
- **Deletion**: Manual via `delete-shared` command (only when no instances running)

### Workspace in Image

- **Purpose**: Source code and project files
- **Location**: Baked into the Docker image at `/workspace`
- **Lifecycle**: Immutable, part of the image
- **Benefits**: No extraction overhead at runtime, faster instance startup, consistent environment

### Evaluations PVC (`evaluations-pvc`)

- **Purpose**: Stores professor-uploaded evaluation bundles (test suites, scripts)
- **Mount Point**: `/data/evaluations` (on the manager pod), `/evaluation` (on eval Job pods, read-only)
- **Lifecycle**: Persistent, managed by the platform
- **Security**: Students never have access to this volume — evaluation files are only mounted into ephemeral evaluation Jobs

---

## Workflow Examples

### Professor: Set Up an Assignment

```bash
# 1. Build the devcontainer image with the right toolchain
python client.py build --workspace ./c-assignment/workspace --name c-basics

# 2. Upload the evaluation bundle (tests, pipeline, scripts)
python client.py eval-upload \
    --assignment-id homework-1 \
    --evaluation-dir ./c-assignment/evaluation \
    --image-name c-basics

# 3. Verify the evaluation is ready
python client.py eval-info homework-1

# 4. Students can now create instances and submit
```

### Student: Work and Submit

```bash
# 1. Create an instance
python client.py create --user-id alice --image-name c-basics

# Output:
# ✅ Instance Created Successfully!
#   Instance ID : alice-a1b2c3
#   URL         : https://vscode.k8s.local/instances/alice-a1b2c3?tkn=abc123...

# 2. Open the URL in browser → write code in VS Code

# 3. Submit from the running instance (code is pulled from the container)
python client.py submit --assignment-id homework-1 --instance-id alice-a1b2c3

# 4. Check results
python client.py sub-status sub-alice-d4e5f6g7
python client.py sub-result sub-alice-d4e5f6g7

# 5. Fix code in VS Code, submit again
python client.py submit --assignment-id homework-1 --instance-id alice-a1b2c3

# 6. When done, delete the instance
python client.py delete alice-a1b2c3
```

### Professor: Review Submissions

```bash
# List all submissions for an assignment
python client.py sub-list --assignment-id homework-1

# View a specific student's detailed results
python client.py sub-result sub-alice-d4e5f6g7

# Check raw evaluation logs for debugging
python client.py sub-logs sub-alice-d4e5f6g7
```

---

## Devcontainer Configuration

Your workspace must contain a `.devcontainer/` directory with at minimum:

### Required Files

1. **`.devcontainer/devcontainer.json`** — Devcontainer configuration
2. **`.devcontainer/Dockerfile`** — Base image and dependencies

### Example Structure

```
my-project/
├── .devcontainer/
│   ├── devcontainer.json
│   └── Dockerfile
├── src/
│   └── main.c
└── README.md
```

### Sample devcontainer.json (C Development)

```json
{
    "name": "C Assignment Environment",
    "build": {
        "dockerfile": "Dockerfile"
    },
    "customizations": {
        "vscode": {
            "extensions": [
                "llvm-vs-code-extensions.vscode-clangd",
                "mutantdino.resourcemonitor"
            ],
            "settings": {
                "clangd.path": "/usr/bin/clangd",
                "editor.formatOnSave": true
            }
        }
    },
    "remoteUser": "root"
}
```

### Sample Dockerfile (C Development)

```dockerfile
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get -y install --no-install-recommends \
    ca-certificates curl wget git locales openssl \
    libstdc++6 libc6 libgcc-s1 tar jq unzip file gzip \
    procps lsb-release bash gnupg2 software-properties-common \
    build-essential gcc gdb valgrind make clangd \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

RUN locale-gen en_US.UTF-8
ENV LANG=en_US.UTF-8

ENV DEBIAN_FRONTEND=dialog
SHELL ["/bin/bash", "-c"]
WORKDIR /root
```

**Note:** Use `clangd` instead of `ms-vscode.cpptools` for C/C++ IntelliSense. The cpptools extension requires downloading a language server binary at runtime, which fails in pods without internet access. `clangd` is installed as a system binary and works fully offline.

---

## Tips & Best Practices

### Image Management

1. **Use descriptive names**: `c-basics`, `python-ml`, `node-react`
2. **Version your images**: Rebuild when dependencies change
3. **Keep workspaces focused**: Smaller workspaces = faster builds
4. **Match eval to instance images**: The evaluation Job uses the same image as the student's instance

### Evaluation Design

1. **Mark compilation as `required`**: Failed compilation should abort the pipeline — no point running tests against nothing
2. **Use proportional scoring for tests**: The `test-suite` type automatically awards partial credit (7/10 tests = 70% of points)
3. **Separate concerns into stages**: Compilation, correctness, style, and advanced checks as distinct stages
4. **Test your pipeline locally**: The evaluation runner has zero dependencies and can be run standalone
5. **Use custom scripts for complex checks**: Valgrind, performance benchmarks, or any domain-specific validation

### Instance Management

1. **Delete unused instances**: They consume cluster resources
2. **Use shared storage wisely**: For data that persists across instances
3. **One instance per task**: Better resource isolation

---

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
python client.py status <instance_id>
python client.py logs <instance_id>

# Common issues:
# - Image pull errors (check registry access)
# - VS Code Server download failures (check DNS)
# - Permission issues (should run as root)
```

### Submission Fails

```bash
# "Instance pod is not running"
# → The instance may have been terminated. Create a new one.
python client.py create --user-id alice --image-name c-basics

# "No evaluation found for assignment"
# → The professor hasn't uploaded an evaluation bundle yet.
python client.py eval-list

# Evaluation Job fails
# → Check raw logs for errors
python client.py sub-logs <submission_id>

# Unexpected score
# → Check the detailed results for per-test diffs
python client.py sub-result <submission_id>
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

### VS Code Extensions Not Working

- **C/C++ IntelliSense not loading**: Use `clangd` instead of `ms-vscode.cpptools`. The cpptools extension needs internet to download its language server binary.
- **Extensions installed but inactive**: Check instance logs for download failures. Prefer extensions that don't require runtime downloads.