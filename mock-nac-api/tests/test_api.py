import os

os.environ["NAC_API_KEY"] = "test-key"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app, store  # noqa: E402

H = {"X-API-Key": "test-key"}


def setup_function():
    store.groups.clear()
    store.endpoints.clear()


def test_auth_required():
    with TestClient(app) as c:
        assert c.get("/api/v1/endpoint-groups").status_code == 401
        assert c.get("/api/v1/endpoint-groups", headers={"X-API-Key": "wrong"}).status_code == 401
        assert c.get("/healthz").status_code == 200


def test_group_and_endpoint_lifecycle():
    with TestClient(app) as c:
        g = c.post("/api/v1/endpoint-groups", json={"name": "acme-ot"}, headers=H).json()
        assert c.post("/api/v1/endpoint-groups", json={"name": "acme-ot"}, headers=H).status_code == 409

        r = c.post("/api/v1/endpoints", json={"mac": "00-00-5e-00-53-01", "group_id": g["id"]}, headers=H)
        assert r.status_code == 201
        assert r.json()["mac"] == "00:00:5E:00:53:01"
        assert c.post("/api/v1/endpoints", json={"mac": "00:00:5E:00:53:01", "group_id": g["id"]},
                      headers=H).status_code == 409

        found = c.get("/api/v1/endpoints", params={"mac": "00:00:5e:00:53:01"}, headers=H).json()
        assert len(found) == 1
        assert c.delete(f"/api/v1/endpoint-groups/{g['id']}", headers=H).status_code == 409


def test_validation():
    with TestClient(app) as c:
        g = c.post("/api/v1/endpoint-groups", json={"name": "acme-ot"}, headers=H).json()
        assert c.post("/api/v1/endpoints", json={"mac": "not-a-mac", "group_id": g["id"]},
                      headers=H).status_code == 422
        assert c.post("/api/v1/endpoints", json={"mac": "00:00:5E:00:53:01", "group_id": "nope"},
                      headers=H).status_code == 422
        assert c.post("/api/v1/endpoint-groups", json={"name": "bad name;"}, headers=H).status_code == 422


def test_delete():
    with TestClient(app) as c:
        g = c.post("/api/v1/endpoint-groups", json={"name": "acme-guest"}, headers=H).json()
        e = c.post("/api/v1/endpoints", json={"mac": "00:00:5E:00:53:20", "group_id": g["id"]}, headers=H).json()
        assert c.delete(f"/api/v1/endpoints/{e['id']}", headers=H).status_code == 204
        assert c.delete(f"/api/v1/endpoints/{e['id']}", headers=H).status_code == 404
        assert c.delete(f"/api/v1/endpoint-groups/{g['id']}", headers=H).status_code == 204
