"""個股損益表（#/fs/<代號>）：近 8 季＋近 4 年

資料：data/archive/fin/<年>/<年>Q<季>.csv.gz（季報累計數，千元；EPS 元）。
單季＝本季累計 − 上一季累計（Q1 直接用、Q4＝全年 − Q3 累計）；全年＝Q4 累計。
每檔輸出 site/data/fs/<代號>.json：{code, q: [[期別, 營收, 毛利, 營業利益, 業外, 稅前, EPS], …新到舊], y: [...], yoy 用前端算}
內容沒變就不重寫（避免每晚產生大量 git 變動）。

python -m pipeline.fs        （history 工作每晚跑；需要完整的 data/archive/fin）
"""
from __future__ import annotations

import csv
import gzip
import json
import logging
import sys

from . import config

log = logging.getLogger(__name__)
FIN = config.ROOT / "data" / "archive" / "fin"
OUT = config.OUT_DIR / "fs"
F = ("rev", "gross", "op", "nonop", "pretax", "eps")
NQ, NY = 12, 5            # 多留 4 季、1 年給前端算年增率


def _num(v):
    try:
        return None if v in ("", None) else float(v)
    except ValueError:
        return None


def load() -> dict[str, dict[tuple[int, int], list]]:
    """代號 → {(年, 季): [累計值…]}"""
    out: dict[str, dict] = {}
    for p in sorted(FIN.glob("*/*.csv.gz")):
        y, q = int(p.name[:4]), int(p.name[5])
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                c = r.get("code", "")
                if len(c) != 4:
                    continue
                out.setdefault(c, {})[(y, q)] = [_num(r.get(k)) for k in F]
    return out


def _sub(a, b):
    return [None if x is None or y is None else x - y for x, y in zip(a, b)]


def build(cum: dict[tuple[int, int], list]) -> dict:
    keys = sorted(cum, reverse=True)
    quarters, years = [], []
    for y, q in keys:
        cur = cum[(y, q)]
        if q == 1:
            single = cur
        elif (y, q - 1) in cum:
            single = _sub(cur, cum[(y, q - 1)])
        else:
            single = None
        if single is not None and len(quarters) < NQ:
            quarters.append([f"{y}Q{q}", *[None if v is None else round(v, 2) for v in single]])
        if q == 4 and len(years) < NY:
            years.append([str(y), *[None if v is None else round(v, 2) for v in cur]])
    return {"q": quarters, "y": years}


def run() -> int:
    data = load()
    try:
        comp = json.loads((config.ROOT / "data" / "state" / "companies.json").read_text(encoding="utf-8"))["data"]
    except (OSError, ValueError, KeyError):
        comp = {}
    OUT.mkdir(parents=True, exist_ok=True)
    n = changed = 0
    for code, cum in data.items():
        res = build(cum)
        if not res["q"]:
            continue
        c = comp.get(code) or {}
        txt = json.dumps({"code": code, "name": c.get("name", ""), "industry": c.get("industry", ""), "market": c.get("market", ""), **res},
                         ensure_ascii=False, separators=(",", ":"))
        p = OUT / f"{code}.json"
        n += 1
        if p.exists() and p.read_text(encoding="utf-8") == txt:
            continue
        p.write_text(txt, encoding="utf-8")
        changed += 1
    log.info("個股損益表：%d 檔（更新 %d 檔）", n, changed)
    return n


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
