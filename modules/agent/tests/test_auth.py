from agent_api.auth import TOOL_ROLES, allowed, issue, verify


def test_issue_and_verify(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "unit-test-secret-24chars-min")
    from agent_api import config

    config.settings.jwt_secret = "unit-test-secret-24chars-min"
    token = issue("analyst", "analyst", ttl=60)
    claims = verify(token)
    assert claims["sub"] == "analyst"
    assert claims["role"] == "analyst"
    assert claims["iss"] == "vin-day28"


def test_viewer_cannot_erp_or_write():
    assert allowed("read_crm", "viewer")
    assert not allowed("read_erp", "viewer")
    assert not allowed("create_credit_request", "viewer")
    assert not allowed("ask_research_agent", "viewer")
    assert allowed("run_python", "viewer")
    assert allowed("create_credit_request", "analyst")
    assert "read_erp" in TOOL_ROLES
