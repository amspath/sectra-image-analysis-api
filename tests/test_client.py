import socket
import time
from collections.abc import Iterator
from threading import Thread, Timer

import pytest
import requests

from sectra_client import SectraClient, client
from sectra_client.mock_server import MockSectraServer
from sectra_client.schemas import ApplicationInfo, PrimitiveResultContent, Result, ResultData


@pytest.fixture
def listener(monkeypatch: pytest.MonkeyPatch) -> Iterator[socket.socket]:
    """A bound port of which a client already knows the versions, so its first call is the one under test."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        info = ApplicationInfo(apiVersion="1.10", softwareVersion="mock")
        monkeypatch.setitem(client._info_cache, address(server), (time.monotonic(), info))
        yield server


def address(server: socket.socket) -> str:
    return f"http://127.0.0.1:{server.getsockname()[1]}"


def create(url: str) -> None:
    data = ResultData(result=PrimitiveResultContent(content=[]))
    with SectraClient(url, "token", _allow_http=True) as sectra:
        sectra.create_results("my-app", Result(slideId="s", displayResult="", applicationVersion="1", data=data))


def test_a_connection_that_cannot_be_made_is_tried_again(listener):
    port, url = listener.getsockname()[1], address(listener)
    listener.close()
    mock = MockSectraServer(token="token")
    starting = Timer(0.5, mock.run, kwargs={"port": port})
    starting.start()
    try:
        create(url)
    finally:
        starting.join()
        mock.stop()
    assert len(mock.get_results("my-app", "s")) == 1


def test_a_request_sectra_received_is_not_sent_again(listener):
    received = []

    def drop_every_request() -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            received.append(connection.recv(65536))
            connection.close()

    Thread(target=drop_every_request, daemon=True).start()
    with pytest.raises(requests.ConnectionError):
        create(address(listener))
    assert len(received) == 1
