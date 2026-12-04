"""大盤急殺後改買「跌最深」的股票，加進營收主力策略會不會更好？（2026-12-05）

平時：營收年增加速＋挑最接近一年高點（20 份、持有 60 日、20 日均成交 ≥ 1 億、排除營建金融）。
大跌：pipeline/rebound.py 的反彈訊號出現（同訊號 20 個交易日內只算一次），隔天收盤買
      20 日均成交 ≥ 1 億、離自己一年高點最遠的 N 檔（用前一天收盤判斷），持有 60 日。
兩邊共用 20 份資金，同一天大跌訊號優先（主力名單份數不夠就少買）。
成本：手續費 3 折＋證交稅＋每邊滑價 0.3%。2013/2 起（營收資料起點），另看 2005 起只做大跌買進的結果。

python -m research.crash_dip
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pipeline import backtest as bt
from pipeline import rebound as rb
from research import fin_signals as fs
from research import portfolio as pf
from research.robust_check import excl_mask

SLIP = 0.003
pf.BUY0, pf.SELL0 = 0.001425 * 0.3, 0.001425 * 0.3 + 0.003

SIGS = {
    "恐慌≥4＋距高點≤−15%": lambda d: (d["npanic"] >= 4) & (d["dd"] <= -0.15),
    "RSI≤20": lambda d: d["rsi"] <= 20,
    "20日急跌≥15%": lambda d: d["r20"] <= -0.15,
    "恐慌≥3後首次收紅站上5日線": lambda d: (d["npanic"].rolling(5).max() >= 3) & (d["close"] > d["close"].rolling(5).mean()) & (d["close"].diff() > 0),
}


def fmt(lab, res, a=None, b=None):
    t, c = res["trade"], res["curve"]
    s = f"{lab:40s} 年化 {c['cagr']:+.1%} 回落 {c['mdd']:+.0%}｜每筆 {t['mean']:+.1%} 賺錢 {t['win']:.0%}｜{res['n_trades']} 筆、持股 {res['invested']:.0%}"
    if a is not None:
        s += f"｜前 {a['cagr']:+.1%} 後 {b['cagr']:+.1%}"
    return s


def run(e, start="2013-02-01", slots=20):
    res = pf.simulate(e, 60, slots, slip=SLIP, start=start)
    a = pf.simulate(e, 60, slots, slip=SLIP, start=start, end="2019-12-31")["curve"]
    b = pf.simulate(e, 60, slots, slip=SLIP, start="2020-01-01")["curve"]
    return res, a, b


def main():
    q = bt.load_quotes()[["date", "code", "adj", "value"]]
    adj = q.pivot(index="date", columns="code", values="adj")
    near = adj / adj.rolling(250, min_periods=200).max()            # 當天收盤（下一天進場時已知）
    liq = q.pivot(index="date", columns="code", values="value").rolling(20, min_periods=15).mean()
    days = adj.index
    cols = pd.DataFrame({"code": list(adj.columns)})
    excl = set(cols.loc[excl_mask(cols).to_numpy(), "code"])          # 營建、金融
    d = rb.indicators()
    # 主力
    r, rs = fs.revenue()
    m = pf.events_at_next_close(r.loc[rs["rev_accel"].fillna(False), ["code", "deadline"]])
    m = m[m["date"] >= "2013-02-01"]
    prev = {x: days[i - 1] for i, x in enumerate(days) if i}
    look = lambda mat, dd, c: mat.at[prev[dd], c] if c in mat.columns and dd in prev else np.nan  # noqa: E731
    m["score"] = [look(near, x, c) for x, c in zip(m["date"], m["code"])]
    m["liq"] = [look(liq, x, c) for x, c in zip(m["date"], m["code"])]
    m = m[(m["liq"].fillna(0) >= 1e8) & ~m["code"].isin(excl)]
    m = m.assign(score=m["score"].fillna(-1))[["code", "date", "score"]]
    res, a, b = run(m)
    print(fmt("只做營收主力", res, a, b))
    # 另一種：大跌時把主力也換成跌最深（不預留現金）→ 用『大跌訊號後 60 日內的主力進場改挑跌最深』太複雜，先不做
    print("   每年：" + "  ".join(f"{y[2:]} {v:+.0%}" for y, v in res["yearly"].items()))
    for name, f in SIGS.items():
        ev = rb._events(d, f(d).fillna(False).astype(bool))
        sig_days = [x for x in ev.index if x >= pd.Timestamp("2005-03-01")]
        for N in (10, 20):
            rows = []
            for sd in sig_days:
                i = days.searchsorted(sd, side="right")
                if i >= len(days):
                    continue
                ent = days[i]
                s = near.loc[sd].dropna()
                lq = liq.loc[sd].reindex(s.index)
                s = s[(lq >= 1e8) & ~s.index.isin(excl)]
                for c in s.nsmallest(N).index:
                    rows.append((c, ent, 9.0))
            dip = pd.DataFrame(rows, columns=["code", "date", "score"])
            if N == 20:
                r0 = pf.simulate(dip, 60, 20, slip=SLIP, start="2005-03-01")
                yy = {y: v for y, v in r0["yearly"].items() if abs(v) > 0.001}
                print(f"\n== {name}：2005 起 {len(sig_days)} 次訊號（{', '.join(str(x.date()) for x in sig_days[-6:])} …）")
                print(fmt("  只做大跌買跌最深 20 檔（2005 起）", r0))
                print("     有出手的年份：" + "  ".join(f"{y[2:]} {v:+.0%}" for y, v in yy.items()))
                # 對照：同一天改買最接近高點／隨機
                alt = []
                for sd in sig_days:
                    i = days.searchsorted(sd, side="right")
                    if i >= len(days):
                        continue
                    s = near.loc[sd].dropna(); lq = liq.loc[sd].reindex(s.index)
                    s = s[(lq >= 1e8) & ~s.index.isin(excl)]
                    alt += [(c, days[i], 9.0) for c in s.nlargest(20).index]
                print(fmt("  對照：同一天改買最接近高點 20 檔", pf.simulate(pd.DataFrame(alt, columns=["code", "date", "score"]), 60, 20, slip=SLIP, start="2005-03-01")))
            if N != 20:
                continue
            # 分帳：主力用 w，預留 1−w 只等大跌（平常放現金），兩個帳戶各自滾、不互相挪
            em = pf.simulate(m, 60, 20, slip=SLIP, start="2013-02-01")["_eq"]
            ed = pf.simulate(dip, 60, 20, slip=SLIP, start="2013-02-01")["_eq"]
            for w in (1.0, 0.9, 0.8, 0.7):
                eq = w * em / em.iloc[0] + (1 - w) * ed / ed.iloc[0]
                yrs = (eq.index[-1] - eq.index[0]).days / 365.25
                cagr = eq.iloc[-1] ** (1 / yrs) - 1
                mdd = (eq / eq.cummax() - 1).min()
                e1 = eq[:"2019-12-31"]; e2 = eq["2020-01-01":]
                c1 = (e1.iloc[-1] / e1.iloc[0]) ** (365.25 / (e1.index[-1] - e1.index[0]).days) - 1
                c2 = (e2.iloc[-1] / e2.iloc[0]) ** (365.25 / (e2.index[-1] - e2.index[0]).days) - 1
                yr = eq.groupby(eq.index.year).apply(lambda s_: s_.iloc[-1] / s_.iloc[0] - 1)
                print(f"  主力 {w:.0%}＋預留 {1 - w:.0%} 等大跌：年化 {cagr:+.1%} 回落 {mdd:+.0%}｜前 {c1:+.1%} 後 {c2:+.1%}｜"
                      + " ".join(f"{y % 100:02d}:{v:+.0%}" for y, v in yr.items() if y in (2015, 2018, 2020, 2022, 2025, 2026)))


if __name__ == "__main__":
    main()
