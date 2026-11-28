from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from docagent.config import Settings, settings
from fastapi.testclient import TestClient
from pydantic import ValidationError


@pytest.mark.parametrize("value, expected", [("", ""), ("/", ""), ("/folio/", "/folio"),
                                            ("/apps/folio", "/apps/folio")])
def test_base_path_normalization(value, expected):
    config = Settings(_env_file=None, base_path=value, public_url="https://example.org/")
    assert config.base_path == expected
    assert config.public_app_url == "https://example.org" + expected


@pytest.mark.parametrize("value", ["folio", "https://example.org", "//example.org", "/folio//app",
                                    "/folio/../other", "/folio?query=1", "/folio#anchor"])
def test_base_path_rejects_non_path_prefixes(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, base_path=value)


@pytest.mark.parametrize("prefix", ["", "/folio"])
def test_stripped_proxy_routes_assets_docs_and_sessions(isolated, monkeypatch, prefix):
    import docagent.api as api

    cfg = settings()
    cfg.base_path = prefix
    cfg.public_url = "http://testserver"
    cfg.allowed_hosts = "testserver"
    cfg.frontend_dir = isolated / "frontend"
    (cfg.frontend_dir / "assets").mkdir(parents=True)
    (cfg.frontend_dir / "index.html").write_text('<html>Folio</html>')
    (cfg.frontend_dir / "assets" / "app.css").write_text("body { color: green; }")
    (cfg.frontend_dir / "favicon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    with TestClient(api.create_app(), root_path=prefix) as client:
        # These paths are what Nginx forwards after stripping /folio/.
        assert client.get("/").status_code == 200
        css = client.get("/assets/app.css")
        assert css.status_code == 200
        assert css.headers["content-type"].startswith("text/css")
        assert client.get("/favicon.svg").headers["content-type"].startswith("image/svg+xml")
        assert f"{prefix}/openapi.json" in client.get("/docs").text
        docs = client.get(prefix + "/docs")
        assert docs.status_code == 200
        assert "https://cdn.jsdelivr.net" in docs.headers["content-security-policy"]
        if prefix:
            assert client.get("/openapi.json").json()["servers"] == [{"url": prefix}]
        response = client.get("/api/session")
        assert response.status_code == 200
        assert "font-src 'self' data:" in response.headers["content-security-policy"]
        headers = {"X-CSRF-Token": response.json()["csrf_token"], "Origin": "https://untrusted.test"}
        assert client.post("/api/auth/logout", json={}, headers=headers).status_code == 403
        headers["Origin"] = cfg.public_url
        assert client.post("/api/auth/logout", json={}, headers=headers).status_code == 200


@pytest.mark.parametrize("prefix", ["", "/folio"])
def test_oauth_callback_and_return_use_the_deployment_prefix(client, monkeypatch, prefix):
    import docagent.api as api

    cfg = settings()
    cfg.base_path = prefix
    cfg.public_url = "https://example.org"
    cfg.github_client_id = "test-client"
    callback_url = cfg.public_app_url + "/api/auth/github/callback"
    start = client.get("/api/auth/github/start", follow_redirects=False)
    params = parse_qs(urlsplit(start.headers["location"]).query)
    assert params["redirect_uri"] == [callback_url]
    exchanges = []

    def exchange(url, **kwargs):
        exchanges.append(kwargs["data"])
        return httpx.Response(200, json={"access_token": "test-oauth-token"})

    monkeypatch.setattr(api.httpx, "post", exchange)
    monkeypatch.setattr(api.GitHub, "user", lambda self: {"id": 1234, "login": "reviewer"})
    response = client.get(
        "/api/auth/github/callback", params={"code": "test-code", "state": params["state"][0]},
        follow_redirects=False,
    )
    assert response.status_code == 307
    assert exchanges[0]["redirect_uri"] == callback_url
    assert response.headers["location"] == prefix + "/"
