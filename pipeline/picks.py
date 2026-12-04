"""選股清單：營收年增加速＋挑股價最接近一年高點（research/robust_check.py 回測的最佳組合）

規則（和回測一樣）：
  訊號   單月營收年增 ≥ 30%，且連續 3 個月年增一個比一個高（本月 > 上月 > 上上月）
  進場   營收法定公布期限（次月 10 日）之後的第一個交易日收盤買
  過濾   20 日均成交金額 ≥ 1 億、排除營建（建材營造）與金融（金融保險）、只看普通股（4 碼）
  排序   股價 ÷ 近一年（250 日）最高價，越接近 1 越前面（用進場前一天收盤）
  資金   多策略組合：每筆總資金 4%（25 份，和短線事件共用，份數不夠時短線事件優先）；每月進場日用空出來的份數從名單第一名往下買（已持有的跳過）
  出場   收盤比買價跌 15% 以上就在下一個交易日開盤賣（停損，紀錄用隔天收盤近似）；沒停損就持有 60 個交易日賣。停損空出的份數等下個月，不追買
另外模擬「從一年前開始照規則買」，得到目前應有的持股（回測 2013~2026 年化約 +30%、最大回落約 −30%，已扣成本與滑價 0.3%）。

只讀 data/history（約 260 個交易日）、data/archive/revenue、data/state/companies.json；不抓網路、不呼叫 AI。
python -m pipeline.picks      產生 site/data/picks.json（部署時產生，不進 git）
"""
from __future__ import annotations

import csv
import gzip
import logging
import sys
from datetime import date

from . import config, store
from .util import read_json, write_json

log = logging.getLogger(__name__)
OUT = config.OUT_DIR / "picks.json"
SLOTS, HOLD, MIN_LIQ, MIN_YOY, STOP = 25, 60, 1e8, 30.0, 0.15
EXCL_IND = {"建材營造", "金融保險"}
LIVE_START = "2026-11-11"   # 使用者實際開始照做的第一個進場日：通知只管這天之後買的部位
NEAR_N, NEAR_MIN = 250, 120          # 一年高點；資料不足 120 日不排序（排最後）


def _ym_add(y: int, m: int, k: int) -> tuple[int, int]:
    t = y * 12 + (m - 1) + k
    return t // 12, t % 12 + 1


def load_revenue(y: int, m: int) -> dict[str, dict]:
    p = config.DATA_DIR / "archive" / "revenue" / f"{y}" / f"{y}-{m:02d}.csv.gz"
    if not p.exists():
        return {}
    out = {}
    with gzip.open(p, "rt", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            c = r.get("code", "")
            if len(c) != 4 or not c.isdigit():
                continue
            try:
                out[c] = {"yoy": float(r["yoy"]) if r.get("yoy") not in ("", None) else None,
                          "rev": float(r["rev"]) if r.get("rev") not in ("", None) else None, "name": r.get("name", "")}
            except ValueError:
                continue
    return out


def signals(y: int, m: int, rev: dict) -> dict[str, dict]:
    """(y, m) 月營收符合「年增加速」的公司 → {代號: {yoy, yoy1, yoy2, rev}}"""
    cur, p1, p2 = (rev.get(_ym_add(y, m, -k)) or {} for k in (0, 1, 2))
    out = {}
    for c, r in cur.items():
        a, b, d = r["yoy"], (p1.get(c) or {}).get("yoy"), (p2.get(c) or {}).get("yoy")
        if a is not None and b is not None and d is not None and a >= MIN_YOY and a > b > d:
            out[c] = {"yoy": a, "yoy1": b, "yoy2": d, "rev": r["rev"], "name": r["name"]}
    return out


def price_panel():
    """（交易日列表, {代號: [還原收盤或 None]}, {代號: [成交金額]}, {代號: 名稱/市場}），還原方式同 spark"""
    days = list(store.trading_days())
    closes: dict[str, list] = {}
    refs: dict[str, list] = {}
    vals: dict[str, list] = {}
    meta: dict[str, dict] = {}
    n = len(days)
    for i, d in enumerate(days):
        for c, q in store.load_day(d).items():
            if len(c) != 4 or not c.isdigit():
                continue
            if c not in closes:
                closes[c], refs[c], vals[c] = [None] * n, [None] * n, [None] * n
            cl = q.get("close")
            closes[c][i] = cl if cl else None
            refs[c][i] = q.get("prev_close")
            vals[c][i] = q.get("value")
            meta[c] = {"name": q.get("name"), "market": q.get("market")}
    adj = {}
    for c, cl in closes.items():
        a = [None] * n
        f, last = 1.0, None          # last＝較新的一個有成交日（往回走）
        for i in range(n - 1, -1, -1):
            if cl[i] is None:
                continue
            if last is not None:
                ref, prev = refs[c][last], cl[i]
                if ref and prev and abs(ref / prev - 1) > 0.0005 and 0.1 < ref / prev < 10:
                    f *= ref / prev
            a[i] = cl[i] * f
            last = i
        adj[c] = a
    return days, adj, vals, meta


def near_high(a: list, i: int) -> float | None:
    """第 i 天收盤 ÷ 含當天往前 250 日最高"""
    if i < 0 or a[i] is None:
        return None
    w = [x for x in a[max(0, i - NEAR_N + 1):i + 1] if x is not None]
    return a[i] / max(w) if len(w) >= NEAR_MIN else None


def avg_value(v: list, i: int) -> float | None:
    w = [x for x in v[max(0, i - 19):i + 1] if x]
    return sum(w) / len(w) if len(w) >= 15 else None


def entry_index(days: list[date], y: int, m: int) -> tuple[date, int | None]:
    """(公布期限, 進場日索引)：期限＝次月 10 日，進場＝期限之後第一個交易日；還沒到就 None"""
    ny, nm = _ym_add(y, m, 1)
    dl = date(ny, nm, 10)
    for i, d in enumerate(days):
        if d > dl:
            return dl, i
    return dl, None


def build(today: date | None = None, holidays: set[date] | None = None, reserved: int = 0) -> dict:
    comp = (read_json(config.STATE_DIR / "companies.json", {}) or {}).get("data", {})
    days, adj, vals, meta = price_panel()
    if not days:
        return {}
    last = len(days) - 1
    # 最新有營收的月份（檔案存在），往回 14 個月
    t = today or days[-1]
    y, m = _ym_add(t.year, t.month, -1)
    rev, months = {}, []
    for k in range(16):
        yy, mm = _ym_add(y, m, -k)
        r = load_revenue(yy, mm)
        if r:
            rev[(yy, mm)] = r
            if k < 14:
                months.append((yy, mm))
    months = sorted(months)
    latest = months[-1] if months else None
    out_months, holds, trades = [], [], []
    for (yy, mm) in months:
        if (yy, mm) not in rev or _ym_add(yy, mm, -2) not in rev:
            continue
        sig = signals(yy, mm, rev)
        dl, ei = entry_index(days, yy, mm)
        ref_i = (ei - 1) if ei is not None else last           # 排序用進場前一天（還沒進場就用最新一天）
        if ei is not None and ref_i - NEAR_MIN < 0:
            continue
        rows = []
        for c, s in sig.items():
            ind = (comp.get(c) or {}).get("industry", "")
            if ind in EXCL_IND or (not ind and c[:2] in ("25", "28")):
                continue
            if c not in adj:
                continue
            lq = avg_value(vals[c], ref_i)
            if not lq or lq < MIN_LIQ:
                continue
            nh = near_high(adj[c], ref_i)
            rows.append({"code": c, "name": (meta.get(c) or {}).get("name") or s["name"], "market": (meta.get(c) or {}).get("market"),
                         "ind": ind, "yoy": round(s["yoy"], 1), "yoy1": round(s["yoy1"], 1), "yoy2": round(s["yoy2"], 1),
                         "rev": s["rev"], "liq": round(lq), "near": None if nh is None else round(nh, 4)})
        rows.sort(key=lambda r: -(r["near"] if r["near"] is not None else -1))
        for k, r in enumerate(rows):
            r["rank"] = k + 1
            if ei is not None and adj[r["code"]][ei] is not None:
                r["entry_px"] = round(adj[r["code"]][ei], 2)
                cur = next((adj[r["code"]][j] for j in range(last, ei - 1, -1) if adj[r["code"]][j] is not None), None)
                r["ret"] = None if cur is None else round(cur / adj[r["code"]][ei] - 1, 4)
        # 模擬資金 20 份：先把到期的賣掉，再用空出的份數由上往下買
        bought = []
        if ei is not None:
            holds = [h for h in holds if h["exit_i"] > ei]
            # 實際開始照做（LIVE_START）之後：只算實際照做的部位，模擬的舊部位不占份數
            base = holds if days[ei].isoformat() < LIVE_START else [h for h in holds if days[h["entry_i"]].isoformat() >= LIVE_START]
            held = {h["code"] for h in base}
            free = SLOTS - len(base)
            for r in rows:
                if free <= 0:
                    break
                if r["code"] in held or r.get("entry_px") is None:
                    continue
                a = adj[r["code"]]
                p0 = a[ei]
                exit_i, why = ei + HOLD, "到期"
                for j in range(ei + 1, min(ei + HOLD, last) + 1):
                    if a[j] is not None and a[j] <= p0 * (1 - STOP):
                        exit_i, why = j + 1, "停損"
                        break
                h = {"code": r["code"], "name": r["name"], "ym": f"{yy}-{mm:02d}", "entry_i": ei, "exit_i": exit_i, "why": why}
                holds.append(h)
                trades.append(h)
                held.add(r["code"])
                bought.append(r["code"])
                r["bought"] = True
                free -= 1
        prev_n = len(rev.get(_ym_add(yy, mm, -1), {}))
        out_months.append({
            "ym": f"{yy}-{mm:02d}", "deadline": dl.isoformat(),
            "entry": days[ei].isoformat() if ei is not None else None,
            "status": "已進場" if ei is not None else ("公布中" if t <= dl else "待進場"),
            "reported": len(rev[(yy, mm)]), "reported_prev": prev_n,
            "n_signal": len(sig), "bought": bought, "rows": rows,
        })
    # 目前持股（模擬）
    cur = []
    for h in holds:
        if h["exit_i"] <= last:
            continue
        a = adj.get(h["code"]) or []
        p0 = a[h["entry_i"]] if a else None
        p1 = next((a[j] for j in range(last, h["entry_i"] - 1, -1) if a[j] is not None), None)
        cur.append({"code": h["code"], "name": h["name"], "ym": h["ym"], "entry": days[h["entry_i"]].isoformat(),
                    "held_days": last - h["entry_i"], "left_days": h["exit_i"] - last, "total_days": h["exit_i"] - h["entry_i"],
                    "exit_est": _add_tdays(days[-1], h["exit_i"] - last, holidays or set()).isoformat(),
                    "side": "long", "strat": "營收主力",
                    "stop_px": None if not p0 else round(p0 * (1 - STOP), 2), "close": None if not p1 else round(p1, 2),
                    "sell_next": h["why"] == "停損",          # 今天收盤觸發停損，下個交易日收盤賣
                    "ret": None if not p0 or not p1 else round(p1 / p0 - 1, 4)})
    cur.sort(key=lambda r: (r["entry"], r["code"]))
    # 已賣出（模擬，最近一年）
    done = []
    for h in trades:
        if h["exit_i"] > last:
            continue
        a = adj.get(h["code"]) or []
        p0, p1 = a[h["entry_i"]], a[h["exit_i"]] if h["exit_i"] < len(a) else None
        if p1 is None:
            p1 = next((a[j] for j in range(h["exit_i"], h["entry_i"], -1) if a[j] is not None), None)
        done.append({"code": h["code"], "name": h["name"], "ym": h["ym"], "entry": days[h["entry_i"]].isoformat(),
                     "exit": days[h["exit_i"]].isoformat(), "why": h["why"], "ret": None if not p0 or not p1 else round(p1 / p0 - 1, 4)})
    # 下一個交易日要做的事（給通知與頁面「下一步」用）
    nxt = next_trading_day(days[-1], holidays or set())
    live = [h for h in holds if days[h["entry_i"]].isoformat() >= LIVE_START]       # 實際照做的部位（通知用）
    sell = [{"code": h["code"], "name": h["name"], "why": h["why"]} for h in live if h["exit_i"] == last + 1]
    buy, pend = [], None
    for mo in out_months:
        if mo["entry"] is None:
            yy, mm = map(int, mo["ym"].split("-"))
            ny, nm = _ym_add(yy, mm, 1)
            ent = next_trading_day(date(ny, nm, 10), holidays or set())
            mo["entry_est"] = ent.isoformat()
            pend = mo
            if ent == nxt:
                keep = {h["code"] for h in live if h["exit_i"] > last + 1}
                free = SLOTS - len(keep) - reserved           # 短線事件占用的份數優先
                for r in mo["rows"]:
                    if free <= 0:
                        break
                    if r["code"] in keep:
                        continue
                    buy.append({"code": r["code"], "name": r["name"], "rank": r["rank"], "near": r["near"], "yoy": r["yoy"]})
                    r["plan"] = True
                    free -= 1
    log = read_json(config.STATE_DIR / "picks_log.json", {}) or {}
    return {"date": days[-1].isoformat(), "today": (today or days[-1]).isoformat(), "next_day": nxt.isoformat(),
            "next": {"date": nxt.isoformat(), "sell": sell, "buy": buy, "live_open": len([h for h in live if h["exit_i"] > last]),
                     "pending": None if not pend else {"ym": pend["ym"], "entry_est": pend.get("entry_est"), "status": pend["status"],
                                                       "reported": pend["reported"], "reported_prev": pend["reported_prev"]}},
            "log": track(log, adj, days),
            "book": _book(adj, days, holidays or set()),
            "latest_rev": f"{latest[0]}-{latest[1]:02d}" if latest else None,
            "rule": {"slots": SLOTS, "hold": HOLD, "stop": STOP, "min_liq": MIN_LIQ, "min_yoy": MIN_YOY, "excl": sorted(EXCL_IND)},
            "months": out_months[::-1], "holdings": cur, "free": SLOTS - len(cur), "closed": done[::-1],
            "sim_start": out_months[0]["entry"] if out_months else None}


def _add_tdays(d: date, k: int, holidays: set[date]) -> date:
    """d 之後第 k 個交易日（週末、休市日跳過）"""
    for _ in range(max(0, k)):
        d = next_trading_day(d, holidays)
    return d


def _tdays_between(a: date, b: date, holidays: set[date]) -> int:
    """a（不含）到 b（含）之間有幾個交易日"""
    n, x = 0, a
    while x < b and n < 400:
        x = next_trading_day(x, holidays)
        n += 1
    return n


def _book(adj: dict | None = None, days: list[date] | None = None, holidays: set[date] | None = None) -> dict:
    """短線事件部位（pipeline/strats.py 的紀錄），給選股頁顯示；持有中的加上已持有／剩餘交易日與目前報酬（放空時方向相反）"""
    b = read_json(config.STATE_DIR / "strat_book.json", {}) or {}
    opens = []
    for p in b.get("open", []):
        p = dict(p)
        if days:
            di = {d.isoformat(): i for i, d in enumerate(days)}
            i0, last = di.get(p.get("entry")), len(days) - 1
            a = (adj or {}).get(p.get("code")) or []
            if i0 is not None:
                p["held_days"] = last - i0
                cur = next((a[j] for j in range(last, i0 - 1, -1) if a and a[j] is not None), None)
                if a and a[i0] and cur:
                    r = cur / a[i0] - 1
                    p["ret"] = round(-r if p.get("side") == "short" else r, 4)
            try:
                p["left_days"] = _tdays_between(days[-1], date.fromisoformat(p["exit"]), holidays or set())
                p["total_days"] = (p.get("held_days") or 0) + p["left_days"]
            except (KeyError, ValueError):
                pass
        opens.append(p)
    return {"planned": b.get("planned", [])[:60], "open": opens, "closed": b.get("closed", [])[-60:]}


def next_trading_day(d: date, holidays: set[date]) -> date:
    """d 之後的第一個交易日（週末、證交所休市日跳過）"""
    from datetime import timedelta
    x = d + timedelta(days=1)
    while x.weekday() >= 5 or x in holidays:
        x += timedelta(days=1)
    return x


def track(log: dict, adj: dict, days: list[date]) -> dict:
    """實際紀錄：每月進場日凍結的名單（data/state/picks_log.json），算到今天的報酬（已出場的用凍結的出場報酬）"""
    di = {d.isoformat(): i for i, d in enumerate(days)}
    rows = []
    for ym, mo in sorted(log.get("months", {}).items()):
        for b in mo.get("bought", []):
            r = {"ym": ym, "code": b["code"], "name": b["name"], "entry": mo["entry"], "entry_close": b.get("close")}
            if b.get("exit"):
                r.update(status=b["why"], exit=b["exit"], ret=b["ret"], days=b.get("days"))
            else:
                i0, a = di.get(mo["entry"]), adj.get(b["code"]) or []
                cur = next((a[j] for j in range(len(days) - 1, (i0 or 0) - 1, -1) if a and a[j] is not None), None)
                r.update(status="持有中", ret=None if i0 is None or not a or a[i0] is None or cur is None else round(cur / a[i0] - 1, 4),
                         days=None if i0 is None else len(days) - 1 - i0)
            rows.append(r)
    done = [r["ret"] for r in rows if r["status"] != "持有中" and r["ret"] is not None]
    return {"start": min(log.get("months", {}) or [None]), "rows": rows,
            "closed": {"n": len(done), "mean": round(sum(done) / len(done), 4) if done else None,
                       "win": round(sum(x > 0 for x in done) / len(done), 3) if done else None},
            "expect": {"mean": 0.085, "win": 0.54, "note": "回測 2013~2026 每筆（扣成本）平均 +8.5%、賺錢 54%、平均持有約 51 個交易日"}}


def update_log(res: dict, adj: dict, days: list[date], vals_close: dict) -> bool:
    """進場日收盤後凍結當月名單；持有中的到停損／到期就凍結出場。回傳是否有變更"""
    p = config.STATE_DIR / "picks_log.json"
    log = read_json(p, {}) or {}
    log.setdefault("months", {})
    changed = False
    di = {d.isoformat(): i for i, d in enumerate(days)}
    for mo in res.get("months", []):
        if mo["status"] != "已進場" or mo["ym"] in log["months"] or mo["entry"] != days[-1].isoformat():
            continue                     # 只在進場日當天收盤後記錄（之後不補、不改）
        bought = [{"code": r["code"], "name": r["name"], "rank": r["rank"], "near": r["near"], "yoy": r["yoy"],
                   "close": vals_close.get(r["code"])} for r in mo["rows"] if r.get("bought")]
        log["months"][mo["ym"]] = {"entry": mo["entry"], "n_signal": mo["n_signal"], "n_rows": len(mo["rows"]), "bought": bought,
                                   "top": [{"code": r["code"], "name": r["name"], "rank": r["rank"]} for r in mo["rows"][:40]]}
        changed = True
    for ym, mo in log["months"].items():
        i0 = di.get(mo["entry"])
        if i0 is None:
            continue
        for b in mo["bought"]:
            if b.get("exit"):
                continue
            a = adj.get(b["code"]) or []
            if not a or a[i0] is None:
                continue
            p0, last = a[i0], len(days) - 1
            ex = None
            for j in range(i0 + 1, min(i0 + HOLD, last) + 1):
                if a[j] is not None and a[j] <= p0 * (1 - STOP) and j + 1 <= last:
                    ex = (j + 1, "停損")
                    break
            if ex is None and i0 + HOLD <= last:
                ex = (i0 + HOLD, "到期")
            if ex and a[ex[0]] is not None:
                b.update(exit=days[ex[0]].isoformat(), why=ex[1], ret=round(a[ex[0]] / p0 - 1, 4), days=ex[0] - i0)
                changed = True
    if changed:
        write_json(p, log)
    return changed


def run() -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        from . import sources
        hol = sources.fetch_holidays()
    except Exception:  # noqa: BLE001
        hol = set()
    res = build(today=datetime.now(ZoneInfo("Asia/Taipei")).date(), holidays=hol)
    write_json(OUT, res)
    log.info("選股清單：%s 個月、目前持股 %s 檔", len(res.get("months", [])), len(res.get("holdings", [])))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run()
    sys.exit(0)
