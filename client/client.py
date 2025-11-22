#!/usr/bin/env python3
import argparse
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
DEFAULT_API_URL = "https://vscode.k8s.local/api"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-url", default=DEFAULT_API_URL)
    subparsers = parser.add_subparsers(dest="command")

    # Build Command
    build = subparsers.add_parser("build", help="Prepare a base image")
    build.add_argument("--base-image", required=True, help="e.g. python:3.11")

    # Create Command
    create = subparsers.add_parser("create", help="Launch instance")
    create.add_argument("--user-id", required=True)
    create.add_argument("--base-image", required=True)

    args = parser.parse_args()

    if args.command == "build":
        res = requests.post(f"{args.api_url}/images/build", 
                          json={"base_image": args.base_image}, verify=False)
        print(res.json())

    elif args.command == "create":
        res = requests.post(f"{args.api_url}/instances", 
                          json={"user_id": args.user_id, "base_image": args.base_image}, verify=False)
        print(res.json())

if __name__ == "__main__":
    main()
