#!/usr/bin/env python3
"""Resolve the playit Java and Bedrock tunnels into public join addresses.

The playit agent exposes every tunnel attached to the agent secret. The server
needs two of them:

- a Java tunnel whose local port is 25565 (TCP)
- a Bedrock tunnel whose local port is 19132 (UDP)

Tunnels are matched by name when `PLAYIT_JAVA_TUNNEL` / `PLAYIT_BEDROCK_TUNNEL`
are set, then by local port, then by tunnel type. Missing tunnels are created
through the playit API (disable with `PLAYIT_AUTO_CREATE=false`). The resolved
addresses are written to `$GITHUB_ENV` as `JAVA_ADDRESS` and `BEDROCK_ADDRESS`.
"""

from __future__ import annotations

import json
import os
import time
from typing import NoReturn
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API_BASE = "https://api.playit.gg/v1"
LIST_URL = f"{API_BASE}/tunnels/list"
CREATE_URL = f"{API_BASE}/tunnels/create"
RUNDATA_URL = f"{API_BASE}/agents/rundata"
JAVA_PORT = 25565
BEDROCK_PORT = 19132
CREATE_TIMEOUT = 90


def fail(message: str) -> NoReturn:
    print(f"::error::{message}")
    raise SystemExit(1)


def api_post(url: str, secret: str, payload: dict) -> dict:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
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
            body = json.load(response)
    except HTTPError as exc:
        detail = exc.read()[:500].decode("utf-8", "replace")
        hint = ""
        lowered = detail.lower()
        if "port" in lowered and "limit" in lowered:
            hint = (
                " Delete the old 'Minecraft Bedrock' NetherNet tunnel at "
                "https://playit.gg/account/tunnels and re-run."
            )
        if "readonly" in lowered or "read-only" in detail.lower():
            hint = (
                " The playit agent secret is read-only, so tunnels must be created "
                "in the dashboard. Open https://playit.gg/account/tunnels and add "
                "Minecraft Java (TCP 25565) and Minecraft Bedrock (UDP 19132), "
                "then re-run."
            )
        fail(f"playit API returned HTTP {exc.code}: {detail}{hint}")
    except URLError as exc:
        fail(f"could not reach the playit API: {exc.reason}")
    except ValueError:
        fail("playit API returned invalid JSON")

    if not isinstance(body, dict):
        fail("playit API returned an unexpected response")
    return body


def list_tunnels(secret: str) -> list[dict]:
    payload = api_post(LIST_URL, secret, {})
    if payload.get("status") != "success":
        fail(f"playit API error: {json.dumps(payload)[:500]}")

    tunnels = (payload.get("data") or {}).get("tunnels")
    if not isinstance(tunnels, list):
        fail("playit API response has no data.tunnels list")
    return tunnels


def agent_id(secret: str) -> str:
    payload = api_post(RUNDATA_URL, secret, {})
    if payload.get("status") != "success":
        fail(f"playit agent lookup failed: {json.dumps(payload)[:500]}")
    value = str((payload.get("data") or {}).get("agent_id") or "").strip()
    if not value:
        fail("playit did not return an agent id; start the playit agent and re-run")
    return value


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


def find(
    tunnels: list[dict],
    *,
    configured_name: str,
    port: int,
    type_words: tuple[str, ...],
    exclude_words: tuple[str, ...] = (),
    create_name: str = "",
) -> tuple[dict | None, list[dict]]:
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
            return named[0], ignored

    if create_name:
        named = [
            tunnel
            for tunnel in tunnels
            if str(tunnel.get("name") or "") == create_name
        ]
        if len(named) == 1:
            return named[0], ignored

    by_port = [tunnel for tunnel in tunnels if local_port(tunnel) == port]
    if by_port:
        return by_port[0], ignored

    by_type = [
        tunnel
        for tunnel in tunnels
        if any(
            word in str(tunnel.get("tunnel_type") or "").lower()
            for word in type_words
        )
    ]
    if by_type:
        return by_type[0], ignored
    return None, ignored


def create_tunnel(
    secret: str,
    *,
    label: str,
    name: str,
    protocol: str,
    port: int,
) -> None:
    agent = agent_id(secret)
    payload = {
        "name": name,
        "protocol": {
            "type": "raw-ports",
            "details": {
                "port_type": protocol,
                "port_count": 1,
                "software_description": f"Minecraft {protocol.upper()} server",
            },
        },
        "origin": {
            "type": "agent",
            "data": {
                "agent_id": agent,
                "config": {
                    "fields": [
                        {"name": "local_ip", "value": "127.0.0.1"},
                        {"name": "local_port", "value": str(port)},
                    ]
                },
            },
        },
        "endpoint": {
            "type": "region",
            "details": {"region": "global", "port": None},
        },
        "enabled": True,
    }
    print(f"creating {label} tunnel {name!r} (local {protocol.upper()} {port})")
    response = api_post(CREATE_URL, secret, payload)
    if response.get("status") != "success":
        fail(f"could not create the {label} tunnel: {json.dumps(response)[:500]}")
    print(f"::notice title=playit::{label} tunnel created")


def ensure_tunnel(
    secret: str,
    *,
    label: str,
    configured_name: str,
    port: int,
    type_words: tuple[str, ...],
    protocol: str,
    create_name: str,
) -> dict:
    tunnels = list_tunnels(secret)
    found, ignored = find(
        tunnels,
        configured_name=configured_name,
        port=port,
        type_words=type_words,
        exclude_words=("nethernet",),
        create_name=create_name,
    )
    if found:
        return found

    auto_create = os.environ.get("PLAYIT_AUTO_CREATE", "true").strip().lower()
    if auto_create in ("0", "false", "no", "off"):
        message = (
            f"no {label} tunnel found on this agent. Create one with local port "
            f"{port} in the playit dashboard, then re-run."
        )
        if ignored:
            message += "\nIgnored incompatible NetherNet tunnel(s):\n" + describe(ignored)
        message += "\nTunnels on this agent:\n" + describe(tunnels)
        fail(message)

    create_tunnel(
        secret,
        label=label,
        name=configured_name or create_name,
        protocol=protocol,
        port=port,
    )

    deadline = time.time() + CREATE_TIMEOUT
    while time.time() < deadline:
        time.sleep(5)
        tunnels = list_tunnels(secret)
        found, _ = find(
            tunnels,
            configured_name=configured_name,
            port=port,
            type_words=type_words,
            exclude_words=("nethernet",),
            create_name=create_name,
        )
        if found and connect_address(found):
            return found

    fail(
        f"playit accepted the {label} tunnel but it has no public address yet. "
        "Re-run the workflow in a minute; the tunnel stays on the agent."
    )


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

    java_tunnel = ensure_tunnel(
        secret,
        label="Java (TCP)",
        configured_name=os.environ.get("PLAYIT_JAVA_TUNNEL", "").strip(),
        port=JAVA_PORT,
        type_words=("java",),
        protocol="tcp",
        create_name="Minecraft Java",
    )
    bedrock_tunnel = ensure_tunnel(
        secret,
        label="Bedrock (UDP)",
        configured_name=os.environ.get("PLAYIT_BEDROCK_TUNNEL", "").strip(),
        port=BEDROCK_PORT,
        type_words=("bedrock",),
        protocol="udp",
        create_name="Minecraft Bedrock RakNet",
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
