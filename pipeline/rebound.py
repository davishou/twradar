"""大盤下殺：跌到什麼階段，之後反彈的機率高？（頁面 #/rebound）

用加權指數（1997/7 起，已用證交所官方資料修正）與長期資料庫（2004 起的全市場個股、融資），
每天算一組「下殺程度」指標，統計歷史上同樣情況之後 5／20／60 個交易日加權指數的表現：
  漲的機率、平均與中位數報酬、進場後最多還會再跌多少（之後 60 日內最低點）。

指標
  dd      距 250 日（約一年）最高點跌了幾 %             ← 主要的「階段」
  r20     近 20 個交易日漲跌                             ← 跌得多快
  bias60  收盤距 60 日均線（季線）幾 %
  rsi     14 日 RSI
  downs   連續下跌天數
  above20 收盤站上自己 20 日均線的股票比例（2004 起）  ← 市場寬度
  ld      跌停家數（2015/6 前跌停 7%）
  fin20   融資餘額（估算金額）20 日變化（2004 起）      ← 散戶斷頭、去槓桿
  vix     美國 VIX（全球恐慌）
恐慌訊號（每一個都是歷史上反彈前常見的極端值）：20 日跌 ≥10%、季線乖離 ≤ −10%、RSI ≤ 25、
  站上 20 日線 ≤ 10%、跌停 ≥ 全市場 5%、融資 20 日減 ≥ 10%、VIX ≥ 30。

python -m pipeline.rebound          算歷史統計＋今天的位置 → data/state/rebound.json、site/data/rebound.json
只在 history 工作跑（要讀 data/archive 全部個股；排程每晚一次）。需要 pandas。
"""
from __future__ import annotations

import logging
import sys
from datetime import date

import numpy as np
import pandas as pd

from . import config, store
from .util import write_json

log = logging.getLogger(__name__)
ARCH = config.ROOT / "data" / "archive"
OUT = config.OUT_DIR / "rebound.json"
STATE = "rebound"
HZ = (5, 20, 60)

STAGES = [   # (key, 名稱, 距一年高點下限, 上限)
    ("s0", "正常", -0.05, 9),
    ("s1", "回檔", -0.10, -0.05),
    ("s2", "修正", -0.15, -0.10),
    ("s3", "深度修正", -0.20, -0.15),
    ("s4", "空頭", -0.30, -0.20),
    ("s5", "崩盤", -9, -0.30),
]
PANIC = [   # (key, 名稱, 說明, 判斷)
    ("r20", "20 日跌 ≥ 10%", "一個月內急跌一成以上", lambda x: x["r20"] <= -0.10),
    ("bias60", "季線乖離 ≤ −10%", "收盤比 60 日均線低一成以上", lambda x: x["bias60"] <= -0.10),
    ("rsi", "RSI ≤ 25", "14 日 RSI 超賣", lambda x: x["rsi"] <= 25),
    ("above20", "站上 20 日線 ≤ 10%", "九成以上股票跌破自己的月線", lambda x: x["above20"] <= 0.10),
    ("ld", "跌停 ≥ 5%", "跌停家數達全市場 5% 以上", lambda x: x["ldpct"] >= 0.05),
    ("fin20", "融資 20 日減 ≥ 10%", "散戶斷頭、去槓桿", lambda x: x["fin20"] <= -0.10),
    ("vix", "VIX ≥ 30", "美股恐慌指數高", lambda x: x["vix"] >= 30),
]


def _mkt(name: str) -> pd.DataFrame:
    fr = [pd.read_csv(p, parse_dates=["date"]) for p in sorted((ARCH / "mkt" / name).glob("*.csv"))]
    return pd.concat(fr).drop_duplicates("date", keep="last").set_index("date").sort_index()


def _breadth() -> pd.DataFrame:
    """每天：站上 20 日線比例、跌停家數比例、融資餘額估算金額（2004 起）"""
    from . import backtest as bt
    q = bt.load_quotes()[["date", "code", "close", "adj", "ref"]].sort_values(["code", "date"])
    q["ma20"] = q.groupby("code", sort=False)["adj"].transform(lambda s: s.rolling(20, min_periods=20).mean())
    q["above"] = (q["adj"] > q["ma20"]).where(q["ma20"].notna())
    lim = np.where(q["date"] >= pd.Timestamp("2015-06-01"), 0.1, 0.07)
    q["isld"] = (q["ref"] > 0) & (q["close"] <= q["ref"] * (1 - lim) * 1.005)
    g = q.groupby("date")
    out = pd.DataFrame({"above20": g["above"].mean(), "ldpct": g["isld"].mean(), "ldn": g["isld"].sum(), "n": g.size()})
    # 融資：每檔融資餘額（張）× 收盤 × 1000
    fr = []
    for p in sorted((ARCH / "margin").glob("*/*.csv.gz")):
        m = pd.read_csv(p, dtype={"code": str}, usecols=["code", "fin_bal"])
        m["date"] = pd.Timestamp(p.name[:10])
        fr.append(m)
    m = pd.concat(fr).merge(q[["date", "code", "close"]], on=["date", "code"], how="inner")
    m["amt"] = pd.to_numeric(m["fin_bal"], errors="coerce") * m["close"] * 1000
    out["fin"] = m.groupby("date")["amt"].sum().reindex(out.index)
    return out


def indicators() -> pd.DataFrame:
    tx = _mkt("taiex")
    c = tx["close"].astype(float)
    d = pd.DataFrame({"close": c})
    d["hi250"] = c.rolling(250, min_periods=60).max()
    d["dd"] = c / d["hi250"] - 1
    d["r20"] = c / c.shift(20) - 1
    d["bias60"] = c / c.rolling(60).mean() - 1
    ch = c.diff()
    up = ch.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-ch.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    d["rsi"] = 100 - 100 / (1 + up / dn)
    neg = (ch < 0).astype(int)
    d["downs"] = neg.groupby((neg == 0).cumsum()).cumsum()
    try:
        b = _breadth()
        d = d.join(b, how="left")
        d["fin20"] = d["fin"] / d["fin"].shift(20) - 1
    except Exception as e:  # noqa: BLE001
        log.warning("寬度／融資算不出來：%s", e)
        for k in ("above20", "ldpct", "ldn", "n", "fin", "fin20"):
            d[k] = np.nan
    vix = _mkt("vix")["close"].astype(float)
    d["vix"] = vix.reindex(d.index, method="ffill")
    for n in HZ:
        d[f"f{n}"] = c.shift(-n) / c - 1
    # 進場後 60 日內最低點（還會再跌多少）
    lo = c[::-1].rolling(60, min_periods=1).min()[::-1].shift(-1)
    d["low60"] = lo / c - 1
    d["npanic"] = sum(f(d).fillna(False).astype(int) for _, _, _, f in PANIC)
    return d


def _stat(g: pd.DataFrame) -> dict:
    out = {"days": int(len(g))}
    # 不同事件次數：同一段下跌（相隔 20 個交易日以內）只算一次
    idx = g.index
    pos = pd.Series(range(len(idx)), index=idx)
    out["episodes"] = int(((g.index.to_series().diff().dt.days.fillna(999)) > 30).sum())
    for n in HZ:
        x = g[f"f{n}"].dropna()
        out[f"n{n}"] = int(len(x))
        out[f"up{n}"] = None if len(x) < 5 else round(float((x > 0).mean()), 3)
        out[f"mean{n}"] = None if len(x) < 5 else round(float(x.mean()), 4)
        out[f"med{n}"] = None if len(x) < 5 else round(float(x.median()), 4)
    lo = g["low60"].dropna()
    out["low60_med"] = None if len(lo) < 5 else round(float(lo.median()), 4)
    out["low60_p10"] = None if len(lo) < 5 else round(float(lo.quantile(0.1)), 4)
    del pos
    return out


SIGNALS = [   # 反彈訊號：(key, 名稱, 說明, 判斷)
    ("dd15", "第一次跌到距一年高點 −15%", "從一年高點跌了 15%", lambda x: x["dd"] <= -0.15),
    ("dd20", "第一次跌到距一年高點 −20%", "從一年高點跌了 20%（俗稱進入空頭）", lambda x: x["dd"] <= -0.20),
    ("dd25", "第一次跌到距一年高點 −25%", "", lambda x: x["dd"] <= -0.25),
    ("r15", "20 日急跌 ≥ 15%", "一個月內跌 15% 以上（急殺）", lambda x: x["r20"] <= -0.15),
    ("r10", "20 日跌 ≥ 10%", "", lambda x: x["r20"] <= -0.10),
    ("rsi25", "RSI ≤ 25", "14 日 RSI 超賣", lambda x: x["rsi"] <= 25),
    ("rsi20", "RSI ≤ 20", "極度超賣", lambda x: x["rsi"] <= 20),
    ("rsiback", "RSI 由 ≤25 回到 ≥35", "超賣後開始回升（確認型，買得比較晚但再跌較少）",
     lambda x: (x["rsi"] >= 35) & (x["rsi"].rolling(10).min() <= 25)),
    ("bias12", "季線乖離 ≤ −12%", "", lambda x: x["bias60"] <= -0.12),
    ("br5", "站上 20 日線 ≤ 5%", "95% 以上股票跌破月線", lambda x: x["above20"] <= 0.05),
    ("ld5", "跌停 ≥ 5%", "跌停家數達全市場 5%", lambda x: x["ldpct"] >= 0.05),
    ("fin10", "融資 20 日減 ≥ 10%", "", lambda x: x["fin20"] <= -0.10),
    ("vix40", "VIX ≥ 40", "美股極度恐慌", lambda x: x["vix"] >= 40),
    ("p3", "恐慌訊號 ≥ 3 個", "下方 7 個恐慌訊號同時亮 3 個以上", lambda x: x["npanic"] >= 3),
    ("p4dd", "恐慌訊號 ≥ 4 個＋距高點 ≤ −15%", "跌深而且恐慌", lambda x: (x["npanic"] >= 4) & (x["dd"] <= -0.15)),
    ("p3up", "恐慌 ≥ 3 後首次收紅站上 5 日線", "恐慌後第一天轉強（確認型）",
     lambda x: (x["npanic"].rolling(5).max() >= 3) & (x["close"] > x["close"].rolling(5).mean()) & (x["close"].diff() > 0)),
]


def _events(d: pd.DataFrame, m: pd.Series, gap: int = 20) -> pd.DataFrame:
    idx, last = [], -10 ** 9
    for i, v in enumerate(m.to_numpy()):
        if v and i - last > gap:
            idx.append(i)
        if v:
            last = i
    return d.iloc[idx]


def _stat_ev(e: pd.DataFrame) -> dict:
    out = {"n": int(len(e))}
    for n in HZ:
        x = e[f"f{n}"].dropna()
        out[f"n{n}"] = int(len(x))
        out[f"up{n}"] = None if len(x) < 3 else round(float((x > 0).mean()), 3)
        out[f"mean{n}"] = None if len(x) < 3 else round(float(x.mean()), 4)
        out[f"med{n}"] = None if len(x) < 3 else round(float(x.median()), 4)
    lo = e["low60"].dropna()
    out["low60_med"] = None if len(lo) < 3 else round(float(lo.median()), 4)
    out["low60_p10"] = None if len(lo) < 3 else round(float(lo.quantile(0.1)), 4)
    out["dates"] = [[str(i.date()), None if pd.isna(r["f20"]) else round(float(r["f20"]), 4), None if pd.isna(r["f60"]) else round(float(r["f60"]), 4),
                     None if pd.isna(r["low60"]) else round(float(r["low60"]), 4)] for i, r in e.iterrows()]
    return out


def build() -> dict:
    d = indicators()
    v = d[d["f60"].notna() | True]
    base = _stat(d[d["f20"].notna()])
    stages = []
    for key, name, lo, hi in STAGES:
        g = d[(d["dd"] > lo) & (d["dd"] <= hi)] if key != "s0" else d[d["dd"] > lo]
        stages.append({"key": key, "name": name, "lo": lo, "hi": hi, **_stat(g)})
    # 階段 × 恐慌訊號數（只看距高點跌 10% 以上）
    deep = d[d["dd"] <= -0.10]
    combo = []
    for k in (0, 1, 2, 3, 4):
        g = deep[deep["npanic"] >= k] if k == 4 else deep[deep["npanic"] == k]
        combo.append({"k": k, "label": f"{k} 個以上" if k == 4 else f"{k} 個", **_stat(g)})
    panic = []
    for key, name, desc, f in PANIC:
        m = f(d).fillna(False).astype(bool)
        has = d[key if key != "ld" else "ldpct"].notna()
        g = d[m & has]
        panic.append({"key": key, "name": name, "desc": desc, "since": str(d.index[has.values.argmax()].date()) if has.any() else None, **_stat(g)})
    # 下跌事件：距一年高點跌到 ≥ 15% 的每一段（回到距一年高點 5% 以內才算結束）
    eps, c = [], d["close"]
    arr, dates, ddv = c.to_numpy(), d.index, d["dd"].to_numpy()
    j, nn, prev_end = 0, len(arr), 0
    while j < nn:
        if not (ddv[j] <= -0.15):
            j += 1
            continue
        w0 = max(prev_end, j - 250)                       # 上一段結束後才算新的高點
        peak_i = int(np.argmax(arr[w0:j + 1])) + w0
        end = next((k for k in range(j, nn) if ddv[k] > -0.05), None)
        stop = end if end is not None else nn
        bot = j + int(np.argmin(arr[j:stop]))
        bot = min(bot, peak_i + int(np.argmin(arr[peak_i:stop])))
        pk = arr[peak_i]
        first = lambda th: next((k for k in range(peak_i, stop) if arr[k] / pk - 1 <= th), None)  # noqa: E731
        e = {"peak": str(dates[peak_i].date()), "peak_px": round(float(pk), 0),
             "bottom": str(dates[bot].date()), "bottom_px": round(float(arr[bot]), 0),
             "depth": round(float(arr[bot] / pk - 1), 4), "days_down": int(bot - peak_i),
             "recover": None if end is None else str(dates[end].date()), "days_up": None if end is None else int(end - bot)}
        for th in (-0.10, -0.15, -0.20, -0.30):
            k = first(th)
            e[f"at{int(-th * 100)}"] = None if k is None else {
                "date": str(dates[k].date()), "more": round(float(min(arr[k:stop]) / arr[k] - 1), 4),
                "r60": None if k + 60 >= nn else round(float(arr[k + 60] / arr[k] - 1), 4)}
        row = d.iloc[bot]
        e["at_bottom"] = {k: (None if pd.isna(row[k]) else round(float(row[k]), 4)) for k in ("r20", "bias60", "rsi", "above20", "ldpct", "fin20", "vix")}
        e["panic_bottom"] = [k for k, _, _, f in PANIC if bool(f(d.iloc[[bot]]).fillna(False).iloc[0])]
        eps.append(e)
        j = prev_end = stop + 1 if end is not None else nn
    # 反彈訊號（以「事件」計：條件第一次出現，之後 20 個交易日內再出現不重算）
    sigs = []
    for key, name, desc, f in SIGNALS:
        m = f(d).fillna(False).astype(bool)
        e = _events(d, m)
        st = _stat_ev(e)
        recent = [str(x.date()) for x in e.index[-6:]][::-1]
        active = len(e) > 0 and d.index.get_loc(e.index[-1]) >= len(d) - 20     # 近 20 個交易日內「新出現」
        sigs.append({"key": key, "name": name, "desc": desc, **st, "recent": recent, "active": active,
                     "last_on": str(d.index[np.where(m.to_numpy())[0][-1]].date()) if m.any() else None})
    # 今天
    last = d.iloc[-1]
    stage = next(s for s in STAGES if (last["dd"] > s[2] and last["dd"] <= s[3]) or (s[0] == "s0" and last["dd"] > s[2]))
    now = {"date": str(d.index[-1].date()), "close": round(float(last["close"]), 2), "hi250": round(float(last["hi250"]), 2),
           "stage": stage[0], **{k: (None if pd.isna(last[k]) else round(float(last[k]), 4)) for k in ("dd", "r20", "bias60", "rsi", "downs", "above20", "ldpct", "ldn", "fin20", "vix")},
           "panic": [{"key": k, "on": bool(f(d.iloc[[-1]]).fillna(False).iloc[0])} for k, *_, f in PANIC]}
    now["npanic"] = sum(p["on"] for p in now["panic"])
    # 近兩年走勢（給圖）：收盤、距高點
    tail = d.iloc[-500:]
    chart = [[str(i.date()), round(float(r["close"]), 1), round(float(r["dd"]), 4)] for i, r in tail.iterrows()]
    res = {"updated": date.today().isoformat(), "range": [str(d.index[0].date()), str(d.index[-1].date())],
           "base": base, "base_ev": _stat_ev(d.iloc[::20]), "stages": stages, "combo": combo, "panic": panic, "signals": sigs,
           "episodes": eps[::-1], "now": now, "chart": chart}
    del v
    return res


def run() -> dict:
    res = build()
    store.save_state(STATE, {k: v for k, v in res.items() if k != "chart"})
    write_json(OUT, res)
    n = res["now"]
    log.info("大盤階段 %s：距一年高點 %.1f%%、恐慌訊號 %d 個", n["stage"], n["dd"] * 100, n["npanic"])
    return res


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
