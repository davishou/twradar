"""飆股起漲前後的毛利率／營益率變化（bigwinner 的補充；PYTHONPATH=. python research/bigwinner_gm.py）
起漲點前 60 日 ~ 後 120 日之間公布的季報：缺貨訊號（毛利率年增 ≥3 點＋營收年增 ≥20%）、毛利率跳升、毛利率年增 ≥3 點、營益率年增 ≥3 點。
對照：隨機 6,000 個股票×日。"""
import numpy as np, pandas as pd
from research import fin_signals as fs, squeeze as sq
E=pd.read_pickle('research/out/bigwinner.pkl')
f,sig=fs.fin()
f=f.assign(sh=sig['shortage'].fillna(False), gj=sig['gm_jump'].fillna(False))
f['gmy']=f.gm-f.gm_4
px=sq.feats()['px']; days=px.index
def win(code,d0,a=-60,b=120):
    x=f[(f.code==code)]
    i=days.searchsorted(d0); lo=days[max(i+a,0)]; hi=days[min(i+b,len(days)-1)]
    return x[(x.deadline>lo)&(x.deadline<=hi)]
res=[]
for r in E.itertuples():
    w=win(r.code,r.start)
    res.append((w.sh.any(), w.gj.any(), (w.gmy>=3).any(), (w.om-w.om_4>=3).any()))
R=np.array(res); print('飆股', R.mean(0).round(2), len(E))
# base: random 3000 stock-days
rng=np.random.default_rng(0); codes=px.columns
bs=[]
fx=f.groupby('code')
for _ in range(6000):
    c=codes[rng.integers(len(codes))]; d=days[rng.integers(days.searchsorted(pd.Timestamp('2013-03-01')),days.searchsorted(pd.Timestamp('2025-12-01')))]
    if not np.isfinite(px.at[d,c]) or c not in fx.groups: continue
    w=win(c,d); 
    if len(w)==0: continue
    bs.append((w.sh.any(), w.gj.any(), (w.gmy>=3).any(), (w.om-w.om_4>=3).any()))
B=np.array(bs); print('全體', B.mean(0).round(2), len(B)); print('倍數',(R.mean(0)/B.mean(0)).round(1))
