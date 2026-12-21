# Copyright 2014-2026 The aiosmtpd Developers
# SPDX-License-Identifier: Apache-2.0

"""Test the get_available_port() helper of the test suite."""

import errno
import socket
from types import SimpleNamespace

import pytest

from . import conftest


class _FakeSocket:
    """Binds port 0 to the next "free" port; *taken* ports raise EADDRINUSE."""

    def __init__(self, os_state, family, type_, proto):
        if family in os_state.unsupported:
            raise OSError(errno.EAFNOSUPPORT, "Address family not supported")
        self.family = family
        self.port = None
        self.closed = False
        self._os = os_state
        os_state.sockets.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed = True

    def setsockopt(self, *args):
        pass

    def bind(self, sockaddr):
        port = sockaddr[1]
        if port == 0:
            port = self._os.next_port
            self._os.next_port += 1
        elif port in self._os.taken:
            raise OSError(errno.EADDRINUSE, "Address already in use")
        self.port = port

    def getsockname(self):
        return ("", self.port)


class TestGetAvailablePort:
    ADDRINFOS = (
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 0, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
    )

    @pytest.fixture
    def fake_os(self, mocker):
        """Replace the helper's sockets with fakes, and return the state they use."""
        os_state = SimpleNamespace(
            next_port=40000, taken=set(), unsupported=set(), sockets=[]
        )
        fake_socket_module = SimpleNamespace(
            **{name: getattr(socket, name) for name in dir(socket) if name.isupper()},
            getaddrinfo=lambda *args, **kwargs: self.ADDRINFOS,
            socket=lambda *args: _FakeSocket(os_state, *args),
        )
        mocker.patch.object(conftest, "socket", fake_socket_module)
        return os_state

    def test_retries_port_taken_on_other_address(self, fake_os):
        """A port free on one address but taken on the other is not returned."""
        fake_os.taken = {40000}
        assert conftest.get_available_port(host="localhost") == 40001
        assert len(fake_os.sockets) == 4
        assert all(sock.closed for sock in fake_os.sockets)

    def test_skips_unsupported_family(self, fake_os):
        """An address family the kernel can't open is ignored."""
        fake_os.unsupported = {socket.AF_INET6}
        assert conftest.get_available_port(host="localhost") == 40000
        assert [sock.family for sock in fake_os.sockets] == [socket.AF_INET]
        assert all(sock.closed for sock in fake_os.sockets)

    def test_no_usable_family(self, fake_os):
        """It fails when no address family can be opened."""
        fake_os.unsupported = {socket.AF_INET, socket.AF_INET6}
        with pytest.raises(conftest.NoAvailablePortError, match=r"Cannot open a socket"):
            conftest.get_available_port(host="localhost")

    def test_gives_up(self, fake_os):
        """It stops retrying, and chains the last bind error."""
        fake_os.taken = set(range(40000, 40020))
        with pytest.raises(
            conftest.NoAvailablePortError, match=r"free on every address"
        ) as exc:
            conftest.get_available_port(host="localhost")
        assert isinstance(exc.value.__cause__, OSError)
