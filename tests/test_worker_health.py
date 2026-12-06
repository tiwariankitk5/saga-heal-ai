import logging

from saga import cloud_runtime as runtime


def test_worker_health_lifecycle(monkeypatch, caplog):
    monkeypatch.setattr(runtime, "_health", {})
    now = [100.0]
    monkeypatch.setattr(runtime.time, "monotonic", lambda: now[0])
    name = "kafka-payment"
    assert runtime.worker_health()[name] == "starting"
    runtime.heartbeat(name)
    assert runtime.worker_health()[name] == "ready"
    with caplog.at_level(logging.WARNING):
        runtime.worker_failure(name, RuntimeError("sensitive detail"))
    assert runtime.worker_health()[name] == "degraded"
    assert "sensitive detail" not in caplog.text
    assert name in caplog.text
    runtime.heartbeat(name)
    now[0] += 61
    assert runtime.worker_health()[name] == "stalled"