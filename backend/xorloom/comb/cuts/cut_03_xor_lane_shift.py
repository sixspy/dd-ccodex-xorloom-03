"""第 3 刀 xor_lane_shift — 异或校验列错位禁入册（xorloom-03 · 甲路径）。

端点：
- GET  /api/cuts/03/info    刀目录 + 甲路径契约与当前状态；
- GET  /api/cuts/03/sample   票证参数（LOOM-XOR-6 / COMB-SHIFT-11，偏移=1）
                             的规范错位流 hex 与坐标；
- POST /api/cuts/03/run      母仓登记：裸探针仍返回 pending（保持十五刀母仓
                             约定）；带 sample_hex / mode=replay / 票证标识时
                             执行真实甲路径链路并返回同源裁决；
- POST /api/cuts/03/replay   一键复现：单次链路 + 双机争用 + 墙钟重放。

``diagnose_buffer`` 仍满足十五刀诊断钩测试的 ``pending_only`` 约定，
同时附上权威对齐裁决供沙箱/单元调用。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from xorloom.cut_registry import cut_meta, record_pending
from xorloom.comb.xor_alignment import analyze_alignment
from xorloom.loom import xor_replay

router = APIRouter(tags=["cuts"])


class CutPayload(BaseModel):
    sample_hex: str | None = Field(default=None, description="可选样例十六进制流")
    note: str | None = None
    loom_id: int | None = None
    buffer_cap: int | None = None
    mode: str | None = Field(default=None, description="replay 时执行真实甲路径链路")
    runs: int | None = Field(default=None, description="run 模式下的墙钟重放次数")


class ReplayBody(BaseModel):
    runs: int = Field(default=16, ge=1, le=500)
    contention_workers: int = Field(default=2, ge=2, le=8)
    sample_hex: str | None = None


@router.get("/api/cuts/03/info")
def cut_info() -> dict[str, Any]:
    meta = cut_meta(3)
    return {
        "cut": meta,
        "task_id": "xorloom-03",
        "path": "A",
        "status": "active",
        "writes_formal": False,
        "contract": "异或校验列错位时正式切削册零增；错位列拒写并在校验带点亮；"
        "对齐面/入册闸面/齐套灯面同源一致。",
        "scenario": {
            "shift_loom": xor_replay.SHIFT_LOOM_CODE,
            "block_no": xor_replay.SHIFT_BLOCK_CODE,
            "column_shift": xor_replay.KNOWN_COLUMN_SHIFT,
            "canonical_lane_column": xor_replay.CANONICAL_LANE_COLUMN,
            "shifted_lane_column": xor_replay.SHIFTED_LANE_COLUMN,
        },
    }


@router.get("/api/cuts/03/sample")
def cut_sample() -> dict[str, Any]:
    return xor_replay.scenario_sample()


def _wants_real_run(body: CutPayload) -> bool:
    if body.sample_hex:
        return True
    if (body.mode or "").lower() == "replay":
        return True
    note = body.note or ""
    return xor_replay.SHIFT_LOOM_CODE in note or xor_replay.SHIFT_BLOCK_CODE in note


@router.post("/api/cuts/03/run")
def cut_run(body: CutPayload) -> dict[str, Any]:
    run_id = record_pending(3, body.model_dump())
    meta = cut_meta(3) or {}

    if not _wants_real_run(body):
        # 十五刀母仓约定：裸探针一律 pending，默认不写正式切削册。
        return {
            "status": "pending",
            "run_id": run_id,
            "cut_no": 3,
            "code": meta.get("code"),
            "title": meta.get("title"),
            "formal_mutated": False,
            "hint": "异或校验列错位禁入册",
        }

    if body.sample_hex:
        report = xor_replay.replay_once(raw_hex=body.sample_hex)
    else:
        report = xor_replay.replay_once()

    verdict = report["verdict"]
    return {
        "status": "rejected" if not verdict["aligned"] else "accepted",
        "run_id": run_id,
        "cut_no": 3,
        "code": meta.get("code"),
        "title": meta.get("title"),
        "path": "A",
        "formal_mutated": report["formal_delta"] != 0,
        "formal_rows_before": report["formal_rows_before"],
        "formal_rows_after": report["formal_rows_after"],
        "formal_delta": report["formal_delta"],
        "alignment": verdict,
        "surfaces": report["surfaces"],
        "gate": report["gate"],
        "thermal": report["thermal"],
        "hint": "错位列已拒写并点亮校验带，正式切削册零增"
        if not verdict["aligned"]
        else "校验列对齐，按常规闸口处理",
    }


@router.post("/api/cuts/03/replay")
def cut_replay(body: ReplayBody) -> dict[str, Any]:
    report = xor_replay.run_full_report(
        runs=body.runs,
        contention_workers=body.contention_workers,
    )
    if body.sample_hex:
        report["custom_once"] = xor_replay.replay_once(raw_hex=body.sample_hex)
    # 端点本身始终 200 返回；失败以报告内 failure_count / zero_failure 表达，
    # 保证墙钟重放“零失败返回”可被调用方直接判定。
    return report


def diagnose_buffer(buf: bytes) -> dict[str, Any]:
    """供单元测试与沙箱调用的离线诊断钩（保留 pending_only 契约）。"""

    verdict = analyze_alignment(buf)
    return {
        "cut_no": 3,
        "code": "xor_lane_shift",
        "byte_len": len(buf),
        "pending_only": True,
        "path": "A",
        "alignment": verdict.to_dict(),
        "shift_detected": verdict.code == "xor_lane_shift",
        "band_lit": verdict.lit_columns,
    }
