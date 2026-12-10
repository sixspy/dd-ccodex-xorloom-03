"""切削迹预览 — 梳状块解析摘要。"""

from __future__ import annotations

import json
from typing import Any

from xorloom import db
from xorloom.comb.parser import parse_comb_buffer
from xorloom.comb.tooth_dictionary import label_for_tooth, spindle_profile
from xorloom.comb.xor_alignment import (
    SHIFT_BLOCK_CODE,
    SHIFT_LOOM_CODE,
    analyze_alignment,
    persist_verdict,
)


def hex_to_bytes(raw_hex: str) -> bytes:
    cleaned = raw_hex.strip().replace(" ", "").replace("\n", "")
    if cleaned.startswith("0x"):
        cleaned = cleaned[2:]
    return bytes.fromhex(cleaned)


def store_feed(label: str, raw: bytes) -> int:
    conn = db.connect()
    try:
        cur = conn.execute(
            "INSERT INTO comb_feeds(label, raw_hex, byte_len) VALUES (?,?,?)",
            (label, raw.hex(), len(raw)),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def build_trace_from_feed(feed_id: int) -> dict[str, Any]:
    conn = db.connect()
    try:
        row = conn.execute("SELECT raw_hex, label FROM comb_feeds WHERE id=?", (feed_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "feed_missing"}
        raw = hex_to_bytes(row["raw_hex"])
        label = row["label"] or ""
        parsed = parse_comb_buffer(raw)

        # 唯一对齐权威：切削迹预览 / 入册闸 / 齐套灯共用这一份裁决。
        verdict = analyze_alignment(raw)
        shift_loom = SHIFT_LOOM_CODE if SHIFT_LOOM_CODE in label else None
        block_no = SHIFT_BLOCK_CODE if SHIFT_BLOCK_CODE in label else None
        verdict_id = persist_verdict(
            verdict,
            shift_loom=shift_loom,
            block_no=block_no,
            column_shift=verdict.shift_teeth,
        )
        frame_by_offset = {f.start: f for f in verdict.frames if f.role == "tooth"}

        teeth: list[dict[str, Any]] = []
        for t in parsed.teeth:
            vf = frame_by_offset.get(t.offset)
            teeth.append(
                {
                    "index": t.index,
                    "cut_seq": t.cut_seq,
                    "tooth_no": t.tooth_no,
                    "payload_decl_len": t.payload_decl_len,
                    "payload_preview": t.payload[:24].decode("latin-1", errors="replace"),
                    "tooth_label": label_for_tooth(t.tooth_no),
                    "parity_ok": t.parity_ok,
                    "offset": t.offset,
                    "lane_column": vf.lane_column if vf is not None else None,
                    "canonical_lane_column": vf.canonical_lane if vf is not None else None,
                    "lane_state": vf.state if vf is not None else ("aligned" if t.parity_ok else "mismatch"),
                    "lane_shift_teeth": vf.shift_teeth if vf is not None else 0,
                    "lane_delta": vf.delta if vf is not None else 0,
                    "lit_offset": vf.lit_offset if vf is not None else None,
                }
            )
        gate_pass = parsed.ok and verdict.aligned
        summary = {
            "feed_id": feed_id,
            "label": label,
            "header": {
                "version": parsed.header.version if parsed.header else None,
                "block_width": parsed.header.block_width if parsed.header else None,
                "spindle_id": parsed.header.spindle_id if parsed.header else None,
                "spindle_profile": spindle_profile(parsed.header.spindle_id)
                if parsed.header
                else None,
            },
            "teeth": teeth,
            "scrap_reasons": parsed.scrap_reasons,
            "trailing_garbage_len": len(parsed.trailing_garbage),
            "parse_ok": parsed.ok,
            "alignment": verdict.to_dict(),
            "verdict_id": verdict_id,
            "surfaces": {
                "alignment_surface": verdict.code,
                "gate_surface": "pass" if gate_pass else "blocked",
                "kit_lamp_surface": "green" if gate_pass else "red",
                "same_source": True,
                "authority": verdict.source,
            },
        }
        trace_cur = conn.execute(
            "INSERT INTO cut_traces(feed_id, tooth_count, spindle_id, summary_json, preview_ok) VALUES (?,?,?,?,?)",
            (
                feed_id,
                len(parsed.teeth),
                summary["header"]["spindle_id"] or 0,
                json.dumps(summary, ensure_ascii=False),
                1 if gate_pass else 0,
            ),
        )
        trace_id = int(trace_cur.lastrowid)
        summary["trace_id"] = trace_id
        conn.commit()
        return {
            "ok": True,
            "trace_id": trace_id,
            "feed_id": feed_id,
            "summary": summary,
            "verdict_id": verdict_id,
            "alignment": verdict.to_dict(),
        }
    finally:
        conn.close()


def list_traces(limit: int = 50) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT id, feed_id, tooth_count, spindle_id, summary_json, preview_ok, created_at "
            "FROM cut_traces ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": r["id"],
                    "feed_id": r["feed_id"],
                    "tooth_count": r["tooth_count"],
                    "spindle_id": r["spindle_id"],
                    "preview_ok": bool(r["preview_ok"]),
                    "created_at": r["created_at"],
                    "summary": json.loads(r["summary_json"]),
                }
            )
        return out
    finally:
        conn.close()


def trace_detail(trace_id: int) -> dict[str, Any] | None:
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT id, feed_id, tooth_count, spindle_id, summary_json, preview_ok, created_at "
            "FROM cut_traces WHERE id=?",
            (trace_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "feed_id": row["feed_id"],
            "tooth_count": row["tooth_count"],
            "spindle_id": row["spindle_id"],
            "preview_ok": bool(row["preview_ok"]),
            "created_at": row["created_at"],
            "summary": json.loads(row["summary_json"]),
        }
    finally:
        conn.close()