"""Local single-process teaching service for the Qinghe basin."""
import asyncio
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager, contextmanager, closing, suppress
from hashlib import sha256
from io import BytesIO
import json
import logging
import os
import sqlite3
import time

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from run import DATA, ROOT, forward, load_event, np, pd, read_event

MODEL = sha256(b"".join(p.read_bytes().replace(b"\r\n", b"\n") for p in
                     (ROOT/"run.py", DATA/"xaj_model.py", ROOT/"service.py"))).hexdigest()
FLOW = "实测流量Q(m3/s)"
RAIN = "面雨量P(mm)"
LIMITS = pd.read_csv(DATA/"防汛特征值.csv").iloc[:, 2].tolist()
EVENTS = tuple(pd.read_csv(DATA/"events_index.csv")["场次编号"])
BOUNDS = pd.read_csv(DATA/"params_initial.csv").set_index("参数")["参考范围"]


@contextmanager
def transaction():
    with closing(sqlite3.connect(os.getenv("QINGHE_DB", ROOT/"forecast.sqlite"), timeout=30)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def audit(db, action, ref):
    db.execute("insert into audit(action,ref) values(?,?)", (action, str(ref)))


def initialize():
    with transaction() as db:
        for schema in [
            "quality(id integer primary key, at text default current_timestamp, event text, status text, detail text, digest text)",
            "events(name text primary key, csv blob, state text)",
            "plans(id integer primary key, name text, params text, active integer, deleted integer default 0)",
            "runs(id integer primary key, event text, plan integer, snapshot text, result text, signed text, created text default current_timestamp)",
            "audit(id integer primary key, at text default current_timestamp, action text, ref text)",
            "schedule(id integer primary key, event text, seconds integer, due real)"
        ]:
            db.execute("create table if not exists "+schema)
        for name in EVENTS:
            df, state = read_event(name)
            db.execute("insert or ignore into events values(?,?,?)",
                       (name, df.to_csv(index=False).encode(), json.dumps(state)))
        if not db.execute("select 1 from plans").fetchone():
            params = pd.read_csv(ROOT/"calibrated.csv").set_index("参数")["率定值"].to_dict()
            db.execute("insert into plans(name,params,active) values(?,?,1)", ("一期率定", json.dumps(params)))


def tick():
    with transaction() as db:
        job = db.execute("select * from schedule where due<=?", (time.time(),)).fetchone()
        if job:
            forecast(db, job["event"], None, "定时起报")
            db.execute("update schedule set due=?", (time.time()+job["seconds"],))


async def worker():
    while True:
        try:
            await asyncio.to_thread(tick)
        except Exception:
            logging.exception("Scheduled forecast failed")
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app):
    initialize()
    task = asyncio.create_task(worker())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(title="青河流域洪水预报系统", lifespan=lifespan)


def row(db, sql, args=()):
    found = db.execute(sql, args).fetchone()
    if found is None:
        raise HTTPException(404, "记录不存在")
    return found


def compute(s):
    df = pd.DataFrame(s["rows"])
    q, _ = forward((df, s["state"]), s["params"])
    raw = q.copy()
    i = s["cutoff"]
    if i is not None:
        # Assimilate each available outlet state. For fixed inflow, the
        # Muskingum recursion propagates state differences by C2 exactly.
        k = s["params"]["KE"] * (1 - s["params"]["X"])
        c2 = (k - 3) / (k + 3)  # half of the six-hour time step
        delta = 0.0
        observed = df[FLOW].to_numpy()
        for t in range(len(q)):
            predicted = raw[t] + c2 * delta
            updated = observed[t] if t <= i else max(0.0, predicted)
            delta = updated - raw[t]
            if t >= i:
                q[t] = updated
    peak = int(q.argmax())
    return dict(assimilation=None if i is None else dict(steps=i+1, outlet=float(q[i]), c2=c2), times=df["时间"].tolist(), observed=df[FLOW].tolist(), raw=raw.tolist(),
                flow=q.tolist(), peak=float(q[peak]), peak_time=df["时间"].iloc[peak],
                alert=sum(int(q[peak]>=limit) for limit in s["limits"]))


def forecast(db, event, cutoff, action):
    e = row(db, "select * from events where name=?", (event,))
    p = row(db, "select * from plans where active=1")
    df = pd.read_csv(BytesIO(e["csv"]))
    if cutoff is not None and not 0 <= cutoff < len(df):
        raise HTTPException(422, "校正时段越界")
    snap = dict(rows=df.to_dict("records"), state=json.loads(e["state"]), params=json.loads(p["params"]),
                cutoff=cutoff, model=MODEL, limits=LIMITS)
    result = compute(snap)
    rid = db.execute("insert into runs(event,plan,snapshot,result) values(?,?,?,?)",
                     (event,p["id"],json.dumps(snap),json.dumps(result))).lastrowid
    audit(db, action, rid)
    if result["alert"]:
        audit(db, ["正常","警戒","保证"][result["alert"]]+"预警", rid)
    return dict(id=rid, **result)


@app.get("/")
def home():
    return FileResponse(ROOT/"index.html")


@app.get("/events")
def events():
    return EVENTS


@app.get("/quality")
def quality():
    """Most recent CSV quality checks, newest first."""
    with transaction() as db:
        return [dict(r) for r in db.execute("select * from quality order by id desc limit 100")]


def record_quality(db, event, content, status, detail):
    db.execute("insert into quality(event,status,detail,digest) values(?,?,?,?)",
               (event, status, detail, sha256(content).hexdigest()))
    audit(db, "质控" + status, event)


@app.put("/events/{event}")
def ingest(event: str, file: UploadFile = File(...)):
    if event not in EVENTS:
        raise HTTPException(422, "请选择已有初始状态的场次")
    content = file.file.read()
    try:
        df, _ = load_event(BytesIO(content), strict=True)
        from data_validator import REQUIRED_COLUMNS
        if df.empty or df["时间"].isna().any() or not np.isfinite(df[REQUIRED_COLUMNS[1:]].to_numpy(float)).all():
            raise ValueError("时序为空或含无效观测")
    except (ValueError, TypeError) as err:
        with transaction() as db:
            record_quality(db, event, content, "缺测" if "缺测" in str(err) else "异常", str(err))
        raise HTTPException(422, str(err)) from err
    with transaction() as db:
        db.execute("update events set csv=? where name=?", (content,event))
        record_quality(db, event, content, "正常", f"{len(df)} 个时段")
        audit(db,"数据入库",event)
    return {"rows": len(df)}


@app.post("/runs")
def start(event: str="event2", cutoff: int | None=None):
    with transaction() as db:
        return forecast(db,event,cutoff,"手动起报")


@app.get("/runs")
def history():
    with transaction() as db:
        return [dict(r) for r in db.execute("select id,event,plan,created,signed from runs order by id desc")]


@app.get("/runs/{rid}")
def detail(rid: int):
    with transaction() as db:
        r = row(db,"select * from runs where id=?", (rid,))
        return dict(id=rid, event=r["event"], plan=r["plan"], signed=r["signed"], **json.loads(r["result"]))


@app.post("/runs/{rid}/sign")
def sign(rid: int, signer: str=Query(min_length=1)):
    if not signer.strip():
        raise HTTPException(422,"签发人不能为空")
    with transaction() as db:
        r = row(db,"select signed from runs where id=?", (rid,))
        if r["signed"]:
            raise HTTPException(409,"产品已签发")
        db.execute("update runs set signed=? where id=?", (signer,rid))
        audit(db,"产品签发 "+signer,rid)
    return detail(rid)


@app.get("/runs/{rid}/snapshot")
def snapshot(rid: int):
    with transaction() as db:
        return json.loads(row(db,"select snapshot from runs where id=?", (rid,))[0])


@app.post("/runs/{rid}/replay")
def replay(rid: int):
    with transaction() as db:
        r = row(db,"select snapshot,result from runs where id=?", (rid,))
        s = json.loads(r["snapshot"])
        if s["model"] != MODEL:
            raise HTTPException(409,"请切换到快照对应的代码版本回放")
        result = compute(s)
        audit(db,"回放",rid)
        return dict(matches=result==json.loads(r["result"]), **result)


class Plan(BaseModel):
    name: str = Field(min_length=1)
    params: dict[str,float]


@app.get("/plans")
def plans():
    with transaction() as db:
        return [dict(id=r["id"], name=r["name"], active=bool(r["active"]), params=json.loads(r["params"]))
                for r in db.execute("select * from plans where deleted=0")]


@app.post("/plans")
def add(plan: Plan):
    p = plan.params
    if set(p)!=set(BOUNDS.index):
        raise HTTPException(422,"参数名不完整或含未知参数")
    for k, span in BOUNDS.items():
        lo,hi = map(float,span.split("~"))
        if not lo <= p[k] <= hi:
            raise HTTPException(422,k+" 超出参考范围")
    if p["KE"]*p["X"]>3 or p["KE"]*(1-p["X"])<3:
        raise HTTPException(422,"河道演算系数越界")
    with transaction() as db:
        pid = db.execute("insert into plans(name,params,active) values(?,?,0)",
                         (plan.name,json.dumps(p))).lastrowid
        audit(db,"新建方案版本",pid)
    return {"id":pid}


@app.post("/plans/{pid}/activate")
def activate(pid: int):
    with transaction() as db:
        row(db,"select id from plans where id=? and deleted=0",(pid,))
        db.execute("update plans set active=(id=?)",(pid,))
        audit(db,"切换方案",pid)
    return {"active":pid}


@app.delete("/plans/{pid}")
def remove(pid: int):
    with transaction() as db:
        if row(db,"select active from plans where id=? and deleted=0",(pid,))[0]:
            raise HTTPException(409,"先切换当前方案")
        db.execute("update plans set deleted=1 where id=?",(pid,))
        audit(db,"删除方案",pid)
    return {"deleted":pid}


@app.get("/audit")
def records(after: int=0):
    with transaction() as db:
        return [dict(r) for r in db.execute("select * from audit where id>? order by id",(after,))]


@app.put("/schedule")
def schedule(event: str="event2", seconds: int=Query(default=3600,ge=1)):
    with transaction() as db:
        row(db,"select name from events where name=?",(event,))
        db.execute("insert or replace into schedule values(1,?,?,?)",(event,seconds,time.time()+seconds))
        audit(db,"设置定时起报",event)
    return {"event":event,"seconds":seconds}


@app.delete("/schedule")
def cancel():
    with transaction() as db:
        db.execute("delete from schedule")
        audit(db,"关闭定时起报","")
    return {"enabled":False}


def scenario(job):
    df, state, params, sid, factor, shift = job
    frame = df.copy()
    cols = [c for c in frame if c.startswith("P_") or c == RAIN]
    frame[cols] = df[cols].shift(int(shift), fill_value=0) * factor
    return sid, forward((frame, state), params)[0].tolist()


@app.post("/ensemble")
def ensemble():
    scenarios = pd.read_csv(DATA/"集合预报情景.csv")
    with transaction() as db:
        e = row(db,"select * from events where name='event2'")
        p = row(db,"select * from plans where active=1")
        df = pd.read_csv(BytesIO(e["csv"]))
    jobs = [(df, json.loads(e["state"]), json.loads(p["params"]), sid, factor, shift)
            for sid, _, factor, shift, _ in scenarios.itertuples(index=False, name=None)]
    import multiprocessing
    try:
        with ProcessPoolExecutor(max_workers=3, mp_context=multiprocessing.get_context("spawn")) as pool:
            members = dict(pool.map(scenario, jobs))
        backend = "process"
    except PermissionError:
        # Restricted Windows environments can deny multiprocessing pipes.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as pool:
            members = dict(pool.map(scenario, jobs))
        backend = "thread"
    with transaction() as db:
        matrix = np.array(list(members.values()))
        audit(db,"集合预报",p["id"])
        return dict(backend=backend,plan=p["id"],times=df["时间"].tolist(),members=members,
                    quantiles=dict(zip(["P10","P50","P90"],np.percentile(matrix,[10,50,90],axis=0).tolist())),
                    exceedance=[float(np.mean(matrix.max(axis=1)>=lim)) for lim in LIMITS])

@app.get("/alerts/stream")
async def alerts():
    """Stream alerts raised after connection to local subscribers."""
    from fastapi.responses import StreamingResponse
    with transaction() as db:
        cursor = db.execute("select coalesce(max(id),0) from audit").fetchone()[0]

    async def stream():
        last = cursor
        while True:
            rows = await asyncio.to_thread(records,last)
            for entry in rows:
                last = entry["id"]
                if entry["action"].endswith("预警"):
                    yield "data: "+json.dumps(entry,ensure_ascii=False)+"\n\n"
            yield ": connected\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(stream(),media_type="text/event-stream")
