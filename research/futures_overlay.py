"""大跌反彈訊號出現時，用台指期加碼（做多）60 個交易日；過熱時放空避險。疊加在營收主力上（2026-12-05）

台指期用加權指數每日漲跌近似（未計逆價差、轉倉；每次進出扣 0.05% 成本）。加碼倍數＝期貨名目金額 ÷ 總資金。
python -m research.futures_overlay
"""
import numpy as np
import pandas as pd

import research.crash_dip as cd
from pipeline import backtest as bt
from pipeline import rebound as rb
from research import fin_signals as fs
from research import portfolio as pf
from research.robust_check import excl_mask


def main():
    q = bt.load_quotes()[["date", "code", "adj", "value"]]
    adj = q.pivot(index="date", columns="code", values="adj")
    near = adj / adj.rolling(250, min_periods=200).max()
    liq = q.pivot(index="date", columns="code", values="value").rolling(20, min_periods=15).mean()
    days = adj.index
    cols = pd.DataFrame({"code": list(adj.columns)})
    excl = set(cols.loc[excl_mask(cols).to_numpy(), "code"])
    d = rb.indicators()
    c = d["close"]
    d["bias240"] = c / c.rolling(240).mean() - 1
    r, rs = fs.revenue()
    m = pf.events_at_next_close(r.loc[rs["rev_accel"].fillna(False), ["code", "deadline"]])
    m = m[m["date"] >= "2013-02-01"]
    prev = {x: days[i - 1] for i, x in enumerate(days) if i}
    lk = lambda mat, dd, cc: mat.at[prev[dd], cc] if cc in mat.columns and dd in prev else np.nan  # noqa: E731
    m["score"] = [lk(near, x, cc) for x, cc in zip(m["date"], m["code"])]
    m["liq"] = [lk(liq, x, cc) for x, cc in zip(m["date"], m["code"])]
    m = m[(m["liq"].fillna(0) >= 1e8) & ~m["code"].isin(excl)].assign(score=lambda x: x["score"].fillna(-1))[["code", "date", "score"]]
    em = pf.simulate(m, 60, 20, slip=0.003, start="2013-02-01")["_eq"]
    base = em.pct_change().fillna(0)
    tx = c.reindex(em.index).ffill().pct_change().fillna(0)

    def overlay(sig, k, hold=60, side=1):
        pos = pd.Series(0.0, index=em.index)
        ev = rb._events(d, sig.fillna(False).astype(bool))
        n = 0
        for sd in ev.index:
            if sd < em.index[0]:
                continue
            i = em.index.searchsorted(sd, side="right")
            if i >= len(em):
                continue
            pos.iloc[i + 1:i + 1 + hold] = side * k      # 隔天收盤進場，之後的日報酬算進來
            pos.iloc[i] = pos.iloc[i]
            n += 1
        chg = pos.diff().abs().fillna(0)
        return pos * tx - chg * 0.0005, n

    def stat(dr):
        eq = (1 + dr).cumprod()
        yrs = (eq.index[-1] - eq.index[0]).days / 365.25
        yr = eq.groupby(eq.index.year).apply(lambda s: s.iloc[-1] / s.iloc[0] - 1)
        return eq.iloc[-1] ** (1 / yrs) - 1, (eq / eq.cummax() - 1).min(), yr

    cg, mdd, yr = stat(base)
    print(f"只做營收主力：年化 {cg:+.1%} 回落 {mdd:+.0%}")
    sigs = {"恐慌≥4＋距高點≤−15%": cd.SIGS["恐慌≥4＋距高點≤−15%"](d), "RSI≤20": d["rsi"] <= 20,
            "恐慌≥3後首次收紅站上5日線": cd.SIGS["恐慌≥3後首次收紅站上5日線"](d), "20日急跌≥15%": d["r20"] <= -0.15}
    for name, s in sigs.items():
        for k in (0.5, 1.0, 2.0):
            ov, n = overlay(s, k)
            cg, mdd, yr = stat(base + ov)
            print(f"{name}（2013 起 {n} 次）期貨加碼 {k:.1f} 倍 60 日：年化 {cg:+.1%} 回落 {mdd:+.0%}｜"
                  + " ".join(f"{y % 100:02d}:{v:+.0%}" for y, v in yr.items() if y in (2015, 2018, 2020, 2022, 2024, 2025, 2026)))
    print("\n== 過熱時放空期貨避險（20 日）")
    for name, s in {"RSI≥85": d["rsi"] >= 85, "年線乖離≥25%": d["bias240"] >= 0.25, "RSI≥80": d["rsi"] >= 80}.items():
        ov, n = overlay(s, 1.0, hold=20, side=-1)
        cg, mdd, yr = stat(base + ov)
        print(f"{name}（2013 起 {n} 次）放空 1 倍 20 日：年化 {cg:+.1%} 回落 {mdd:+.0%}")
    # 加碼個別事件：每次 60 日加權漲跌
    print("\n== 恐慌≥4＋距高點≤−15% 每一次（隔天收盤進場、持有 60 個交易日的加權漲跌）")
    ev = rb._events(d, sigs["恐慌≥4＋距高點≤−15%"].fillna(False).astype(bool))
    for sd, row in ev.iterrows():
        print(f"  {sd.date()}  距高點 {row['dd']:+.0%}  之後 60 日 {row['f60']:+.1%}  期間最低 {row['low60']:+.1%}" if pd.notna(row["f60"]) else f"  {sd.date()}  距高點 {row['dd']:+.0%}  （未滿 60 日）")


if __name__ == "__main__":
    main()
