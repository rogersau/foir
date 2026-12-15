"""CLI helper for generating and managing FOIR device pairing codes.

Usage:
    python -m app.pair                        # Generate a 15-min pairing code
    python -m app.pair --label "Wife iPhone"  # Pre-label the device
    python -m app.pair --user sarah           # Pair a code for reader "sarah"
    python -m app.pair --users                # List readers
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
    parser.add_argument("--user", default="", help="Reader ID or slug for the pairing code")
    parser.add_argument("--users", action="store_true", help="List all reader profiles")
    parser.add_argument("--list", action="store_true", help="List currently paired devices")
    parser.add_argument("--revoke", type=int, default=None, help="Revoke a paired device by ID")
    args = parser.parse_args(argv)

    db = Database()

    if args.users:
        users = db.list_users()
        if not users:
            print("No readers configured.")
            return 0
        for user in users:
            flags: list[str] = []
            if user["is_primary"]:
                flags.append("primary")
            if user["change_requests_require_approval"]:
                flags.append("approval-required")
            suffix = f"  ({', '.join(flags)})" if flags else ""
            print(
                f"#{user['id']}  {user['slug']}  {user['display_name']}{suffix}"
            )
        return 0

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

    target_user = None
    raw_user = (args.user or "").strip()
    if raw_user:
        if raw_user.isdigit():
            target_user = db.get_user(int(raw_user))
        if target_user is None:
            target_user = db.get_user_by_slug(raw_user)
        if target_user is None:
            print(f"Reader not found: {raw_user}", file=sys.stderr)
            return 1
    else:
        target_user = db.ensure_primary_user()
    target_label = target_user["display_name"] if target_user else ""
    target_slug = target_user["slug"] if target_user else ""
    target_id = int(target_user["id"]) if target_user else 1

    created = generate_pair_code(
        db,
        label=args.label,
        ttl_minutes=args.ttl,
        user_id=target_id,
    )
    code = created["code"]
    ttl = created["ttl_minutes"]
    base = settings.public_url.rstrip("/")

    print(f"\n  FOIR Pairing Code:  {code}")
    if target_label:
        print(f"  Reader:             {target_label} ({target_slug})")
    print(f"  Valid for:          {ttl} minutes (single-use)")
    if base:
        print(f"  One-tap link:       {base}/pair?code={code}")
    else:
        print(f"  Pairing path:       /pair?code={code}")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
