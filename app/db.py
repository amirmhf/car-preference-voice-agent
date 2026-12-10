from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional
from zoneinfo import ZoneInfo

from app.config import get_settings


def now_tehran() -> datetime:
    settings = get_settings()
    return datetime.now(ZoneInfo(settings.timezone))


def now_iso() -> str:
    return now_tehran().isoformat(timespec="seconds")


def today_str() -> str:
    return now_tehran().strftime("%Y-%m-%d")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    settings = get_settings()
    conn = sqlite3.connect(str(settings.db_path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS phone_numbers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                number TEXT NOT NULL UNIQUE,
                label TEXT NOT NULL DEFAULT '',
                flag TEXT NOT NULL CHECK(flag IN ('eligible', 'answered', 'opt-out')) DEFAULT 'eligible',
                last_called_at TEXT,
                last_called_date TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS call_traces (
                call_id TEXT PRIMARY KEY,
                phone_id INTEGER,
                number TEXT NOT NULL,
                trigger_source TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                status TEXT NOT NULL,
                clarifications_asked INTEGER NOT NULL DEFAULT 0,
                transcript_json TEXT NOT NULL DEFAULT '[]',
                intent_json TEXT,
                gate_json TEXT,
                sql_statement TEXT NOT NULL DEFAULT '',
                db_row_written INTEGER NOT NULL DEFAULT 0,
                no_write_reason TEXT NOT NULL DEFAULT '',
                verified_readback_json TEXT,
                telemetry_json TEXT NOT NULL DEFAULT '{}',
                started_at TEXT NOT NULL,
                ended_at TEXT
            );

            CREATE TABLE IF NOT EXISTS car_preferences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL UNIQUE,
                number TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                phone TEXT NOT NULL,
                intent TEXT NOT NULL CHECK(intent IN ('prefer', 'none', 'opt-out', 'unclear')),
                make TEXT NOT NULL DEFAULT '',
                body_type_or_model TEXT NOT NULL DEFAULT '',
                budget TEXT NOT NULL DEFAULT '',
                complete TEXT NOT NULL CHECK(complete IN ('yes', 'no')),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scheduler_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_date TEXT NOT NULL,
                ran_at TEXT NOT NULL,
                trigger_type TEXT NOT NULL,
                eligible_found INTEGER NOT NULL DEFAULT 0,
                calls_started INTEGER NOT NULL DEFAULT 0,
                skipped_rows_json TEXT NOT NULL DEFAULT '[]',
                call_ids_json TEXT NOT NULL DEFAULT '[]'
            );

            CREATE TABLE IF NOT EXISTS eval_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_group_id TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                case_id TEXT NOT NULL,
                case_kind TEXT NOT NULL,
                call_id TEXT NOT NULL,
                passed INTEGER NOT NULL,
                failure_reason TEXT NOT NULL DEFAULT '',
                trace_snapshot_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS feedback_corrections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                field_name TEXT NOT NULL,
                original_value TEXT NOT NULL,
                corrected_value TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            """
        )

    seed_initial_data()


def seed_initial_data() -> None:
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM phone_numbers").fetchone()["c"]
        if count > 0:
            return
        created = now_iso()
        today = today_str()
        seed_rows = [
            ("+989121000001", "Eligible Caller 1 (Clear Demo)", "eligible", None, None),
            ("+989121000002", "Eligible Caller 2 (Bilingual Demo)", "eligible", None, None),
            ("+989121000003", "Already Answered Today", "answered", created, today),
            ("+989121000004", "Opted-Out Number", "opt-out", created, today),
        ]
        for number, label, flag, last_at, last_date in seed_rows:
            conn.execute(
                """
                INSERT INTO phone_numbers (number, label, flag, last_called_at, last_called_date, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (number, label, flag, last_at, last_date, created),
            )


# ---------------- Phone Numbers ----------------

def list_phone_numbers() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM phone_numbers ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]


def get_phone_by_number(number: str) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM phone_numbers WHERE number = ?", (number.strip(),)).fetchone()
        return dict(row) if row else None


def add_phone_number(number: str, label: str = "", flag: str = "eligible") -> dict[str, Any]:
    clean_number = number.strip()
    created = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO phone_numbers (number, label, flag, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (clean_number, label.strip(), flag, created),
        )
        row = conn.execute("SELECT * FROM phone_numbers WHERE number = ?", (clean_number,)).fetchone()
        return dict(row)


def update_phone_flag(phone_id: int, flag: str, clear_called_date: bool = False) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        if clear_called_date:
            conn.execute(
                "UPDATE phone_numbers SET flag = ?, last_called_date = NULL WHERE id = ?",
                (flag, phone_id),
            )
        else:
            conn.execute("UPDATE phone_numbers SET flag = ? WHERE id = ?", (flag, phone_id))
        row = conn.execute("SELECT * FROM phone_numbers WHERE id = ?", (phone_id,)).fetchone()
        return dict(row) if row else None


def mark_phone_called(number: str, new_flag: Optional[str] = None) -> None:
    called_at = now_iso()
    called_date = today_str()
    with get_conn() as conn:
        if new_flag:
            conn.execute(
                """
                UPDATE phone_numbers
                SET flag = ?, last_called_at = ?, last_called_date = ?
                WHERE number = ?
                """,
                (new_flag, called_at, called_date, number),
            )
        else:
            conn.execute(
                """
                UPDATE phone_numbers
                SET last_called_at = ?, last_called_date = ?
                WHERE number = ?
                """,
                (called_at, called_date, number),
            )


# ---------------- Audio File Verification Helpers ----------------

def _is_audio_url_available(url: Optional[str]) -> bool:
    if not url:
        return False
    settings = get_settings()
    if url.startswith("/audio/"):
        return (settings.audio_dir / Path(url).name).is_file()
    if url.startswith("/eval-audio/"):
        return (settings.eval_audio_dir / Path(url).name).is_file()
    return False


def _enrich_transcript_audio(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched = []
    for t in transcript:
        item = dict(t)
        item["audio_available"] = _is_audio_url_available(item.get("audio_url"))
        enriched.append(item)
    return enriched


# ---------------- Call Traces ----------------

def create_call_trace(
    call_id: str,
    phone_id: Optional[int],
    number: str,
    trigger_source: str,
    prompt_version: str,
    status: str = "active",
    transcript: Optional[list[dict[str, Any]]] = None,
    telemetry: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    started = now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO call_traces (
                call_id, phone_id, number, trigger_source, prompt_version,
                status, clarifications_asked, transcript_json, telemetry_json, started_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (
                call_id,
                phone_id,
                number,
                trigger_source,
                prompt_version,
                status,
                json.dumps(transcript or [], ensure_ascii=False),
                json.dumps(telemetry or {}, ensure_ascii=False),
                started,
            ),
        )
    return get_call_trace(call_id)  # type: ignore[return-value]


def update_call_trace(call_id: str, **fields: Any) -> Optional[dict[str, Any]]:
    if not fields:
        return get_call_trace(call_id)

    column_map = {
        "status": "status",
        "clarifications_asked": "clarifications_asked",
        "transcript": "transcript_json",
        "intent": "intent_json",
        "gate": "gate_json",
        "sql_statement": "sql_statement",
        "db_row_written": "db_row_written",
        "no_write_reason": "no_write_reason",
        "verified_readback": "verified_readback_json",
        "telemetry": "telemetry_json",
        "ended_at": "ended_at",
    }

    sets: list[str] = []
    values: list[Any] = []
    for k, v in fields.items():
        col = column_map.get(k)
        if not col:
            continue
        if col.endswith("_json") and not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False)
        elif col == "db_row_written":
            v = 1 if v else 0
        sets.append(f"{col} = ?")
        values.append(v)

    if not sets:
        return get_call_trace(call_id)

    values.append(call_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE call_traces SET {', '.join(sets)} WHERE call_id = ?", values)
    return get_call_trace(call_id)


def _deserialize_trace(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    raw_transcript = json.loads(d.pop("transcript_json") or "[]")
    d["transcript"] = _enrich_transcript_audio(raw_transcript)
    d["intent"] = json.loads(d.pop("intent_json")) if d.get("intent_json") else None
    d.pop("intent_json", None)
    d["gate"] = json.loads(d.pop("gate_json")) if d.get("gate_json") else None
    d.pop("gate_json", None)
    d["verified_readback"] = (
        json.loads(d.pop("verified_readback_json")) if d.get("verified_readback_json") else None
    )
    d.pop("verified_readback_json", None)
    d["telemetry"] = json.loads(d.pop("telemetry_json") or "{}")
    d["db_row_written"] = bool(d["db_row_written"])
    return d


def get_call_trace(call_id: str) -> Optional[dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM call_traces WHERE call_id = ?", (call_id,)).fetchone()
        return _deserialize_trace(row) if row else None


def list_call_traces(limit: int = 50) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM call_traces ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_deserialize_trace(r) for r in rows]


# ---------------- Deterministic Car Preference Write + Verify ----------------

def insert_car_preference_idempotent(
    call_id: str,
    number: str,
    prompt_version: str,
    phone: str,
    intent: str,
    make: str,
    body_type_or_model: str,
    budget: str,
    complete: str,
) -> tuple[dict[str, Any], str]:
    created_at = now_iso()
    sql_template = (
        "INSERT OR IGNORE INTO car_preferences "
        "(call_id, number, prompt_version, phone, intent, make, body_type_or_model, budget, complete, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    params = (
        call_id,
        number,
        prompt_version,
        phone,
        intent,
        make.strip(),
        body_type_or_model.strip(),
        budget.strip(),
        complete,
        created_at,
    )
    rendered_sql = (
        "INSERT OR IGNORE INTO car_preferences "
        "(call_id, number, prompt_version, phone, intent, make, body_type_or_model, budget, complete, created_at) "
        f"VALUES ({', '.join(repr(p) for p in params)});"
    )
    with get_conn() as conn:
        conn.execute(sql_template, params)
        row = conn.execute("SELECT * FROM car_preferences WHERE call_id = ?", (call_id,)).fetchone()
        if not row:
            raise RuntimeError("Database verification failed: inserted row could not be read back.")
        return dict(row), rendered_sql


def list_car_preferences(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM car_preferences ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------- Scheduler Runs ----------------

def has_scheduler_run_today() -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM scheduler_runs WHERE run_date = ? AND trigger_type = 'cron'",
            (today_str(),),
        ).fetchone()
        return row["c"] > 0


def record_scheduler_run(
    trigger_type: str,
    eligible_found: int,
    calls_started: int,
    skipped_rows: list[dict[str, Any]],
    call_ids: list[str],
) -> dict[str, Any]:
    run_date = today_str()
    ran_at = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO scheduler_runs (
                run_date, ran_at, trigger_type, eligible_found,
                calls_started, skipped_rows_json, call_ids_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_date,
                ran_at,
                trigger_type,
                eligible_found,
                calls_started,
                json.dumps(skipped_rows, ensure_ascii=False),
                json.dumps(call_ids, ensure_ascii=False),
            ),
        )
        row = conn.execute("SELECT * FROM scheduler_runs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _deserialize_scheduler_run(row)


def _deserialize_scheduler_run(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["skipped_rows"] = json.loads(d.pop("skipped_rows_json") or "[]")
    d["call_ids"] = json.loads(d.pop("call_ids_json") or "[]")
    return d


def list_scheduler_runs(limit: int = 20) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM scheduler_runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        runs = [_deserialize_scheduler_run(r) for r in rows]
        all_call_ids = [cid for r in runs for cid in r.get("call_ids", [])]
        call_map: dict[str, dict[str, Any]] = {}
        if all_call_ids:
            placeholders = ",".join("?" for _ in all_call_ids)
            t_rows = conn.execute(
                f"SELECT call_id, number, status FROM call_traces WHERE call_id IN ({placeholders})",
                all_call_ids,
            ).fetchall()
            call_map = {tr["call_id"]: dict(tr) for tr in t_rows}
        for r in runs:
            r["called_numbers"] = [
                call_map[cid] for cid in r.get("call_ids", []) if cid in call_map
            ]
        return runs


# ---------------- Eval Runs & Human Feedback Flywheel ----------------

def save_eval_result(
    run_group_id: str,
    prompt_version: str,
    case_id: str,
    case_kind: str,
    call_id: str,
    passed: bool,
    failure_reason: str,
    trace_snapshot: dict[str, Any],
) -> dict[str, Any]:
    created_at = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO eval_runs (
                run_group_id, prompt_version, case_id, case_kind,
                call_id, passed, failure_reason, trace_snapshot_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_group_id,
                prompt_version,
                case_id,
                case_kind,
                call_id,
                1 if passed else 0,
                failure_reason,
                json.dumps(trace_snapshot, ensure_ascii=False),
                created_at,
            ),
        )
        row = conn.execute("SELECT * FROM eval_runs WHERE id = ?", (cur.lastrowid,)).fetchone()
        d = dict(row)
        d["passed"] = bool(d["passed"])
        snap = json.loads(d.pop("trace_snapshot_json"))
        snap["transcript"] = _enrich_transcript_audio(snap.get("transcript") or [])
        d["trace_snapshot"] = snap
        return d


def list_eval_runs(limit: int = 50) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM eval_runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["passed"] = bool(d["passed"])
            snap = json.loads(d.pop("trace_snapshot_json"))
            snap["transcript"] = _enrich_transcript_audio(snap.get("transcript") or [])
            d["trace_snapshot"] = snap
            out.append(d)
        return out


def add_feedback_correction(
    call_id: str,
    prompt_version: str,
    field_name: str,
    original_value: str,
    corrected_value: str,
    notes: str = "",
) -> dict[str, Any]:
    created_at = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO feedback_corrections (
                call_id, prompt_version, field_name, original_value, corrected_value, notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (call_id, prompt_version, field_name, original_value, corrected_value, notes, created_at),
        )
        row = conn.execute(
            "SELECT * FROM feedback_corrections WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return dict(row)


def list_feedback_corrections(call_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if call_id:
            rows = conn.execute(
                "SELECT * FROM feedback_corrections WHERE call_id = ? ORDER BY id DESC", (call_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM feedback_corrections ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
