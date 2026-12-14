"""What every test shares: no test may reach the network."""

import httpx
import pytest


def refuse_network(*args: object, **kwargs: object) -> None:
    """Fail the test: a request got past the fakes and would reach a real service."""
    raise AssertionError("a test tried to reach the network: replace the call with a fake")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every real HTTP request fail, whatever httpx function sent it (get, post, request, a Client)."""
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse_network)
