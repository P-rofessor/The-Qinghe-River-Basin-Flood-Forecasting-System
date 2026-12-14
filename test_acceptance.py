import asyncio
import json
import pytest
from fastapi.testclient import TestClient
from uuid import uuid4
import service as s


@pytest.fixture
def client(monkeypatch):
    path = s.ROOT / (uuid4().hex + ".sqlite")
    monkeypatch.setenv("QINGHE_DB", str(path))
    try:
        with TestClient(s.app) as c:
            yield c
    finally:
        path.unlink(missing_ok=True)


def test_quality_history(client):
    before = client.post("/runs?event=event1").json()["flow"]
    for kind in ("正常", "负值", "缺测", "乱序"):
        data = (s.DATA / f"tests/data/event1_{kind}.csv").read_bytes()
        result = client.put("/events/event1", files={"file": data})
        assert result.status_code == (200 if kind == "正常" else 422)
    records = client.get("/quality").json()
    assert [r["status"] for r in records] == ["异常", "缺测", "异常", "正常"]
    assert "第" in records[1]["detail"]
    assert before == client.post("/runs?event=event1").json()["flow"]


def test_roll_forward(client):
    r = client.post("/runs?cutoff=5").json()
    a = r["assimilation"]
    assert a["steps"] == 6
    assert r["flow"][6] == pytest.approx(r["raw"][6]+a["c2"]*(r["observed"][5]-r["raw"][5]))
    snap = client.get("/runs/1/snapshot").json()
    snap["rows"][6][s.FLOW] += 500
    assert s.compute(snap)["flow"] == r["flow"]
    assert client.post("/runs/1/replay").json()["matches"]
    assert client.post("/runs?cutoff=9999").status_code == 422


def test_protections(client):
    assert client.delete("/plans/1").status_code == 409
    assert client.post("/plans", json={"name":"invalid","params":{}}).status_code == 422
    client.post("/runs")
    assert client.post("/runs/1/sign?signer=%20").status_code == 422


def test_sse(client):
    async def check():
        stream = (await s.alerts()).body_iterator
        r = client.post("/runs?event=event2").json()
        assert r["alert"] == 1
        msg = json.loads((await anext(stream)).removeprefix("data: "))
        assert msg["action"] == "警戒预警" and msg["ref"] == str(r["id"])
        await stream.aclose()
    asyncio.run(check())


def test_api_contract():
    assert s.app.openapi() == json.loads((s.ROOT/"openapi.json").read_text("utf8"))
