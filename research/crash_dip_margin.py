"""大跌買跌最深：不預留現金、改用融資額外加碼（2026-12-05）。python -m research.crash_dip_margin"""
import numpy as np, pandas as pd
import research.crash_dip as cd
from pipeline import backtest as bt, rebound as rb
from research import fin_signals as fs, portfolio as pf
from research.robust_check import excl_mask
# 重用 crash_dip 的資料準備（簡化複製）
q = bt.load_quotes()[["date","code","adj","value"]]
adj = q.pivot(index="date", columns="code", values="adj")
near = adj/adj.rolling(250, min_periods=200).max()
liq = q.pivot(index="date", columns="code", values="value").rolling(20, min_periods=15).mean()
days = adj.index
cols = pd.DataFrame({"code": list(adj.columns)}); excl = set(cols.loc[excl_mask(cols).to_numpy(),"code"])
d = rb.indicators()
r, rs = fs.revenue()
m = pf.events_at_next_close(r.loc[rs["rev_accel"].fillna(False), ["code","deadline"]]); m = m[m["date"]>="2013-02-01"]
prev = {x: days[i-1] for i,x in enumerate(days) if i}
lk = lambda mat,dd,c: mat.at[prev[dd],c] if c in mat.columns and dd in prev else np.nan
m["score"]=[lk(near,x,c) for x,c in zip(m["date"],m["code"])]; m["liq"]=[lk(liq,x,c) for x,c in zip(m["date"],m["code"])]
m = m[(m["liq"].fillna(0)>=1e8)&~m["code"].isin(excl)].assign(score=lambda x: x["score"].fillna(-1))[["code","date","score"]]
em = pf.simulate(m,60,20,slip=0.003,start="2013-02-01")["_eq"]
for name in ("恐慌≥4＋距高點≤−15%","RSI≤20"):
    ev = rb._events(d, cd.SIGS[name](d).fillna(False).astype(bool))
    rows=[]
    for sd in [x for x in ev.index if x>=pd.Timestamp("2013-01-01")]:
        i = days.searchsorted(sd, side="right")
        if i>=len(days): continue
        s = near.loc[sd].dropna(); lq = liq.loc[sd].reindex(s.index); s = s[(lq>=1e8)&~s.index.isin(excl)]
        rows += [(c, days[i]) for c in s.nsmallest(20).index]
    dip = pd.DataFrame(rows, columns=["code","date"])
    rd = pf.simulate(dip,60,20,slip=0.003,start="2013-02-01")
    ed, inv = rd["_eq"], rd["_inv"]
    for k in (0.2, 0.3, 0.5):
        # 額外用融資買（借 k 倍本金，只有大跌後 60 天會用到），利息年 6.5% 只算有持股的日子
        dr_m = em.pct_change().fillna(0); dr_d = ed.pct_change().fillna(0)
        dr = dr_m + k*dr_d - k*inv.reindex(dr_d.index).fillna(0)*0.065/250
        eq = (1+dr).cumprod(); yrs=(eq.index[-1]-eq.index[0]).days/365.25
        yr = eq.groupby(eq.index.year).apply(lambda s: s.iloc[-1]/s.iloc[0]-1)
        print(f"{name} 大跌時額外用融資加碼 {k:.0%}：年化 {eq.iloc[-1]**(1/yrs)-1:+.1%} 回落 {(eq/eq.cummax()-1).min():+.0%}｜" + " ".join(f"{y%100:02d}:{v:+.0%}" for y,v in yr.items() if y in (2015,2018,2020,2022,2024,2025,2026)))
eq=em/em.iloc[0]; yrs=(eq.index[-1]-eq.index[0]).days/365.25
print(f"只做主力：年化 {eq.iloc[-1]**(1/yrs)-1:+.1%} 回落 {(eq/eq.cummax()-1).min():+.0%}")
