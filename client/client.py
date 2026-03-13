#!/usr/bin/env python3
import argparse
import requests
import urllib3
import json
import sys
import tarfile
import io
import os
from pathlib import Path

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
DEFAULT_API_URL = "https://vscode.k8s.local/api"

def compress_workspace(workspace_path):
    """Compress workspace directory into a tar.gz bytes buffer"""
    workspace_path = Path(workspace_path).resolve()
    
    if not workspace_path.exists():
        raise FileNotFoundError(f"Workspace directory not found: {workspace_path}")
    
    if not (workspace_path / ".devcontainer").exists():
        raise FileNotFoundError(f"No .devcontainer directory found in {workspace_path}")
    
    tar_buffer = io.BytesIO()
    
    with tarfile.open(fileobj=tar_buffer, mode='w:gz') as tar:
        tar.add(workspace_path, arcname='workspace')
    
    tar_buffer.seek(0)
    return tar_buffer.read()


def compress_directory(dir_path, arcname=None):
    """Compress any directory into a tar.gz bytes buffer"""
    dir_path = Path(dir_path).resolve()
    
    if not dir_path.exists():
        raise FileNotFoundError(f"Directory not found: {dir_path}")
    
    tar_buffer = io.BytesIO()
    arcname = arcname or dir_path.name
    
    with tarfile.open(fileobj=tar_buffer, mode='w:gz') as tar:
        tar.add(dir_path, arcname=arcname)
    
    tar_buffer.seek(0)
    return tar_buffer.read()


def main():
    parser = argparse.ArgumentParser(description="VS Code Server CLI Manager")
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help="URL of the Manager API")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # ── Instance Commands ───────────────────────────────────────────

    build = subparsers.add_parser("build", help="Prepare a devcontainer environment")
    build.add_argument("--workspace", required=True, help="Path to workspace directory with .devcontainer")
    build.add_argument("--name", help="Optional name for the built image (defaults to workspace directory name)")

    create = subparsers.add_parser("create", help="Launch a new instance")
    create.add_argument("--user-id", required=True, help="Unique identifier for the user")
    create.add_argument("--image-name", required=True, help="Name of the built image to use")
    create.add_argument("--storage", default="2Gi", help="Size of the shared storage (default: 2Gi)")

    lst = subparsers.add_parser("list", help="List running instances")
    lst.add_argument("--user-id", help="Filter by user ID")

    status = subparsers.add_parser("status", help="Get details of a specific instance")
    status.add_argument("instance_id", help="The ID of the instance")

    delete = subparsers.add_parser("delete", help="Delete an instance and its isolated data")
    delete.add_argument("instance_id", help="The ID of the instance")

    del_ws = subparsers.add_parser("delete-shared", help="Delete the shared storage (ONLY if no instances are running)")
    del_ws.add_argument("--user-id", required=True, help="The User ID owning the shared storage")

    logs = subparsers.add_parser("logs", help="Get logs from the instance pod")
    logs.add_argument("instance_id", help="The ID of the instance")
    logs.add_argument("--lines", type=int, default=50, help="Number of lines to retrieve")

    # ── Evaluation Commands ─────────────────────────────────────────

    eval_upload = subparsers.add_parser("eval-upload", help="Upload evaluation bundle for an assignment")
    eval_upload.add_argument("--assignment-id", required=True, help="Unique assignment identifier")
    eval_upload.add_argument("--evaluation-dir", required=True, help="Path to evaluation directory (must contain pipeline.json)")
    eval_upload.add_argument("--image-name", required=True, help="Devcontainer image to use for evaluation")

    eval_info = subparsers.add_parser("eval-info", help="Get evaluation info for an assignment")
    eval_info.add_argument("assignment_id", help="The assignment ID")

    subparsers.add_parser("eval-list", help="List all evaluation bundles")

    eval_del = subparsers.add_parser("eval-delete", help="Delete an evaluation bundle")
    eval_del.add_argument("assignment_id", help="The assignment ID")

    # ── Submission Commands ─────────────────────────────────────────

    submit = subparsers.add_parser("submit", help="Submit code from a running instance for evaluation")
    submit.add_argument("--assignment-id", required=True, help="Assignment to submit for")
    submit.add_argument("--instance-id", required=True, help="Running instance to submit from")

    sub_status = subparsers.add_parser("sub-status", help="Check submission status")
    sub_status.add_argument("submission_id", help="The submission ID")

    sub_result = subparsers.add_parser("sub-result", help="Get detailed submission results")
    sub_result.add_argument("submission_id", help="The submission ID")

    sub_logs = subparsers.add_parser("sub-logs", help="Get raw logs from evaluation job")
    sub_logs.add_argument("submission_id", help="The submission ID")
    sub_logs.add_argument("--lines", type=int, default=200, help="Number of log lines")

    sub_list = subparsers.add_parser("sub-list", help="List submissions")
    sub_list.add_argument("--user-id", help="Filter by user ID")
    sub_list.add_argument("--assignment-id", help="Filter by assignment ID")

    args = parser.parse_args()

    try:
        # ── Instance Commands ───────────────────────────────────────

        if args.command == "build":
            workspace_path = Path(args.workspace).resolve()
            image_name = args.name or workspace_path.name
            
            print(f"Compressing workspace: {workspace_path}")
            workspace_tar = compress_workspace(workspace_path)
            print(f"Workspace compressed: {len(workspace_tar)} bytes")
            
            print(f"Requesting build for image: {image_name}")
            
            files = {
                'workspace': ('workspace.tar.gz', workspace_tar, 'application/gzip')
            }
            data = {
                'image_name': image_name
            }
            
            res = requests.post(
                f"{args.api_url}/images/build",
                files=files,
                data=data,
                verify=False
            )
            print_response(res)

        elif args.command == "create":
            print(f"Creating instance for {args.user_id}...")
            
            data = {
                'user_id': args.user_id,
                'image_name': args.image_name,
                'storage_size': args.storage
            }
            
            res = requests.post(
                f"{args.api_url}/instances",
                data=data,
                verify=False
            )
            
            if res.status_code == 200:
                data = res.json()
                print("\n✅ Instance Created Successfully!")
                print(f"  Instance ID : {data['instance_id']}")
                print(f"  URL         : {data['url']}")
                print(f"  Token       : {data['access_token']}")
            else:
                print_response(res)

        elif args.command == "list":
            params = {"user_id": args.user_id} if args.user_id else {}
            res = requests.get(f"{args.api_url}/instances", params=params, verify=False)
            if res.status_code == 200:
                items = res.json()
                if not items:
                    print("No instances found.")
                else:
                    print(f"{'INSTANCE ID':<30} {'USER':<15} {'STATUS':<20} {'CREATED'}")
                    print("-" * 80)
                    for i in items:
                        print(f"{i['instance_id']:<30} {i['user_id']:<15} {i['status']:<20} {i['created_at']}")
            else:
                print_response(res)

        elif args.command == "status":
            res = requests.get(f"{args.api_url}/instances/{args.instance_id}", verify=False)
            if res.status_code == 200:
                data = res.json()
                print(f"\n🔍 Status for {data['instance_id']}")
                print(f"  User       : {data['user_id']}")
                print(f"  App Status : {data['status']}")
                print(f"  Pod Phase  : {data['pod_status']}")
                print(f"  Created    : {data['created_at']}")
                print(f"  URL        : {data['url']}")
                print(f"  Token      : {data['access_token']}")
            else:
                print_response(res)

        elif args.command == "delete":
            url = f"{args.api_url}/instances/{args.instance_id}"
            print(f"Deleting instance {args.instance_id} and its isolated data...")
            res = requests.delete(url, verify=False)
            print_response(res)

        elif args.command == "delete-shared":
            url = f"{args.api_url}/shared/{args.user_id}"
            print(f"Attempting to delete shared storage for {args.user_id}...")
            res = requests.delete(url, verify=False)
            if res.status_code == 409:
                print(f"❌ Error: {res.json().get('detail')}")
            else:
                print_response(res)

        elif args.command == "logs":
            res = requests.get(f"{args.api_url}/instances/{args.instance_id}/logs", 
                             params={"lines": args.lines}, verify=False)
            if res.status_code == 200:
                print(res.json()['logs'])
            else:
                print_response(res)

        # ── Evaluation Commands ─────────────────────────────────────

        elif args.command == "eval-upload":
            eval_dir = Path(args.evaluation_dir).resolve()
            
            if not (eval_dir / "pipeline.json").exists():
                print(f"❌ Error: pipeline.json not found in {eval_dir}")
                sys.exit(1)
            
            print(f"Compressing evaluation bundle: {eval_dir}")
            bundle_tar = compress_directory(eval_dir, arcname="evaluation")
            print(f"Bundle compressed: {len(bundle_tar)} bytes")
            
            print(f"Uploading evaluation for assignment: {args.assignment_id}")
            
            files = {
                'bundle': ('evaluation.tar.gz', bundle_tar, 'application/gzip')
            }
            data = {
                'image_name': args.image_name
            }
            
            res = requests.post(
                f"{args.api_url}/evaluations/{args.assignment_id}",
                files=files,
                data=data,
                verify=False
            )
            
            if res.status_code == 200:
                data = res.json()
                print(f"\n✅ Evaluation Bundle Uploaded!")
                print(f"  Assignment  : {data['assignment_id']}")
                print(f"  Image       : {data['image_name']}")
                print(f"  Stages      : {data['stages']}")
                print(f"  Total Points: {data['total_points']}")
            else:
                print_response(res)

        elif args.command == "eval-info":
            res = requests.get(f"{args.api_url}/evaluations/{args.assignment_id}", verify=False)
            if res.status_code == 200:
                data = res.json()
                print(f"\n📋 Evaluation: {data['assignment_id']}")
                print(f"  Image     : {data['image_name']}")
                print(f"  Created   : {data['created_at']}")
                print(f"  Points    : {data['pipeline_summary']['total_points']}")
                print(f"  Stages:")
                for s in data['pipeline_summary']['stages']:
                    print(f"    - {s['name']} ({s['type']}) — {s['points']} pts")
            else:
                print_response(res)

        elif args.command == "eval-list":
            res = requests.get(f"{args.api_url}/evaluations", verify=False)
            if res.status_code == 200:
                items = res.json()
                if not items:
                    print("No evaluation bundles found.")
                else:
                    print(f"{'ASSIGNMENT':<25} {'IMAGE':<20} {'POINTS':<10} {'STAGES':<10} {'CREATED'}")
                    print("-" * 80)
                    for e in items:
                        print(f"{e['assignment_id']:<25} {e['image_name']:<20} {e['total_points']:<10} {e['stage_count']:<10} {e['created_at']}")
            else:
                print_response(res)

        elif args.command == "eval-delete":
            res = requests.delete(f"{args.api_url}/evaluations/{args.assignment_id}", verify=False)
            print_response(res)

        # ── Submission Commands ─────────────────────────────────────

        elif args.command == "submit":
            print(f"Submitting from instance {args.instance_id} for assignment {args.assignment_id}...")
            print(f"  (Snapshotting workspace from running instance)")
            
            data = {
                'assignment_id': args.assignment_id,
                'instance_id': args.instance_id,
            }
            
            res = requests.post(
                f"{args.api_url}/submissions",
                data=data,
                verify=False
            )
            
            if res.status_code == 200:
                data = res.json()
                print(f"\n✅ Submission Created!")
                print(f"  Submission ID : {data['submission_id']}")
                print(f"  Assignment    : {data['assignment_id']}")
                print(f"  User          : {data['user_id']}")
                print(f"  Instance      : {data['instance_id']}")
                print(f"  Job           : {data['job_name']}")
                print(f"  Status        : {data['status']}")
                print(f"\nCheck results with:")
                print(f"  python client.py sub-status {data['submission_id']}")
                print(f"  python client.py sub-result {data['submission_id']}")
            else:
                print_response(res)

        elif args.command == "sub-status":
            res = requests.get(
                f"{args.api_url}/submissions/{args.submission_id}/status",
                verify=False
            )
            if res.status_code == 200:
                data = res.json()
                print(f"\n📊 Submission: {data['submission_id']}")
                print(f"  Status : {data['status']}")
                if 'earned_points' in data:
                    print(f"  Score  : {data['earned_points']}/{data['total_points']} ({data['percentage']}%)")
            else:
                print_response(res)

        elif args.command == "sub-result":
            res = requests.get(
                f"{args.api_url}/submissions/{args.submission_id}",
                verify=False
            )
            if res.status_code == 200:
                data = res.json()
                print(f"\n📊 Submission: {data['submission_id']}")
                print(f"  Assignment : {data['assignment_id']}")
                print(f"  User       : {data['user_id']}")
                print(f"  Instance   : {data['instance_id']}")
                print(f"  Status     : {data['status']}")
                print(f"  Created    : {data['created_at']}")
                
                report = data.get('report')
                if report:
                    print(f"\n  ── Results ──")
                    print(f"  Score: {report['earned_points']}/{report['total_points']} ({report['percentage']}%)")
                    if report.get('aborted'):
                        print(f"  ⚠ Pipeline was aborted (required stage failed)")
                    
                    print(f"\n  ── Stages ──")
                    for stage in report.get('stages', []):
                        icon = "✅" if stage['result'].get('passed') else "⏭️" if stage.get('skipped') else "❌"
                        print(f"  {icon} {stage['name']}: {stage['points_earned']}/{stage['points_possible']} pts")
                        
                        result = stage.get('result', {})
                        if stage['type'] == 'test-suite' and 'tests_passed' in result:
                            print(f"     Tests: {result['tests_passed']}/{result['tests_total']} passed")
                            for tr in result.get('test_results', []):
                                t_icon = "✓" if tr['passed'] else "✗"
                                msg = f" ({tr.get('execution_time', '?')}s)" if tr['passed'] else f" — {tr.get('error', tr.get('diff', ''))[:80]}"
                                print(f"       {t_icon} {tr['test']}{msg}")
                        elif not result.get('passed') and result.get('error'):
                            print(f"     Error: {result['error'][:200]}")
                        elif not result.get('passed') and result.get('stderr'):
                            print(f"     Stderr: {result['stderr'][:200]}")
                else:
                    if data['status'] in ('Pending', 'Running'):
                        print(f"\n  Evaluation still in progress...")
                    else:
                        print(f"\n  No report available (job may have failed)")
            else:
                print_response(res)

        elif args.command == "sub-logs":
            res = requests.get(
                f"{args.api_url}/submissions/{args.submission_id}/logs",
                params={"lines": args.lines},
                verify=False
            )
            if res.status_code == 200:
                print(res.json()['logs'])
            else:
                print_response(res)

        elif args.command == "sub-list":
            params = {}
            if args.user_id:
                params["user_id"] = args.user_id
            if args.assignment_id:
                params["assignment_id"] = args.assignment_id
            
            res = requests.get(f"{args.api_url}/submissions", params=params, verify=False)
            if res.status_code == 200:
                items = res.json()
                if not items:
                    print("No submissions found.")
                else:
                    print(f"{'SUBMISSION ID':<35} {'ASSIGNMENT':<18} {'USER':<12} {'INSTANCE':<25} {'STATUS':<12} {'SCORE':<12} {'CREATED'}")
                    print("-" * 130)
                    for s in items:
                        score = s.get('score') or '-'
                        print(f"{s['submission_id']:<35} {s['assignment_id']:<18} {s['user_id']:<12} {s['instance_id']:<25} {s['status']:<12} {score:<12} {s['created_at']}")
            else:
                print_response(res)

    except FileNotFoundError as e:
        print(f"❌ Error: {e}")
        sys.exit(1)
    except requests.exceptions.ConnectionError:
        print(f"❌ Error: Could not connect to API at {args.api_url}")
        sys.exit(1)
    except Exception as e:
        print(f"❌ Error: {e}")
        sys.exit(1)

def print_response(res):
    try:
        print(json.dumps(res.json(), indent=2))
    except:
        print(f"Error {res.status_code}: {res.text}")

if __name__ == "__main__":
    main()
