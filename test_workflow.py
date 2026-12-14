import time
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from service import app, DATA, ROOT, tick


import uuid
from pathlib import Path


def test_workflow(monkeypatch, request):
    database = ROOT / (uuid.uuid4().hex + ".sqlite")
    request.addfinalizer(lambda: database.unlink(missing_ok=True))
    monkeypatch.setenv("QINGHE_DB", str(database))
    with TestClient(app) as c:
        def post(url, **kwargs):
            response = c.post(url, **kwargs)
            assert response.status_code == 200, response.text
            return response.json()
        for f in (DATA/"tests/data").glob("*.csv"):
            response = c.put("/events/event1", files={"file":f.read_bytes()})
            assert response.status_code == (200 if "正常" in f.name else 422)
        r = post("/runs?event=event4")
        golden = pd.read_csv(ROOT/"golden/event4.csv")
        np.testing.assert_allclose(r["flow"], golden["Q率定"])
        pid = post("/plans",json={"name":"测试","params":c.get("/plans").json()[0]["params"]})["id"]
        post(f"/plans/{pid}/activate")
        assert c.delete("/plans/1").status_code==200
        result = post("/runs?cutoff=5")
        assert result["flow"][:5]==result["raw"][:5]
        assert np.isclose(result["flow"][5],result["observed"][5])
        assert post("/runs/1/sign?signer=test")["signed"]=="test"
        assert c.post("/runs/1/sign?signer=again").status_code==409
        assert post("/runs/1/replay")["matches"]
        ensemble = post("/ensemble")
        assert len(ensemble["members"])==15
        np.testing.assert_allclose(ensemble["members"]["S08"], result["raw"])
        assert c.put("/schedule?seconds=1").status_code==200
        time.sleep(1.05)
        tick()
        assert c.delete("/schedule").status_code==200
        assert any(r["action"]=="定时起报" for r in c.get("/audit").json())
        assert c.get("/").status_code==200

