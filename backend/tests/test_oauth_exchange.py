import httpx

from app.api import routes_integrations


def test_oauth_exchange_sends_json_and_basic_auth_for_notion(monkeypatch):
    seen = {}
    credential_value = "fake-value-1"
    expected_value = "fake-value-2"

    def fake_post(url, **kwargs):
        seen["url"] = url
        seen.update(kwargs)
        return httpx.Response(
            200, json={"access_token": expected_value}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(routes_integrations.httpx, "post", fake_post)
    result = routes_integrations._oauth_token(
        "https://api.notion.com/v1/oauth/token",
        client_id="client-id",
        client_secret=credential_value,
        basic_auth=True,
        body={"grant_type": "authorization_code", "code": "one-time-code"},
    )

    assert result["access_token"] == expected_value
    assert seen["json"]["grant_type"] == "authorization_code"
    assert "data" not in seen
    assert seen["headers"]["Content-Type"] == "application/json"
    assert seen["headers"]["Authorization"].startswith("Basic ")


def test_oauth_exchange_sends_json_client_credentials_for_jira(monkeypatch):
    seen = {}
    credential_value = "fake-value-1"
    expected_value = "fake-value-2"

    def fake_post(url, **kwargs):
        seen.update(kwargs)
        return httpx.Response(
            200, json={"access_token": expected_value}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(routes_integrations.httpx, "post", fake_post)
    result = routes_integrations._oauth_token(
        "https://auth.atlassian.com/oauth/token",
        client_id="client-id",
        client_secret=credential_value,
        body={"grant_type": "authorization_code", "code": "one-time-code"},
    )

    assert result["access_token"] == expected_value
    assert seen["json"]["client_id"] == "client-id"
    assert seen["json"]["client_secret"] == credential_value
    assert "data" not in seen
    assert seen["headers"]["Content-Type"] == "application/json"
