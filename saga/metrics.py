from prometheus_client import Counter, Histogram
REQUESTS=Counter('saga_requests_total','HTTP requests',['service','outcome'])
LATENCY=Histogram('saga_request_duration_seconds','HTTP duration',['service'])
