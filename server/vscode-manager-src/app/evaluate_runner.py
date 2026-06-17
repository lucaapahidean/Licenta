#!/usr/bin/env python3
"""
Evaluation Runner — executes inside an ephemeral K8s Job.

Zero external dependencies (Python 3.8+ stdlib only).
Reads a pipeline.json, executes stages sequentially against the student's
code in /workspace, and emits a JSON report to stdout between delimiters
so the manager API can parse it from pod logs.

Usage:
    SANDBOX_USER=student REPORT_PATH=/reports/report.json \
    python3 evaluate_runner.py \
        --pipeline /eval-private/pipeline.json \
        --workspace /workspace \
        --evaluation /eval-private
"""

import argparse
import difflib
import json
import os
import shlex
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

# ── Sandboxing ───────────────────────────────────────────────────────────
# When SANDBOX_USER is set in the environment, build/lint/test-suite
# commands are wrapped with `runuser -u <user>` so the student-controlled
# code they execute runs as an unprivileged user that cannot read the
# root-owned /eval-private directory containing hidden tests.
SANDBOX_USER = os.environ.get("SANDBOX_USER") or None


def _sandbox_wrap(cmd: str) -> str:
    if not SANDBOX_USER:
        return cmd
    return f"runuser -u {SANDBOX_USER} -- bash -c {shlex.quote(cmd)}"

# ── Delimiters for extracting the JSON report from pod logs ──────────────
RESULT_DELIM_START = "===EVALUATION_RESULT_START==="
RESULT_DELIM_END = "===EVALUATION_RESULT_END==="

# Maximum characters captured per stream to avoid memory issues
MAX_CAPTURE = 4000


# ── Helpers ──────────────────────────────────────────────────────────────

def truncate(text: str, limit: int = MAX_CAPTURE) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + f"\n... ({len(text) - limit} chars truncated) ...\n" + text[-half:]


def run_command(cmd, timeout=30, cwd=None, stdin_data=None, env=None):
    """
    Run a shell command with timeout.
    Returns (exit_code, stdout, stderr, elapsed_seconds).
    exit_code is -1 on timeout, -2 on other errors.
    """
    merged_env = {**os.environ, **(env or {})}
    cwd = cwd or os.getcwd()
    start = time.monotonic()

    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            input=stdin_data,
            env=merged_env,
        )
        elapsed = time.monotonic() - start
        return (
            proc.returncode,
            truncate(proc.stdout),
            truncate(proc.stderr),
            round(elapsed, 3),
        )
    except subprocess.TimeoutExpired:
        elapsed = time.monotonic() - start
        return -1, "", f"Timeout: command exceeded {timeout}s", round(elapsed, 3)
    except Exception as exc:
        elapsed = time.monotonic() - start
        return -2, "", f"Execution error: {exc}", round(elapsed, 3)


def compare_output(actual: str, expected: str, mode: str = "exact_trimmed") -> bool:
    """Compare student output against expected output."""
    if mode == "exact":
        return actual == expected
    if mode == "exact_trimmed":
        return actual.rstrip("\n") == expected.rstrip("\n")
    if mode == "token":
        # Compare whitespace-insensitively (split on any whitespace)
        return actual.split() == expected.split()
    if mode == "numeric":
        try:
            a_nums = [float(x) for x in actual.split()]
            e_nums = [float(x) for x in expected.split()]
            return len(a_nums) == len(e_nums) and all(
                abs(a - e) < 1e-6 for a, e in zip(a_nums, e_nums)
            )
        except ValueError:
            return actual.rstrip("\n") == expected.rstrip("\n")
    # Default fallback
    return actual.rstrip("\n") == expected.rstrip("\n")


def unified_diff_snippet(expected: str, actual: str, max_lines: int = 20) -> str:
    exp_lines = expected.splitlines(keepends=True)
    act_lines = actual.splitlines(keepends=True)
    diff = list(
        difflib.unified_diff(
            exp_lines, act_lines, fromfile="expected", tofile="actual", lineterm=""
        )
    )
    return "\n".join(diff[:max_lines])


# ── Stage Handlers ──────────────────────────────────────────────────────

class StageRunner:
    """Executes individual pipeline stages."""

    def __init__(self, workspace: Path, evaluation: Path):
        self.workspace = workspace
        self.evaluation = evaluation

    # ── build ────────────────────────────────────────────────────────

    def run_build(self, stage: dict) -> dict:
        code, stdout, stderr, elapsed = run_command(
            _sandbox_wrap(stage["command"]),
            timeout=stage.get("timeout", 60),
            cwd=str(self.workspace),
        )
        return {
            "passed": code == 0,
            "exit_code": code,
            "stdout": stdout,
            "stderr": stderr,
            "execution_time": elapsed,
        }

    # ── test-suite ───────────────────────────────────────────────────

    def run_test_suite(self, stage: dict) -> dict:
        test_dir = Path(stage["test_dir"])
        if not test_dir.is_absolute():
            test_dir = self.evaluation / test_dir

        run_cmd = _sandbox_wrap(stage["run"])
        comparator = stage.get("comparator", "exact_trimmed")
        per_test_timeout = stage.get("timeout_per_test", 10)

        test_inputs = sorted(test_dir.glob("*.in"))
        if not test_inputs:
            return {
                "passed": False,
                "tests_passed": 0,
                "tests_total": 0,
                "error": f"No .in files found in {test_dir}",
                "test_results": [],
            }

        test_results = []
        passed_count = 0
        total_time = 0.0

        for in_file in test_inputs:
            test_name = in_file.stem
            expected_file = in_file.with_suffix(".expected")

            if not expected_file.exists():
                test_results.append({
                    "test": test_name,
                    "passed": False,
                    "error": f"Missing expected output file: {expected_file.name}",
                })
                continue

            input_data = in_file.read_text()
            expected_data = expected_file.read_text()

            code, stdout, stderr, elapsed = run_command(
                run_cmd,
                timeout=per_test_timeout,
                cwd=str(self.workspace),
                stdin_data=input_data,
            )
            total_time += elapsed

            if code == -1:
                test_results.append({
                    "test": test_name,
                    "passed": False,
                    "error": "Time limit exceeded",
                    "execution_time": elapsed,
                })
                continue

            if code != 0:
                test_results.append({
                    "test": test_name,
                    "passed": False,
                    "exit_code": code,
                    "error": stderr[:500] if stderr else "Non-zero exit code",
                    "execution_time": elapsed,
                })
                continue

            if compare_output(stdout, expected_data, comparator):
                passed_count += 1
                test_results.append({
                    "test": test_name,
                    "passed": True,
                    "execution_time": elapsed,
                })
            else:
                diff = unified_diff_snippet(expected_data, stdout)
                test_results.append({
                    "test": test_name,
                    "passed": False,
                    "expected_preview": expected_data[:300],
                    "actual_preview": stdout[:300],
                    "diff": diff,
                    "execution_time": elapsed,
                })

        total = len(test_inputs)
        return {
            "passed": passed_count == total and total > 0,
            "tests_passed": passed_count,
            "tests_total": total,
            "test_results": test_results,
            "execution_time": round(total_time, 3),
        }

    # ── lint ─────────────────────────────────────────────────────────

    def run_lint(self, stage: dict) -> dict:
        code, stdout, stderr, elapsed = run_command(
            _sandbox_wrap(stage["command"]),
            timeout=stage.get("timeout", 60),
            cwd=str(self.workspace),
        )
        combined = (stdout.strip() + "\n" + stderr.strip()).strip()
        return {
            "passed": code == 0,
            "exit_code": code,
            "output": truncate(combined, 3000),
            "execution_time": elapsed,
        }

    # ── custom ───────────────────────────────────────────────────────

    def run_custom(self, stage: dict) -> dict:
        script_path = Path(stage["script"])
        if not script_path.is_absolute():
            script_path = self.evaluation / script_path

        if not script_path.exists():
            return {"passed": False, "error": f"Script not found: {script_path}"}

        env_extra = {
            "WORKSPACE": str(self.workspace),
            "EVALUATION": str(self.evaluation),
        }

        # Run via bash — the evaluation mount is read-only so we can't chmod
        code, stdout, stderr, elapsed = run_command(
            f"bash {script_path}",
            timeout=stage.get("timeout", 120),
            cwd=str(self.workspace),
            env=env_extra,
        )

        # If the script outputs valid JSON, merge it into the result
        structured = {}
        try:
            structured = json.loads(stdout)
        except (json.JSONDecodeError, ValueError):
            structured = {"output": truncate((stdout + "\n" + stderr).strip())}

        return {
            "passed": code == 0,
            "exit_code": code,
            "execution_time": elapsed,
            **structured,
        }

    # ── dispatcher ───────────────────────────────────────────────────

    HANDLERS = {
        "build": run_build,
        "test-suite": run_test_suite,
        "lint": run_lint,
        "custom": run_custom,
    }

    def run_stage(self, stage: dict) -> dict:
        stage_type = stage.get("type", "")
        handler = self.HANDLERS.get(stage_type)
        if handler is None:
            return {"passed": False, "error": f"Unknown stage type: {stage_type}"}
        try:
            return handler(self, stage)
        except Exception as exc:
            return {
                "passed": False,
                "error": f"Internal runner error: {exc}",
                "traceback": traceback.format_exc(),
            }


# ── Pipeline Execution ──────────────────────────────────────────────────

def execute_pipeline(pipeline: dict, workspace: Path, evaluation: Path) -> dict:
    runner = StageRunner(workspace, evaluation)

    total_points = pipeline.get("total_points", 100)
    stages = pipeline.get("stages", [])
    results = []
    earned = 0.0
    aborted = False

    for stage_def in stages:
        name = stage_def.get("name", "unnamed")
        points = stage_def.get("points", 0)
        required = stage_def.get("required", False)

        if aborted:
            results.append({
                "name": name,
                "type": stage_def.get("type"),
                "points_possible": points,
                "points_earned": 0,
                "skipped": True,
                "result": {"passed": False, "error": "Skipped — prior required stage failed"},
            })
            continue

        print(f"\n{'=' * 60}", flush=True)
        print(f"  Stage: {name}  ({stage_def.get('type')})", flush=True)
        print(f"{'=' * 60}", flush=True)

        result = runner.run_stage(stage_def)

        # Proportional scoring for test suites
        if stage_def.get("type") == "test-suite" and "tests_total" in result:
            total_tests = max(result["tests_total"], 1)
            ratio = result["tests_passed"] / total_tests
            stage_points = round(points * ratio, 2)
        else:
            stage_points = points if result["passed"] else 0

        earned += stage_points

        results.append({
            "name": name,
            "type": stage_def.get("type"),
            "points_possible": points,
            "points_earned": stage_points,
            "skipped": False,
            "result": result,
        })

        status = "PASS" if result["passed"] else "FAIL"
        print(f"  => {status}  ({stage_points}/{points} pts)", flush=True)

        if required and not result["passed"]:
            print("\n  !! Required stage failed — aborting pipeline", flush=True)
            aborted = True

    report = {
        "total_points": total_points,
        "earned_points": round(earned, 2),
        "percentage": round((earned / max(total_points, 1)) * 100, 2),
        "stages": results,
        "aborted": aborted,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return report


# ── Main ────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Evaluation Runner")
    parser.add_argument("--pipeline", required=True, help="Path to pipeline.json")
    parser.add_argument("--workspace", required=True, help="Path to student workspace")
    parser.add_argument("--evaluation", required=True, help="Path to evaluation bundle")
    args = parser.parse_args()

    pipeline_path = Path(args.pipeline)
    workspace_path = Path(args.workspace)
    evaluation_path = Path(args.evaluation)

    if not pipeline_path.exists():
        print(f"ERROR: Pipeline file not found: {pipeline_path}", file=sys.stderr)
        sys.exit(1)
    if not workspace_path.is_dir():
        print(f"ERROR: Workspace directory not found: {workspace_path}", file=sys.stderr)
        sys.exit(1)

    with open(pipeline_path) as f:
        pipeline = json.load(f)

    print(f"Evaluation Runner v1.0")
    print(f"Pipeline : {pipeline_path}")
    print(f"Workspace: {workspace_path}")
    print(f"Stages   : {len(pipeline.get('stages', []))}")
    print(f"Max Score: {pipeline.get('total_points', 100)}")

    report = execute_pipeline(pipeline, workspace_path, evaluation_path)

    print(f"\n{'=' * 60}")
    print(f"  FINAL SCORE: {report['earned_points']} / {report['total_points']}  ({report['percentage']}%)")
    print(f"{'=' * 60}")

    # Persist report to a mounted file so the manager doesn't have to
    # scrape pod logs (which truncate large stdout). The log delimiters
    # are still emitted below as a fallback.
    report_path = os.environ.get("REPORT_PATH")
    if report_path:
        try:
            Path(report_path).parent.mkdir(parents=True, exist_ok=True)
            with open(report_path, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2, ensure_ascii=False)
            print(f"Report written to {report_path}")
        except OSError as exc:
            print(f"WARNING: Failed to write report file: {exc}", file=sys.stderr)

    # Emit structured report between delimiters for the API to parse
    print(f"\n{RESULT_DELIM_START}")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(RESULT_DELIM_END)

    sys.exit(0)


if __name__ == "__main__":
    main()
