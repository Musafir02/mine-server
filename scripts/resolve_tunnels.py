#!/usr/bin/env python3
"""Resolve the playit Java and Bedrock tunnels into public join addresses.

The playit agent exposes every tunnel attached to the agent secret. The server
needs two of them:

- a Java tunnel whose local port is 25565 (TCP)
- a Bedrock tunnel whose local port is 19132 (UDP)

Tunnels are matched by name when `PLAYIT_JAVA_TUNNEL` / `PLAYIT_BEDROCK_TUNNEL`
are set, then by local port, then by tunnel type. The resolved addresses are
written to `$GITHUB_ENV` as `JAVA_ADDRESS` and `BEDROCK_ADDRESS`.
"""

from __future__ import annotations

import json
import os
from typing import NoReturn
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API_URL = "https://api.playit.gg/v1/tunnels/list"
JAVA_PORT = 25565
BEDROCK_PORT = 19132


def fail(message: str) -> NoReturn:
    print(f"::error::{message}")
    raise SystemExit(1)


def list_tunnels(secret: str) -> list[dict]:
    request = Request(
        API_URL,
        data=b"{}",
        method="POST",
        headers={
            "Authorization": f"Agent-Key {secret}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "mine-server-tunnel-resolver",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except HTTPError as exc:
        fail(f"playit API returned HTTP {exc.code}: {exc.read()[:300]!r}")
    except URLError as exc:
        fail(f"could not reach the playit API: {exc.reason}")
    except ValueError:
        fail("playit API returned invalid JSON")

    if payload.get("status") != "success":
        fail(f"playit API error: {json.dumps(payload)[:500]}")

    tunnels = (payload.get("data") or {}).get("tunnels")
    if not isinstance(tunnels, list):
        fail("playit API response has no data.tunnels list")
    return tunnels


def local_port(tunnel: dict) -> int | None:
    fields = (
        ((tunnel.get("origin") or {}).get("details") or {})
        .get("config_data", {})
        .get("fields")
    )
    if not isinstance(fields, list):
        return None
    for field in fields:
        if field.get("name") != "local_port":
            continue
        try:
            return int(field.get("value"))
        except (TypeError, ValueError):
            return None
    return None


def connect_address(tunnel: dict) -> str:
    addresses = tunnel.get("connect_addresses")
    if not isinstance(addresses, list):
        return ""
    preferred = next(
        (entry for entry in addresses if entry.get("type") == "auto"), None
    )
    for entry in (preferred, *addresses):
        if not entry:
            continue
        value = entry.get("value") or {}
        address = str(value.get("address") or "").strip()
        if address:
            return address
    return ""


def normalize(address: str, default_port: int) -> str:
    if not address:
        return ""
    host, separator, port = address.rpartition(":")
    if separator and port.isdigit():
        return f"{host}:{port}"
    return f"{address}:{default_port}"


def describe(tunnels: list[dict]) -> str:
    lines = []
    for tunnel in tunnels:
        lines.append(
            "  - name={!r} type={!r} local_port={!r}".format(
                tunnel.get("name"),
                tunnel.get("tunnel_type"),
                local_port(tunnel),
            )
        )
    return "\n".join(lines) or "  (none)"


def pick(
    tunnels: list[dict],
    *,
    label: str,
    configured_name: str,
    port: int,
    type_words: tuple[str, ...],
    exclude_words: tuple[str, ...] = (),
) -> dict:
    ignored: list[dict] = []
    if exclude_words:
        kept = []
        for tunnel in tunnels:
            tunnel_type = str(tunnel.get("tunnel_type") or "").lower()
            if any(word in tunnel_type for word in exclude_words):
                ignored.append(tunnel)
            else:
                kept.append(tunnel)
        tunnels = kept

    if configured_name:
        named = [
            tunnel
            for tunnel in tunnels
            if str(tunnel.get("name") or "") == configured_name
        ]
        if len(named) == 1:
            return named[0]
        if len(named) > 1:
            fail(f"multiple {label} tunnels are named {configured_name!r}")

    by_port = [tunnel for tunnel in tunnels if local_port(tunnel) == port]
    if by_port:
        return by_port[0]

    by_type = [
        tunnel
        for tunnel in tunnels
        if any(
            word in str(tunnel.get("tunnel_type") or "").lower()
            for word in type_words
        )
    ]
    if by_type:
        return by_type[0]

    message = (
        f"no {label} tunnel found on this agent. Create one with local port {port} "
        "in the playit dashboard, then re-run."
    )
    if ignored:
        message += "\nIgnored incompatible NetherNet tunnel(s):\n" + describe(ignored)
    message += "\nTunnels on this agent:\n" + describe(tunnels)
    fail(message)


def export(key: str, value: str) -> None:
    print(f"{key}={value}")
    github_env = os.environ.get("GITHUB_ENV")
    if github_env:
        with open(github_env, "a", encoding="utf-8") as handle:
            handle.write(f"{key}={value}\n")


def main() -> int:
    secret = os.environ.get("PLAYIT_SECRET", "").strip()
    if not secret:
        fail("PLAYIT_SECRET is missing. Add the playit agent secret to the repo.")

    tunnels = list_tunnels(secret)
    java_tunnel = pick(
        tunnels,
        label="Java (TCP)",
        configured_name=os.environ.get("PLAYIT_JAVA_TUNNEL", "").strip(),
        port=JAVA_PORT,
        type_words=("java",),
        exclude_words=("nethernet",),
    )
    bedrock_tunnel = pick(
        tunnels,
        label="Bedrock (UDP)",
        configured_name=os.environ.get("PLAYIT_BEDROCK_TUNNEL", "").strip(),
        port=BEDROCK_PORT,
        type_words=("bedrock",),
        exclude_words=("nethernet",),
    )

    java_address = normalize(connect_address(java_tunnel), JAVA_PORT)
    bedrock_address = normalize(connect_address(bedrock_tunnel), BEDROCK_PORT)
    if not java_address:
        fail("the Java tunnel has no connect address yet; restart the playit agent")
    if not bedrock_address:
        fail("the Bedrock tunnel has no connect address yet; restart the playit agent")

    export("JAVA_ADDRESS", java_address)
    export("BEDROCK_ADDRESS", bedrock_address)
    print(f"::notice title=Java join address::{java_address}")
    print(f"::notice title=Bedrock join address::{bedrock_address}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
