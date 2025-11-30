#!/usr/bin/env python3
import argparse
import requests
import urllib3
import json
import sys

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
DEFAULT_API_URL = "https://vscode.k8s.local/api"

def main():
    parser = argparse.ArgumentParser(description="VS Code Server CLI Manager")
    parser.add_argument("--api-url", default=DEFAULT_API_URL, help="URL of the Manager API")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # --- Build Command ---
    build = subparsers.add_parser("build", help="Prepare a base image")
    build.add_argument("--base-image", required=True, help="e.g. python:3.11")

    # --- Create Command ---
    create = subparsers.add_parser("create", help="Launch a new instance")
    create.add_argument("--user-id", required=True, help="Unique identifier for the user")
    create.add_argument("--base-image", required=True, help="Base image to use (must be built first)")
    create.add_argument("--storage", default="2Gi", help="Size of the shared storage (default: 2Gi)")
    create.add_argument("--instance-storage", default="1Gi", help="Size of the instance-specific storage (default: 1Gi)")

    # --- List Command ---
    lst = subparsers.add_parser("list", help="List running instances")
    lst.add_argument("--user-id", help="Filter by user ID")

    # --- Status/Get Command ---
    status = subparsers.add_parser("status", help="Get details of a specific instance")
    status.add_argument("instance_id", help="The ID of the instance")

    # --- Delete Instance Command ---
    delete = subparsers.add_parser("delete", help="Delete an instance and its isolated data")
    delete.add_argument("instance_id", help="The ID of the instance")

    # --- Delete Shared Storage Command ---
    del_ws = subparsers.add_parser("delete-shared", help="Delete the shared storage (ONLY if no instances are running)")
    del_ws.add_argument("--user-id", required=True, help="The User ID owning the shared storage")

    # --- Logs Command ---
    logs = subparsers.add_parser("logs", help="Get logs from the instance pod")
    logs.add_argument("instance_id", help="The ID of the instance")
    logs.add_argument("--lines", type=int, default=50, help="Number of lines to retrieve")

    args = parser.parse_args()

    try:
        if args.command == "build":
            print(f"Requesting build for {args.base_image}...")
            res = requests.post(f"{args.api_url}/images/build", 
                              json={"base_image": args.base_image}, verify=False)
            print_response(res)

        elif args.command == "create":
            print(f"Creating instance for {args.user_id}...")
            res = requests.post(f"{args.api_url}/instances", 
                              json={
                                  "user_id": args.user_id, 
                                  "base_image": args.base_image, 
                                  "storage_size": args.storage,
                                  "instance_storage_size": args.instance_storage
                              }, 
                              verify=False)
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