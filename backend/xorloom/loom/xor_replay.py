"""xorloom-03 甲路径复现编排 — 班次 LOOM-XOR-6 / 块号 COMB-SHIFT-11。

把“投喂 → 同源裁决迹 → 入册闸 → 温升齐套灯”整条主链路按票证参数串起来，
并提供：

- :func:`build_scenario_stream`：列偏移已知（错一齿）的规范错位 COMB 流；
- :func:`replay_once`：一次完整链路，返回三个面的同源裁决与正式册行数差；
- :func:`run_wall_clock_replay`：墙钟重放，逐次计数，要求零失败；
- :func:`run_contention`：两台织机并发发送同一错位带，正式册必须零增、无双行。

严格只走甲路径：错位列拒写正式册 + 校验带点亮 + 各面同源标红。
不实现乙路径的“废块隔离 → 重新对齐 → 单次入账 → 错位稿晋升”。
"""

from __future__ import annotations

import struct
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from xorloom.comb.constants import TOOTH_MAGIC
from xorloom.comb.parser import build_header_bytes
from xorloom.comb.xor_alignment import (
    KNOWN_COLUMN_SHIFT,
    SCENARIO_BLOCK_WIDTH,
    SHIFT_BLOCK_CODE,
    SHIFT_LOOM_CODE,
    SHIFT_LOOM_ID,
    AlignmentVerdict,
)
from xorloom.comb.xor_lane import compute_lane_parity
from xorloom.heatperf import thermal_service
from xorloom.loom import feed_service
from xorloom.spindle import formal_book

# 末列锚点（格式规定的校验带位置）与错位后的实际列（向内一齿）。
CANONICAL_LANE_COLUMN = SCENARIO_BLOCK_WIDTH - 1  # 47
SHIFTED_LANE_COLUMN = CANONICAL_LANE_COLUMN - KNOWN_COLUMN_SHIFT  # 46
# 原末列锚点留下的残迹字节（非合法校验），让朴素末字节核验确定性失败。
ANCHOR_RESIDUE = 0xA5

SCENARIO_LABEL = f"{SHIFT_LOOM_CODE}/{SHIFT_BLOCK_CODE}"


def build_shifted_tooth_record(
    cut_seq: int,
    tooth_no: int,
    payload: bytes,
    *,
    width: int = SCENARIO_BLOCK_WIDTH,
    lane_column: int = SHIFTED_LANE_COLUMN,
    residue: int = ANCHOR_RESIDUE,
) -> bytes:
    """构造“校验带整列错位一齿”的 TOTH 齿记录。

    魔数/定长字段/载荷布局全部保持梳状块形态；异或校验带被写到
    ``lane_column``（相对末列锚点偏移已知 = 1 齿），末列锚点留残迹。
    """

    if not (2 <= lane_column < width - 1):
        raise ValueError("lane_column 必须落在帧内且早于末列锚点")
    rec = bytearray(width)
    rec[0:4] = TOOTH_MAGIC
    decl = min(len(payload), width - 11)
    struct.pack_into(">HHH", rec, 4, cut_seq, tooth_no, decl)
    rec[10 : 10 + decl] = payload[:decl]
    # 错位校验带：对其左侧前缀逐字节异或，写入错位列。
    rec[lane_column] = compute_lane_parity(bytes(rec[:lane_column]))
    # 末列锚点不再是合法校验，形成确定性的错位指纹。
    rec[width - 1] = residue
    return bytes(rec)


def build_scenario_stream(shift: int = KNOWN_COLUMN_SHIFT) -> bytes:
    """LOOM-XOR-6 / COMB-SHIFT-11 规范错位流（头合法 + 两齿整列错位）。"""

    width = SCENARIO_BLOCK_WIDTH
    shifted_col = CANONICAL_LANE_COLUMN - shift
    header = build_header_bytes(version=2, block_width=width, spindle_id=9011)
    tooth_prev = build_shifted_tooth_record(
        cut_seq=6,  # 班次 LOOM-XOR-6
        tooth_no=10,
        payload=b"LOOM-XOR-6-AXIS",
        width=width,
        lane_column=shifted_col,
    )
    tooth_shift = build_shifted_tooth_record(
        cut_seq=6,
        tooth_no=11,  # 块号 COMB-SHIFT-11
        payload=SHIFT_BLOCK_CODE.encode("ascii"),
        width=width,
        lane_column=shifted_col,
    )
    return header + tooth_prev + tooth_shift


def scenario_sample() -> dict[str, Any]:
    raw = build_scenario_stream()
    return {
        "task_id": "xorloom-03",
        "path": "A",
        "shift_loom": SHIFT_LOOM_CODE,
        "block_no": SHIFT_BLOCK_CODE,
        "loom_id": SHIFT_LOOM_ID,
        "label": SCENARIO_LABEL,
        "block_width": SCENARIO_BLOCK_WIDTH,
        "column_shift": KNOWN_COLUMN_SHIFT,
        "canonical_lane_column": CANONICAL_LANE_COLUMN,
        "shifted_lane_column": SHIFTED_LANE_COLUMN,
        "anchor_residue": f"0x{ANCHOR_RESIDUE:02x}",
        "bytes": len(raw),
        "raw_hex": raw.hex(),
        "expected": {
            "aligned": False,
            "code": "xor_lane_shift",
            "formal_delta": 0,
            "kit_green": False,
        },
    }


def _surface_triplet(verdict: AlignmentVerdict, thermal: dict[str, Any]) -> dict[str, Any]:
    """把三个面的终态收敛成同一份裁决的三视图。"""

    same_code = thermal.get("alignment_code") == verdict.code
    return {
        "alignment_surface": {
            "name": "异或列对齐面（切削迹预览/校验带）",
            "state": "red_shifted" if not verdict.aligned else "green_aligned",
            "code": verdict.code,
            "aligned": verdict.aligned,
            "lit_columns": verdict.lit_columns,
        },
        "gate_surface": {
            "name": "入册闸面（正式切削册）",
            "state": "rejected_zero_add" if not verdict.aligned else "accepted",
            "code": verdict.code,
        },
        "kit_lamp_surface": {
            "name": "齐套灯面（温升内存板）",
            "state": "red" if not thermal.get("kit_green", True) else "green",
            "code": thermal.get("alignment_code"),
            "memory_ok": thermal.get("memory_ok"),
            "kit_green": thermal.get("kit_green"),
        },
        "same_source": bool(same_code),
        "authority": verdict.source,
    }


def replay_once(
    *,
    raw_hex: str | None = None,
    label: str | None = None,
    book_no: str | None = None,
    loom_id: int = SHIFT_LOOM_ID,
    mem_kb: int = 768,
    threshold_kb: int = 1024,
) -> dict[str, Any]:
    """执行一次完整甲路径链路；任何异常向上抛给重放计数。"""

    if raw_hex is None:
        raw = build_scenario_stream()
        raw_hex = raw.hex()
    raw = bytes.fromhex(raw_hex)
    use_label = label or SCENARIO_LABEL
    use_book = book_no or f"{SHIFT_BLOCK_CODE}-BOOK"

    formal_before = formal_book.formal_count()

    feed = feed_service.ingest_hex_label(use_label, raw.hex())
    trace_id = int(feed["trace"]["trace_id"])
    verdict_dict = feed["trace"]["alignment"]
    verdict_id = int(feed["trace"]["verdict_id"])

    gate = formal_book.propose_book(trace_id, use_book, version=2)

    # 温升本应“内存未越阈”（768 <= 1024），但齐套灯由同源对齐裁决否决。
    frame_chunks = [raw[0:32]]
    off = 32
    while off + SCENARIO_BLOCK_WIDTH <= len(raw):
        frame_chunks.append(raw[off : off + SCENARIO_BLOCK_WIDTH])
        off += SCENARIO_BLOCK_WIDTH
    heat = thermal_service.sample_memory(
        loom_id,
        mem_kb,
        threshold_kb,
        frame_chunks,
        verdict_id=verdict_id,
    )

    formal_after = formal_book.formal_count()
    verdict = _verdict_from_dict(verdict_dict)

    return {
        "task_id": "xorloom-03",
        "path": "A",
        "shift_loom": SHIFT_LOOM_CODE,
        "block_no": SHIFT_BLOCK_CODE,
        "label": use_label,
        "trace_id": trace_id,
        "feed_id": feed.get("feed_id"),
        "verdict_id": verdict_id,
        "formal_rows_before": formal_before,
        "formal_rows_after": formal_after,
        "formal_delta": formal_after - formal_before,
        "feed_parse_ok": bool(feed.get("parse_ok")),
        "feed_scrap_reasons": feed.get("scrap_reasons", []),
        "verdict": verdict_dict,
        "gate": {
            "ok": bool(gate.get("ok")),
            "rejected": bool(gate.get("rejected")),
            "status": gate.get("status"),
            "reason_code": gate.get("reason_code") or gate.get("error"),
            "gate_decision_id": gate.get("gate_decision_id"),
            "formal_delta": gate.get("formal_delta"),
            "message": gate.get("message"),
        },
        "thermal": heat,
        "surfaces": _surface_triplet(verdict, heat),
    }


def _verdict_from_dict(data: dict[str, Any]) -> Any:
    from xorloom.comb.xor_alignment import verdict_from_dict

    return verdict_from_dict(data)


def run_wall_clock_replay(runs: int = 24) -> dict[str, Any]:
    """墙钟重放：顺序执行 ``runs`` 次完整链路，统计失败与耗时。"""

    runs = max(1, min(int(runs), 500))
    failures: list[dict[str, Any]] = []
    ok_runs = 0
    deltas: set[int] = set()
    codes: set[str] = set()
    started = time.perf_counter()
    for i in range(runs):
        try:
            report = replay_once(book_no=f"{SHIFT_BLOCK_CODE}-REPLAY-{i:03d}")
            if report["formal_delta"] != 0 or not report["gate"]["rejected"]:
                failures.append(
                    {"run": i, "kind": "invariant_violation", "report": {
                        "formal_delta": report["formal_delta"],
                        "gate": report["gate"],
                    }}
                )
            else:
                ok_runs += 1
            deltas.add(report["formal_delta"])
            codes.add(report["verdict"]["code"])
        except Exception as exc:  # noqa: BLE001 - 重放必须把异常计为失败而非中断
            failures.append({"run": i, "kind": "exception", "error": repr(exc)})
    wall_ms = round((time.perf_counter() - started) * 1000, 2)
    return {
        "runs": runs,
        "ok_runs": ok_runs,
        "failures": failures,
        "failure_count": len(failures),
        "zero_failure": len(failures) == 0,
        "wall_ms": wall_ms,
        "ms_per_run": round(wall_ms / runs, 3),
        "formal_deltas": sorted(deltas),
        "verdict_codes": sorted(codes),
    }


def run_contention(workers: int = 2) -> dict[str, Any]:
    """两台（或多台）织机并发发送同一错位带：册里不得出现两行。"""

    workers = max(2, min(int(workers), 8))
    formal_before = formal_book.formal_count()
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    def _one(worker: int) -> dict[str, Any]:
        return replay_once(
            label=f"{SCENARIO_LABEL}-W{worker}",
            book_no=f"{SHIFT_BLOCK_CODE}-CONTENTION-W{worker}",
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_one, w) for w in range(workers)]
        for w, fut in enumerate(futures):
            try:
                results.append(fut.result(timeout=60))
            except Exception as exc:  # noqa: BLE001
                errors.append({"worker": w, "error": repr(exc)})

    formal_after = formal_book.formal_count()
    gate_rejected = all(r["gate"]["rejected"] and r["formal_delta"] == 0 for r in results)
    return {
        "scenario": f"{SHIFT_LOOM_CODE} / {SHIFT_BLOCK_CODE}",
        "workers": workers,
        "formal_rows_before": formal_before,
        "formal_rows_after": formal_after,
        "formal_delta": formal_after - formal_before,
        "all_gates_rejected": gate_rejected,
        "errors": errors,
        "zero_failure": not errors and formal_after - formal_before == 0 and gate_rejected,
        "wall_ms": round((time.perf_counter() - started) * 1000, 2),
        "trace_ids": [r["trace_id"] for r in results],
        "verdict_ids": [r["verdict_id"] for r in results],
    }


def run_full_report(runs: int = 16, contention_workers: int = 2) -> dict[str, Any]:
    """切 03 复现端点的总报告：单次链路 + 争用 + 墙钟重放。"""

    once = replay_once()
    contention = run_contention(workers=contention_workers)
    replay = run_wall_clock_replay(runs=runs)
    return {
        "task_id": "xorloom-03",
        "path": "A",
        "contract": "异或校验列错位禁入册：正式册零增、错位列拒写并点亮校验带、三面同源",
        "scenario": scenario_sample(),
        "once": once,
        "contention": contention,
        "wall_clock_replay": replay,
        "summary": {
            "formal_zero_add": once["formal_delta"] == 0
            and contention["formal_delta"] == 0
            and replay["formal_deltas"] == [0],
            "surfaces_same_source": once["surfaces"]["same_source"],
            "contention_no_duplicate_rows": contention["formal_delta"] == 0,
            "replay_zero_failure": replay["zero_failure"],
        },
    }
