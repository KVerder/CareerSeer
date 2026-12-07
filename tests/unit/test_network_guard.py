from __future__ import annotations

import socket

import pytest

from tests.conftest import NetworkBlockedError


def test_external_connections_are_blocked() -> None:
    with pytest.raises(NetworkBlockedError), socket.create_connection(("192.0.2.1", 80), 1):
        pass


def test_dns_is_blocked() -> None:
    with pytest.raises(NetworkBlockedError):
        socket.getaddrinfo("example.com", 443)
