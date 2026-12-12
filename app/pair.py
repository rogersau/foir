"""CLI helper for generating and managing FOIR device pairing codes.

Usage:
    python -m app.pair                        # Generate a 15-min pairing code
    python -m app.pair --label "Wife iPhone"  # Pre-label the device
    python -m app.pair --list                 # List currently paired devices
    python -m app.pair --revoke 3             # Revoke paired device #3
"""

from __future__ import annotations

import argparse
import sys

from app.config import settings
from app.db import Database
from app.services.auth import generate_pair_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FOIR device pairing helper")
    parser.add_argument("--label", default="", help="Optional friendly name for the device")
    parser.add_argument("--ttl", type=int, default=None, help="Code lifetime in minutes")
    parser.add_argument("--list", action="store_true", help="List currently paired devices")
    parser.add_argument("--revoke", type=int, default=None, help="Revoke a paired device by ID")
    args = parser.parse_args(argv)

    db = Database()

    if args.revoke is not None:
        if db.revoke_paired_device(args.revoke):
            print(f"Revoked device #{args.revoke}.")
            return 0
        print(f"Device #{args.revoke} not found.", file=sys.stderr)
        return 1

    if args.list:
        devices = db.list_paired_devices()
        if not devices:
            print("No paired devices.")
            return 0
        for d in devices:
            print(f"#{d['id']}  {d['name']}  (last active: {d['last_seen_at'][:10]}, expires: {d['expires_at'][:10]})")
        return 0

    created = generate_pair_code(db, label=args.label, ttl_minutes=args.ttl)
    code = created["code"]
    ttl = created["ttl_minutes"]
    base = settings.public_url.rstrip("/")

    print(f"\n  FOIR Pairing Code:  {code}")
    print(f"  Valid for:          {ttl} minutes (single-use)")
    if base:
        print(f"  One-tap link:       {base}/pair?code={code}")
    else:
        print(f"  Pairing path:       /pair?code={code}")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
