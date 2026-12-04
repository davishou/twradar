"""本益比 ÷ 營收成長率（『營收版 PEG』）有沒有用（2026-12-05）
python -m research.pe_revg   （先跑過 research.psg_bt 產生 out/psg_table.pkl）
每月營收公布期限後第一個交易日收盤，2014~2026、成交 ≥1 億、排除營建金融；本益比 >0、成長 >0 才算。
營收成長三種：單月年增 g1、近 3 月年增 g3、近 12 月年增 g12。看之後 60 日贏全市場（等權）。
『放緩』：在近 3 月營收年增 ≥30% 的股票裡，比 3 個月前的 PE÷g3 高很多（≥1.5 倍）／營收年增比 3 個月前少 ≥20 個百分點。
"""
from pathlib import Path
import numpy as np
import pandas as pd

OUT = Path(__file__).parent / "out"


def line(lab, s):
    s = s.dropna()
    if len(s) < 100:
        return f"  {lab:<34} n={len(s):>6}"
    t = s.mean() / s.std() * np.sqrt(len(s))
    return f"  {lab:<34} n={len(s):>6,} 60日贏全市場 {s.mean():+.1%}（t={t:4.1f}）贏的比例 {(s > 0).mean():.0%}"


def main():
    e = pd.read_pickle(OUT / "psg_table.pkl").sort_values(["code", "date"])
    out = []
    P = lambda s="": (print(s, flush=True), out.append(s))  # noqa: E731
    for g in ("g1", "g3", "g12"):
        e[f"pr_{g}"] = np.where((e.pe > 0) & (e[g] > 0), e.pe / (e[g] * 100), np.nan)
    P("===== 一、本益比 ÷ 營收成長，每月分 5 組（第 1 組＝最低＝最便宜） =====")
    for g, lab in (("g1", "單月營收年增"), ("g3", "近 3 月營收年增"), ("g12", "近 12 月營收年增")):
        P(f"--- 本益比 ÷ {lab} ---")
        k = f"pr_{g}"
        x = e.dropna(subset=[k, "x60"]).copy()
        x["q"] = x.groupby("date")[k].transform(lambda s: pd.qcut(s.rank(method="first"), 5, labels=False) + 1)
        for q in range(1, 6):
            y = x[x.q == q]
            P(line(f"第 {q} 組（中位 {y[k].median():.2f}）", y.x60))
    P("\n對照：原本的 PEG（本益比 ÷ EPS 成長）最低組 −0.4%、最高組 +1.6%（psg_bt）")
    P("\n===== 二、能不能提早看到『成長放緩』（近 3 月營收年增 ≥30% 的股票） =====")
    g = e.groupby("code")
    e["pr3_3"] = g["pr_g3"].shift(3)
    e["g3_3"] = g["g3"].shift(3)
    e["ym_3"] = g["ym"].shift(3)
    ok3 = (e.ym - e.ym_3).map(lambda d: getattr(d, "n", np.nan)) == 3
    hi = e[(e.g3 >= 0.3) & ok3]
    P(line("全部（近 3 月年增 ≥30%）", hi.x60))
    P(line("PE÷營收成長 比 3 個月前高 ≥1.5 倍", hi[hi.pr_g3 >= 1.5 * hi.pr3_3].x60))
    P(line("PE÷營收成長 比 3 個月前低", hi[hi.pr_g3 < hi.pr3_3].x60))
    P(line("營收年增比 3 個月前少 ≥20 個百分點", hi[hi.g3 <= hi.g3_3 - 0.2].x60))
    P(line("營收年增比 3 個月前多 ≥20 個百分點", hi[hi.g3 >= hi.g3_3 + 0.2].x60))
    P(line("PE÷營收成長 >2（貴）", hi[hi.pr_g3 > 2].x60))
    P(line("PE÷營收成長 <0.5（便宜）", hi[hi.pr_g3 < 0.5].x60))
    (OUT / "pe_revg.txt").write_text("\n".join(out))


if __name__ == "__main__":
    main()
