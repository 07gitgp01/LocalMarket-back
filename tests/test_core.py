from app.core.cache import Cache, MemoryBackend


async def test_cache_namespace_invalidation():
    cache = Cache(MemoryBackend(), prefix="t")
    calls = []

    async def loader():
        calls.append(1)
        return {"n": len(calls)}

    assert await cache.get_or_set("products", "k", loader) == {"n": 1}
    assert await cache.get_or_set("products", "k", loader) == {"n": 1}
    await cache.invalidate("products")
    assert await cache.get_or_set("products", "k", loader) == {"n": 2}


async def test_health_and_request_id(client):
    r = await client.get("/health", headers={"X-Request-ID": "abc123"})
    assert r.status_code == 200 and r.json()["database"] == "ok"
    assert r.headers["X-Request-ID"] == "abc123"


async def test_errors_have_uniform_shape(client):
    r = await client.get("/products/999999")
    assert r.status_code == 404
    assert set(r.json()) == {"code", "message", "details", "requestId"}
    assert (await client.get("/does-not-exist")).json()["code"] == "http_error"


def test_cors_origins_accept_comma_separated_env(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("CORS_ORIGINS", "http://a.bf, http://b.bf")
    assert Settings().CORS_ORIGINS == ["http://a.bf", "http://b.bf"]
    monkeypatch.setenv("CORS_ORIGINS", '["http://c.bf"]')
    assert Settings().CORS_ORIGINS == ["http://c.bf"]


def test_database_url_from_host_uses_asyncpg(monkeypatch):
    """Render fournit `postgresql://…` (ou `postgres://…`) : le pilote asyncpg est imposé."""
    from app.core.config import Settings

    for given in ("postgresql://u:p@db:5432/lm", "postgres://u:p@db:5432/lm"):
        monkeypatch.setenv("DATABASE_URL", given)
        assert Settings().DATABASE_URL == "postgresql+asyncpg://u:p@db:5432/lm"
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db/lm")
    assert Settings().DATABASE_URL == "postgresql+asyncpg://u:p@db/lm"


async def test_metrics_endpoint_counts_requests_by_route(client):
    await client.get("/products/123456")
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as root:
        body = (await root.get("/metrics")).text
    assert 'lm_http_requests_total{method="GET",route="/api/v1/products/{product_id}",status="404"}' in body
    assert "lm_http_request_duration_seconds_bucket" in body
