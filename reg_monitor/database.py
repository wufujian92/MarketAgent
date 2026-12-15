"""
柬埔寨航空法规智能监测系统 - SQLite 数据库与版本管理模块 (V1.0 + V2.0)
负责法规主表、历史版本链（用于新旧对比）及信源健康状态日志的持久化存储。
"""

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "regulations.db",
)


def compute_hash(text: str) -> str:
    """计算规范化文本的 SHA-256 哈希值，用于精确检测内容变更"""
    normalized = " ".join((text or "").split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class RegulationDB:
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._init_tables()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_tables(self) -> None:
        with self._get_conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS regulations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reg_key TEXT NOT NULL UNIQUE,
                    doc_number TEXT DEFAULT '',
                    title_orig TEXT NOT NULL,
                    title_zh TEXT DEFAULT '',
                    source_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    pdf_url TEXT DEFAULT '',
                    domain_id TEXT DEFAULT 'GENERAL',
                    domain_name TEXT DEFAULT '',
                    priority TEXT DEFAULT 'P2',
                    score INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'ACTIVE',
                    published_date TEXT DEFAULT '',
                    effective_date TEXT DEFAULT '',
                    current_version INTEGER DEFAULT 1,
                    current_hash TEXT NOT NULL,
                    summary_zh TEXT DEFAULT '',
                    impact_analysis TEXT DEFAULT '',
                    action_items TEXT DEFAULT '',
                    alert_sent INTEGER DEFAULT 0,
                    first_seen_at TEXT NOT NULL,
                    last_checked_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_reg_priority ON regulations(priority);
                CREATE INDEX IF NOT EXISTS idx_reg_domain ON regulations(domain_id);
                CREATE INDEX IF NOT EXISTS idx_reg_updated ON regulations(updated_at);
                CREATE INDEX IF NOT EXISTS idx_reg_alert ON regulations(alert_sent);

                CREATE TABLE IF NOT EXISTS regulation_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reg_id INTEGER NOT NULL,
                    version_num INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    diff_summary TEXT DEFAULT '',
                    captured_at TEXT NOT NULL,
                    FOREIGN KEY (reg_id) REFERENCES regulations(id) ON DELETE CASCADE,
                    UNIQUE(reg_id, version_num)
                );

                CREATE INDEX IF NOT EXISTS idx_ver_reg_id ON regulation_versions(reg_id);

                CREATE TABLE IF NOT EXISTS source_health_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    http_code INTEGER DEFAULT 0,
                    items_fetched INTEGER DEFAULT 0,
                    error_msg TEXT DEFAULT '',
                    checked_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_health_source ON source_health_logs(source_id, checked_at);
                """
            )

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def upsert_regulation(self, item: Dict[str, Any]) -> Tuple[str, int, Optional[str]]:
        """
        插入或更新法规记录，并维护历史版本表。
        返回: (变更类型: 'NEW' | 'UPDATED' | 'UNCHANGED', reg_id, 上一版本原文或 None)
        """
        now = self._now_iso()
        reg_key = item["reg_key"]
        raw_text = item.get("raw_text", "") or item.get("title_orig", "")
        new_hash = compute_hash(raw_text)

        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM regulations WHERE reg_key = ?", (reg_key,)
            ).fetchone()

            if row is None:
                cur = conn.execute(
                    """
                    INSERT INTO regulations (
                        reg_key, doc_number, title_orig, title_zh,
                        source_id, source_name, url, pdf_url,
                        domain_id, domain_name, priority, score, status,
                        published_date, effective_date, current_version, current_hash,
                        summary_zh, impact_analysis, action_items,
                        alert_sent, first_seen_at, last_checked_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        reg_key,
                        item.get("doc_number", ""),
                        item["title_orig"],
                        item.get("title_zh", ""),
                        item["source_id"],
                        item["source_name"],
                        item["url"],
                        item.get("pdf_url", ""),
                        item.get("domain_id", "GENERAL"),
                        item.get("domain_name", ""),
                        item.get("priority", "P2"),
                        int(item.get("score", 0)),
                        item.get("status", "ACTIVE"),
                        item.get("published_date", ""),
                        item.get("effective_date", ""),
                        new_hash,
                        item.get("summary_zh", ""),
                        item.get("impact_analysis", ""),
                        item.get("action_items", ""),
                        now,
                        now,
                        now,
                    ),
                )
                reg_id = cur.lastrowid
                conn.execute(
                    """
                    INSERT INTO regulation_versions (
                        reg_id, version_num, content_hash, raw_text, diff_summary, captured_at
                    ) VALUES (?, 1, ?, ?, ?, ?)
                    """,
                    (reg_id, new_hash, raw_text, "首次收录初始版本", now),
                )
                return ("NEW", reg_id, None)

            reg_id = row["id"]
            if row["current_hash"] == new_hash:
                conn.execute(
                    "UPDATE regulations SET last_checked_at = ? WHERE id = ?",
                    (now, reg_id),
                )
                return ("UNCHANGED", reg_id, None)

            prev_ver_row = conn.execute(
                """
                SELECT raw_text FROM regulation_versions
                WHERE reg_id = ? ORDER BY version_num DESC LIMIT 1
                """,
                (reg_id,),
            ).fetchone()
            prev_text = prev_ver_row["raw_text"] if prev_ver_row else ""

            next_version = int(row["current_version"]) + 1
            conn.execute(
                """
                UPDATE regulations SET
                    doc_number = COALESCE(NULLIF(?, ''), doc_number),
                    title_orig = ?,
                    title_zh = COALESCE(NULLIF(?, ''), title_zh),
                    url = ?,
                    pdf_url = COALESCE(NULLIF(?, ''), pdf_url),
                    domain_id = COALESCE(NULLIF(?, ''), domain_id),
                    domain_name = COALESCE(NULLIF(?, ''), domain_name),
                    priority = ?,
                    score = ?,
                    status = 'AMENDED',
                    effective_date = COALESCE(NULLIF(?, ''), effective_date),
                    current_version = ?,
                    current_hash = ?,
                    summary_zh = COALESCE(NULLIF(?, ''), summary_zh),
                    impact_analysis = COALESCE(NULLIF(?, ''), impact_analysis),
                    action_items = COALESCE(NULLIF(?, ''), action_items),
                    alert_sent = 0,
                    last_checked_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    item.get("doc_number", ""),
                    item["title_orig"],
                    item.get("title_zh", ""),
                    item["url"],
                    item.get("pdf_url", ""),
                    item.get("domain_id", ""),
                    item.get("domain_name", ""),
                    item.get("priority", row["priority"]),
                    int(item.get("score", row["score"])),
                    item.get("effective_date", ""),
                    next_version,
                    new_hash,
                    item.get("summary_zh", ""),
                    item.get("impact_analysis", ""),
                    item.get("action_items", ""),
                    now,
                    now,
                    reg_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO regulation_versions (
                    reg_id, version_num, content_hash, raw_text, diff_summary, captured_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    reg_id,
                    next_version,
                    new_hash,
                    raw_text,
                    item.get("diff_summary", f"检测到第 {next_version} 版内容修订"),
                    now,
                ),
            )
            return ("UPDATED", reg_id, prev_text)

    def update_analysis(
        self,
        reg_id: int,
        title_zh: str,
        summary_zh: str,
        impact_analysis: str,
        action_items: str,
        diff_summary: str = "",
    ) -> None:
        """回写 AI 生成的中文译名、合规影响评估、行动清单及新旧版本差异摘要"""
        now = self._now_iso()
        with self._get_conn() as conn:
            conn.execute(
                """
                UPDATE regulations SET
                    title_zh = COALESCE(NULLIF(?, ''), title_zh),
                    summary_zh = ?,
                    impact_analysis = ?,
                    action_items = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (title_zh, summary_zh, impact_analysis, action_items, now, reg_id),
            )
            if diff_summary:
                conn.execute(
                    """
                    UPDATE regulation_versions SET diff_summary = ?
                    WHERE reg_id = ? AND version_num = (
                        SELECT current_version FROM regulations WHERE id = ?
                    )
                    """,
                    (diff_summary, reg_id, reg_id),
                )

    def get_unalerted_high_priority(self, priorities: Tuple[str, ...] = ("P0", "P1")) -> List[Dict[str, Any]]:
        """获取尚未发送微信即时预警的高优先级（P0/P1）法规列表"""
        placeholders = ",".join("?" for _ in priorities)
        query = f"""
            SELECT r.*, v.diff_summary
            FROM regulations r
            LEFT JOIN regulation_versions v
              ON r.id = v.reg_id AND r.current_version = v.version_num
            WHERE r.alert_sent = 0 AND r.priority IN ({placeholders})
            ORDER BY r.priority ASC, r.score DESC, r.updated_at DESC
        """
        with self._get_conn() as conn:
            rows = conn.execute(query, priorities).fetchall()
            return [dict(row) for row in rows]

    def mark_alerts_sent(self, reg_ids: List[int]) -> None:
        """标记指定法规已完成即时微信预警推送"""
        if not reg_ids:
            return
        placeholders = ",".join("?" for _ in reg_ids)
        with self._get_conn() as conn:
            conn.execute(
                f"UPDATE regulations SET alert_sent = 1 WHERE id IN ({placeholders})",
                reg_ids,
            )

    def get_regulations_since(self, since_iso: str) -> List[Dict[str, Any]]:
        """查询指定时间（ISO 格式）之后新增或修订的所有法规，用于生成合规周报/月报"""
        query = """
            SELECT r.*, v.diff_summary
            FROM regulations r
            LEFT JOIN regulation_versions v
              ON r.id = v.reg_id AND r.current_version = v.version_num
            WHERE r.updated_at >= ?
            ORDER BY
                CASE r.priority
                    WHEN 'P0' THEN 1
                    WHEN 'P1' THEN 2
                    WHEN 'P2' THEN 3
                    ELSE 4
                END ASC,
                r.score DESC,
                r.updated_at DESC
        """
        with self._get_conn() as conn:
            rows = conn.execute(query, (since_iso,)).fetchall()
            return [dict(row) for row in rows]

    def get_version_history(self, reg_id: int) -> List[Dict[str, Any]]:
        """查询单条法规的完整历史版本记录"""
        with self._get_conn() as conn:
            rows = conn.execute(
                """
                SELECT id, reg_id, version_num, content_hash, diff_summary, captured_at
                FROM regulation_versions
                WHERE reg_id = ?
                ORDER BY version_num DESC
                """,
                (reg_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def log_source_health(
        self,
        source_id: str,
        source_name: str,
        status: str,
        http_code: int = 0,
        items_fetched: int = 0,
        error_msg: str = "",
    ) -> None:
        """记录信源抓取状态（OK / WAF_BLOCKED / ERROR），便于监控 GDT 等官网连通性"""
        now = self._now_iso()
        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT INTO source_health_logs (
                    source_id, source_name, status, http_code, items_fetched, error_msg, checked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (source_id, source_name, status, http_code, items_fetched, error_msg[:500], now),
            )

    def get_latest_source_health(self) -> List[Dict[str, Any]]:
        """获取各信源最近一次采集的健康状态快照"""
        query = """
            SELECT h.*
            FROM source_health_logs h
            INNER JOIN (
                SELECT source_id, MAX(id) AS max_id
                FROM source_health_logs
                GROUP BY source_id
            ) latest ON h.id = latest.max_id
            ORDER BY h.source_id ASC
        """
        with self._get_conn() as conn:
            rows = conn.execute(query).fetchall()
            return [dict(row) for row in rows]

