"""台光電（2383）股票期貨：2025/4/9 收盤 100 萬進場，抱到 2026/6/26（2026-12-05）

python -m research.emc_fut
沿用 river_lev.sim：每天收盤看，盤中最低點權益數低於維持保證金＝追繳並砍到原始保證金撐得住的口數。
假設小型契約（100 股／口）；損益用還原報酬（除息時期交所調整契約）。每月換倉一次。
保證金級距：一級 13.5%／10.35%、三級 20.25%／15.53%（高波動股常被調高）。
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from research.river_lev import sim, stock_series

CAP = 1_000_000.0


def run(s, a, b, lev, tol, im=0.135, mm=0.1035, ledger=None):
    m = (s.index >= a) & (s.index <= b)
    c, r, lr = s["close"].to_numpy()[m], s["r"].to_numpy()[m], s["lowr"].to_numpy()[m]
    r = r.copy(); r[0] = 0.0; lr = lr.copy(); lr[0] = 1.0
    roll = pd.Series(s.index[m]).dt.month.diff().fillna(0).ne(0).to_numpy()
    return sim(c, r, lr, np.ones(m.sum()), lev, lev, tol, mult=100, im=im, mm=mm, roll_mask=roll, start=CAP, ledger=ledger), s.index[m]


def main():
    s = stock_series("2383")
    A, B = "2025-04-09", "2026-06-26"
    px = s.loc[A:B]
    print(f"台光電 {A} 收盤 {px.close.iloc[0]:.0f} → {B} {px.close.iloc[-1]:.0f}；含息報酬 {px.adj.iloc[-1] / px.adj.iloc[0]:.2f} 倍")
    dd = px.adj / px.adj.cummax() - 1
    print(f"期間最大回檔（收盤）{dd.min():+.0%}（{dd.idxmin().date()}）；盤中更深")
    # 回檔清單
    peak, out, cur = px.adj.iloc[0], [], None
    for d, v in px.adj.items():
        if v > peak:
            if cur and cur[2] <= -0.15: out.append(cur)
            peak, cur = v, None
        else:
            x = v / peak - 1
            if cur is None or x < cur[2]: cur = (px.adj[:d].idxmax(), d, x)
    if cur and cur[2] <= -0.15: out.append(cur)
    for p0, p1, x in out:
        print(f"  回檔 {p0.date()} {s.close[p0]:.0f} → {p1.date()} {s.close[p1]:.0f}（{x:+.0%}）")
    cases = [("1 倍（等於買現股）", 1, 0.5), ("2 倍、偏離 0.5 倍才調", 2, 0.5), ("3 倍、偏離 0.5 倍才調", 3, 0.5),
             ("4 倍、偏離 0.5 倍才調", 4, 0.5), ("5 倍、偏離 0.5 倍才調", 5, 0.5),
             ("一開始買滿、之後不加不減", 7.4, 1e9), ("一直加到滿（每天補到 7.4 倍）", 7.4, 0)]
    for tag, im, mm in (("保證金一級 13.5%", 0.135, 0.1035), ("保證金三級 20.25%", 0.2025, 0.1553)):
        print(f"\n--- {tag} ---")
        for name, lev, tol in cases:
            lev2 = min(lev, 1 / im)
            (e, mn, mdd, calls, mx, tr), _ = run(s, A, B, lev2, tol, im, mm)
            print(f"  {name:<26} 100 萬 → {e:>14,.0f}（{e / CAP:6.1f} 倍）最低 {mn:>10,.0f} 回落 {mdd:+.0%} 追繳 {calls} 次 最高槓桿 {mx:4.1f} 倍 交易 {tr} 次")
    print("\n--- 換個進場日（同樣抱到 2026/6/26，一級保證金） ---")
    for a in ("2024-10-01", "2025-01-02", "2025-03-03", "2025-04-09", "2025-05-02", "2025-07-01", "2025-10-01", "2026-01-02"):
        row = [f"{a} 收盤 {s.close[s.index >= a].iloc[0]:>5.0f}"]
        for lev, tol in ((1, 0.5), (2, 0.5), (3, 0.5), (7.4, 1e9), (7.4, 0)):
            (e, mn, mdd, calls, mx, tr), _ = run(s, a, B, lev, tol)
            row.append(f"{e / CAP:6.1f}x{'*' if calls else ' '}")
        print("  " + " ".join(row))
    print("  欄位：1 倍／2 倍／3 倍／買滿不動／一直加滿；* ＝被追繳過")
    led = []
    (e, *_), idx = run(s, A, B, 3, 0.5, ledger=led)
    print("\n--- 3 倍的實際操作紀錄（每次調整：日期、收盤、口數、權益數、部位市值） ---")
    for i, k, lots, eq, val in led:
        print(f"  {idx[i].date()} {s.close[idx[i]]:>6.0f} {k} → {lots:>4} 口 權益 {eq:>13,.0f} 部位 {val:>14,.0f} 槓桿 {val / eq:.1f}")


if __name__ == "__main__":
    main()
