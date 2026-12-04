"""大飆股逐檔拆解：一年內漲 3 倍以上的股票，起漲前後有什麼共同點（2026-12-05）

python -m research.bigwinner
飆股定義：從某天收盤（起漲點＝那段的最低收盤）算，250 個交易日內還原收盤曾 ≥3 倍。
  起漲點 2013/3 ~ 2025/12；起漲點 20 日均成交 ≥2,000 萬、股價 ≥10 元；同一檔漲完（創高後回檔 40% 或滿 250 日）才找下一段。
每段看「起漲初期」＝起漲點後 40 個交易日（約 2 個月）裡看得到的資料（營收照公布期限生效），和起漲點當天的位置。
對照組：全部同條件的股票×每 5 個交易日，假裝那天是起漲點、算同樣特徵 → 倍數＝飆股裡有這特徵的比例 ÷ 全體的比例。
也算「等到某個訊號出現才買，還剩多少漲幅」：訊號出現那天收盤 → 這段最高點。
"""
from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import pandas as pd
from pipeline import config
from research import squeeze as sq
from research.chips import mats

OUT = Path(__file__).parent / "out"
W = 40


def main():
    comp = json.loads((config.DATA_DIR / "state" / "companies.json").read_text())["data"]
    f = sq.feats()
    px, near, ret120, val20, volat, ew = f["px"], f["near"], f["ret120"], f["val20"], f["volat"], f["ew"]
    days, cols = px.index, px.columns
    rs = sq.revenue_state(days, cols)
    yoy, accel, rhigh = rs["yoy"], rs["accel"].fillna(0) > 0, rs["high"].fillna(0) > 0
    _, vol, _, tr, fo, fin, _ = mats()
    vol, tr, fo, fin = (x.reindex(index=days, columns=cols).astype("float32") for x in (vol, tr, fo, fin))
    raw = None
    from pipeline import backtest as bt
    q = bt.load_quotes()[["date", "code", "close"]]
    raw = q.pivot(index="date", columns="code", values="close").reindex(index=days, columns=cols)
    del q
    ewdd = (ew / ew.rolling(60, min_periods=40).max() - 1)
    newhi = near >= 0.999
    # 前瞻用的累計（W 日內）
    fw = lambda m: m[::-1].rolling(W, min_periods=1).sum()[::-1]   # noqa: E731  t..t+W-1
    fwmax = lambda m: m[::-1].rolling(W, min_periods=1).max()[::-1]  # noqa: E731
    T = {
        "tr": fw(tr.fillna(0)) / fw(vol.fillna(0)).replace(0, np.nan),
        "fo": fw(fo.fillna(0)) / fw(vol.fillna(0)).replace(0, np.nan),
        "trb": (tr.fillna(0) > 0).astype("float32").pipe(fw),
        "yoymax": fwmax(yoy), "acc": fwmax(accel.astype("float32")) > 0, "rhi": fwmax(rhigh.astype("float32")) > 0,
        "fin": fin.shift(-W) / fin - 1,
        "nh": fwmax(newhi.astype("float32")) > 0,
    }
    A = np.asarray(px, dtype="float64")
    i0, i1 = days.searchsorted(pd.Timestamp("2013-03-01")), days.searchsorted(pd.Timestamp("2025-12-31"), "right")
    eps = []
    for j, c in enumerate(cols):
        a = A[:, j]
        t = i0
        while t < i1:
            if not np.isfinite(a[t]) or val20.iat[t, j] < 2e7 or raw.iat[t, j] < 10:
                t += 1; continue
            fut = a[t + 1: t + 251]
            if not len(fut) or np.nanmax(fut) < 3 * a[t]:
                t += 1; continue
            # 起漲點：從 t 往後 60 日內，仍能在 250 日內漲 3 倍的最低點
            best = t
            for u in range(t, min(t + 60, i1)):
                if np.isfinite(a[u]) and a[u] < a[best] and val20.iat[u, j] >= 2e7 and np.nanmax(a[u + 1:u + 251]) >= 3 * a[u]:
                    best = u
            L = best
            seg = a[L:L + 251]
            k3 = int(np.argmax(seg >= 3 * a[L]))
            # 最高點：從 L 起，到第一次從高點回檔 40%（或 500 日）為止的最高收盤
            hi, hk = a[L], 0
            for k in range(1, min(500, len(a) - L)):
                v = a[L + k]
                if not np.isfinite(v): continue
                if v > hi: hi, hk = v, k
                elif v < 0.6 * hi and k > k3: break
            if k3 > 0 and c in comp:
                eps.append((c, L, k3, hk, hi / a[L]))
            t = L + max(hk, k3) + 1
    print(f"找到 {len(eps)} 段飆股（{len({e[0] for e in eps})} 檔）")
    rows = []
    for c, L, k3, hk, mult in eps:
        j = cols.get_loc(c)
        a = A[:, j]
        d = days[L]
        def first(mask, start=L, end=None):
            end = end or L + hk + 1
            idx = np.flatnonzero(np.asarray(mask.iloc[start:end, j], dtype=bool))
            return start + idx[0] if len(idx) else None
        e_nh = first(newhi, L + 1)
        e_acc = first(accel, L - 20)
        if e_acc is not None and e_acc < L: e_acc = L
        e_y30 = first(yoy >= 30, L - 20)
        if e_y30 is not None and e_y30 < L: e_y30 = L
        peak = a[L + hk]
        rem = lambda e: (peak / a[e]) if e is not None else np.nan   # noqa: E731
        rows.append(dict(
            code=c, name=(comp.get(c) or {}).get("name", ""), ind=(comp.get(c) or {}).get("industry", ""),
            start=d, low=raw.iat[L, j], days3=k3, peak_days=hk, mult=mult,
            near=near.iat[L, j], ret120=ret120.iat[L, j], volat=volat.iat[L, j], val20=val20.iat[L, j] / 1e8,
            ewdd=ewdd.iat[L], yoy0=yoy.iat[L, j], yoymax=T["yoymax"].iat[L, j], acc=T["acc"].iat[L, j], rhi=T["rhi"].iat[L, j],
            tr=T["tr"].iat[L, j], fo=T["fo"].iat[L, j], trb=T["trb"].iat[L, j], fin=T["fin"].iat[L, j], nh=T["nh"].iat[L, j],
            d_nh=(e_nh - L) if e_nh is not None else np.nan, rem_nh=rem(e_nh),
            d_acc=(e_acc - L) if e_acc is not None else np.nan, rem_acc=rem(e_acc),
            d_y30=(e_y30 - L) if e_y30 is not None else np.nan, rem_y30=rem(e_y30),
        ))
    E = pd.DataFrame(rows)
    # 對照組
    samp = np.arange(i0, i1, 5)
    def mat_at(m):
        return np.asarray(m, dtype="float64")[samp]
    ok = (mat_at(val20) >= 2e7) & (mat_at(raw) >= 10) & np.isfinite(mat_at(px))
    base = {k: mat_at(v)[ok] for k, v in dict(near=near, ret120=ret120, volat=volat, yoy0=yoy, yoymax=T["yoymax"], acc=T["acc"], rhi=T["rhi"],
                                                 tr=T["tr"], fo=T["fo"], trb=T["trb"], fin=T["fin"], nh=T["nh"]).items()}
    base["ewdd"] = np.broadcast_to(np.asarray(ewdd)[samp][:, None], ok.shape)[ok]
    base["val20"] = mat_at(val20)[ok] / 1e8
    out = []
    P = lambda s="": (print(s, flush=True), out.append(s))  # noqa: E731
    P(f"===== 大飆股（250 日內漲 ≥3 倍）{len(E)} 段、{E.code.nunique()} 檔；對照組 {ok.sum():,} 筆 =====")
    P(f"最後漲到（起漲點→最高）中位 {E.mult.median():.1f} 倍；到 3 倍中位 {E.days3.median():.0f} 個交易日；到最高點中位 {E.peak_days.median():.0f} 日")
    P("各年段數：" + "、".join(f"{y} {n}" for y, n in E.start.dt.year.value_counts().sort_index().items()))
    P("產業（段數）：" + "、".join(f"{k} {v}" for k, v in E.ind.value_counts().head(12).items()))
    conds = [
        ("起漲點當時營收年增 ≥30%（已公布的最新一月）", "yoy0", lambda x: x >= 30),
        ("起漲點當時營收年增 <0（還在衰退）", "yoy0", lambda x: x < 0),
        ("起漲後 2 個月內出現營收年增 ≥30%", "yoymax", lambda x: x >= 30),
        ("起漲後 2 個月內出現營收年增 ≥100%", "yoymax", lambda x: x >= 100),
        ("起漲後 2 個月內出現營收加速（主力策略訊號）", "acc", lambda x: x > 0),
        ("起漲後 2 個月內營收創 24 月新高且年增 ≥30%", "rhi", lambda x: x > 0),
        ("起漲後 2 個月投信買超 ≥ 成交量 2%", "tr", lambda x: x >= 0.02),
        ("起漲後 2 個月投信有買的天數 ≥15 天", "trb", lambda x: x >= 15),
        ("起漲後 2 個月外資買超 ≥ 成交量 5%", "fo", lambda x: x >= 0.05),
        ("起漲後 2 個月外資賣超（<0）", "fo", lambda x: x < 0),
        ("起漲後 2 個月融資增加 ≥30%", "fin", lambda x: x >= 0.3),
        ("起漲後 2 個月融資減少", "fin", lambda x: x < 0),
        ("起漲後 2 個月內創一年新高", "nh", lambda x: x > 0),
        ("起漲點離一年高點 ≥40%（被殺很深）", "near", lambda x: x <= 0.6),
        ("起漲點在一年高點 10% 內", "near", lambda x: x >= 0.9),
        ("起漲前 120 日跌 ≥30%", "ret120", lambda x: x <= -0.3),
        ("起漲點大盤（等權）離 60 日高點跌 ≥10%", "ewdd", lambda x: x <= -0.10),
        ("起漲點年化波動 ≥60%", "volat", lambda x: x >= 0.6),
        ("起漲點 20 日均成交 <1 億（小型股）", "val20", lambda x: x < 1),
        ("起漲點 20 日均成交 ≥5 億", "val20", lambda x: x >= 5),
    ]
    P(f"\n{'特徵':<36}{'飆股有':>8}{'全體有':>8}{'倍數':>7}")
    for lab, k, fn in conds:
        a_ = E[k].astype(float); b_ = base[k].astype(float)
        pa = fn(a_[np.isfinite(a_)]).mean(); pb = fn(b_[np.isfinite(b_)]).mean()
        P(f"{lab:<36}{pa:>8.0%}{pb:>8.0%}{pa / pb:>7.1f}")
    P("\n--- 等訊號出現才買：還剩多少（中位；從訊號當天收盤到這段最高點） ---")
    for lab, d, r in (("創一年新高", "d_nh", "rem_nh"), ("單月營收年增 ≥30% 公布", "d_y30", "rem_y30"), ("營收加速訊號", "d_acc", "rem_acc")):
        x = E[np.isfinite(E[r])]
        P(f"  {lab:<20} 有出現 {len(x) / len(E):.0%}；起漲後中位第 {x[d].median():.0f} 日出現；之後還能漲到 {x[r].median():.2f} 倍（四分位 {x[r].quantile(.25):.2f}~{x[r].quantile(.75):.2f}）；剩 ≥2 倍的比例 {(x[r] >= 2).mean():.0%}")
    P(f"  （對照：這些飆股從起漲點算中位 {E.mult.median():.1f} 倍）")
    # 反過來：當天看得到的條件 → 之後 250 日內漲 3 倍的機率、250 日後報酬、腰斬機率
    fmax = px[::-1].rolling(250, min_periods=60).max()[::-1].shift(-1)
    fmin = px[::-1].rolling(250, min_periods=60).min()[::-1].shift(-1)
    hit = mat_at(fmax / px)[ok]
    dn = mat_at(fmin / px)[ok]
    r250 = mat_at(px.shift(-250) / px)[ok]
    yr = np.broadcast_to(np.asarray(days[samp].year)[:, None], ok.shape)[ok]
    accn = mat_at(accel.astype("float32"))[ok] > 0
    known = {
        "全體": np.ones_like(hit, dtype=bool),
        "營收年增 ≥30%": base["yoy0"] >= 30,
        "營收加速（主力訊號當月）": accn,
        "前 120 日跌 ≥30%": base["ret120"] <= -0.3,
        "離一年高點 ≥40%": base["near"] <= 0.6,
        "大盤離 60 日高點跌 ≥10%": base["ewdd"] <= -0.10,
        "大盤跌 ≥10%＋營收年增 ≥30%": (base["ewdd"] <= -0.10) & (base["yoy0"] >= 30),
        "大盤跌 ≥10%＋離高點 ≥40%＋營收年增 ≥30%": (base["ewdd"] <= -0.10) & (base["near"] <= 0.6) & (base["yoy0"] >= 30),
        "個股前 120 日跌 ≥30%＋營收年增 ≥30%": (base["ret120"] <= -0.3) & (base["yoy0"] >= 30),
        "年化波動 ≥60%": base["volat"] >= 0.6,
        "在一年高點 10% 內＋營收年增 ≥30%": (base["near"] >= 0.9) & (base["yoy0"] >= 30),
        "20 日均成交 <1 億": base["val20"] < 1,
    }
    P("\n--- 反過來看：當天看得到的條件 → 之後 250 日內曾漲 3 倍的機率（同時看風險） ---")
    P(f"{'條件':<34}{'筆數':>9}{'漲3倍機率':>9}{'倍數':>6}{'一年後中位':>9}{'曾腰斬':>7}{'出現的年份（筆數最多的 3 年）':>16}")
    b0 = np.nanmean(hit[np.isfinite(hit)] >= 3)
    for lab, m in known.items():
        m = m & np.isfinite(hit)
        if m.sum() < 50: continue
        p3 = (hit[m] >= 3).mean()
        yrs = pd.Series(yr[m]).value_counts().head(3)
        P(f"{lab:<34}{m.sum():>9,}{p3:>9.1%}{p3 / b0:>6.1f}{np.nanmedian(r250[m]) - 1:>+9.0%}{(dn[m] <= 0.5).mean():>7.0%}   " + "、".join(f"{y}:{n:,}" for y, n in yrs.items()))
    E.to_pickle(OUT / "bigwinner.pkl")
    pd.to_pickle(base, OUT / "bigwinner_base.pkl")
    P("\n--- 逐檔（2023 年以後起漲，依倍數排序） ---")
    P("起漲日 代號 名稱 產業｜起漲價→倍數(到3倍天數)｜起漲當時營收年增→2個月內最高｜投信/外資買超占量｜融資變化｜離高點｜前120日｜大盤跌｜創新高後還剩")
    for r in E[E.start >= "2023-01-01"].sort_values("mult", ascending=False).itertuples():
        P(f"{r.start.date()} {r.code} {r.name} {r.ind}｜{r.low:.1f}→{r.mult:.1f}倍({r.days3}日)｜{r.yoy0:+.0f}%→{r.yoymax:+.0f}%｜{r.tr:+.1%}/{r.fo:+.1%}｜{r.fin:+.0%}｜{r.near:.0%}｜{r.ret120:+.0%}｜{r.ewdd:+.0%}｜{r.rem_nh:.1f}倍")
    (OUT / "bigwinner.txt").write_text("\n".join(out))


if __name__ == "__main__":
    main()
