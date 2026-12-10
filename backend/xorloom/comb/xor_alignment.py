"""异或校验列对齐权威（xorloom-03 · 甲路径唯一裁决源）。

甲路径主链路：「异或校验列错位禁入册」。

切削迹预览、入册闸、温升齐套灯、校验带点亮、墙钟复现报告，全部调用
本模块的 :func:`analyze_alignment` 取同一份裁决，禁止各面各自实现判定，
杜绝“预览说对齐 / 闸放行进册 / 齐套灯亮绿”的同源分裂假绿。

帧机理（见 README）：
- COMB 头固定 32 字节，末字节（索引 31）是头的异或校验带；
- 其后是定宽 TOTH 齿记录，宽度取头偏移 6:8 的大端 u16，
  每条记录末字节（索引 ``width - 1``）是该齿的异或校验带。

cut-03 的错位形态：校验带整列相对“末列锚点”错位一齿（列偏移已知），
魔数与载荷仍像梳状块；朴素的“只查末字节”会在零填充/列移动时误判，
因此本权威同时给出规范列核验、邻近列位移指纹与要点亮的错位列。
"""

from __future__ import annotations

import json
import struct
from dataclasses import asdict, dataclass, field
from typing import Any

from xorloom.comb.constants import (
    COMB_MAGIC,
    HEADER_FIXED_WIDTH,
    MAX_BLOCK_WIDTH,
    MIN_BLOCK_WIDTH,
    TOOTH_MAGIC,
)
from xorloom.comb.xor_lane import xor_fold_bytes

AUTHORITY_SOURCE = "xor_alignment.authority.v1"
TASK_ID = "xorloom-03"

# 复现班次 / 块号 / 已知列偏移（票证参数，集中定义，全链路同源引用）。
SHIFT_LOOM_CODE = "LOOM-XOR-6"
SHIFT_BLOCK_CODE = "COMB-SHIFT-11"
SHIFT_LOOM_ID = 6
SCENARIO_BLOCK_WIDTH = 48
KNOWN_COLUMN_SHIFT = 1  # 向右/向内错一齿的列位移量级

CODE_ALIGNED = "xor_lane_aligned"
CODE_SHIFT = "xor_lane_shift"
CODE_MISMATCH = "xor_mismatch"
CODE_UNKNOWN = "xor_lane_alignment_unknown"

REASON_SHIFT = "xor_lane_shift"
REASON_MISMATCH = "xor_mismatch"


@dataclass(slots=True)
class LaneFrame:
    """单条定长帧（COMB 头或 TOTH 齿记录）的校验列裁决。"""

    role: str  # header | tooth | raw
    index: int
    start: int  # 在整段流中的绝对起始偏移
    width: int
    canonical_lane: int  # 格式规定的末列锚点（width - 1）
    lane_column: int  # 权威认定的校验带实际列
    expected: int  # 规范列上的期望异或
    actual: int  # 规范列上的实际字节
    canonical_ok: bool
    state: str  # aligned | shift | mismatch | short
    delta: int | None  # lane_column - canonical_lane（索引左→右递增）
    shift_teeth: int  # 列位移量级（齿数/字节列）
    candidates: list[int] = field(default_factory=list)  # 所有自洽校验列
    lit_offset: int | None = None  # 校验带上应点亮的绝对流偏移
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class AlignmentVerdict:
    """整段 COMB 流的同源对齐裁决 —— 各页面/闸/灯只认这一个对象。"""

    aligned: bool
    code: str
    reason_codes: list[str]
    shift_teeth: int
    direction: str  # none | inward_left | outward_right
    canonical_lane_column: int  # 齿记录末列锚点（场景宽度下为 47）
    shifted_column: int | None  # 检测到的错位校验列（帧内索引）
    frames: list[LaneFrame]
    lit_columns: list[dict[str, Any]]
    source: str = AUTHORITY_SOURCE
    task_id: str = TASK_ID
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "aligned": self.aligned,
            "code": self.code,
            "reason_codes": list(self.reason_codes),
            "shift_teeth": self.shift_teeth,
            "direction": self.direction,
            "canonical_lane_column": self.canonical_lane_column,
            "shifted_column": self.shifted_column,
            "frames": [f.to_dict() for f in self.frames],
            "lit_columns": list(self.lit_columns),
            "source": self.source,
            "task_id": self.task_id,
            "message": self.message,
        }

    def gate_decision(self) -> dict[str, Any]:
        """入册闸使用的最小裁决快照（与页面展示同源）。"""
        return {
            "aligned": self.aligned,
            "code": self.code,
            "reason_codes": list(self.reason_codes),
            "shift_teeth": self.shift_teeth,
            "direction": self.direction,
            "shifted_column": self.shifted_column,
            "source": self.source,
        }


def _candidate_parity_columns(rec: bytes, upto: int | None = None) -> list[int]:
    """返回所有满足 ``xor(rec[:c]) == rec[c]`` 的列 c。"""
    limit = len(rec) if upto is None else min(upto + 1, len(rec))
    hits: list[int] = []
    for c in range(2, limit):
        if xor_fold_bytes(rec[:c]) == rec[c]:
            hits.append(c)
    return hits


def analyze_frame(
    rec: bytes,
    *,
    role: str,
    index: int,
    start: int,
    width: int | None = None,
    hint_lane_offset: int | None = None,
) -> LaneFrame:
    """裁决单帧校验列。

    ``hint_lane_offset`` 是复现班次已知的列偏移（票证参数）；给出时优先
    用它确认“错位带实际落在哪一列”，但帧是否符合格式仍以末列锚点为准。
    """

    w = int(width or len(rec))
    canonical = w - 1
    if w < 2 or len(rec) < w:
        return LaneFrame(
            role=role,
            index=index,
            start=start,
            width=w,
            canonical_lane=canonical,
            lane_column=max(0, min(canonical, len(rec) - 1)),
            expected=0,
            actual=rec[min(canonical, len(rec) - 1)] if rec else 0,
            canonical_ok=False,
            state="short",
            delta=None,
            shift_teeth=0,
            candidates=[],
            lit_offset=start + max(0, min(canonical, len(rec) - 1)),
            detail="帧长不足，校验带截断",
        )

    body = rec[:canonical]
    expected = xor_fold_bytes(body)
    actual = rec[canonical]
    canon_ok = expected == actual

    # 完整候选列（流都很小；这是错位指纹的依据）。
    candidates = _candidate_parity_columns(rec[:w])

    def _aligned_frame(detail: str = "末列校验一致") -> LaneFrame:
        return LaneFrame(
            role=role,
            index=index,
            start=start,
            width=w,
            canonical_lane=canonical,
            lane_column=canonical,
            expected=expected,
            actual=actual,
            canonical_ok=True,
            state="aligned",
            delta=0,
            shift_teeth=0,
            candidates=candidates,
            lit_offset=None,
            detail=detail,
        )

    # 复现已知列偏移提示：提示列自洽时，它就是校验带实际落位列。
    if hint_lane_offset is not None and 0 <= hint_lane_offset < w:
        hint_ok = xor_fold_bytes(rec[:hint_lane_offset]) == rec[hint_lane_offset]
        if hint_ok and hint_lane_offset == canonical and canon_ok:
            return _aligned_frame("已知偏移列即末列锚点，校验一致")
        if hint_ok and hint_lane_offset != canonical:
            detected_col = hint_lane_offset
            delta = detected_col - canonical
            return LaneFrame(
                role=role,
                index=index,
                start=start,
                width=w,
                canonical_lane=canonical,
                lane_column=detected_col,
                expected=expected,
                actual=actual,
                canonical_ok=canon_ok,
                state="shift",
                delta=delta,
                shift_teeth=abs(delta),
                candidates=candidates,
                lit_offset=start + detected_col,
                detail=(
                    f"校验带整列错位：锚点列 {canonical}，已知实际列 {detected_col}"
                    f"（{'outward_right' if delta > 0 else 'inward_left'} {abs(delta)} 齿）"
                ),
            )

    if canon_ok:
        # 无提示（或提示未给出异本）时，末列锚点自洽即对齐。
        return _aligned_frame()

    # 规范末列不通过：自动搜索距锚点最近的自洽列（典型：锚点-1，整列错一齿）。
    detected_col: int | None = None
    shifted_candidates = [c for c in candidates if c != canonical]
    if shifted_candidates:
        detected_col = min(shifted_candidates, key=lambda c: (abs(c - canonical), -c))

    if detected_col is not None and detected_col != canonical:
        delta = detected_col - canonical
        teeth = abs(delta)
        direction = "outward_right" if delta > 0 else "inward_left"
        return LaneFrame(
            role=role,
            index=index,
            start=start,
            width=w,
            canonical_lane=canonical,
            lane_column=detected_col,
            expected=expected,
            actual=actual,
            canonical_ok=canon_ok,
            state="shift",
            delta=delta,
            shift_teeth=teeth,
            candidates=candidates,
            lit_offset=start + detected_col,
            detail=(
                f"校验带整列错位：锚点列 {canonical}，实际列 {detected_col}"
                f"（{direction} {teeth} 齿）"
            ),
        )

    # 末列失败且找不到任何位移后的自洽列 → 普通校验失配（含截断/损坏）。
    return LaneFrame(
        role=role,
        index=index,
        start=start,
        width=w,
        canonical_lane=canonical,
        lane_column=canonical,
        expected=expected,
        actual=actual,
        canonical_ok=False,
        state="mismatch",
        delta=None,
        shift_teeth=0,
        candidates=candidates,
        lit_offset=start + canonical,
        detail=f"末列校验失配：期望 {expected:02x}，实际 {actual:02x}",
    )


def _frame_specs(buf: bytes, block_width: int | None) -> list[tuple[bytes, str, int, int, int]]:
    """按 COMB 帧机理切帧：(rec, role, index, start, width)。"""

    specs: list[tuple[bytes, str, int, int, int]] = []
    if len(buf) >= HEADER_FIXED_WIDTH and buf[:4] == COMB_MAGIC:
        specs.append((buf[:HEADER_FIXED_WIDTH], "header", 0, 0, HEADER_FIXED_WIDTH))
        bw = block_width
        if bw is None and len(buf) >= 8:
            bw = struct.unpack(">H", buf[6:8])[0]
        if not isinstance(bw, int) or not (MIN_BLOCK_WIDTH <= bw <= MAX_BLOCK_WIDTH):
            bw = block_width if isinstance(block_width, int) else SCENARIO_BLOCK_WIDTH
        offset = HEADER_FIXED_WIDTH
        idx = 0
        while offset + bw <= len(buf):
            chunk = buf[offset : offset + bw]
            if chunk[:4] != TOOTH_MAGIC:
                break  # 断在齿边界/魔数损坏，交给解析器记 framing 原因
            specs.append((chunk, "tooth", idx, offset, bw))
            offset += bw
            idx += 1
        return specs

    # 非 COMB 起流（离线诊断钩等）：把整段当单帧裁决。
    specs.append((buf, "raw", 0, 0, len(buf)))
    return specs


def analyze_alignment(
    buf: bytes,
    block_width: int | None = None,
    *,
    lane_offset: int | None = None,
    known_shift: int | None = None,
) -> AlignmentVerdict:
    """对整段 COMB 流做唯一权威对齐裁决。

    - ``lane_offset``：复现已知的校验带列偏移（帧内列索引），用于精确
      点亮错位列；不传则自动搜索邻近自洽列。
    - ``known_shift``：已知错齿量级（票证为 1），仅用于报告一致性留痕。
    """

    specs = _frame_specs(buf, block_width)
    frames: list[LaneFrame] = []
    for rec, role, idx, start, width in specs:
        frame_hint = lane_offset if role == "tooth" else None
        frames.append(
            analyze_frame(
                rec,
                role=role,
                index=idx,
                start=start,
                width=width,
                hint_lane_offset=frame_hint,
            )
        )

    shift_frames = [f for f in frames if f.state == "shift"]
    bad_frames = [f for f in frames if f.state in ("mismatch", "short")]

    reason_codes: list[str] = []
    lit_columns: list[dict[str, Any]] = []
    max_shift = 0
    direction = "none"
    shifted_column: int | None = None

    for f in frames:
        if f.state == "shift":
            if REASON_SHIFT not in reason_codes:
                reason_codes.append(REASON_SHIFT)
            max_shift = max(max_shift, f.shift_teeth)
            if f.delta is not None:
                direction = "outward_right" if f.delta > 0 else "inward_left"
            if shifted_column is None:
                shifted_column = f.lane_column
        elif f.state in ("mismatch", "short"):
            if REASON_MISMATCH not in reason_codes:
                reason_codes.append(REASON_MISMATCH)
        if f.lit_offset is not None and f.state != "aligned":
            lit_columns.append(
                {
                    "abs_offset": f.lit_offset,
                    "frame_start": f.start,
                    "column": f.lane_column if f.state == "shift" else f.canonical_lane,
                    "canonical_column": f.canonical_lane,
                    "role": f.role,
                    "frame_index": f.index,
                    "state": f.state,
                    "shift_teeth": f.shift_teeth,
                }
            )

    canonical_tooth_col = SCENARIO_BLOCK_WIDTH - 1
    tooth_widths = {f.width for f in frames if f.role == "tooth"}
    if tooth_widths:
        canonical_tooth_col = max(tooth_widths) - 1

    if shift_frames:
        code = CODE_SHIFT
        aligned = False
        message = (
            f"异或校验列错位 {max_shift} 齿（{direction}）：{len(shift_frames)} 帧校验带偏离末列锚点，"
            "入册闸拒写，校验带错位列点亮；预览/齐套灯必须同源标红。"
        )
    elif bad_frames:
        code = CODE_MISMATCH
        aligned = False
        message = f"异或校验带失配：{len(bad_frames)} 帧末列核验失败，禁止入册。"
    elif frames:
        code = CODE_ALIGNED
        aligned = True
        message = "异或校验列与末列锚点一致，对齐面放行。"
    else:
        code = CODE_UNKNOWN
        aligned = False
        message = "无法识别 COMB 帧，对齐状态未知，按禁入册处理。"

    if known_shift and max_shift != known_shift and code == CODE_SHIFT:
        # 已知偏移与实测量级不一致时不改变裁决方向，但在 message 中留痕。
        message += f"（票证已知偏移={known_shift}，实测={max_shift}）"

    return AlignmentVerdict(
        aligned=aligned,
        code=code,
        reason_codes=reason_codes,
        shift_teeth=max_shift,
        direction=direction,
        canonical_lane_column=canonical_tooth_col,
        shifted_column=shifted_column,
        frames=frames,
        lit_columns=lit_columns,
        message=message,
    )


def verdict_from_dict(data: dict[str, Any]) -> AlignmentVerdict:
    """从台账 JSON 还原裁决（热板等面读取同源快照用）。"""

    frames = [LaneFrame(**f) for f in data.get("frames", [])]
    return AlignmentVerdict(
        aligned=bool(data.get("aligned")),
        code=str(data.get("code", CODE_UNKNOWN)),
        reason_codes=list(data.get("reason_codes", [])),
        shift_teeth=int(data.get("shift_teeth", 0)),
        direction=str(data.get("direction", "none")),
        canonical_lane_column=int(data.get("canonical_lane_column", SCENARIO_BLOCK_WIDTH - 1)),
        shifted_column=data.get("shifted_column"),
        frames=frames,
        lit_columns=list(data.get("lit_columns", [])),
        source=str(data.get("source", AUTHORITY_SOURCE)),
        task_id=str(data.get("task_id", TASK_ID)),
        message=str(data.get("message", "")),
    )


# ---------------------------------------------------------------------------
# 裁决台账：每次权威裁决落一行，预览 / 闸 / 齐套灯通过 verdict_id 同源引用。
# ---------------------------------------------------------------------------


def persist_verdict(
    verdict: AlignmentVerdict,
    *,
    shift_loom: str | None = None,
    block_no: str | None = None,
    column_shift: int = 0,
) -> int:
    from xorloom import db

    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO xor_lane_verdicts"
            "(task_id, shift_loom, block_no, column_shift, aligned, code, verdict_json) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                TASK_ID,
                shift_loom,
                block_no,
                int(column_shift),
                1 if verdict.aligned else 0,
                verdict.code,
                json.dumps(verdict.to_dict(), ensure_ascii=False),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def load_verdict(verdict_id: int) -> dict[str, Any] | None:
    from xorloom import db

    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT id, task_id, shift_loom, block_no, column_shift, aligned, code, verdict_json, created_at "
            "FROM xor_lane_verdicts WHERE id=?",
            (verdict_id,),
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["aligned"] = bool(data["aligned"])
        data["verdict"] = json.loads(data.pop("verdict_json"))
        return data
    finally:
        conn.close()
