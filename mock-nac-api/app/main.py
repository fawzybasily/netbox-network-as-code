"""
Mock NAC API: a tiny stand-in for a NAC (network access control) server.

It imitates the *shape* of an endpoint / endpoint-group API (MAC address -> group),
so the reconciler can be developed and tested without a real NAC. In-memory only.
No real product configuration, policy or schema is copied here.

Auth: header "X-API-Key" must match NAC_API_KEY.
Seed: optional JSON file in NAC_SEED_FILE (see sample-data/nac-seed-drifted.json).
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Response, Security, status
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, field_validator

log = logging.getLogger("mock-nac")
MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")


# ---------------------------------------------------------------- models

class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    description: str = Field(default="", max_length=256)


class Group(GroupIn):
    id: str


class EndpointIn(BaseModel):
    mac: str
    name: str = Field(default="", max_length=64)
    group_id: str
    description: str = Field(default="", max_length=256)

    @field_validator("mac")
    @classmethod
    def normalize_mac(cls, v: str) -> str:
        v = v.strip().upper().replace("-", ":")
        if not MAC_RE.match(v):
            raise ValueError("mac must look like 00:00:5E:00:53:01")
        return v


class Endpoint(EndpointIn):
    id: str


# ---------------------------------------------------------------- store

class Store:
    def __init__(self) -> None:
        self.groups: dict[str, Group] = {}
        self.endpoints: dict[str, Endpoint] = {}

    def group_by_name(self, name: str) -> Group | None:
        return next((g for g in self.groups.values() if g.name == name), None)

    def endpoint_by_mac(self, mac: str) -> Endpoint | None:
        return next((e for e in self.endpoints.values() if e.mac == mac), None)

    def seed(self, path: Path) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        for g in data.get("groups", []):
            gid = str(uuid.uuid4())
            self.groups[gid] = Group(id=gid, **g)
        for e in data.get("endpoints", []):
            group = self.group_by_name(e.pop("group"))
            if group is None:
                continue
            eid = str(uuid.uuid4())
            self.endpoints[eid] = Endpoint(id=eid, group_id=group.id, **e)
        log.info("seeded %d groups, %d endpoints", len(self.groups), len(self.endpoints))


store = Store()


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed = os.environ.get("NAC_SEED_FILE")
    if seed and Path(seed).exists():
        store.seed(Path(seed))
    if os.environ.get("NAC_API_KEY", "CHANGE_ME") == "CHANGE_ME":
        log.warning("NAC_API_KEY is the placeholder value - fine for a lab, never elsewhere")
    yield


app = FastAPI(title="Mock NAC API", version="1.0.0", lifespan=lifespan)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_key(key: str | None = Security(api_key_header)) -> None:
    expected = os.environ.get("NAC_API_KEY", "CHANGE_ME")
    if not key or not secrets.compare_digest(key.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or missing X-API-Key")


auth = [Depends(require_key)]


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


# ---------------------------------------------------------------- endpoint groups

@app.get("/api/v1/endpoint-groups", dependencies=auth)
def list_groups(name: str | None = None) -> list[Group]:
    return [g for g in store.groups.values() if name is None or g.name == name]


@app.post("/api/v1/endpoint-groups", status_code=201, dependencies=auth)
def create_group(body: GroupIn) -> Group:
    if store.group_by_name(body.name):
        raise HTTPException(409, f"group {body.name} already exists")
    g = Group(id=str(uuid.uuid4()), **body.model_dump())
    store.groups[g.id] = g
    return g


@app.delete("/api/v1/endpoint-groups/{group_id}", status_code=204, response_class=Response, dependencies=auth)
def delete_group(group_id: str) -> Response:
    if group_id not in store.groups:
        raise HTTPException(404, "group not found")
    if any(e.group_id == group_id for e in store.endpoints.values()):
        raise HTTPException(409, "group still has endpoints")
    del store.groups[group_id]
    return Response(status_code=204)


# ---------------------------------------------------------------- endpoints

@app.get("/api/v1/endpoints", dependencies=auth)
def list_endpoints(mac: str | None = Query(default=None), group_id: str | None = None) -> list[Endpoint]:
    mac = mac.upper().replace("-", ":") if mac else None
    return [e for e in store.endpoints.values()
            if (mac is None or e.mac == mac) and (group_id is None or e.group_id == group_id)]


@app.get("/api/v1/endpoints/{endpoint_id}", dependencies=auth)
def get_endpoint(endpoint_id: str) -> Endpoint:
    if endpoint_id not in store.endpoints:
        raise HTTPException(404, "endpoint not found")
    return store.endpoints[endpoint_id]


def _check_group(group_id: str) -> None:
    if group_id not in store.groups:
        raise HTTPException(422, f"unknown group_id {group_id}")


@app.post("/api/v1/endpoints", status_code=201, dependencies=auth)
def create_endpoint(body: EndpointIn) -> Endpoint:
    _check_group(body.group_id)
    if store.endpoint_by_mac(body.mac):
        raise HTTPException(409, f"endpoint {body.mac} already exists")
    e = Endpoint(id=str(uuid.uuid4()), **body.model_dump())
    store.endpoints[e.id] = e
    return e


@app.put("/api/v1/endpoints/{endpoint_id}", dependencies=auth)
def update_endpoint(endpoint_id: str, body: EndpointIn) -> Endpoint:
    if endpoint_id not in store.endpoints:
        raise HTTPException(404, "endpoint not found")
    _check_group(body.group_id)
    other = store.endpoint_by_mac(body.mac)
    if other and other.id != endpoint_id:
        raise HTTPException(409, f"mac {body.mac} belongs to another endpoint")
    store.endpoints[endpoint_id] = Endpoint(id=endpoint_id, **body.model_dump())
    return store.endpoints[endpoint_id]


@app.delete("/api/v1/endpoints/{endpoint_id}", status_code=204, response_class=Response, dependencies=auth)
def delete_endpoint(endpoint_id: str) -> Response:
    if store.endpoints.pop(endpoint_id, None) is None:
        raise HTTPException(404, "endpoint not found")
    return Response(status_code=204)
