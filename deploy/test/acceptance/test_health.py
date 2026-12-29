"""Acceptance tests: health endpoint."""

import httpx2


def test_health_ok(api_client: httpx2.Client) -> None:
    response = api_client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["database"] == "ok"
