"""温升内存板 — XOR 折皱采样与齐套灯。

xorloom-03 起，齐套灯不是只看内存阈值：它必须与异或列对齐权威
（``xor_alignment.analyze_alignment`` / 裁决台账）同源。错位带即使
内存读数低于阈值，齐套灯也必须为红，杜绝“温升内存板亮齐套”的假绿面。
"""

from __future__ import annotations

from typing import Any

from xorloom import db
from xorloom.comb.constants import COMB_MAGIC
from xorloom.comb.xor_lane import xor_lane_over_buffer
from xorloom.comb.xor_alignment import analyze_alignment, load_verdict


def resolve_alignment(
    chunks: list[bytes],
    *,
    alignment_ok: bool | None = None,
    alignment_code: str | None = None,
    verdict_id: int | None = None,
) -> tuple[bool, str | None, int | None]:
    """把齐套灯的对齐输入收敛到唯一权威。

    优先级：显式 verdict_id 台账快照 > 显式 alignment_ok > 对 COMB 分块
    拼接流实时裁决 > 无对齐信息（保持纯内存阈值旧行为）。
    """

    if verdict_id is not None:
        record = load_verdict(verdict_id)
        if record is not None:
            return bool(record["aligned"]), str(record["code"]), verdict_id

    if alignment_ok is not None:
        return bool(alignment_ok), alignment_code, verdict_id

    joined = b"".join(chunks)
    if joined[:4] == COMB_MAGIC and len(joined) >= 32:
        verdict = analyze_alignment(joined)
        return verdict.aligned, verdict.code, verdict_id

    return True, None, verdict_id


def sample_memory(
    loom_id: int,
    mem_kb: int,
    threshold_kb: int,
    chunks: list[bytes],
    *,
    alignment_ok: bool | None = None,
    alignment_code: str | None = None,
    verdict_id: int | None = None,
) -> dict[str, Any]:
    digest = xor_lane_over_buffer(chunks)
    memory_ok = mem_kb <= threshold_kb
    align_ok, align_code, linked_verdict_id = resolve_alignment(
        chunks,
        alignment_ok=alignment_ok,
        alignment_code=alignment_code,
        verdict_id=verdict_id,
    )
    # 齐套绿 = 内存未越阈 且 异或校验列同源对齐；任一不满足即红灯。
    kit_green = bool(memory_ok and align_ok)
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO thermal_samples"
            "(loom_id, mem_kb, threshold_kb, xor_digest_hex, kit_green, "
            " alignment_ok, alignment_code, verdict_id) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                loom_id,
                mem_kb,
                threshold_kb,
                digest.hex(),
                1 if kit_green else 0,
                1 if align_ok else 0,
                align_code,
                linked_verdict_id,
            ),
        )
        conn.commit()
        return {
            "id": cur.lastrowid,
            "loom_id": loom_id,
            "mem_kb": mem_kb,
            "threshold_kb": threshold_kb,
            "memory_ok": memory_ok,
            "alignment_ok": align_ok,
            "alignment_code": align_code,
            "verdict_id": linked_verdict_id,
            "kit_green": kit_green,
            "xor_digest_hex": digest.hex(),
            "same_source": align_code is not None or verdict_id is not None,
        }
    finally:
        conn.close()


def board_rows(limit: int = 60) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT id, loom_id, mem_kb, threshold_kb, xor_digest_hex, kit_green, "
            "alignment_ok, alignment_code, verdict_id, sampled_at "
            "FROM thermal_samples ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if item.get("alignment_ok") is not None:
                item["alignment_ok"] = bool(item["alignment_ok"])
            item["kit_green"] = bool(item["kit_green"])
            out.append(item)
        return out
    finally:
        conn.close()


def latest_kit_status(loom_id: int) -> dict[str, Any] | None:
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT mem_kb, threshold_kb, kit_green, alignment_ok, alignment_code, verdict_id, sampled_at "
            "FROM thermal_samples WHERE loom_id=? ORDER BY id DESC LIMIT 1",
            (loom_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()
