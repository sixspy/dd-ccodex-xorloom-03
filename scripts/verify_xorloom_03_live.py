#!/usr/bin/env python3
"""xorloom-03 甲路径 · 真实运行实例 HTTP 验收（不导入后端，只打 HTTP）。

用法：
    python3 scripts/verify_xorloom_03_live.py [BASE_URL]

默认 BASE_URL=http://127.0.0.1:14911。
覆盖票证口径：
  - 登录页/五个收工页面与本地 Vue 资源；
  - 班次 LOOM-XOR-6 / 块号 COMB-SHIFT-11 / 已知列偏移 1；
  - 入册前行数已知，错位投喂 → 预览同源标红；
  - 入册闸拒写、正式册零增、闸决策留痕；
  - 温升板齐套灯同源置红（内存未越阈也红）；
  - 两台织机真实 HTTP 并发同一错位带 → 册里无两行（零增）；
  - 错位列墙钟重放 N 次全部 HTTP 200 且业务零失败。
证据写入 scripts/evidence/xorloom_03_live_evidence.json。
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("XORLOOM_BASE", "http://127.0.0.1:14911")
ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = ROOT / "scripts" / "evidence"
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)

CHECKS: list[dict] = []
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: object = None) -> bool:
    CHECKS.append({"name": name, "pass": bool(cond), "detail": detail})
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" :: {detail}" if detail is not None and not cond else ""))
    if not cond:
        FAILURES.append(name)
    return bool(cond)


def http(method: str, path: str, token: str | None = None, body: dict | None = None, timeout: float = 30.0):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Xorloom-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            payload = json.loads(raw.decode()) if "json" in ctype else raw
            return resp.status, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw.decode())
        except Exception:
            payload = raw.decode(errors="replace")
        return exc.code, payload


def main() -> int:
    t0 = time.perf_counter()
    print(f"== xorloom-03 live verification against {BASE} ==")

    # 0) 健康与页面资源
    st, health = http("GET", "/health")
    check("health 200", st == 200 and health.get("service") == "xorloom", health)

    with urllib.request.urlopen(BASE + "/", timeout=15) as resp:
        index_html = resp.read().decode("utf-8")
    for label in ["登录", "梳状块投喂", "切削迹预览", "正式切削册", "温升内存板"]:
        check(f"页面含可见入口「{label}」", label in index_html)
    check("本地 Vue 资源引用（离线可渲染）", '/assets/vendor/vue.global.prod.js' in index_html)
    with urllib.request.urlopen(BASE + "/assets/vendor/vue.global.prod.js", timeout=15) as resp:
        vue_head = resp.read(120).decode("utf-8", errors="replace")
    check("vendor Vue 资源可加载", "Vue" in vue_head, vue_head[:60])

    # 1) 登录
    st, login = http("POST", "/api/auth/login", body={"username": "loom01", "password": "loom01"})
    check("loom01 登录", st == 200 and bool(login.get("token")), login)
    token = login["token"]

    st, me = http("GET", "/api/auth/me", token)
    check("token 可用 /api/auth/me", st == 200 and me.get("username") == "loom01", me)

    # 2) 票证样例坐标
    st, sample = http("GET", "/api/cuts/03/sample")
    check("cut03 sample 200", st == 200)
    check("班次 LOOM-XOR-6", sample.get("shift_loom") == "LOOM-XOR-6", sample.get("shift_loom"))
    check("块号 COMB-SHIFT-11", sample.get("block_no") == "COMB-SHIFT-11", sample.get("block_no"))
    check("列偏移已知=1", sample.get("column_shift") == 1, sample.get("column_shift"))
    check("错位列 46 / 锚点列 47", sample.get("shifted_lane_column") == 46 and sample.get("canonical_lane_column") == 47)
    shift_hex = sample["raw_hex"]

    # 3) 入册前行数已知
    st, cnt_before = http("GET", "/api/spindle/formal/count", token)
    formal_before = int(cnt_before["count"])
    check("入册前行数可读取", st == 200 and isinstance(formal_before, int), formal_before)
    print(f"    入册前 formal_cuts 行数 = {formal_before}")

    # 4) 投喂错位带 → 对齐面同源红
    label = f"{sample['shift_loom']}/{sample['block_no']}"
    st, feed = http("POST", "/api/loom/feed", token, {"label": label, "raw_hex": shift_hex})
    check("投喂错位带 200", st == 200, feed if st != 200 else None)
    check("投喂解析判定失败（非假绿）", feed.get("parse_ok") is False, feed.get("parse_ok"))
    check("原因码含 xor_lane_shift", "xor_lane_shift" in feed.get("scrap_reasons", []), feed.get("scrap_reasons"))
    align = feed["trace"]["alignment"]
    trace_id = feed["trace"]["trace_id"]
    verdict_id = feed["trace"]["verdict_id"]
    check("投喂响应裁决 xor_lane_shift/未对齐", align.get("code") == "xor_lane_shift" and align.get("aligned") is False, align.get("code"))
    check("校验带点亮列=两齿错位列(绝对78,126)", {c["abs_offset"] for c in align["lit_columns"]} == {78, 126}, align.get("lit_columns"))

    st, traces = http("GET", "/api/spindle/traces", token)
    row = next((t for t in traces if t["id"] == trace_id), None)
    check("预览列表存在该迹", row is not None)
    check("切削迹预览 preview_ok=False（不画成已对齐）", row and row["preview_ok"] is False, row and row.get("preview_ok"))
    check("预览摘要同源裁决码", row and row["summary"]["alignment"]["code"] == "xor_lane_shift")

    # 5) 入册闸：拒写 + 零增 + 台账
    st, gate = http("POST", "/api/spindle/formal/propose", token,
                    {"trace_id": trace_id, "book_no": "LIVE-XOR-03-GATE", "version": 2})
    check("入册闸调用 200（业务拒绝）", st == 200)
    check("闸面拒绝且原因 xor_lane_shift", gate.get("rejected") is True and gate.get("reason_code") == "xor_lane_shift", gate)
    check("闸面 formal_delta=0", gate.get("formal_delta") == 0, gate.get("formal_delta"))

    st, cnt_after_gate = http("GET", "/api/spindle/formal/count", token)
    formal_after_gate = int(cnt_after_gate["count"])
    check("甲路径正式切削册零增", formal_after_gate == formal_before,
          f"before={formal_before} after={formal_after_gate}")

    st, formals = http("GET", "/api/spindle/formal", token)
    check("正式册列表不含错位迹", all(f["trace_id"] != trace_id for f in formals))

    st, decisions = http("GET", "/api/spindle/gate-decisions", token)
    dec = next((d for d in decisions if d["trace_id"] == trace_id), None)
    check("闸决策台账有 rejected/xor_lane_shift",
          dec and dec["decision"] == "rejected" and dec["reason_code"] == "xor_lane_shift", dec)

    # 6) 齐套灯面：内存未越阈但同源裁决否决 → 红
    st, heat = http("POST", "/api/heat/sample", token, {
        "loom_id": 6, "mem_kb": 768, "threshold_kb": 1024,
        "chunk_hex": [shift_hex], "verdict_id": verdict_id,
    })
    check("热采样 200", st == 200, heat if st != 200 else None)
    check("内存面本身未越阈", heat.get("memory_ok") is True, heat.get("memory_ok"))
    check("齐套灯同源置红 kit_green=False", heat.get("kit_green") is False, heat)
    check("热板对齐码同源 xor_lane_shift", heat.get("alignment_code") == "xor_lane_shift")
    st, board = http("GET", "/api/heat/board", token)
    hrow = next((h for h in board if h["id"] == heat.get("id")), None)
    check("温升内存板列表显示齐套红 + 对齐码",
          hrow and hrow["kit_green"] is False and hrow["alignment_code"] == "xor_lane_shift", hrow)

    # 7) 真实 HTTP 争用：两台织机并发同一错位带
    st, cnt_cont_start = http("GET", "/api/spindle/formal/count", token)
    cont_start = int(cnt_cont_start["count"])

    def loom_send(idx: int) -> dict:
        s2, f2 = http("POST", "/api/loom/feed", token, {
            "label": f"{label}-W{idx}", "raw_hex": shift_hex})
        tid = f2["trace"]["trace_id"]
        s3, g2 = http("POST", "/api/spindle/formal/propose", token,
                      {"trace_id": tid, "book_no": f"LIVE-CONT-{idx}", "version": 2})
        return {"idx": idx, "feed_status": s2, "gate_status": s3, "gate": g2, "trace_id": tid}

    with ThreadPoolExecutor(max_workers=2) as pool:
        cont_results = list(pool.map(loom_send, range(2)))
    check("两台织机请求均 HTTP 200", all(r["feed_status"] == 200 and r["gate_status"] == 200 for r in cont_results), cont_results)
    check("两台闸均拒错位带", all(r["gate"].get("rejected") is True for r in cont_results))
    st, cnt_cont_end = http("GET", "/api/spindle/formal/count", token)
    cont_end = int(cnt_cont_end["count"])
    check("争用后册里没有出现两行（计数零增）", cont_end == cont_start, f"{cont_start} -> {cont_end}")

    # 8) 错位列墙钟重放：N 次真实 HTTP /api/cuts/03/run 带样例
    REPLAY_N = int(os.environ.get("XORLOOM_REPLAY_N", "60"))
    replay_failures: list[dict] = []
    replay_codes: set[str] = set()
    rp_start = time.perf_counter()

    def one_replay(i: int) -> dict:
        st_r, body_r = http("POST", "/api/cuts/03/run",
                            body={"sample_hex": shift_hex, "note": f"LOOM-XOR-6 COMB-SHIFT-11 replay {i}"})
        ok = (st_r == 200 and body_r.get("status") == "rejected"
              and body_r.get("formal_delta") == 0
              and body_r.get("alignment", {}).get("code") == "xor_lane_shift")
        replay_codes.add(body_r.get("alignment", {}).get("code"))
        return {"i": i, "ok": ok, "status": st_r, "body_status": body_r.get("status")}

    for i in range(REPLAY_N):
        r = one_replay(i)
        if not r["ok"]:
            replay_failures.append(r)
    replay_wall_ms = round((time.perf_counter() - rp_start) * 1000, 1)
    check(f"错位列墙钟重放 {REPLAY_N} 次零失败返回", len(replay_failures) == 0,
          f"failures={replay_failures[:3]} wall={replay_wall_ms}ms")

    # 并发重放突发（8 路 × 5）
    def burst(_: int) -> bool:
        r = one_replay(1000 + _)
        return r["ok"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        burst_ok = list(pool.map(burst, range(40)))
    check("8 路并发重放 40 次全部零失败", all(burst_ok), f"ok={sum(burst_ok)}/40")

    # 9) 一键复现端点的服务端汇总（含内部争用+重放）
    st, full = http("POST", "/api/cuts/03/replay", token=None, body={"runs": 32, "contention_workers": 2})
    check("cut03/replay 端点 200", st == 200)
    summ = full.get("summary", {})
    check("复现报告 summary 全绿口径",
          summ.get("formal_zero_add") and summ.get("surfaces_same_source")
          and summ.get("contention_no_duplicate_rows") and summ.get("replay_zero_failure"), summ)

    elapsed = round((time.perf_counter() - t0) * 1000, 1)
    evidence = {
        "task_id": "xorloom-03",
        "path": "A",
        "base": BASE,
        "elapsed_ms": elapsed,
        "scenario": {"shift_loom": label, "block_no": sample["block_no"], "column_shift": 1},
        "formal_rows_before": formal_before,
        "formal_rows_after": int(http("GET", "/api/spindle/formal/count", token)[1]["count"]),
        "replay": {"sequential_n": REPLAY_N, "sequential_wall_ms": replay_wall_ms,
                   "failures": replay_failures, "codes": sorted(replay_codes),
                   "concurrent_burst_ok": sum(burst_ok), "concurrent_burst_n": 40},
        "checks": CHECKS,
        "failures": FAILURES,
        "passed": len(CHECKS) - len(FAILURES),
        "total": len(CHECKS),
    }
    out = EVIDENCE_DIR / "xorloom_03_live_evidence.json"
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== {evidence['passed']}/{evidence['total']} checks passed in {elapsed}ms ==")
    print(f"evidence -> {out}")
    if FAILURES:
        print("FAILURES:", FAILURES)
        return 1
    print("XORLOOM-03 PATH-A LIVE VERIFICATION: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
