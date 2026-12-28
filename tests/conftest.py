"""Тести не виходять у мережу (28.12.2026: тест агента «Ціна?» надіслав власнику справжнє повідомлення в Telegram)."""
import socket

import pytest

LOCAL = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def guard(real, host_of):
        def f(*a, **k):
            host = host_of(a)
            host = host.decode() if isinstance(host, bytes) else host
            if host is not None and host not in LOCAL:
                raise OSError(f"мережа в тестах заборонена: {host}")
            return real(*a, **k)
        return f
    addr = lambda a: a[1][0] if isinstance(a[1], tuple) else None      # (socket, (host, port)); unix-сокети — можна
    monkeypatch.setattr(socket, "getaddrinfo", guard(socket.getaddrinfo, lambda a: a[0]))
    monkeypatch.setattr(socket.socket, "connect", guard(socket.socket.connect, addr))
    monkeypatch.setattr(socket.socket, "connect_ex", guard(socket.socket.connect_ex, addr))
