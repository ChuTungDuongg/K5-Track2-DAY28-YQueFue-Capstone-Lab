import jwt

from agent_api.auth import allowed, issue
from agent_api.config import settings


def test_login_token_shape():
    settings.jwt_secret = "unit-test-secret-24chars-min"
    settings.jwt_iss = "vin-day28"
    token = issue("analyst", "analyst")
    claims = jwt.decode(
        token, settings.jwt_secret, algorithms=["HS256"], issuer="vin-day28"
    )
    assert claims["role"] == "analyst"
    assert claims["sub"] == "analyst"


def test_viewer_forbidden_write():
    assert not allowed("create_credit_request", "viewer")
    assert not allowed("read_erp", "viewer")
    assert allowed("read_crm", "viewer")
