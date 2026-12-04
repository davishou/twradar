"""『大盤跌多少才算崩』換不同天數、門檻，結論會不會變（2026-12-05）
python -m research.crash_window
大盤＝全市場等權指數；跌幅＝今天 ÷ 近 N 日最高 − 1。股票條件：當天已公布的最新單月營收年增 ≥30%、20 日均成交 ≥2,000 萬、股價 ≥10 元。
看之後 250 日：曾漲 3 倍的機率、250 日後報酬中位、曾腰斬的比例；每 5 個交易日抽一次（2013/3~2025/12）。
另做『事件版』：大盤第一次跌破門檻那天（之前 60 日沒跌破過）收盤，買當天全部符合營收條件的股票，各抱 60 日／250 日。
"""
import numpy as np
import pandas as pd
from pipeline import backtest as bt
from research import squeeze as sq

f = sq.feats()
px, ew, val20 = f["px"], f["ew"], f["val20"]
days, cols = px.index, px.columns
yoy = sq.revenue_state(days, cols)["yoy"]
raw = bt.load_quotes()[["date", "code", "close"]].pivot(index="date", columns="code", values="close").reindex(index=days, columns=cols)
fmax = px[::-1].rolling(250, min_periods=60).max()[::-1].shift(-1) / px
fmin = px[::-1].rolling(250, min_periods=60).min()[::-1].shift(-1) / px
r250, r60 = px.shift(-250) / px, px.shift(-60) / px
i0, i1 = days.searchsorted(pd.Timestamp("2013-03-01")), days.searchsorted(pd.Timestamp("2025-12-31"), "right")
samp = np.arange(i0, i1, 5)
A = lambda m: np.asarray(m, dtype="float64")[samp]  # noqa: E731
ok = (A(val20) >= 2e7) & (A(raw) >= 10) & np.isfinite(A(px)) & np.isfinite(A(fmax))
good = ok & (A(yoy) >= 30)
H, D, R = A(fmax), A(fmin), A(r250)
def stat(m):
    return f"{m.sum():>8,} {np.mean(H[m] >= 3):>7.1%} {np.nanmedian(R[m]) - 1:>+8.0%} {np.mean(D[m] <= 0.5):>6.0%}"
print(f"{'大盤條件':<22}{'營收≥30%的股票：筆數':>10}{'漲3倍':>8}{'一年後中位':>8}{'腰斬':>6}   ｜ 不看營收：筆數  漲3倍  一年後中位 腰斬")
print(f"{'不管大盤（對照）':<22}{stat(good)}   ｜{stat(ok)}")
for n in (20, 60, 120, 250):
    dd = np.asarray(ew / ew.rolling(n, min_periods=int(n * 0.7)).max() - 1)[samp][:, None]
    for th in (0.10, 0.15, 0.20):
        c = dd <= -th
        print(f"{f'近 {n} 日高點跌 ≥{th:.0%}':<22}{stat(good & c)}   ｜{stat(ok & c)}")
print("\n--- 事件版：大盤第一次跌破門檻那天收盤，買全部營收年增 ≥30% 的股票（等權） ---")
P, Y, V = np.asarray(px, dtype="float64"), np.asarray(yoy, dtype="float64"), np.asarray(val20, dtype="float64")
RW = np.asarray(raw, dtype="float64")
for n, th in ((20, .10), (60, .10), (60, .15), (120, .15), (250, .20)):
    dd = np.asarray(ew / ew.rolling(n, min_periods=int(n * 0.7)).max() - 1)
    hit = dd <= -th
    ev = [t for t in range(i0, i1) if hit[t] and not hit[max(0, t - 60):t].any()]
    out = []
    for t in ev:
        m = (Y[t] >= 30) & (V[t] >= 2e7) & (RW[t] >= 10) & np.isfinite(P[t])
        a = np.nanmean(P[min(t + 60, len(P) - 1), m] / P[t, m]) - 1
        b = np.nanmean(P[min(t + 250, len(P) - 1), m] / P[t, m]) - 1 if t + 250 < len(P) else np.nan
        mk = np.nanmean(P[min(t + 250, len(P) - 1), np.isfinite(P[t])] / P[t, np.isfinite(P[t])]) - 1 if t + 250 < len(P) else np.nan
        out.append((days[t].date(), m.sum(), a, b, mk))
    o = pd.DataFrame(out, columns=["date", "n", "r60", "r250", "mkt250"])
    print(f"近 {n} 日高點跌 ≥{th:.0%}：{len(o)} 次；60 日平均 {o.r60.mean():+.1%}、250 日平均 {o.r250.mean():+.1%}（同期全市場 {o.mkt250.mean():+.1%}）；250 日賠錢的次數 {(o.r250 < 0).sum()}")
    print("   " + "、".join(f"{r.date}（{r.n}檔 {r.r250:+.0%}）" for r in o.itertuples()))
