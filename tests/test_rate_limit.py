"""Transport identity and bounded admission tests."""
import pytest
from fastapi import HTTPException
from markinit import rate_limit
from markinit.rate_limit import RunLimiter
from starlette.requests import Request


def request(peer: str, *visitors: str) -> Request:
    return Request({
        "type": "http", "method": "POST", "path": "/api/research",
        "client": (peer, 1234),
        "headers": [(b"cf-connecting-ip", visitor.encode()) for visitor in visitors],
    })


def test_untrusted_clients_cannot_spoof_identity():
    limiter = RunLimiter("127.0.0.1/32")
    assert limiter.identity(request("192.0.2.10", "192.0.2.11")) == "192.0.2.10"
    assert limiter.identity(request("127.0.0.1", "192.0.2.11")) == "192.0.2.11"
    for headers in [("bad",), ("192.0.2.1, 192.0.2.2",), ("192.0.2.1", "192.0.2.2")]:
        assert limiter.identity(request("127.0.0.1", *headers)) == "127.0.0.1"
    assert limiter.identity(request("127.0.0.1", "2001:0db8::01")) == "2001:db8::1"


def test_per_visitor_and_global_limits_expire(monkeypatch):
    limiter = RunLimiter("127.0.0.1/32", per_client=2, global_limit=3)
    now = [1.0]
    monkeypatch.setattr(rate_limit, "monotonic", lambda: now[0])
    first = request("127.0.0.1", "192.0.2.1")
    second = request("127.0.0.1", "192.0.2.2")
    third = request("127.0.0.1", "192.0.2.3")
    limiter.admit(first)
    limiter.admit(first)
    with pytest.raises(HTTPException, match="Run quota reached") as exc:
        limiter.admit(first)
    assert exc.value.status_code == 429
    limiter.admit(second)
    with pytest.raises(HTTPException, match="Service run quota reached"):
        limiter.admit(third)
    now[0] += 60
    limiter.admit(third)
    assert len(limiter.clients) == len(limiter.total) == 1


@pytest.mark.parametrize("value", ["0.0.0.0/0", "::/0", "invalid"])
def test_invalid_proxy_configuration_is_rejected(value):
    with pytest.raises(ValueError):
        RunLimiter(value)
