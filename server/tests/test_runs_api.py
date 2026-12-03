"""Runs listing, filters, facets, detail; projects and API keys."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from httpx import AsyncClient

from abb_server.pricing import estimate_cost, price_for
from abb_test_helpers import TestProject
from agentblackbox import semconv as sc

T0 = dt.datetime(2026, 3, 1, 12, 0, tzinfo=dt.UTC)


def run_batch(
    name: str,
    *,
    model: str,
    tokens: tuple[int, int],
    status: str = "ok",
    outcome: str | None = None,
    tags: list[str] | None = None,
    start: dt.datetime = T0,
    duration_s: int = 2,
) -> dict[str, Any]:
    trace_id = uuid.uuid4().hex
    root_id, chat_id = uuid.uuid4().hex[:16], uuid.uuid4().hex[:16]
    root_attrs: dict[str, Any] = {sc.ABB_SEQ: 0, sc.ABB_RUN_TAGS: tags or []}
    if outcome:
        root_attrs[sc.ABB_RUN_OUTCOME] = outcome
    end = start + dt.timedelta(seconds=duration_s)
    return {
        "spans": [
            {
                "trace_id": trace_id,
                "span_id": chat_id,
                "parent_span_id": root_id,
                "name": f"chat {model}",
                "kind": "chat",
                "start_time": start.isoformat(),
                "end_time": end.isoformat(),
                "status": "ok",
                "attributes": {
                    sc.ABB_SEQ: 1,
                    sc.GEN_AI_REQUEST_MODEL: model,
                    sc.GEN_AI_USAGE_INPUT_TOKENS: tokens[0],
                    sc.GEN_AI_USAGE_OUTPUT_TOKENS: tokens[1],
                },
            },
            {
                "trace_id": trace_id,
                "span_id": root_id,
                "parent_span_id": None,
                "name": name,
                "kind": "invoke_agent",
                "start_time": start.isoformat(),
                "end_time": end.isoformat(),
                "status": status,
                "attributes": root_attrs,
            },
        ]
    }


@pytest.fixture
async def seeded(client: AsyncClient, project: TestProject) -> TestProject:
    batches = [
        run_batch(
            "alpha-search", model="gpt-4o", tokens=(10_000, 1_000), outcome="pass", tags=["prod"]
        ),
        run_batch(
            "beta-math",
            model="gpt-4o-mini",
            tokens=(1_000, 100),
            status="error",
            outcome="fail",
            start=T0 + dt.timedelta(days=1),
            duration_s=10,
        ),
        run_batch(
            "gamma-local",
            model="qwen2.5:7b-instruct",
            tokens=(5_000, 500),
            tags=["prod", "local"],
            start=T0 + dt.timedelta(days=2),
            duration_s=3,
        ),
    ]
    for batch in batches:
        resp = await client.post("/v1/traces", json=batch, headers=project.auth)
        assert resp.status_code == 202
    return project


async def names(client: AsyncClient, slug: str, **params: Any) -> list[str]:
    resp = await client.get("/v1/runs", params={"project": slug, **params})
    assert resp.status_code == 200, resp.text
    return [r["name"] for r in resp.json()["items"]]


async def test_default_listing_is_newest_first(client: AsyncClient, seeded: TestProject) -> None:
    resp = await client.get("/v1/runs", params={"project": seeded.slug})
    body = resp.json()
    assert body["total"] == 3
    assert [r["name"] for r in body["items"]] == ["gamma-local", "beta-math", "alpha-search"]


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"status": "error"}, ["beta-math"]),
        ({"status": ["ok", "error"]}, ["gamma-local", "beta-math", "alpha-search"]),
        ({"outcome": "pass"}, ["alpha-search"]),
        ({"outcome": "unknown"}, ["gamma-local"]),
        ({"model": "gpt-4o-mini"}, ["beta-math"]),
        ({"tag": "local"}, ["gamma-local"]),
        ({"q": "MATH"}, ["beta-math"]),
        ({"min_cost": 0.01}, ["alpha-search"]),
        ({"max_cost": 0.0}, ["gamma-local"]),
        ({"since": (T0 + dt.timedelta(hours=12)).isoformat()}, ["gamma-local", "beta-math"]),
        ({"until": (T0 + dt.timedelta(hours=12)).isoformat()}, ["alpha-search"]),
        ({"sort": "latency_ms"}, ["beta-math", "gamma-local", "alpha-search"]),
        ({"sort": "cost_usd", "order": "asc"}, ["gamma-local", "beta-math", "alpha-search"]),
    ],
)
async def test_filters_and_sorting(
    client: AsyncClient, seeded: TestProject, params: dict[str, Any], expected: list[str]
) -> None:
    assert await names(client, seeded.slug, **params) == expected


async def test_pagination(client: AsyncClient, seeded: TestProject) -> None:
    page1 = (await client.get("/v1/runs", params={"project": seeded.slug, "limit": 2})).json()
    page2 = (
        await client.get("/v1/runs", params={"project": seeded.slug, "limit": 2, "offset": 2})
    ).json()
    assert page1["total"] == page2["total"] == 3
    assert len(page1["items"]) == 2
    assert len(page2["items"]) == 1
    assert {r["id"] for r in page1["items"]}.isdisjoint({r["id"] for r in page2["items"]})


async def test_costs_use_pricing_table(client: AsyncClient, seeded: TestProject) -> None:
    items = (await client.get("/v1/runs", params={"project": seeded.slug})).json()["items"]
    cost = {r["name"]: r["cost_usd"] for r in items}
    assert cost["alpha-search"] == pytest.approx((10_000 * 2.5 + 1_000 * 10) / 1e6)
    assert cost["gamma-local"] == 0.0


async def test_facets(client: AsyncClient, seeded: TestProject) -> None:
    facets = (await client.get("/v1/runs/facets", params={"project": seeded.slug})).json()
    assert facets["models"] == ["gpt-4o", "gpt-4o-mini", "qwen2.5:7b-instruct"]
    assert facets["tags"] == ["local", "prod"]
    assert facets["status_counts"] == {"ok": 2, "error": 1}
    assert facets["outcome_counts"] == {"pass": 1, "fail": 1, "unknown": 1}


async def test_project_by_id_and_not_found(client: AsyncClient, seeded: TestProject) -> None:
    assert len(await names(client, seeded.id)) == 3
    assert (await client.get("/v1/runs", params={"project": "nope"})).status_code == 404
    assert (await client.get(f"/v1/runs/{uuid.uuid4()}")).status_code == 404
    assert (
        await client.get("/v1/runs", params={"project": seeded.slug, "limit": 0})
    ).status_code == 422


async def test_projects_and_api_keys(client: AsyncClient, seeded: TestProject) -> None:
    projects = {p["slug"]: p for p in (await client.get("/v1/projects")).json()}
    assert projects[seeded.slug]["run_count"] == 3
    assert "default" in projects

    dup = await client.post("/v1/projects", json={"name": "x", "slug": seeded.slug})
    assert dup.status_code == 409
    auto = await client.post("/v1/projects", json={"name": f"My Agent {uuid.uuid4().hex[:6]}!"})
    assert auto.status_code == 201
    assert auto.json()["slug"].startswith("my-agent-")
    bad = await client.post("/v1/projects", json={"name": "x", "slug": "Bad Slug"})
    assert bad.status_code == 422

    created = (
        await client.post(f"/v1/projects/{seeded.slug}/api-keys", json={"name": "ci"})
    ).json()
    assert created["key"].startswith("abb_")
    assert created["prefix"] == created["key"][:12]
    keys = (await client.get(f"/v1/projects/{seeded.slug}/api-keys")).json()
    assert {k["name"] for k in keys} == {"test", "ci"}
    assert all("key" not in k for k in keys)

    headers = {"Authorization": f"Bearer {created['key']}"}
    ok = await client.post(
        "/v1/traces", json=run_batch("x", model="m", tokens=(1, 1)), headers=headers
    )
    assert ok.status_code == 202
    used = {k["name"]: k for k in (await client.get(f"/v1/projects/{seeded.slug}/api-keys")).json()}
    assert used["ci"]["last_used_at"] is not None

    revoked = (await client.post(f"/v1/api-keys/{created['id']}/revoke")).json()
    assert revoked["revoked_at"] is not None
    denied = await client.post(
        "/v1/traces", json=run_batch("y", model="m", tokens=(1, 1)), headers=headers
    )
    assert denied.status_code == 401
    assert (await client.post(f"/v1/api-keys/{uuid.uuid4()}/revoke")).status_code == 404
    assert (await client.get("/v1/projects/nope/api-keys")).status_code == 404


def test_pricing_lookup() -> None:
    assert price_for("gpt-4o-mini-2024-07-18") == price_for("gpt-4o-mini")
    assert price_for("gpt-4o-2024-08-06") != price_for("gpt-4o-mini")
    assert price_for("Qwen2.5:7B") == (0.0, 0.0)
    assert price_for("unknown-model") is None
    assert price_for(None) is None
    assert estimate_cost("unknown", 10, 10) is None
    assert estimate_cost("gpt-4o", None, None) is None
    assert estimate_cost("claude-sonnet-4-5", 1_000_000, 0) == pytest.approx(3.0)
