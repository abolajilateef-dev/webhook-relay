"""Dev helper: sign a payload with HMAC-SHA256 and POST it to a local ingest endpoint."""

import argparse
import hashlib
import hmac
import sys
from pathlib import Path

import httpx


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--api-key", required=True)
    p.add_argument("--secret", required=True)
    p.add_argument("--event-id", required=True)
    p.add_argument("--event-type", default="push")
    p.add_argument("--header-name", default="X-Relay-Source")
    p.add_argument("--header-value", default="github")
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--file", help="JSON body file; stdin if omitted")
    args = p.parse_args()

    body = Path(args.file).read_bytes() if args.file else sys.stdin.buffer.read()
    sig = hmac.new(args.secret.encode(), body, hashlib.sha256).hexdigest()

    r = httpx.post(
        f"{args.url}/ingest/{args.api_key}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": f"sha256={sig}",
            "X-GitHub-Delivery": args.event_id,
            "X-GitHub-Event": args.event_type,
            args.header_name: args.header_value,
        },
        timeout=10,
    )
    print(r.status_code, r.text)


if __name__ == "__main__":
    main()
