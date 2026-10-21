"""Métriques Prometheus : trafic, latence et erreurs par route, événements métier.

Exposées sur GET /metrics (non relayé par nginx : à scraper depuis le réseau
interne). En multi-workers, définir PROMETHEUS_MULTIPROC_DIR (cf. doc
prometheus_client) pour agréger les processus.
"""

import time

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

HTTP_REQUESTS = Counter("lm_http_requests_total", "Requêtes HTTP", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "lm_http_request_duration_seconds",
    "Durée des requêtes HTTP",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
DOMAIN_EVENTS = Counter("lm_domain_events_total", "Événements de domaine publiés", ["event"])
EVENT_HANDLER_FAILURES = Counter("lm_event_handler_failures_total", "Échecs d'abonnés", ["event"])


def _route_template(request: Request) -> str:
    # Gabarit (/products/{product_id}) plutôt que l'URL réelle : cardinalité bornée.
    route = request.scope.get("route")
    return getattr(route, "path", "unmatched")


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = _route_template(request)
            if route != "/metrics":
                HTTP_REQUESTS.labels(request.method, route, str(status)).inc()
                HTTP_LATENCY.labels(request.method, route).observe(time.perf_counter() - start)


def metrics_response() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
