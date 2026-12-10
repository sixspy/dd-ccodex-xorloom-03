"""正式切削册 — xorloom-03 甲路径「异或校验列错位禁入册」入册闸。

闸面只认 :func:`xorloom.comb.xor_alignment.analyze_alignment` 的同源裁决：

- 异或校验列错位（``xor_lane_shift``）或任何对齐/解析不过的迹，**一律拒写**
  正式切削册，``formal_cuts`` 零增，并在 ``xor_gate_decisions`` 留拒绝痕；
- 只有解析干净且对齐权威放行的迹才允许落正式行（保持既有 draft 语义）；
- 进程内闸锁 + SQLite busy_timeout 保证两台织机并发送同一错位带时
  不会出现两行、也不会因锁竞争返回失败。

甲路径不包含“隔离废块后重新对齐、对齐后仅入账一次”的乙路径流程。
"""

from __future__ import annotations

import json
import threading
from typing import Any

from xorloom import db
from xorloom.comb.parser import parse_comb_buffer
from xorloom.comb.xor_alignment import AlignmentVerdict, analyze_alignment
from xorloom.spindle.trace_service import hex_to_bytes

# 入册闸临界区：把“计数 -> 裁决 -> 写册 -> 记决策”串行化，争用下不双成。
GATE_LOCK = threading.Lock()


def list_formal_books(limit: int = 40) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT id, trace_id, book_no, version, status, promoted_at FROM formal_cuts ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def formal_count() -> int:
    conn = db.connect()
    try:
        return int(conn.execute("SELECT COUNT(*) AS c FROM formal_cuts").fetchone()["c"])
    finally:
        conn.close()


def list_gate_decisions(limit: int = 80) -> list[dict[str, Any]]:
    conn = db.connect()
    try:
        rows = conn.execute(
            "SELECT id, trace_id, feed_id, book_no, version, decision, reason_code, "
            "verdict_id, formal_count_before, formal_count_after, detail_json, created_at "
            "FROM xor_gate_decisions ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if item.get("detail_json"):
                try:
                    item["detail"] = json.loads(item.pop("detail_json"))
                except json.JSONDecodeError:
                    item["detail"] = None
            else:
                item["detail"] = None
            out.append(item)
        return out
    finally:
        conn.close()


def _count_formal(conn: sqlite3.Connection) -> int:  # noqa: F821 - sqlite3.Connection 仅类型提示
    return int(conn.execute("SELECT COUNT(*) AS c FROM formal_cuts").fetchone()["c"])


def _insert_decision(
    conn: Any,
    *,
    trace_id: int | None,
    feed_id: int | None,
    book_no: str,
    version: int,
    decision: str,
    reason_code: str,
    verdict_id: int | None,
    before: int,
    after: int,
    detail: dict[str, Any],
) -> int:
    cur = conn.execute(
        "INSERT INTO xor_gate_decisions"
        "(trace_id, feed_id, book_no, version, decision, reason_code, verdict_id, "
        "formal_count_before, formal_count_after, detail_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            trace_id,
            feed_id,
            book_no,
            version,
            decision,
            reason_code,
            verdict_id,
            before,
            after,
            json.dumps(detail, ensure_ascii=False),
        ),
    )
    return int(cur.lastrowid)


def evaluate_trace_gate(raw: bytes) -> tuple[bool, AlignmentVerdict, bool, list[str]]:
    """闸面同源评估：返回 (是否放行, 对齐裁决, 解析是否干净, 解析原因)。"""

    verdict = analyze_alignment(raw)
    parsed = parse_comb_buffer(raw)
    return (parsed.ok and verdict.aligned), verdict, parsed.ok, list(parsed.scrap_reasons)


def propose_book(trace_id: int, book_no: str, version: int) -> dict[str, Any]:
    """晋升正式册入口 — 甲路径闸：错位必拒、正式零增；对齐才落 draft。"""

    with GATE_LOCK:
        conn = db.connect()
        try:
            trace = conn.execute(
                "SELECT id, feed_id, preview_ok, summary_json FROM cut_traces WHERE id=?",
                (trace_id,),
            ).fetchone()
            if not trace:
                return {"ok": False, "error": "trace_missing", "status": "not_found"}

            feed_row = conn.execute(
                "SELECT raw_hex FROM comb_feeds WHERE id=?", (trace["feed_id"],)
            ).fetchone()
            raw = hex_to_bytes(feed_row["raw_hex"]) if feed_row else b""

            allowed, verdict, parse_ok, scrap_reasons = evaluate_trace_gate(raw)

            stored_verdict_id: int | None = None
            try:
                stored = json.loads(trace["summary_json"] or "{}")
                stored_verdict_id = stored.get("verdict_id")
            except json.JSONDecodeError:
                stored = {}

            before = _count_formal(conn)

            if not allowed:
                if not verdict.aligned:
                    reason_code = verdict.code
                    error = (
                        "xor_lane_shift_blocked"
                        if verdict.code == "xor_lane_shift"
                        else "xor_alignment_blocked"
                    )
                else:
                    reason_code = "preview_not_green"
                    error = "preview_not_green"
                decision_id = _insert_decision(
                    conn,
                    trace_id=trace_id,
                    feed_id=trace["feed_id"],
                    book_no=book_no,
                    version=version,
                    decision="rejected",
                    reason_code=reason_code,
                    verdict_id=stored_verdict_id,
                    before=before,
                    after=before,
                    detail={
                        "alignment": verdict.to_dict(),
                        "parse_ok": parse_ok,
                        "scrap_reasons": scrap_reasons,
                        "stored_preview_ok": bool(trace["preview_ok"]),
                    },
                )
                conn.commit()
                return {
                    "ok": False,
                    "rejected": True,
                    "status": "rejected",
                    "error": error,
                    "reason_code": reason_code,
                    "gate_decision_id": decision_id,
                    "formal_count_before": before,
                    "formal_count_after": before,
                    "formal_delta": 0,
                    "alignment": verdict.to_dict(),
                    "message": verdict.message,
                }

            cur = conn.execute(
                "INSERT INTO formal_cuts(trace_id, book_no, version, status) VALUES (?,?,?, 'draft')",
                (trace_id, book_no, version),
            )
            formal_id = int(cur.lastrowid)
            after = _count_formal(conn)
            decision_id = _insert_decision(
                conn,
                trace_id=trace_id,
                feed_id=trace["feed_id"],
                book_no=book_no,
                version=version,
                decision="accepted",
                reason_code="ok",
                verdict_id=stored_verdict_id,
                before=before,
                after=after,
                detail={"formal_id": formal_id, "alignment_code": verdict.code},
            )
            conn.commit()
            return {
                "ok": True,
                "formal_id": formal_id,
                "status": "draft",
                "gate_decision_id": decision_id,
                "formal_count_before": before,
                "formal_count_after": after,
                "formal_delta": after - before,
                "alignment": verdict.to_dict(),
            }
        finally:
            conn.close()


def book_with_trace(formal_id: int) -> dict[str, Any] | None:
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT f.id, f.trace_id, f.book_no, f.version, f.status, f.promoted_at, t.summary_json "
            "FROM formal_cuts f LEFT JOIN cut_traces t ON t.id=f.trace_id WHERE f.id=?",
            (formal_id,),
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        if row["summary_json"]:
            data["trace_summary"] = json.loads(row["summary_json"])
        data.pop("summary_json", None)
        return data
    finally:
        conn.close()
