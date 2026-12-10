"""xorloom-03（甲路径）回归：异或校验列错位禁入册 + 三面同源 + 争用 + 重放。

这些测试与 tests/conftest.py 的会话临时库配合，全部走真实 FastAPI 路由 /
服务层与 SQLite，不做静态源码宣称。
"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from xorloom.app import create_app
from xorloom.comb.parser import build_header_bytes, build_tooth_record
from xorloom.comb.xor_alignment import analyze_alignment
from xorloom.loom import feed_service, xor_replay
from xorloom.spindle import formal_book


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post("/api/auth/login", json={"username": "loom01", "password": "loom01"})
    assert r.status_code == 200
    return r.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"X-Xorloom-Token": token}


def test_authority_detects_one_column_shift_and_clean_stays_aligned():
    sample = xor_replay.scenario_sample()
    assert sample["shift_loom"] == "LOOM-XOR-6"
    assert sample["block_no"] == "COMB-SHIFT-11"
    assert sample["column_shift"] == 1
    assert sample["shifted_lane_column"] == 46
    assert sample["canonical_lane_column"] == 47

    verdict = analyze_alignment(bytes.fromhex(sample["raw_hex"]))
    assert verdict.aligned is False
    assert verdict.code == "xor_lane_shift"
    assert verdict.shift_teeth == 1
    assert verdict.direction == "inward_left"
    assert verdict.shifted_column == 46
    assert len(verdict.lit_columns) == 2  # 两齿的错位列都要点亮
    assert {c["column"] for c in verdict.lit_columns} == {46}

    clean = build_header_bytes(2, 48, 9011) + build_tooth_record(48, 1, 11, b"COMB-SHIFT-11")
    clean_verdict = analyze_alignment(clean)
    assert clean_verdict.aligned is True
    assert clean_verdict.code == "xor_lane_aligned"
    assert clean_verdict.lit_columns == []

    # 显式已知列偏移：错位流按 46 列提示仍判 shift；干净流提示末列 47 仍判对齐。
    hinted_shift = analyze_alignment(bytes.fromhex(sample["raw_hex"]), lane_offset=46)
    assert hinted_shift.code == "xor_lane_shift" and hinted_shift.aligned is False
    hinted_clean = analyze_alignment(clean, lane_offset=47)
    assert hinted_clean.code == "xor_lane_aligned" and hinted_clean.aligned is True


def test_cut03_sample_info_and_replay_report(client: TestClient):
    info = client.get("/api/cuts/03/info")
    assert info.status_code == 200
    assert info.json()["path"] == "A"
    assert info.json()["status"] == "active"

    sample = client.get("/api/cuts/03/sample")
    assert sample.status_code == 200
    assert sample.json()["raw_hex"]

    r = client.post("/api/cuts/03/replay", json={"runs": 6, "contention_workers": 2})
    assert r.status_code == 200
    rep = r.json()
    assert rep["task_id"] == "xorloom-03"
    assert rep["path"] == "A"
    summary = rep["summary"]
    assert summary["formal_zero_add"] is True
    assert summary["surfaces_same_source"] is True
    assert summary["contention_no_duplicate_rows"] is True
    assert summary["replay_zero_failure"] is True
    assert rep["wall_clock_replay"]["failure_count"] == 0
    assert rep["wall_clock_replay"]["zero_failure"] is True
    assert rep["wall_clock_replay"]["formal_deltas"] == [0]
    assert rep["contention"]["formal_delta"] == 0
    assert rep["contention"]["zero_failure"] is True
    # 单次链路的三个面裁决码必须同源
    once = rep["once"]
    assert once["verdict"]["code"] == "xor_lane_shift"
    assert once["gate"]["reason_code"] == "xor_lane_shift"
    assert once["thermal"]["alignment_code"] == "xor_lane_shift"
    assert once["thermal"]["kit_green"] is False
    assert once["thermal"]["memory_ok"] is True  # 768 <= 1024：是对齐否决了绿


def test_bare_cut03_run_still_pending_but_sample_executes_path_a(client: TestClient):
    # 十五刀母仓约定：裸探针仍 pending（既有 test_api 也锁这个契约）
    bare = client.post("/api/cuts/03/run", json={"note": "xor lane probe"})
    assert bare.status_code == 200
    assert bare.json()["status"] == "pending"

    sample = xor_replay.scenario_sample()
    real = client.post(
        "/api/cuts/03/run",
        json={"sample_hex": sample["raw_hex"], "note": "LOOM-XOR-6 COMB-SHIFT-11"},
    )
    assert real.status_code == 200
    body = real.json()
    assert body["status"] == "rejected"
    assert body["path"] == "A"
    assert body["formal_delta"] == 0
    assert body["alignment"]["code"] == "xor_lane_shift"


def test_feed_trace_gate_and_heat_three_surfaces_same_source(client: TestClient):
    token = _login(client)
    headers = _auth(token)
    sample = xor_replay.scenario_sample()
    label = f"{sample['shift_loom']}/{sample['block_no']}"

    before = client.get("/api/spindle/formal/count", headers=headers).json()["count"]

    feed = client.post(
        "/api/loom/feed", headers=headers, json={"label": label, "raw_hex": sample["raw_hex"]}
    )
    assert feed.status_code == 200
    feed_json = feed.json()
    assert feed_json["parse_ok"] is False
    assert "xor_lane_shift" in feed_json["scrap_reasons"]
    alignment = feed_json["trace"]["alignment"]
    assert alignment["aligned"] is False
    assert alignment["code"] == "xor_lane_shift"
    trace_id = feed_json["trace"]["trace_id"]
    verdict_id = feed_json["trace"]["verdict_id"]

    # 面 1：切削迹预览必须显示错位（preview_ok=False 且摘要同源）
    traces = client.get("/api/spindle/traces", headers=headers).json()
    trace_row = next(t for t in traces if t["id"] == trace_id)
    assert trace_row["preview_ok"] is False
    assert trace_row["summary"]["alignment"]["code"] == "xor_lane_shift"
    tooth = trace_row["summary"]["teeth"][1]
    assert tooth["tooth_no"] == 11  # COMB-SHIFT-11
    assert tooth["lane_state"] == "shift"
    assert tooth["lane_column"] == 46

    # 面 2：入册闸拒写，正式册零增，闸决策留痕
    gate = client.post(
        "/api/spindle/formal/propose",
        headers=headers,
        json={"trace_id": trace_id, "book_no": "TEST-XOR-03-GATE", "version": 2},
    ).json()
    assert gate["ok"] is False
    assert gate["rejected"] is True
    assert gate["reason_code"] == "xor_lane_shift"
    assert gate["formal_delta"] == 0

    after = client.get("/api/spindle/formal/count", headers=headers).json()["count"]
    assert after == before
    formals = client.get("/api/spindle/formal", headers=headers).json()
    assert all(f["trace_id"] != trace_id for f in formals)

    decisions = client.get("/api/spindle/gate-decisions", headers=headers).json()
    decision = next(d for d in decisions if d["trace_id"] == trace_id)
    assert decision["decision"] == "rejected"
    assert decision["reason_code"] == "xor_lane_shift"
    assert decision["formal_count_before"] == decision["formal_count_after"]

    # 面 3：温升内存板在内存未越阈时仍必须红，且引用同一裁决台账
    heat = client.post(
        "/api/heat/sample",
        headers=headers,
        json={
            "loom_id": 6,
            "mem_kb": 768,
            "threshold_kb": 1024,
            "chunk_hex": [sample["raw_hex"]],
            "verdict_id": verdict_id,
        },
    ).json()
    assert heat["memory_ok"] is True
    assert heat["alignment_ok"] is False
    assert heat["alignment_code"] == "xor_lane_shift"
    assert heat["kit_green"] is False

    board = client.get("/api/heat/board", headers=headers).json()
    row = next(h for h in board if h["id"] == heat["id"])
    assert row["kit_green"] is False
    assert row["alignment_code"] == "xor_lane_shift"
    assert row["verdict_id"] == verdict_id


def test_two_looms_concurrent_same_shift_band_produces_zero_book_rows():
    sample = xor_replay.scenario_sample()
    before = formal_book.formal_count()

    def send_and_gate(worker: int) -> dict:
        fed = feed_service.ingest_hex_label(f"CONT-LOOM-{worker}", sample["raw_hex"])
        trace_id = int(fed["trace"]["trace_id"])
        return formal_book.propose_book(trace_id, f"COMB-SHIFT-11-CONT-{worker}", 2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        gates = list(pool.map(send_and_gate, range(2)))

    assert len(gates) == 2
    assert all(g["rejected"] is True for g in gates)
    assert all(g["formal_delta"] == 0 for g in gates)
    assert formal_book.formal_count() == before
