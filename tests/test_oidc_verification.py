"""M2.3：OIDC 令牌校验（自签测试密钥 + 本地 JWKS 端点，无需真人账号）。"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import jwt

from yuleosh.ui import oidc
from yuleosh.ui.auth_extended import verify_token


ISSUER = "https://idp.example.test"
AUDIENCE = "yuleosh"


def _jwk(private_key, kid: str) -> dict:
    data = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    data["kid"] = kid
    return data


class _Handler(BaseHTTPRequestHandler):
    payload: dict = {}

    def do_GET(self):  # noqa: N802 - http.server 接口
        body = json.dumps(_Handler.payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # 静音
        pass


@pytest.fixture()
def idp(monkeypatch):
    first = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    second = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _Handler.payload = {"keys": [_jwk(first, "k1")]}
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    monkeypatch.setenv("YULEOSH_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("YULEOSH_OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("YULEOSH_OIDC_JWKS_URL", f"http://127.0.0.1:{port}/jwks")
    oidc.reset_cache()
    try:
        yield {"first": first, "second": second, "port": port}
    finally:
        server.shutdown()
        oidc.reset_cache()


def _claims(**overrides) -> dict:
    payload = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "u-1",
        "exp": int(time.time()) + 300,
        "email": "u@example.test",
        "org_id": "org-1",
        "role": "reviewer",
    }
    payload.update(overrides)
    return payload


def _sign(key, kid="k1", payload=None, algorithm="RS256") -> str:
    return jwt.encode(payload or _claims(), key, algorithm=algorithm, headers={"kid": kid})


def test_valid_oidc_token_is_accepted_without_local_session(idp):
    user = verify_token(_sign(idp["first"]))
    assert user is not None
    assert user["user_id"] == "u-1"
    assert user["org_id"] == "org-1"
    assert user["email"] == "u@example.test"
    assert user["role"] == "reviewer"
    assert user["identity_source"] == "oidc"


def test_wrong_audience_is_rejected(idp):
    assert verify_token(_sign(idp["first"], payload=_claims(aud="other"))) is None


def test_expired_token_is_rejected(idp):
    assert verify_token(_sign(idp["first"], payload=_claims(exp=int(time.time()) - 10))) is None


def test_unknown_role_falls_back_to_viewer(idp):
    user = verify_token(_sign(idp["first"], payload=_claims(role="superuser")))
    assert user["role"] == "viewer"


def test_multiple_roles_pick_highest_privilege(idp):
    user = verify_token(_sign(idp["first"], payload=_claims(role=["viewer", "admin"])))
    assert user["role"] == "admin"


def test_unsigned_algorithm_is_rejected(idp):
    token = jwt.encode(_claims(), key=None, algorithm="none", headers={"kid": "k1"})
    assert verify_token(token) is None


def test_issuer_mismatch_does_not_fall_through(idp):
    assert verify_token(_sign(idp["first"], payload=_claims(iss="https://evil.test"))) is None


def test_missing_subject_is_rejected(idp):
    payload = _claims()
    payload.pop("sub")
    assert verify_token(_sign(idp["first"], payload=payload)) is None


def test_jwks_rotation_is_picked_up(idp):
    assert verify_token(_sign(idp["second"], kid="k2")) is None  # k2 未发布

    _Handler.payload = {"keys": [_jwk(idp["first"], "k1"), _jwk(idp["second"], "k2")]}
    user = verify_token(_sign(idp["second"], kid="k2"))
    assert user is not None and user["user_id"] == "u-1"


def test_unconfigured_oidc_leaves_local_flow_untouched(monkeypatch):
    monkeypatch.delenv("YULEOSH_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("YULEOSH_OIDC_AUDIENCE", raising=False)
    monkeypatch.delenv("YULEOSH_OIDC_JWKS_URL", raising=False)
    assert oidc.configured() is False
    assert verify_token("not-a-token") is None
