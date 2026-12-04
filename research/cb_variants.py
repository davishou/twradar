"""CB 訊號的三種做法比較（2026-12-05）：買 CB（免證交稅）、買 CBAS（槓桿）、改買對應股票

同一批訊號（pipeline/cbsig.py），隔天收盤進場、資金 10 份、持有 20／60 日、手續費 3 折：
  CB    ：CB 實際免證交稅；每邊滑價 0.5%。
  CBAS  ：權利金 ＝ CB 價 − 債券價值（面額 100 按剩餘年限、年利率 2% 折現，近似拆解利率），最低 0.5 元；
          CB 漲 1 元權利金就漲 1 元，最多賠光權利金。成本：每邊 0.5 元（約滑價＋手續費，以 CB 面額計），
          換算成權利金的百分比（平均槓桿越高，成本占比越大）。
  股票  ：訊號 CB 的標的股；股票手續費＋證交稅 0.3%＋每邊滑價 0.3%。
python -m research.cb_variants [panel 快取檔]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline import cbsig
from research import cb_portfolio as cp
from research import cb_signals as cs
from research import portfolio as pf

DISC = 0.3
RATE = 0.02
LONG = [k for k, _, kind, *_ in cbsig.SIGNALS if kind == "多"] + ["new6"]


def fees(tax: float):
    pf.BUY0, pf.SELL0 = 0.001425 * DISC, 0.001425 * DISC + tax


def bh_sim(V: pd.DataFrame, e: pd.DataFrame, hold: int, slots: int = 10, start=None, end=None, seed: int = 0) -> dict:
    """買進就抱（不每天再平衡）：每筆用當時總資產的 1/slots 買，價值跟著自己的價格走，到期或下市出場。
    e：code、date、cin（進場成本比例）、cout（出場成本比例）。回傳年化、最大回落、每筆報酬。"""
    days = V.index
    if start is not None:
        days = days[days >= pd.Timestamp(start)]
    if end is not None:
        days = days[days <= pd.Timestamp(end)]
    Vd = V.reindex(days)
    col = {c: j for j, c in enumerate(Vd.columns)}
    arr = Vd.to_numpy()
    di = {d: i for i, d in enumerate(days)}
    e = e[e["code"].isin(col) & e["date"].isin(di)].sample(frac=1, random_state=seed).sort_values("date", kind="stable")
    by_day: dict[int, list] = {}
    for r in e.itertuples():
        by_day.setdefault(di[r.date], []).append(r)
    cash, opens, eq, trades = 1.0, [], [], []
    for i in range(len(days)):
        # 出場
        keep = []
        for p in opens:
            j = p["j"]
            v = arr[i, j]
            last_ok = p["last"] if not np.isfinite(v) else v
            p["last"] = last_ok
            done = i >= p["exit_i"] or (i + 1 < len(days) and not np.isfinite(arr[i + 1, j]) and not np.isfinite(arr[min(i + 5, len(days) - 1), j]))
            if done:
                val = p["amt"] * p["last"] / p["p0"] * (1 - p["cout"])
                cash += val
                trades.append(val / p["cost"] - 1)
            else:
                keep.append(p)
        opens = keep
        tot = cash + sum(p["amt"] * p["last"] / p["p0"] for p in opens)
        # 進場（收盤買）
        for r in by_day.get(i, []):
            if len(opens) >= slots:
                break
            j = col[r.code]
            p0 = arr[i, j]
            if not np.isfinite(p0) or p0 <= 0:
                continue
            amt = min(cash, tot / slots)
            if amt <= 0:
                break
            cash -= amt
            opens.append({"j": j, "p0": p0, "last": p0, "amt": amt * (1 - r.cin), "cost": amt, "cout": r.cout, "exit_i": i + hold})
        eq.append(cash + sum(p["amt"] * p["last"] / p["p0"] for p in opens))
    eq = pd.Series(eq, index=days)
    yrs = (days[-1] - days[0]).days / 365.25
    tr = np.array(trades) if trades else np.array([np.nan])
    yearly = eq.groupby(eq.index.year).apply(lambda s: s.iloc[-1] / s.iloc[0] - 1)
    return {"cagr": float(eq.iloc[-1] ** (1 / yrs) - 1), "mdd": float((eq / eq.cummax() - 1).min()),
            "mean": float(np.nanmean(tr)), "med": float(np.nanmedian(tr)), "win": float(np.nanmean(tr > 0)),
            "payoff": round(float(tr[tr > 0].mean() / -tr[tr <= 0].mean()), 2) if (tr > 0).any() and (tr <= 0).any() else None,
            "n": int(len(trades)), "yearly": {str(y): round(float(v), 4) for y, v in yearly.items()}}


def run2(label, e, hold, V, start):
    r = bh_sim(V, e, hold, start=start)
    a = bh_sim(V, e, hold, start=start, end="2022-06-30")
    b = bh_sim(V, e, hold, start="2022-07-01")
    return {"label": label, "hold": hold, **r, "early": a["cagr"], "late": b["cagr"]}


def run(label, e, hold, mats, slip, start):
    res = pf.simulate(e, hold, 10, slip=slip, mats=mats, start=start)
    a = pf.simulate(e, hold, 10, slip=slip, mats=mats, start=start, end="2022-06-30")["curve"]
    b = pf.simulate(e, hold, 10, slip=slip, mats=mats, start="2022-07-01")["curve"]
    t, c = res["trade"], res["curve"]
    return {"label": label, "hold": hold, "cagr": c["cagr"], "mdd": c["mdd"], "early": a["cagr"], "late": b["cagr"],
            "mean": t["mean"], "med": t["med"], "win": t["win"], "payoff": t["payoff"], "n": res["n_trades"], "yearly": res["yearly"]}


def main():
    cache = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if cache and cache.exists():
        q = pd.read_pickle(cache)
    else:
        q = cs.panel()
        if cache:
            q.to_pickle(cache)
    ev = cs.events(q)
    cb_m = cp.cb_mats(q)
    days = cb_m[0].index
    i = days.searchsorted(ev["date"].values, side="right")
    ok = i < len(days)
    ev = ev[ok].assign(date=days[i[ok]])
    start = str(ev["date"].min().date())
    # CBAS：權利金矩陣
    px = q.pivot(index="date", columns="code", values="price").sort_index()
    yrs = q.pivot(index="date", columns="code", values="yrs").sort_index().ffill()
    floor = 100 / (1 + RATE) ** yrs.clip(lower=0).fillna(0)
    prem = (px - floor).clip(lower=0.5).where(px.notna())
    pr = prem.pct_change(fill_method=None).clip(-0.95, 5)
    cbas_m = ((1 + pr.fillna(0)).cumprod().where(prem.notna()), pr)
    stats = []
    # 價格矩陣：CB 用原始價格（ffill 到下市），股票用還原價（截異常跳動）
    cbV = cb_m[0]
    stV = pf.prices()[0]
    fee_in, fee_out_cb, fee_out_st = 0.001425 * DISC, 0.001425 * DISC, 0.001425 * DISC + 0.003
    for k in LONG:
        e = ev[ev["sig"] == k]
        name = next(n for kk, n, *_ in cbsig.SIGNALS if kk == k)
        pm = [prem.at[d, c] if d in prem.index and c in prem.columns else np.nan for d, c in zip(e["date"], e["code"])]
        cp_ = [px.at[d, c] if d in px.index and c in px.columns else np.nan for d, c in zip(e["date"], e["code"])]
        e = e.assign(prem=pm, cbpx=cp_)
        ok_cbas = e["prem"] >= 3                                   # 權利金太小（CB 價貼近債券價值）實際很難成交，排除
        lev = (e.loc[ok_cbas, "cbpx"] / e.loc[ok_cbas, "prem"])
        print(f"\n== {name}：{len(e)} 次（CBAS 可做 {int(ok_cbas.sum())} 次），CBAS 槓桿中位數 {lev.median():.1f} 倍")
        ecb = e[["code", "date"]].assign(cin=fee_in + 0.005, cout=fee_out_cb + 0.005)
        ecbas = e.loc[ok_cbas, ["code", "date"]].assign(cin=(0.5 / e.loc[ok_cbas, "prem"]).clip(upper=0.2).values,
                                                      cout=(0.5 / e.loc[ok_cbas, "prem"]).clip(upper=0.2).values)
        est = e[["scode", "date"]].rename(columns={"scode": "code"}).assign(cin=fee_in + 0.003, cout=fee_out_st + 0.003)
        for hold in (20, 60):
            rs = [run2("買 CB（免稅）", ecb, hold, cbV, start), run2("買 CBAS", ecbas, hold, prem, start), run2("買對應股票", est, hold, stV, start)]
            for r in rs:
                print(f"  持有{hold}日 {r['label']:8s} 年化 {r['cagr']:+.1%} 回落 {r['mdd']:+.0%}｜前 {r['early']:+.1%} 後 {r['late']:+.1%}"
                      f"｜每筆 {r['mean']:+.1%} 中位 {r['med']:+.1%} 賺錢 {r['win']:.0%} 盈虧比 {r['payoff']}｜{r['n']} 筆")
                stats.append({"sig": k, "name": name, "lev": round(float(lev.median()), 1) if len(lev) else None, **r})
        print("  持有60日每年：")
        for r in [x for x in stats if x["sig"] == k and x["hold"] == 60]:
            print(f"    {r['label']:8s} " + "  ".join(f"{a[2:]} {v:+.0%}" for a, v in r["yearly"].items()))
    out = Path(__file__).parent / "out" / "cb_variants.json"
    out.parent.mkdir(exist_ok=True)
    import json
    out.write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    fees(0.003)


if __name__ == "__main__":
    main()
