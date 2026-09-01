"""Provision the Cloudflare Access application for agent.csleping.com.

The script is dry-run by default. It reads credentials only from apps/api/.env
and never prints the API token.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / "apps" / "api" / ".env"
API_BASE = "https://api.cloudflare.com/client/v4"
POLICY_NAME = "AI Amazon Agent - Employee allowlist"


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


class CloudflareClient:
    def __init__(self, token: str) -> None:
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    def request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> Any:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"{API_BASE}{path}", data=body, headers=self._headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Cloudflare API returned HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Cloudflare API connection failed: {exc.reason}") from exc

        if not result.get("success", False):
            raise RuntimeError(f"Cloudflare API rejected the request: {result.get('errors')}")
        return result.get("result")


def find_by(items: list[dict[str, Any]], key: str, value: str) -> dict[str, Any] | None:
    expected = value.casefold()
    return next(
        (item for item in items if str(item.get(key, "")).casefold() == expected),
        None,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply", action="store_true", help="Create missing Cloudflare resources."
    )
    args = parser.parse_args()

    env = load_env(ENV_FILE)
    token = env.get("CLOUDFLARE_API_TOKEN", "").strip()
    account_id = env.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    domain = env.get("CLOUDFLARE_ACCESS_APP_DOMAIN", "").strip().lower()
    app_name = env.get("CLOUDFLARE_ACCESS_APP_NAME", "").strip()
    emails = sorted(
        {
            email.strip().lower()
            for email in env.get("CLOUDFLARE_ACCESS_ALLOWED_EMAILS", "").split(",")
            if email.strip()
        }
    )

    missing = [
        name
        for name, value in {
            "CLOUDFLARE_API_TOKEN": token,
            "CLOUDFLARE_ACCOUNT_ID": account_id,
            "CLOUDFLARE_ACCESS_APP_DOMAIN": domain,
            "CLOUDFLARE_ACCESS_APP_NAME": app_name,
        }.items()
        if not value
    ]
    if missing:
        raise RuntimeError(f"Missing required .env settings: {', '.join(missing)}")
    if any("@" not in email or email.startswith("@") for email in emails):
        raise RuntimeError("CLOUDFLARE_ACCESS_ALLOWED_EMAILS contains an invalid address.")

    client = CloudflareClient(token)
    verify_path = (
        f"/accounts/{urllib.parse.quote(account_id)}/tokens/verify"
        if token.startswith("cfat_")
        else "/user/tokens/verify"
    )
    token_status = client.request("GET", verify_path)
    if token_status.get("status") != "active":
        raise RuntimeError(
            f"Cloudflare API token is not active: {token_status.get('status', 'unknown')}"
        )

    apps = client.request(
        "GET", f"/accounts/{urllib.parse.quote(account_id)}/access/apps?per_page=100"
    )
    app = find_by(apps, "domain", domain)
    planned = []
    if app is None:
        planned.append(f"create self-hosted Access app for {domain}")
    else:
        planned.append(f"reuse existing Access app for {domain}")

    if emails:
        planned.append(f"allow exactly {len(emails)} configured employee email address(es)")
        planned.append("create or reuse the One-time PIN identity provider")
    else:
        planned.append("leave the application default-deny with no allow policy")

    print("Plan:")
    for item in planned:
        print(f"- {item}")
    if not args.apply:
        print("Dry-run complete. Re-run with --apply after reviewing the plan.")
        return 0

    if app is None:
        app = client.request(
            "POST",
            f"/accounts/{urllib.parse.quote(account_id)}/access/apps",
            {
                "name": app_name,
                "domain": domain,
                "type": "self_hosted",
                "session_duration": "24h",
                "app_launcher_visible": True,
            },
        )
        print(f"Created Access app for {domain}.")
    else:
        print(f"Access app for {domain} already exists; no duplicate created.")

    if not emails:
        print("No allow policy created; the application remains default-deny.")
        return 0

    idps = client.request(
        "GET",
        f"/accounts/{urllib.parse.quote(account_id)}/access/identity_providers?per_page=100",
    )
    otp = find_by(idps, "type", "onetimepin")
    if otp is None:
        otp = client.request(
            "POST",
            f"/accounts/{urllib.parse.quote(account_id)}/access/identity_providers",
            {"name": "One-time PIN", "type": "onetimepin", "config": {}},
        )
        print("Created One-time PIN identity provider.")
    else:
        print("One-time PIN identity provider already exists.")

    app_id = str(app["id"])
    policies = client.request(
        "GET",
        f"/accounts/{urllib.parse.quote(account_id)}/access/apps/{urllib.parse.quote(app_id)}/policies?per_page=100",
    )
    policy = find_by(policies, "name", POLICY_NAME)
    if policy is not None:
        print("Employee allowlist policy already exists; no duplicate created.")
        return 0

    client.request(
        "POST",
        f"/accounts/{urllib.parse.quote(account_id)}/access/apps/{urllib.parse.quote(app_id)}/policies",
        {
            "name": POLICY_NAME,
            "decision": "allow",
            "precedence": 1,
            "session_duration": "24h",
            "include": [{"email": {"email": email}} for email in emails],
            "require": [{"login_method": {"id": str(otp["id"])}}],
        },
    )
    print("Created the exact-email employee allowlist policy.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
