"""Set a new secret path for the Statistician MCP server and print its URL.

Usage (with AWS credentials for the Statistician account):
  uv run scripts/rotate_mcp_secret.py

The old URL stops working within five minutes (the server caches the
secret that long), so update the claude.ai connector right after running
this. The URL is the credential: paste it only into the connector settings.
"""

import secrets
import sys

import boto3

PARAMETER = "/statistician/prod/mcp/path-secret"
API_DOMAIN = "statistician.bensoyka.com"


def main() -> None:
    secret = secrets.token_urlsafe(32)
    boto3.client("ssm", region_name="us-east-1").put_parameter(
        Name=PARAMETER, Value=secret, Type="SecureString", Overwrite=True
    )
    print("New MCP server URL (set it as the claude.ai connector URL):", file=sys.stderr)
    print(f"https://{API_DOMAIN}/mcp/{secret}")


if __name__ == "__main__":
    main()
