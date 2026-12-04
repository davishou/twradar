"""CB 策略統一用「年化報酬」：每個鄭大訊號都實際模擬買賣、算資金曲線（2026-12-05）

和回測總表（#/bt）同一套算法（research/portfolio.simulate）：
  - 訊號隔天收盤進場，資金 10 份，同天訊號太多隨機挑；持有 20 或 60 個交易日。
  - 做多訊號＝買 CB；CB 中途下市（贖回、轉換完、到期、賣回）用最後價出場。
  - 警訊（CB 先破底、跌破面額）＝照他的做法放空標的股票；「上市第 6 天」原本是提醒別急著買，也算買 CB 的結果給參考。
  - 成本：手續費原價 0.1425%×2＋證交稅 0.3%（CB 實際免稅，偏保守）＋每邊滑價 0.5%；同時算 3 折手續費的版本。
  - 前段 2017~2022/6、後段 2022/7~今。
判定（和回測總表一致）：成立＝年化 ≥ 5% 且前後段都賺；部分＝年化 > 0 但不穩；不成立＝年化 ≤ 0。

python -m research.cb_annual      → data/state/cb_sig.json 的 port（網站 CB 策略頁、回測總表都讀它）
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from pipeline import cbsig, store
from research import cb_portfolio as cp
from research import cb_signals as cs
from research import portfolio as pf

SLIP = 0.005
SPLIT = "2022-07-01"
SHORT = {"cblow", "below100"}          # 警訊：放空標的股


def _fees(disc: float):
    pf.BUY0, pf.SELL0 = 0.001425 * disc, 0.001425 * disc + 0.003


def _one(e: pd.DataFrame, hold: int, mats, start: str) -> dict:
    res = pf.simulate(e, hold, 10, slip=SLIP, mats=mats, start=start)
    a = pf.simulate(e, hold, 10, slip=SLIP, mats=mats, start=start, end="2022-06-30")["curve"]
    b = pf.simulate(e, hold, 10, slip=SLIP, mats=mats, start=SPLIT)["curve"]
    t, c = res["trade"], res["curve"]
    yrs = (pd.Timestamp(res["range"][1]) - pd.Timestamp(res["range"][0])).days / 365.25
    return {"cagr": c["cagr"], "mdd": c["mdd"], "early": a["cagr"], "late": b["cagr"], "n": res["n_trades"],
            "per_year": round(res["n_trades"] / yrs, 1), "invested": res["invested"],
            "mean": t["mean"], "med": t["med"], "win": t["win"], "payoff": t["payoff"], "yearly": res["yearly"]}


def verdict(x: dict) -> str:
    if x["cagr"] is None or x["cagr"] <= 0:
        return "不成立"
    return "成立" if x["cagr"] >= 0.05 and (x["early"] or 0) > 0 and (x["late"] or 0) > 0 else "部分"


def main():
    q = cs.panel()
    ev = cs.events(q)
    cb_m = cp.cb_mats(q)
    days = cb_m[0].index
    i = days.searchsorted(ev["date"].values, side="right")
    ok = i < len(days)
    ev = ev[ok].assign(date=days[i[ok]])
    start = str(ev["date"].min().date())
    # 放空股票：用股票還原價的反向每日報酬
    spx, sr, _, _ = pf.prices()
    short_m = ((1 - sr.fillna(0)).cumprod().where(spx.notna()), -sr)
    d = days[days >= start]
    first = pd.Series(d).groupby([d.year, d.month]).first().values
    base = q[q["date"].isin(first) & (q["price"] <= 120)][["code", "date"]]
    base = base.assign(date=days[days.searchsorted(base["date"].values, side="right").clip(max=len(days) - 1)])
    out = {}
    jobs = [("_base", base, cb_m)] + [
        (k, (ev[ev["sig"] == k][["scode", "date"]].rename(columns={"scode": "code"}) if k in SHORT else ev[ev["sig"] == k][["code", "date"]]),
         short_m if k in SHORT else cb_m) for k, *_ in cbsig.SIGNALS]
    for k, e, mats in jobs:
        r = {"side": "放空股票" if k in SHORT else "買 CB"}
        for disc, tag in ((1.0, ""), (0.3, "_d3")):
            _fees(disc)
            for hold in (20, 60):
                r[f"h{hold}{tag}"] = _one(e, hold, mats, start)
        best = "h60" if r["h60"]["cagr"] >= r["h20"]["cagr"] else "h20"
        r["best"] = best
        r["verdict"] = verdict(r[best])
        out[k] = r
        x = r[best + "_d3"]
        print(f"{k:9s} {r['side']} 持有{best[1:]}日 3折：年化 {x['cagr']:+.1%} 回落 {x['mdd']:+.0%} 前 {x['early']:+.1%} 後 {x['late']:+.1%} "
              f"每筆 {x['mean']:+.1%} 賺錢 {x['win']:.0%} 每年 {x['per_year']} 次 → {r['verdict']}")
    _fees(1.0)
    st = store.state(cbsig.STATE, {}) or {}
    st["port"] = out
    st["port_range"] = [start, str(days[-1].date())]
    st["port_updated"] = date.today().isoformat()
    store.save_state(cbsig.STATE, st)
    cbsig.run()
    return out


if __name__ == "__main__":
    main()
