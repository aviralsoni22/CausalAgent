"""docker-compose.yml: nothing is published beyond this machine, and the API's
password setting really reaches the API. Reads the file only; no Docker needed."""
from __future__ import annotations

import re
from pathlib import Path

_COMPOSE = (Path(__file__).parents[1] / "docker-compose.yml").read_text(encoding="utf-8")


def test_every_published_port_is_loopback_only():
    ports = re.findall(r'^\s+- "([^"]*:\d+)"$', _COMPOSE, flags=re.M)
    assert len(ports) >= 5
    assert [p for p in ports if not p.startswith(("127.0.0.1:", "[::1]:"))] == []


def test_api_password_is_passed_through_to_the_api_only():
    assert _COMPOSE.count("INGRESS_API_KEYS: ") == 1
    api = _COMPOSE.split("\n  api:\n")[1].split("\n  worker:\n")[0]
    assert 'INGRESS_API_KEYS: "${INGRESS_API_KEYS:-}"' in api
