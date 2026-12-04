from time import perf_counter

from fastapi import FastAPI, Request, Response
from prometheus_client import Counter, Histogram, CONTENT_TYPE_LATEST, generate_latest

REQUESTS = Counter("saga_requests_total", "HTTP requests", ["service", "outcome"])
LATENCY = Histogram("saga_request_duration_seconds", "HTTP duration", ["service"])


def instrument(app: FastAPI, service: str):
    @app.middleware("http")
    async def observe(request: Request, call_next):
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            REQUESTS.labels(service, f"{status // 100}xx").inc()
            LATENCY.labels(service).observe(perf_counter() - start)

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
