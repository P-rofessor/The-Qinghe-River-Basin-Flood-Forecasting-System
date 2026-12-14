"""Reproduce the Qinghe flood experiment. Run: python run.py"""
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parent
DATA = next(p for p in (ROOT / "data", ROOT.parent / "青河流域数据包-学生版") if p.is_dir())
OUT = ROOT / "results"
sys.path.insert(0, str(DATA))
import xaj_model as xaj
from data_validator import load_event

NAMES = xaj.PARAM_NAMES
STATES = "WU WL WD S QS QI QG".split()
TRAIN = ("event1", "event2", "event3")


def read_event(name):
    df, _ = load_event(DATA / "events" / f"{name}.csv", strict=True)
    row = pd.read_csv(DATA / "events_index.csv").set_index("场次编号").loc[name]
    state = {k: float(row[next(c for c in row.index if c.startswith("初始" + k + "("))]) for k in STATES}
    return df, state


def forward(event, params):
    """Scale permeable-land fluxes to basin area before routing."""
    df, state = event
    rain = df["面雨量P(mm)"].to_numpy()
    out = xaj.simulate(rain, df["蒸发皿EM(mm)"], params, state)
    imp = params["IM"]
    direct = imp * np.maximum(rain - out["E"], 0)
    qs, qi, qg = xaj.route((1-imp)*(out["RS_mm"]-direct)+direct,
                           (1-imp)*out["RI_mm"], (1-imp)*out["RG_mm"],
                           state["QS"], state["QI"], state["QG"], params)
    inlet = qs + qi + qg
    flow = xaj.muskingum(inlet, params["KE"], params["X"])
    evap = (1-imp)*out["E"] + imp*np.minimum(rain, out["E"])
    soil0 = sum(min(state[k], params[k+"M"]) for k in ("WU", "WL", "WD"))
    # Convert each linear reservoir's discharge state into storage depth.
    soil = (1-imp)*(out["W"] + out["S"])
    store = soil.copy()
    initial = (1-imp)*(soil0 + min(state["S"], params["SM"]))
    for key, series, coeff in [("QS", qs, "CS"), ("QI", qi, "CI"), ("QG", qg, "CG")]:
        factor = params[coeff]/(1-params[coeff])/xaj.U_CONV
        store += factor*series
        initial += factor*state[key]
    # Equivalent endpoint storage for the discrete Muskingum recursion.
    # The supplied first step sets outlet = inlet, hence zero channel change.
    k, x, dt = params["KE"], params["X"], xaj.DT_H
    channel = ((dt/2+k*x)*inlet + (k*(1-x)-dt/2)*flow)/(dt*xaj.U_CONV)
    store += channel
    initial += channel[0]
    delta = np.diff(store, prepend=initial)
    residual = rain-evap-flow/xaj.U_CONV-delta
    return flow, np.column_stack([rain, evap, flow/xaj.U_CONV, delta, residual])


def observed(event):
    return event[0]["实测流量Q(m3/s)"].to_numpy()


def errors(params, events):
    parts = []
    for event in events:
        obs = observed(event)
        parts.append((forward(event, params)[0]-obs)/np.linalg.norm(obs-obs.mean()))
    return np.concatenate(parts)


def save(frame, name):
    frame.to_csv(OUT / name, index=False, encoding="utf-8-sig")


def main():
    OUT.mkdir(exist_ok=True)
    table = pd.read_csv(DATA / "params_initial.csv").set_index("参数").loc[NAMES]
    base = table["参数值"].to_dict()
    bounds = table["参考范围"].str.split("~",expand=True).astype(float).to_numpy().T
    # Keep Muskingum weights nonnegative: X <= dt/(2*KE).
    # Optimize X as a fraction of its feasible upper bound.
    def unpack(v):
        p = dict(zip(NAMES, v))
        p["X"] *= min(.4, xaj.DT_H/(2*p["KE"]))
        return p
    bounds[1,-1] = 1.
    initial = np.array(list(base.values()))
    initial[-1] /= min(.4, xaj.DT_H/(2*base["KE"]))
    train = [read_event(name) for name in TRAIN]
    rng = np.random.default_rng(42)
    candidates = []
    for start in [initial, *rng.uniform(*bounds, size=(4,len(NAMES)))]:
        fit = least_squares(lambda v: errors(unpack(v), train), start, bounds=bounds,
                            max_nfev=65, ftol=2e-7, xtol=2e-7, x_scale="jac")
        candidates.append(dict(mean_dc=1-np.sum(fit.fun**2)/len(train), **unpack(fit.x)))
    ranked = pd.DataFrame(candidates).sort_values("mean_dc", ascending=False)
    save(ranked, "candidates.csv")
    best = ranked.iloc[0][NAMES].to_dict()
    save(pd.DataFrame({"参数":NAMES,"初值":list(base.values()),"率定值":[best[k] for k in NAMES]}),"params.csv")
    # Parameters are saved before opening the validation observations.
    metrics, balances = [], []
    plt.rcParams.update({"font.family":"Microsoft YaHei","axes.unicode_minus":False,"pdf.fonttype":42})
    fig, axes = plt.subplots(3,1,figsize=(7,7),sharex=True,layout="constrained")
    for i,(name,event) in enumerate(zip((*TRAIN,"event4"),[*train,read_event("event4")])):
        obs = observed(event)
        q, ledger = forward(event,best)
        before = forward(event,base)[0]
        dc = xaj.dc_coefficient(obs,q)
        dt = xaj.DT_H
        metrics.append([name,xaj.dc_coefficient(obs,before),xaj.rmse(obs,before),dc,xaj.rmse(obs,q),
                        obs.max(),q.max(),int(np.argmax(q)-np.argmax(obs))*dt,100*(q.sum()/obs.sum()-1)])
        balances.append([name,*ledger.sum(axis=0),np.max(np.abs(ledger[:,-1]))])
        assert np.max(np.abs(ledger[:,-1])) < 1e-8
        save(pd.DataFrame({"时间":event[0]["时间"],"Q观测":obs,"Q初值":before,"Q率定":q,
                           "平衡残差mm":ledger[:,-1]}),name+".csv")
        if i==3:
            vf, ax = plt.subplots(figsize=(7,3),layout="constrained")
        else:
            ax = axes[i]
        t = np.arange(len(q))*dt
        ax.plot(t,obs,"o-",color="#202d41",ms=2.8,label="实测")
        ax.plot(t,before,"--",color="#979797",lw=1.3,label="初值")
        ax.plot(t,q,color="#087f82",lw=1.6,label="率定参数")
        ax.set(title=f"{name}   DC = {dc:.4f}",ylabel="流量 (m³/s)")
        ax.grid(axis="y",alpha=.22)
        ax.legend(frameon=False,ncol=3,fontsize=8)
        if i>=2:
            ax.set_xlabel("距场次开始的时间 (h)")
    fig.savefig(OUT/"training.pdf")
    vf.savefig(OUT/"validation.pdf")
    plt.close("all")
    save(pd.DataFrame(metrics,columns="event initialDC initialRMSE DC RMSE obsPeak simPeak lagHours volumePct".split()),"metrics.csv")
    save(pd.DataFrame(balances,columns="event P E out dStore residual maxStepResidual".split()),"balance.csv")
    checks = []
    for key in ["K","B","SM","CS","CI","KE"]:
        lo, hi = bounds[:,NAMES.index(key)]
        for shift in [-.1,.1]:
            p = best.copy()
            p[key] = np.clip(p[key]*(1+shift),lo,hi)
            if p["KE"]*p["X"] > xaj.DT_H/2:
                p["KE"] = xaj.DT_H/(2*p["X"])
            checks.append([key,shift,p[key],1-np.sum(errors(p,train)**2)/3])
    save(pd.DataFrame(checks,columns=["parameter","change","value","meanDC"]),"sensitivity.csv")
    print(pd.read_csv(OUT/"metrics.csv").to_string(index=False))


if __name__ == "__main__":
    main()
