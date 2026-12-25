"""Love Live! Staff Archive backend router for Nijigasaki DB."""

from __future__ import annotations

import math
import os
import re
import sqlite3
import threading
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

ROOT_DIR = Path(__file__).resolve().parent.parent


def _resolve_staff_dir() -> Path:
    explicit = os.getenv("STAFF_DATA_DIR", "").strip()
    if explicit:
        return Path(explicit)
    data_dir = Path(os.getenv("DATA_DIR", "/data"))
    candidates = [
        data_dir / "staff",
        data_dir,
        ROOT_DIR / "data" / "staff",
    ]
    for candidate in candidates:
        if (candidate / "ll-anime-staff.db").is_file():
            return candidate
    return data_dir / "staff"


STAFF_DIR = _resolve_staff_dir()
ANIME_DB = STAFF_DIR / "ll-anime-staff.db"
LIVE_DB = STAFF_DIR / "ll-live-staff.db"
CD_DB = STAFF_DIR / "ll-cd-staff.db"

_INDEX_LOCK = threading.RLock()
_INDEX_STAMP: tuple[tuple[str, int, int], ...] | None = None
PERSON_INDEX: dict[str, Any] = {}
KSL_PERSON_WORKS: dict[str, int] = {}

VARIANT_TRANS = str.maketrans({
    "髙": "高",
    "涉": "渉",
    "瀨": "瀬",
    "﨑": "崎",
    "戸": "戸",
    "户": "戸",
    "邊": "辺",
    "邉": "辺",
    "边": "辺",
    "澤": "沢",
    "泽": "沢",
    "齊": "斉",
    "齋": "斉",
    "斎": "斉",
    "廣": "広",
    "广": "広",
    "櫻": "桜",
    "樱": "桜",
    "嶋": "島",
    "島": "島",
    "島": "島",
    "國": "国",
    "學": "学",
    "實": "実",
    "实": "実",
    "貴": "貴",
    "贵": "貴",
    "樹": "樹",
    "树": "樹",
    "鈴": "鈴",
    "铃": "鈴",
    "優": "優",
    "优": "優",
    "將": "将",
    "紀": "紀",
    "纪": "紀",
    "裕": "裕",
    "橋": "橋",
    "桥": "橋",
    "萬": "万",
    "万": "万",
})

MATRIX_ROLES = [
    ("企画", "企画"),
    ("エグゼクティブプロデューサー", "EP"),
    ("チーフプロデューサー", "CP"),
    ("企画プロデューサー", "企画P"),
    ("プロデューサー", "P"),
    ("音楽プロデューサー", "音楽P"),
    ("アニメーションプロデューサー", "アニメP"),
    ("制作事務", "制作事務"),
    ("企画営業", "企画営業"),
    ("宣伝", "宣伝"),
]

SERIES_CATALOG = [
    {"key": "muse", "label": "μ's / ラブライブ！"},
    {"key": "aqours", "label": "Aqours / サンシャイン!!"},
    {"key": "nijigasaki", "label": "虹ヶ咲学園スクールアイドル同好会"},
    {"key": "liella", "label": "Liella! / スーパースター!!"},
    {"key": "hasunosora", "label": "蓮ノ空女学院スクールアイドルクラブ"},
    {"key": "bluebird", "label": "蓝鸟 / イキヅライブ！ BLUEBIRD"},
    {"key": "yohane", "label": "幻日のヨハネ"},
    {"key": "musical", "label": "スクールアイドルミュージカル"},
    {"key": "series_all", "label": "系列合同 / 跨团"},
]

ANILIVE_LIVE_LINKS: dict[int, list[dict]] = {
    1: [{"label": "网盘", "flags": "BD/SCANS", "url": "https://pan.baidu.com/s/1h8UMDx9xQQBbgNpUyB710g", "pwd": "6iu3"}],
    2: [{"label": "网盘", "flags": "BD/SCANS", "url": "https://pan.baidu.com/s/1kku5ea6zy8vZbuyZfWdHNA", "pwd": "vsgv"}],
    4: [{"label": "网盘", "flags": "BD/SCANS", "url": "https://pan.baidu.com/s/1mGVhHbQxRSGxh9WgctWmDA", "pwd": "jnty"}],
    5: [{"label": "网盘", "flags": "BD/SCANS", "url": "https://pan.baidu.com/s/1I9xeFxhT91xe1w4PVIi4KQ", "pwd": "qodl"}],
    7: [{"label": "网盘", "flags": "BD/SCANS", "url": "https://pan.baidu.com/s/1doH1jVXK3MMTfRVh5rP55w", "pwd": "yqv2"}],
    41: [{"label": "网盘", "flags": "BD", "url": "https://pan.baidu.com/s/11iIPp8E_nfit_RJkX7y0Vg", "pwd": "q7g6"}],
    42: [{"label": "网盘", "flags": "BD", "url": "https://pan.baidu.com/s/1kZfuAbMXVDfpOwQRxIg-ng", "pwd": "tsa5"}],
    50: [{"label": "网盘", "flags": "BD/SCANS", "url": "https://pan.baidu.com/s/1t7ytILOSBm2kEH3sCqx3ug", "pwd": "ghqy"}],
    43: [{"label": "网盘", "flags": "BD", "url": "https://pan.baidu.com/s/1RW5t_-1Ym-CbMPa8ufsiFA", "pwd": "t3pt"}],
    46: [
        {"label": "LOST WORLD", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1VDT8UIhAQmc2M-tipHunYw", "pwd": "0lfs"},
        {"label": "WHITE ISLAND", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/17pINdHN-JtxaTj9rCre4wg", "pwd": "f34d"},
    ],
    85: [{"label": "6th 合集", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1Z-iNns6FRUCwMtPakLAo6g", "pwd": "pgtx"}],
    86: [{"label": "6th 合集", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1Z-iNns6FRUCwMtPakLAo6g", "pwd": "pgtx"}],
    100: [{"label": "网盘", "flags": "BD", "url": "https://pan.baidu.com/s/1Lap_Z43I7oxSLt9wmNeNZA", "pwd": "vofb"}],
    111: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1N_GXFy37mO5UzKBTu0nVOQ", "pwd": "rdo5"}],
    114: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1odh9SVxaeX1_Pv2DUPj-_A", "pwd": "kxhj"}],
    112: [{"label": "网盘", "flags": "BD/WEB/SCANS", "url": "https://pan.baidu.com/s/169-5y1Nwpc0FKiaXQTukcQ", "pwd": "0j6g"}],
    117: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1a2uMlv7lPMnNhdOVR6EYbg", "pwd": "7gdl"}],
    118: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1hiKdR6-rqPmgnTiUo7wobg", "pwd": "z9rn"}],
    115: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1DMGtRR22Aht8SLnivC5lZg", "pwd": "7z6b"}],
    119: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1Y2OzhNv6Auaw_q_nnaUt_g", "pwd": "8skh"}],
    131: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1caSwKHmGVTyCKOeFyWkEQQ", "pwd": "fn7w"}],
    130: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/16OFs-rE8UqYxSh6k46uLNA", "pwd": "dbjo"}],
    129: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1uS0WTKKrhIMxZ1FoRpMERA", "pwd": "e0gk"}],
    137: [{"label": "专辑盘", "flags": "ALBUM", "url": "https://pan.baidu.com/s/1j_YMyY_iyW8EJFPQyJ9DAA", "pwd": "c5b8"}],
    135: [
        {"label": "3rd Tour", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1IyJMxAnH760eUB7a-KhKaQ", "pwd": "phxz"},
        {"label": "TRY TRY UNITY", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1D7FyAmkr2fVnSMjbua92XA", "pwd": "gwjk"},
    ],
    132: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/18XnHuGRaH6GtU0ojO0PXqw", "pwd": "axza"}],
    143: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1K2mMXov2jy5G-afLHbpIGQ", "pwd": "bswi"}],
    138: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1JotZ_ik5T105YW0wO6GOZQ", "pwd": "nmsl"}],
    141: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1mcTFZ8O9pbe0CGCNONwWEA", "pwd": "fhq9"}],
    142: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1fXlqqn4LgTWgfAKka3gAjg", "pwd": "pufp"}],
    148: [
        {"label": "1st Gen", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/13zlZjD1MtgPyCOHK4-NgtQ", "pwd": "vbjs"},
        {"label": "Special", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/1L1trz89yyW-jV9y2heRR4Q", "pwd": "6f11"},
    ],
    147: [{"label": "网盘", "flags": "BD/WEB", "url": "https://pan.baidu.com/s/18NXk2EB9GIIGse0vOq67tA", "pwd": "9jyg"}],
    146: [{"label": "网盘", "flags": "WEB", "url": "https://pan.baidu.com/s/15uLe9qA3O_WCuz8piMYtrg", "pwd": "yx7t"}],
    153: [{"label": "网盘", "flags": "WEB", "url": "https://pan.baidu.com/s/1MgBjkk7qA3JUvZbMAYvFCw", "pwd": "hmqa"}],
    152: [{"label": "网盘", "flags": "WEB", "url": "https://pan.baidu.com/s/1WZpRlPmjSQcY5ZdA_e0TwA", "pwd": "2cx2"}],
    154: [{"label": "网盘", "flags": "WEB", "url": "https://pan.baidu.com/s/1M4dh9wM4DSXP0fvrDt34kQ", "pwd": "mnpq"}],
}

def format_pan_links(links: list[dict]) -> list[dict]:
    out = []
    for item in links:
        d = dict(item)
        url = (d.get("url") or "").strip()
        pwd = (d.get("pwd") or "").strip()
        if url and pwd and "pwd=" not in url.lower():
            sep = "&" if "?" in url else "?"
            d["url"] = f"{url}{sep}pwd={pwd}"
        out.append(d)
    return out


BLUEBIRD_WEB_LIVES = [
    {
        "extra_key": "bluebird_2nd",
        "llfans_id": None,
        "released_at": "",
        "event_date_start": "2026-09-19",
        "event_date_end": "2026-09-20",
        "series": "イキヅライブ！ LOVELIVE! BLUEBIRD",
        "llfans_name": "イキヅライブ！ LOVELIVE! BLUEBIRD いきづらい部！ 2nd LIVE Dou-Da? DOING! ～Reply to L～",
        "coverage_status": "web_only",
        "note": "尚未发售 BD（AniLive 已有 WEB 录播）",
        "llfans_url": None,
        "anilive_links": [{"label": "网盘", "flags": "WEB", "url": "https://pan.baidu.com/s/1lyD2zBupxxwJayj61PONkg", "pwd": "awux"}],
    },
]
BLUEBIRD_WEB_LIVE_KEYS = {item["extra_key"] for item in BLUEBIRD_WEB_LIVES}

# Local release IDs for bonus footage without a standalone LL-Fans videogram.
ANILIVE_LOCAL_BD_LINKS = {
    73: [{"label": "网盘", "flags": "WEB", "url": "https://pan.baidu.com/s/1N9iIBid0Mt3qp3rSEaGrfA", "pwd": "ntms"}],
    75: [{"label": "网盘", "flags": "BD", "url": "https://pan.baidu.com/s/1KimRGg2OkWhJyPixw4rRjg", "pwd": "ox2g"}],
}


def missing_local_bds(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute("""
        SELECT id AS release_id, NULL AS llfans_id, title AS llfans_name,
               series, release_date AS released_at, event_date_start, event_date_end,
               'missing_credits' AS coverage_status, notes AS note
        FROM releases
        WHERE llfans_videogram_id IS NULL AND release_date > '' AND credit_status = 'missing'
    """)]


def series_matches(raw_series: str | None, filter_key: str) -> bool:
    if not filter_key:
        return True
    raw = (raw_series or "").strip()
    if not raw:
        return False
    parts = [p.strip() for p in raw.split(" / ") if p.strip()]
    if filter_key == "muse":
        return any(p == "ラブライブ！" for p in parts)
    if filter_key == "aqours":
        return any("サンシャイン!!" in p for p in parts)
    if filter_key == "nijigasaki":
        return any("虹ヶ咲" in p for p in parts)
    if filter_key == "liella":
        return any("スーパースター" in p for p in parts)
    if filter_key == "hasunosora":
        return any("蓮ノ空" in p for p in parts)
    if filter_key == "bluebird":
        return any("イキヅライブ" in p or "BLUEBIRD" in p.upper() or "いきづらい部" in p for p in parts)
    if filter_key == "yohane":
        return any("幻日のヨハネ" in p for p in parts)
    if filter_key == "musical":
        return any("スクールアイドルミュージカル" in p for p in parts)
    if filter_key == "series_all":
        return "LoveLive! Series" in raw or " / " in raw
    return filter_key in raw


def norm_key(name: str | None) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFKC", name).strip()
    s = re.sub(r"[\s\u3000・･]+", "", s)
    return s.translate(VARIANT_TRANS).lower()


ROLE_CANONICAL_MAP: dict[str, str] = {
    "producer": "プロデューサー",
    "プロデューサー": "プロデューサー",
    "executive producer": "エグゼクティブプロデューサー",
    "エグゼクティブプロデューサー": "エグゼクティブプロデューサー",
    "chief producer": "チーフプロデューサー",
    "チーフプロデューサー": "チーフプロデューサー",
    "associate producer": "アソシエイトプロデューサー",
    "アソシエイトプロデューサー": "アソシエイトプロデューサー",
    "assistant producer": "アシスタントプロデューサー",
    "アシスタントプロデューサー": "アシスタントプロデューサー",
    "ar": "A&R",
    "a&r": "A&R",
    "a & r": "A&R",
    "artist management": "アーティストマネジメント",
    "アーティストマネジメント": "アーティストマネジメント",
    "management": "マネジメント",
    "マネジメント": "マネジメント",
    "sales promotion": "セールスプロモーション",
    "セールスプロモーション": "セールスプロモーション",
    "sales promotion producer": "セールスプロモーションプロデューサー",
    "セールスプロモーションプロデューサー": "セールスプロモーションプロデューサー",
    "promotion": "プロモーション",
    "プロモーション": "プロモーション",
    "promotion producer": "プロモーションプロデューサー",
    "プロモーションプロデューサー": "プロモーションプロデューサー",
    "creative producer": "クリエイティブプロデューサー",
    "クリエイティブプロデューサー": "クリエイティブプロデューサー",
    "creative director": "クリエイティブディレクター",
    "クリエイティブディレクター": "クリエイティブディレクター",
    "creative coordinate": "クリエイティブコーディネート",
    "クリエイティブコーディネート": "クリエイティブコーディネート",
    "general manager": "ゼネラルマネージャー",
    "ゼネラルマネージャー": "ゼネラルマネージャー",
    "chief manager": "チーフマネージャー",
    "チーフマネージャー": "チーフマネージャー",
    "special thanks": "スペシャルサンクス",
    "スペシャルサンクス": "スペシャルサンクス",
    "composer": "作曲",
    "作曲": "作曲",
    "arranger": "編曲",
    "編曲": "編曲",
    "lyricist": "作詞",
    "作詞": "作詞",
}


def canonical_role(role: str | None) -> str:
    if not role:
        return ""
    s = unicodedata.normalize("NFKC", role).strip()
    if not s:
        return ""
    lookup = re.sub(r"\s+", " ", s).replace("・", "").replace("･", "").lower()
    return ROLE_CANONICAL_MAP.get(lookup, s)


AFFILIATION_CANONICAL_MAP: dict[str, str] = {
    "amuse": "Amuse",
    "bandai namco music live": "Bandai Namco Music Live",
    "bnml": "Bandai Namco Music Live",
    "bandai namco arts": "BANDAI NAMCO Arts",
    "bandai namco artists": "BANDAI NAMCO Arts",
    "bna": "BANDAI NAMCO Arts",
    "bandai namco filmworks": "Bandai Namco Filmworks",
    "bnfw": "Bandai Namco Filmworks",
    "bushiroad": "Bushiroad",
    "ブシロード": "Bushiroad",
    "kadokawa": "KADOKAWA",
    "角川": "KADOKAWA",
    "atd": "atd inc.",
    "atd inc.": "atd inc.",
    "nippon columbia": "Nippon Columbia",
    "face music": "FACE MUSIC",
    "facemusic": "FACE MUSIC",
    "scoop music": "SCOOP Music",
    "jazzin'park": "Jazzin'park",
    "n/y inc.": "N/Y inc.",
    "ny inc.": "N/Y inc.",
    "asahi production": "ASAHI PRODUCTION",
    "redefine": "Redefine",
    "sister": "SISTER.INC.",
    "sister.inc.": "SISTER.INC.",
    "japan central music,ltd": "Japan Central Music,LTD.",
    "japan central music,ltd.": "Japan Central Music,LTD.",
    "five eighth": "Five Eighth",
    "five eighth inc.": "Five Eighth",
    "coo": "COO inc.",
    "coo inc.": "COO inc.",
    "brooklyn ny": "Brooklyn, NY",
    "brooklyn, ny": "Brooklyn, NY",
    "artre refact": "Arte Refact",
    "kibatsh inc.": "kibatsu inc.",
    "startdust": "STARDUST",
    "imagica ema": "Imagica EMS",
}


def canonical_affiliation(aff: str | None) -> str:
    if not aff:
        return ""
    s = unicodedata.normalize("NFKC", aff).strip()
    if not s:
        return ""
    s = re.sub(r"\s+", " ", s).replace("’", "'").replace("‘", "'")
    return AFFILIATION_CANONICAL_MAP.get(s.lower(), s)


def open_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def open_rw(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def load_ui_notes(conn: sqlite3.Connection) -> dict[str, str]:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ui_notes'"
    ).fetchone()
    if not row:
        return {}
    return {r["target_key"]: (r["note"] or "") for r in conn.execute("SELECT target_key, note FROM ui_notes")}


def save_note(target: str, item_id: object, note: str) -> tuple[int, dict]:
    note_clean = note.strip()
    note_val = note_clean if note_clean else None

    if target == "llfans_videogram":
        try:
            vid = int(item_id)
        except (TypeError, ValueError):
            return 400, {"error": "invalid id"}
        conn = open_rw(LIVE_DB)
        try:
            cur = conn.execute("UPDATE llfans_videograms SET note = ? WHERE llfans_id = ?", (note_val, vid))
            conn.commit()
            if cur.rowcount == 0:
                return 404, {"error": "not found"}
            return 200, {"ok": True, "target": target, "id": vid, "note": note_clean}
        finally:
            conn.close()

    if target in ("bluebird_web_live", "person_label"):
        key = str(item_id or "").strip()
        if target == "person_label":
            if key not in PERSON_INDEX["by_key"]:
                return 404, {"error": "not found"}
            if len(note_clean) > 32 or len(note_clean.splitlines()) > 1:
                return 400, {"error": "标记限单行 32 字"}
        elif key not in BLUEBIRD_WEB_LIVE_KEYS:
            return 404, {"error": "not found"}
        conn = open_rw(LIVE_DB)
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS ui_notes (
                    target_key TEXT PRIMARY KEY,
                    note TEXT,
                    updated_at TEXT NOT NULL
                )
            """)
            now = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO ui_notes (target_key, note, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(target_key) DO UPDATE SET note = excluded.note, updated_at = excluded.updated_at
                """,
                (f"person:{key}" if target == "person_label" else key, note_clean, now),
            )
            conn.commit()
            if target == "person_label":
                PERSON_INDEX["by_key"][key]["label"] = note_clean
            return 200, {"ok": True, "target": target, "id": key, "note": note_clean}
        finally:
            conn.close()

    if target == "live_release":
        try:
            rid = int(item_id)
        except (TypeError, ValueError):
            return 400, {"error": "invalid id"}
        conn = open_rw(LIVE_DB)
        try:
            cur = conn.execute("UPDATE releases SET notes = ? WHERE id = ?", (note_val, rid))
            conn.commit()
            if cur.rowcount == 0:
                return 404, {"error": "not found"}
            return 200, {"ok": True, "target": target, "id": rid, "note": note_clean}
        finally:
            conn.close()

    if target == "anime_work":
        try:
            wid = int(item_id)
        except (TypeError, ValueError):
            return 400, {"error": "invalid id"}
        conn = open_rw(ANIME_DB)
        try:
            cur = conn.execute("UPDATE works SET notes = ? WHERE id = ?", (note_val, wid))
            conn.commit()
            if cur.rowcount == 0:
                return 404, {"error": "not found"}
            return 200, {"ok": True, "target": target, "id": wid, "note": note_clean}
        finally:
            conn.close()

    return 400, {"error": "unsupported target"}


def _album_series(conn: sqlite3.Connection) -> dict[int, str]:
    grouped: dict[int, set[str]] = defaultdict(set)
    for row in conn.execute("""
        SELECT m.album_id, l.series
        FROM llfans_vgmdb_map m
        JOIN llfans_cds l ON l.llfans_id = m.llfans_id
        WHERE l.series IS NOT NULL AND l.series != ''
    """):
        grouped[row["album_id"]].update(s.strip() for s in row["series"].split(" / ") if s.strip())
    return {aid: " / ".join(sorted(parts)) for aid, parts in grouped.items()}


def _matching_series_keys(raw_series: str | None) -> list[str]:
    # A shared credit cannot establish a staff role in each participating group.
    if series_matches(raw_series, "series_all"):
        return ["series_all"]
    return [s["key"] for s in SERIES_CATALOG if series_matches(raw_series, s["key"])]


def build_person_index() -> dict:
    """Build a unified cross-DB person index in memory for instant search & timelines."""
    people: dict[str, dict] = {}

    def touch(display_name: str, alt_name: str | None = None) -> tuple[str, dict]:
        key = norm_key(display_name)
        if not key:
            return "", {}
        entry = people.get(key)
        if entry is None:
            entry = {
                "key": key,
                "name": display_name.strip(),
                "aliases": set(),
                "anime_count": 0,
                "live_count": 0,
                "cd_count": 0,
                "anime_works": set(),
                "live_releases": set(),
                "cd_albums": set(),
                "roles": defaultdict(int),
                "affiliations": set(),
                "series": set(),
                "first_date": None,
                "last_date": None,
                "planning_hits": 0,
            }
            people[key] = entry
        entry["aliases"].add(display_name.strip())
        if alt_name and alt_name.strip():
            entry["aliases"].add(alt_name.strip())
        # Prefer Japanese kanji name with fewer spaces as primary display name
        cur = entry["name"]
        cand = display_name.strip()
        if any("\u3040" <= ch <= "\u9fff" for ch in cand) and not any("\u3040" <= ch <= "\u9fff" for ch in cur):
            entry["name"] = cand
        return key, entry

    def bump_date(entry: dict, dt: str | None) -> None:
        if not dt or not re.match(r"^\d{4}", dt):
            return
        if entry["first_date"] is None or dt < entry["first_date"]:
            entry["first_date"] = dt
        if entry["last_date"] is None or dt > entry["last_date"]:
            entry["last_date"] = dt

    # 1. Anime DB
    conn = open_ro(ANIME_DB)
    for r in conn.execute("""
        SELECT c.work_id, c.name_norm, c.name_raw, c.role_norm, c.role_category,
               c.affiliation, w.release_date, w.series
        FROM credits c
        JOIN works w ON w.id = c.work_id
        WHERE c.entity_type = 'person'
    """):
        key, entry = touch(r["name_norm"], r["name_raw"])
        if not key:
            continue
        entry["anime_count"] += 1
        entry["anime_works"].add(r["work_id"])
        crole = canonical_role(r["role_norm"])
        if crole:
            entry["roles"][crole] += 1
        if r["role_category"] in ("executive", "producer", "music", "marketing"):
            entry["planning_hits"] += 1
        caff = canonical_affiliation(r["affiliation"])
        if caff:
            entry["affiliations"].add(caff)
        if r["series"]:
            entry["series"].add(r["series"])
        bump_date(entry, r["release_date"])
    conn.close()

    # 2. Live BD DB
    conn = open_ro(LIVE_DB)
    for r in conn.execute("""
        SELECT c.release_id, c.name_norm, c.name_raw, c.role_norm,
               c.affiliation, r.event_date_start, r.release_date, r.series
        FROM credits c
        JOIN releases r ON r.id = c.release_id
        WHERE c.entity_type = 'person'
    """):
        key, entry = touch(r["name_norm"], r["name_raw"])
        if not key:
            continue
        entry["live_count"] += 1
        entry["live_releases"].add(r["release_id"])
        crole = canonical_role(r["role_norm"])
        if crole:
            entry["roles"][crole] += 1
        entry["planning_hits"] += 1
        caff = canonical_affiliation(r["affiliation"])
        if caff:
            entry["affiliations"].add(caff)
        if r["series"]:
            entry["series"].add(r["series"])
        bump_date(entry, r["release_date"] or r["event_date_start"])
    conn.close()

    # 3. CD DB (credits table has clean paired ja/en names)
    conn = open_ro(CD_DB)
    album_series = _album_series(conn)

    for r in conn.execute("""
        SELECT c.album_id, c.name_ja, c.name_en, c.role_ja, c.role_en,
               c.affiliation_ja, c.affiliation_en, a.release_date, a.products
        FROM credits c
        JOIN albums a ON a.album_id = c.album_id
    """):
        primary = (r["name_ja"] or r["name_en"] or "").strip()
        alt = (r["name_en"] if r["name_ja"] else None)
        if not primary:
            continue
        key, entry = touch(primary, alt)
        if not key:
            continue
        entry["cd_count"] += 1
        entry["cd_albums"].add(r["album_id"])
        raw_role = (r["role_ja"] or r["role_en"] or "").strip()
        role = canonical_role(raw_role)
        if role:
            entry["roles"][role] += 1
            rl = raw_role.lower()
            crl = role.lower()
            if any(
                k in rl or k in crl
                for k in ("producer", "a&r", "director", "プロデューサー", "企画", "宣伝", "manager", "マネージャー", "ディレクター")
            ):
                entry["planning_hits"] += 1
        aff = canonical_affiliation(r["affiliation_ja"] or r["affiliation_en"])
        if aff:
            entry["affiliations"].add(aff)
        series = album_series.get(r["album_id"]) or r["products"]
        if series:
            entry["series"].add(series)
        bump_date(entry, r["release_date"])
    conn.close()

    # Finalize serializable list and facet counts (counted by distinct people)
    records = []
    by_key = {}
    role_people_cnt: dict[str, int] = defaultdict(int)
    aff_people_cnt: dict[str, int] = defaultdict(int)
    series_keys_catalog = [s["key"] for s in SERIES_CATALOG]

    for key, e in people.items():
        top_roles = [k for k, _ in sorted(e["roles"].items(), key=lambda kv: (-kv[1], kv[0]))[:6]]
        all_roles = sorted(e["roles"].keys())
        all_affs = sorted(e["affiliations"])
        for rname in all_roles:
            role_people_cnt[rname] += 1
        for aname in all_affs:
            aff_people_cnt[aname] += 1
        keys = {sk for s in e["series"] for sk in _matching_series_keys(s)}
        matched_series = [sk for sk in series_keys_catalog if sk in keys]
        rec = {
            "key": key,
            "name": e["name"],
            "aliases": sorted(a for a in e["aliases"] if a != e["name"])[:8],
            "search_blob": " ".join(
                [key, e["name"].lower()] + [norm_key(a) for a in e["aliases"]] + [a.lower() for a in e["aliases"]]
            ),
            "_roles_lower": {rname.lower() for rname in all_roles},
            "_affs_lower": {aname.lower() for aname in all_affs},
            "_series_keys": set(matched_series),
            "anime_works": len(e["anime_works"]),
            "live_releases": len(e["live_releases"]),
            "cd_albums": len(e["cd_albums"]),
            "anime_credits": e["anime_count"],
            "live_credits": e["live_count"],
            "cd_credits": e["cd_count"],
            "total_works": len(e["anime_works"]) + len(e["live_releases"]) + len(e["cd_albums"]),
            "db_span": int(len(e["anime_works"]) > 0) + int(len(e["live_releases"]) > 0) + int(len(e["cd_albums"]) > 0),
            "planning_hits": e["planning_hits"],
            "top_roles": top_roles,
            "affiliations": all_affs[:6],
            "series": sorted(e["series"]),
            "series_keys": matched_series,
            "first_date": e["first_date"],
            "last_date": e["last_date"],
        }
        records.append(rec)
        by_key[key] = rec

    conn = open_ro(LIVE_DB)
    try:
        for target, label in load_ui_notes(conn).items():
            if target.startswith("person:") and target[7:] in by_key:
                by_key[target[7:]]["label"] = label
    finally:
        conn.close()

    records.sort(key=lambda x: (-x["db_span"], -x["planning_hits"], -x["total_works"], x["name"]))
    top_roles_facet = [
        {"name": k, "count": v}
        for k, v in sorted(role_people_cnt.items(), key=lambda kv: (-kv[1], kv[0]))[:40]
    ]
    top_affs_facet = [
        {"name": k, "count": v}
        for k, v in sorted(aff_people_cnt.items(), key=lambda kv: (-kv[1], kv[0]))[:40]
    ]
    return {
        "records": records,
        "by_key": by_key,
        "top_roles": top_roles_facet,
        "top_affiliations": top_affs_facet,
    }


def build_ksl_person_works() -> dict[str, int]:
    conn = open_ro(ANIME_DB)
    works_by_key: dict[str, set[int]] = defaultdict(set)
    try:
        for r in conn.execute("SELECT name, work_id FROM ksl_staff WHERE is_studio = 0 AND work_id IS NOT NULL"):
            k = norm_key(r["name"])
            if k:
                works_by_key[k].add(r["work_id"])
    finally:
        conn.close()
    return {k: len(v) for k, v in works_by_key.items()}


def ensure_index() -> None:
    global STAFF_DIR, ANIME_DB, LIVE_DB, CD_DB, _INDEX_STAMP
    resolved = _resolve_staff_dir()
    anime_db = resolved / "ll-anime-staff.db"
    live_db = resolved / "ll-live-staff.db"
    cd_db = resolved / "ll-cd-staff.db"
    if not (anime_db.is_file() and live_db.is_file() and cd_db.is_file()):
        raise HTTPException(503, "Staff 数据库未就绪")
    stamp = tuple(
        (str(p), p.stat().st_mtime_ns, p.stat().st_size)
        for p in (anime_db, live_db, cd_db)
    )
    if _INDEX_STAMP == stamp and PERSON_INDEX:
        return
    with _INDEX_LOCK:
        if _INDEX_STAMP == stamp and PERSON_INDEX:
            return
        STAFF_DIR = resolved
        ANIME_DB = anime_db
        LIVE_DB = live_db
        CD_DB = cd_db
        new_person_index = build_person_index()
        new_ksl_works = build_ksl_person_works()
        PERSON_INDEX.clear()
        PERSON_INDEX.update(new_person_index)
        KSL_PERSON_WORKS.clear()
        KSL_PERSON_WORKS.update(new_ksl_works)
        _INDEX_STAMP = stamp


# Core planning / production / executive role tiers: canonical_role -> (tier_weight, short_label)
CORE_ROLE_TIERS: dict[str, tuple[float, str]] = {
    "エグゼクティブプロデューサー": (5.0, "EP"),
    "General Producer": (5.0, "GP"),
    "ゼネラルプロデューサー": (5.0, "GP"),
    "企画": (5.0, "企画"),
    "チーフプロデューサー": (4.5, "CP"),
    "Executive Director": (4.5, "ED"),
    "企画プロデューサー": (4.2, "企画P"),
    "プロデューサー": (4.0, "P"),
    "監督": (4.0, "監督"),
    "音楽プロデューサー": (3.8, "音楽P"),
    "ゼネラルマネージャー": (3.8, "GM"),
    "アニメーションプロデューサー": (3.6, "AniP"),
    "クリエイティブプロデューサー": (3.6, "CrP"),
    "宣伝プロデューサー": (3.5, "宣伝P"),
    "プロモーションプロデューサー": (3.5, "PromoP"),
    "セールスプロモーションプロデューサー": (3.5, "SP-P"),
    "チーフマネージャー": (3.5, "CM"),
    "アソシエイトプロデューサー": (3.2, "AssocP"),
    "A&R": (3.2, "A&R"),
    "クリエイティブディレクター": (3.0, "CDir"),
    "アシスタントプロデューサー": (2.8, "AsstP"),
    "アーティストマネジメント": (2.8, "AM"),
    "副監督": (2.8, "副監督"),
    "ライブプロモーション": (2.6, "LiveP"),
    "制作": (2.5, "制作"),
    "企画営業": (2.5, "企画営業"),
    "宣伝": (2.4, "宣伝"),
    "プロモーション": (2.4, "Promo"),
    "マネジメント": (2.4, "Mgmt"),
    "セールスプロモーション": (2.2, "SP"),
    "クリエイティブコーディネート": (2.2, "CrCoord"),
    "Director": (2.2, "Dir"),
    "制作デスク": (2.0, "デスク"),
    "Sound Director": (2.0, "SDir"),
}

CORE_SERIES_SHORT: dict[str, str] = {
    "muse": "μ's",
    "aqours": "Aqours",
    "nijigasaki": "虹ヶ咲",
    "liella": "Liella!",
    "hasunosora": "蓮ノ空",
    "bluebird": "BLUEBIRD",
    "yohane": "幻日",
    "musical": "音乐剧",
    "series_all": "跨团合同",
}


def build_core_heatmap_cache() -> tuple[dict[tuple[str, str], list[tuple]], dict[tuple[str, str], dict[str, int]]]:
    """Pre-aggregate core staff appearances bucketed by (series_key, db).

    Each tuple: (year: int | None, pkey: str, item_id: int, crole: str, tier: float, abbr: str, aff: str)
    """
    buckets: dict[tuple[str, str], list[tuple]] = defaultdict(list)
    latest: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()

    def push(skeys: list[str] | set[str], db: str, dt: str | None, pkey: str, item_id: int, role_raw: str | None, aff: str | None) -> None:
        if not pkey or not skeys:
            return
        yr = int(dt[:4]) if dt and re.match(r"^\d{4}", dt) else None
        if yr and dt[:10] <= today:
            for sk in skeys:
                seen = latest[(sk, db)]
                seen[pkey] = max(seen.get(pkey, 0), yr)
        crole = canonical_role(role_raw)
        meta = CORE_ROLE_TIERS.get(crole)
        if not meta:
            return
        tier, abbr = meta
        aff_s = canonical_affiliation(aff)
        for sk in skeys:
            buckets[(sk, db)].append((yr, pkey, item_id, crole, tier, abbr, aff_s))

    # 1. Anime DB
    ca = open_ro(ANIME_DB)
    try:
        for r in ca.execute("""
            SELECT c.work_id, c.name_norm, c.role_norm, c.affiliation, w.release_date, w.series
            FROM credits c
            JOIN works w ON w.id = c.work_id
            WHERE c.entity_type = 'person'
        """):
            push(
                _matching_series_keys(r["series"]),
                "anime",
                r["release_date"],
                norm_key(r["name_norm"]),
                r["work_id"],
                r["role_norm"],
                r["affiliation"],
            )
    finally:
        ca.close()

    # 2. Live BD DB
    cl = open_ro(LIVE_DB)
    try:
        for r in cl.execute("""
            SELECT c.release_id, c.name_norm, c.role_norm, c.affiliation,
                   r.release_date, r.event_date_start, r.series
            FROM credits c
            JOIN releases r ON r.id = c.release_id
            WHERE c.entity_type = 'person'
        """):
            push(
                _matching_series_keys(r["series"]),
                "live",
                r["release_date"] or r["event_date_start"],
                norm_key(r["name_norm"]),
                r["release_id"],
                r["role_norm"],
                r["affiliation"],
            )
    finally:
        cl.close()

    # 3. CD DB
    cc = open_ro(CD_DB)
    try:
        album_series = _album_series(cc)

        for r in cc.execute("""
            SELECT c.album_id, c.name_ja, c.name_en, c.role_ja, c.role_en,
                   c.affiliation_ja, c.affiliation_en, a.release_date, a.products
            FROM credits c
            JOIN albums a ON a.album_id = c.album_id
        """):
            primary = (r["name_ja"] or r["name_en"] or "").strip()
            push(
                _matching_series_keys(album_series.get(r["album_id"]) or r["products"]),
                "cd",
                r["release_date"],
                norm_key(primary),
                r["album_id"],
                r["role_ja"] or r["role_en"],
                r["affiliation_ja"] or r["affiliation_en"],
            )
    finally:
        cc.close()

    return buckets, latest


def person_count(key: str | None) -> int:
    if not key:
        return 0
    rec = PERSON_INDEX["by_key"].get(key)
    base = rec["total_works"] if rec else 0
    return max(base, KSL_PERSON_WORKS.get(key, 0))


def _public_person(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if k != "search_blob" and not k.startswith("_")}


def get_overview() -> dict:
    ca = open_ro(ANIME_DB)
    cl = open_ro(LIVE_DB)
    cc = open_ro(CD_DB)
    try:
        today_jst = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
        anime_works_rows = list(ca.execute("""
            SELECT w.id, w.title, w.series, w.work_type, w.release_date,
                   (SELECT COUNT(*) FROM credits cr WHERE cr.work_id = w.id) AS credit_count,
                   (SELECT COUNT(*) FROM ksl_menus km WHERE km.work_id = w.id) AS ksl_menu_count
            FROM works w
        """))
        anime_missing_cnt = sum(1 for w in anime_works_rows if w["credit_count"] == 0 or w["ksl_menu_count"] == 0)
        anime_stats = {
            "works": len(anime_works_rows),
            "covered_works": len(anime_works_rows) - anime_missing_cnt,
            "credits": ca.execute("SELECT COUNT(*) FROM credits").fetchone()[0],
            "ksl_staff": ca.execute("SELECT COUNT(*) FROM ksl_staff").fetchone()[0],
            "ksl_menus": ca.execute("SELECT COUNT(*) FROM ksl_menus").fetchone()[0],
            "people": ca.execute("SELECT COUNT(DISTINCT name_norm) FROM credits WHERE entity_type='person'").fetchone()[0],
            "series": [r[0] for r in ca.execute("SELECT DISTINCT series FROM works ORDER BY series")],
        }

        live_vid_rows = list(cl.execute(
            "SELECT llfans_id, series, coverage_status FROM llfans_videograms"
        ))
        local_bds = missing_local_bds(cl)
        live_cov: dict[str, int] = defaultdict(int)
        for v in live_vid_rows:
            live_cov[v["coverage_status"]] += 1
        live_cov_dict = dict(live_cov)
        live_missing_cnt = sum(
            1 for v in live_vid_rows
            if v["coverage_status"] not in ("complete", "copied", "duplicate_on_llfans")
        ) + len(BLUEBIRD_WEB_LIVES) + len(local_bds)
        live_covered_cnt = live_cov_dict.get("complete", 0) + live_cov_dict.get("copied", 0)
        live_effective_total = live_covered_cnt + live_missing_cnt
        live_stats = {
            "releases": cl.execute("SELECT COUNT(*) FROM releases").fetchone()[0],
            "credits": cl.execute("SELECT COUNT(*) FROM credits").fetchone()[0],
            "people": cl.execute("SELECT COUNT(DISTINCT name_norm) FROM credits WHERE entity_type='person'").fetchone()[0],
            "llfans_total": len(live_vid_rows),
            "effective_total": live_effective_total,
            "covered_total": live_covered_cnt,
            "missing_total": live_missing_cnt,
            "coverage": live_cov_dict,
            "series": [r[0] for r in cl.execute("SELECT DISTINCT series FROM releases ORDER BY series")],
        }

        cd_rows = list(cc.execute(
            f"""
            SELECT series, release_date,
                   CASE WHEN {CD_IS_BONUS_OR_FC_SQL} THEN 1 ELSE 0 END AS is_bonus_or_fc,
                   CASE WHEN vgmdb_primary_album_id IS NOT NULL
                         AND vgmdb_primary_album_id IN (SELECT DISTINCT album_id FROM credits)
                        THEN 1 ELSE 0 END AS has_credits
            FROM v_llfans_reconciled
            """
        ))
        cd_released_std_total = 0
        cd_missing_cnt = 0
        for row in cd_rows:
            if row["is_bonus_or_fc"]:
                continue
            rd = row["release_date"]
            if rd is not None and rd > today_jst:
                continue
            cd_released_std_total += 1
            if not row["has_credits"]:
                cd_missing_cnt += 1
        cd_stats = {
            "albums": cc.execute("SELECT COUNT(*) FROM albums").fetchone()[0],
            "llfans_cds": len(cd_rows),
            "released_std_total": cd_released_std_total,
            "released_std_covered": cd_released_std_total - cd_missing_cnt,
            "credits": cc.execute("SELECT COUNT(*) FROM credits").fetchone()[0],
            "staff_credits": cc.execute("SELECT COUNT(*) FROM staff_credits").fetchone()[0],
            "years": [r[0] for r in cc.execute("SELECT DISTINCT release_year FROM llfans_cds WHERE release_year IS NOT NULL ORDER BY release_year DESC")],
        }

        # Per-series 3-DB progress
        series_progress = []
        for sc in SERIES_CATALOG:
            sk = sc["key"]
            a_works = sum(1 for w in anime_works_rows if series_matches(w["series"], sk))
            a_miss = sum(
                1 for w in anime_works_rows
                if series_matches(w["series"], sk) and (w["credit_count"] == 0 or w["ksl_menu_count"] == 0)
            )
            l_cov = sum(
                1 for v in live_vid_rows
                if series_matches(v["series"], sk) and v["coverage_status"] in ("complete", "copied")
            )
            l_miss = sum(
                1 for v in live_vid_rows
                if series_matches(v["series"], sk) and v["coverage_status"] not in ("complete", "copied", "duplicate_on_llfans")
            ) + sum(1 for v in (*BLUEBIRD_WEB_LIVES, *local_bds) if series_matches(v["series"], sk))
            c_total = sum(1 for c in cd_rows if series_matches(c["series"], sk))
            c_miss = sum(
                1 for c in cd_rows
                if series_matches(c["series"], sk)
                and not c["is_bonus_or_fc"]
                and (c["release_date"] is None or c["release_date"] <= today_jst)
                and not c["has_credits"]
            )
            p_cnt = sum(1 for p in PERSON_INDEX["records"] if sk in p["_series_keys"])
            series_progress.append({
                "key": sk,
                "label": sc["label"],
                "anime_works": a_works,
                "anime_missing": a_miss,
                "live_covered": l_cov,
                "live_total": l_cov + l_miss,
                "live_missing": l_miss,
                "cd_total": c_total,
                "cd_missing": c_miss,
                "people_count": p_cnt,
            })

        # Recent entries across the 3 DBs
        recent_lives = [
            dict(r) for r in cl.execute("""
                SELECT r.id, r.title, r.series, r.release_date, r.event_date_start, r.event_date_end,
                       r.credit_status,
                       (SELECT COUNT(*) FROM credits c WHERE c.release_id = r.id) AS credit_count
                FROM releases r
                WHERE r.credit_status = 'complete'
                ORDER BY COALESCE(NULLIF(r.release_date, ''), r.event_date_start, '') DESC, r.id DESC
                LIMIT 6
            """)
        ]
        recent_anime = [
            {
                "id": w["id"],
                "title": w["title"],
                "series": w["series"],
                "work_type": w["work_type"],
                "release_date": w["release_date"] or "",
                "credit_count": w["credit_count"],
                "ksl_menu_count": w["ksl_menu_count"],
            }
            for w in sorted(anime_works_rows, key=lambda x: (x["release_date"] or "", x["id"]), reverse=True)[:6]
        ]
        recent_cds = [
            dict(r) for r in cc.execute("""
                SELECT v.vgmdb_primary_album_id AS album_id,
                       v.title,
                       v.vgmdb_catalog_number AS catalog_number,
                       v.release_date,
                       v.series,
                       (SELECT COUNT(*) FROM credits c WHERE c.album_id = v.vgmdb_primary_album_id) AS credit_count
                FROM v_llfans_reconciled v
                WHERE v.release_date IS NOT NULL AND v.release_date <= ?
                  AND v.vgmdb_primary_album_id IS NOT NULL
                  AND EXISTS (SELECT 1 FROM credits c WHERE c.album_id = v.vgmdb_primary_album_id)
                GROUP BY v.vgmdb_primary_album_id
                ORDER BY v.release_date DESC, v.llfans_id DESC
                LIMIT 6
            """, (today_jst,))
        ]

        featured = [
            _public_person(r)
            for r in PERSON_INDEX["records"]
            if r["anime_works"] > 0 and r["live_releases"] > 0
        ][:24]
        return {
            "anime": anime_stats,
            "live": live_stats,
            "cd": cd_stats,
            "series_catalog": SERIES_CATALOG,
            "series_progress": series_progress,
            "recent": {
                "live": recent_lives,
                "anime": recent_anime,
                "cd": recent_cds,
            },
            "missing": {
                "live": live_missing_cnt,
                "cd": cd_missing_cnt,
                "anime": anime_missing_cnt,
                "total": live_missing_cnt + cd_missing_cnt + anime_missing_cnt,
            },
            "unified_people": len(PERSON_INDEX["records"]),
            "featured_people": featured,
        }
    finally:
        ca.close()
        cl.close()
        cc.close()


def search_people(
    q: str = "",
    scope: str = "all",
    planning_only: bool = False,
    series: str = "",
    role: str = "",
    affiliation: str = "",
    sort: str = "default",
    page: int = 1,
    per_page: int = 48,
) -> dict:
    nq = norm_key(q)
    lq = q.strip().lower()
    crl = canonical_role(role).lower() if role.strip() else ""
    al = canonical_affiliation(affiliation).lower() if affiliation.strip() else ""
    matched = []
    for r in PERSON_INDEX["records"]:
        if scope == "anime" and r["anime_works"] == 0:
            continue
        if scope == "live" and r["live_releases"] == 0:
            continue
        if scope == "cd" and r["cd_albums"] == 0:
            continue
        if scope == "cross" and r["db_span"] < 2:
            continue
        if planning_only and r["planning_hits"] == 0:
            continue
        if series and series not in r["_series_keys"]:
            continue
        if crl and not any(crl in rn for rn in r["_roles_lower"]):
            continue
        if al and not any(al in an for an in r["_affs_lower"]):
            continue
        if nq:
            if nq not in r["search_blob"] and lq not in r["search_blob"] and nq not in norm_key(r.get("label")):
                continue
        matched.append(r)

    if sort == "works":
        matched.sort(key=lambda x: (-x["total_works"], -x["db_span"], x["name"]))
    elif sort == "span":
        matched.sort(key=lambda x: (-x["db_span"], -x["total_works"], x["name"]))
    elif sort == "recent":
        matched.sort(key=lambda x: (x["last_date"] or "", x["total_works"]), reverse=True)
    elif sort == "earliest":
        matched.sort(key=lambda x: (x["first_date"] or "9999-99-99", -x["total_works"], x["name"]))
    elif sort == "anime":
        matched.sort(key=lambda x: (-x["anime_works"], -x["total_works"], x["name"]))
    elif sort == "live":
        matched.sort(key=lambda x: (-x["live_releases"], -x["total_works"], x["name"]))
    elif sort == "cd":
        matched.sort(key=lambda x: (-x["cd_albums"], -x["total_works"], x["name"]))
    # else "default": already sorted in PERSON_INDEX["records"]

    total = len(matched)
    per_page = min(120, max(1, per_page))
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(max(1, page), total_pages)
    start = (page - 1) * per_page
    page_items = [_public_person(r) for r in matched[start:start + per_page]]
    return {
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
        "items": page_items,
        "facets": {
            "roles": PERSON_INDEX["top_roles"],
            "affiliations": PERSON_INDEX["top_affiliations"],
        },
    }


def get_person_detail(key: str) -> dict | None:
    nk = norm_key(key)
    summary = PERSON_INDEX["by_key"].get(nk)
    if not summary:
        return None

    timeline = []
    anime_work_ids: set[int] = set()
    live_release_ids: set[int] = set()

    # Anime appearances
    ca = open_ro(ANIME_DB)
    try:
        for r in ca.execute("""
            SELECT w.id AS work_id, w.title, w.series, w.work_type, w.release_date,
                   w.llfans_url, w.seesaawiki_url,
                   c.role_norm, c.role_category, c.name_norm, c.affiliation,
                   c.episode_note, c.source, c.correction_note
            FROM credits c
            JOIN works w ON w.id = c.work_id
            WHERE c.entity_type = 'person'
        """):
            if norm_key(r["name_norm"]) == nk:
                anime_work_ids.add(r["work_id"])
                crole = canonical_role(r["role_norm"])
                caff = canonical_affiliation(r["affiliation"])
                timeline.append({
                    "db": "anime",
                    "date": r["release_date"] or "",
                    "item_id": r["work_id"],
                    "title": r["title"],
                    "series": r["series"],
                    "series_keys": _matching_series_keys(r["series"]),
                    "sub": r["work_type"],
                    "role": crole,
                    "role_raw": r["role_norm"] or "",
                    "roles_list": [crole] if crole else [],
                    "role_category": r["role_category"],
                    "affiliation": caff or None,
                    "affiliations_list": [caff] if caff else [],
                    "note": r["episode_note"] or r["correction_note"],
                    "source": r["source"],
                })

        # Collaborators from shared anime works
        collab_anime: dict[str, set[int]] = defaultdict(set)
        if anime_work_ids:
            ph = ",".join("?" for _ in anime_work_ids)
            for r in ca.execute(
                f"SELECT work_id, name_norm FROM credits WHERE entity_type = 'person' AND work_id IN ({ph})",
                tuple(anime_work_ids),
            ):
                ck = norm_key(r["name_norm"])
                if ck and ck != nk:
                    collab_anime[ck].add(r["work_id"])
    finally:
        ca.close()

    # Live BD appearances
    cl = open_ro(LIVE_DB)
    try:
        for r in cl.execute("""
            SELECT rel.id AS release_id, rel.title, rel.series, rel.release_date,
                   rel.event_date_start, rel.event_date_end, s.section_name,
                   c.role_norm, c.name_norm, c.affiliation, c.unit_group
            FROM credits c
            JOIN releases rel ON rel.id = c.release_id
            JOIN sections s ON s.id = c.section_id
            WHERE c.entity_type = 'person'
        """):
            if norm_key(r["name_norm"]) == nk:
                live_release_ids.add(r["release_id"])
                crole = canonical_role(r["role_norm"])
                caff = canonical_affiliation(r["affiliation"])
                timeline.append({
                    "db": "live",
                    "date": r["release_date"] or r["event_date_start"] or "",
                    "event_date_start": r["event_date_start"],
                    "event_date_end": r["event_date_end"],
                    "release_date": r["release_date"],
                    "item_id": r["release_id"],
                    "title": r["title"],
                    "series": r["series"],
                    "series_keys": _matching_series_keys(r["series"]),
                    "sub": r["section_name"] if r["section_name"] != "本編" else None,
                    "role": crole,
                    "role_raw": r["role_norm"] or "",
                    "roles_list": [crole] if crole else [],
                    "role_category": "live",
                    "affiliation": caff or None,
                    "affiliations_list": [caff] if caff else [],
                    "note": f"担当: {r['unit_group']}" if r["unit_group"] else None,
                    "source": "live_bd",
                })

        # Collaborators from shared Live BD releases
        collab_live: dict[str, set[int]] = defaultdict(set)
        if live_release_ids:
            ph = ",".join("?" for _ in live_release_ids)
            for r in cl.execute(
                f"SELECT release_id, name_norm FROM credits WHERE entity_type = 'person' AND release_id IN ({ph})",
                tuple(live_release_ids),
            ):
                ck = norm_key(r["name_norm"])
                if ck and ck != nk:
                    collab_live[ck].add(r["release_id"])
    finally:
        cl.close()

    # CD appearances
    cc = open_ro(CD_DB)
    try:
        album_series = _album_series(cc)

        cd_grouped: dict[int, dict] = {}
        for r in cc.execute("""
            SELECT c.album_id, c.name_ja, c.name_en, c.role_ja, c.role_en,
                   c.affiliation_ja, c.affiliation_en,
                   a.title_ja, a.title_en, a.catalog_number, a.release_date, a.products
            FROM credits c
            JOIN albums a ON a.album_id = c.album_id
        """):
            if norm_key(r["name_ja"]) == nk or norm_key(r["name_en"]) == nk:
                aid = r["album_id"]
                raw_role = (r["role_ja"] or r["role_en"] or "").strip()
                role = canonical_role(raw_role)
                aff = canonical_affiliation(r["affiliation_ja"] or r["affiliation_en"])
                if aid not in cd_grouped:
                    ser = album_series.get(aid) or r["products"] or ""
                    cd_grouped[aid] = {
                        "db": "cd",
                        "date": r["release_date"] or "",
                        "item_id": aid,
                        "title": r["title_ja"] or r["title_en"] or f"Album #{aid}",
                        "series": ser,
                        "series_keys": _matching_series_keys(ser),
                        "sub": r["catalog_number"] or "",
                        "roles": [],
                        "roles_raw": [],
                        "affiliations": set(),
                    }
                if role and role not in cd_grouped[aid]["roles"]:
                    cd_grouped[aid]["roles"].append(role)
                if raw_role and raw_role not in cd_grouped[aid]["roles_raw"]:
                    cd_grouped[aid]["roles_raw"].append(raw_role)
                if aff:
                    cd_grouped[aid]["affiliations"].add(aff)
    finally:
        cc.close()

    for item in cd_grouped.values():
        affs_sorted = sorted(item["affiliations"])
        timeline.append({
            "db": "cd",
            "date": item["date"],
            "item_id": item["item_id"],
            "title": item["title"],
            "series": item["series"],
            "series_keys": item["series_keys"],
            "sub": item["sub"],
            "role": " / ".join(item["roles"]),
            "role_raw": " / ".join(item["roles_raw"]),
            "roles_list": item["roles"],
            "role_category": "cd",
            "affiliation": " / ".join(affs_sorted) or None,
            "affiliations_list": affs_sorted,
            "note": None,
            "source": "vgmdb",
        })

    timeline.sort(key=lambda x: (x["date"] or "9999-99-99", x["db"], x["title"]))

    # Career summary (roles, series distribution, affiliation timeline)
    role_counts: dict[str, int] = defaultdict(int)
    series_counts: dict[str, int] = defaultdict(int)
    aff_spans: dict[str, dict] = {}
    for item in timeline:
        dt = item["date"] or ""
        yr = dt[:4] if re.match(r"^\d{4}", dt) else ""
        item["year"] = yr
        for rl in item["roles_list"]:
            if rl:
                role_counts[rl] += 1
        for sk in item["series_keys"]:
            series_counts[sk] += 1
        for part in item.get("affiliations_list") or ():
            if not part:
                continue
            sp = aff_spans.get(part)
            if sp is None:
                sp = {"affiliation": part, "first_date": dt or None, "last_date": dt or None, "count": 0}
                aff_spans[part] = sp
            sp["count"] += 1
            if dt:
                if not sp["first_date"] or dt < sp["first_date"]:
                    sp["first_date"] = dt
                if not sp["last_date"] or dt > sp["last_date"]:
                    sp["last_date"] = dt

    series_label_map = {s["key"]: s["label"] for s in SERIES_CATALOG}
    career = {
        "roles": [
            {"role": k, "count": v}
            for k, v in sorted(role_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "series": [
            {"key": k, "label": series_label_map.get(k, k), "count": v}
            for k, v in sorted(series_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "affiliations": sorted(
            aff_spans.values(),
            key=lambda x: (x["first_date"] or "9999-99-99", -x["count"], x["affiliation"]),
        ),
    }

    # Build top collaborators across anime + live
    collab_keys = set(collab_anime.keys()) | set(collab_live.keys())
    collaborators = []
    for ck in collab_keys:
        crec = PERSON_INDEX["by_key"].get(ck)
        if not crec:
            continue
        sa = len(collab_anime.get(ck, ()))
        sl = len(collab_live.get(ck, ()))
        collaborators.append({
            "key": ck,
            "name": crec["name"],
            "total_works": crec["total_works"],
            "shared_total": sa + sl,
            "shared_anime": sa,
            "shared_live": sl,
            "top_role": crec["top_roles"][0] if crec["top_roles"] else "",
        })
    collaborators.sort(key=lambda x: (-x["shared_total"], -x["shared_live"], -x["shared_anime"], -x["total_works"], x["name"]))

    return {
        "person": _public_person(summary),
        "career": career,
        "collaborators": collaborators[:16],
        "timeline": timeline,
    }


def get_anime_list(series: str = "", work_type: str = "", q: str = "") -> list[dict]:
    conn = open_ro(ANIME_DB)
    try:
        rows = conn.execute("""
            SELECT w.id, w.slug, w.title, w.series, w.work_type, w.release_date,
                   w.in_obsidian_note, w.has_screenshots, w.seesaawiki_url,
                   w.llfans_anime_season_id, w.llfans_url, w.notes,
                   COUNT(c.id) AS credit_count,
                   SUM(CASE WHEN c.role_category IN ('executive','producer','music','marketing') AND c.entity_type='person' THEN 1 ELSE 0 END) AS planning_count,
                   SUM(CASE WHEN c.correction_note IS NOT NULL THEN 1 ELSE 0 END) AS correction_count
            FROM works w
            LEFT JOIN credits c ON c.work_id = w.id
            GROUP BY w.id
            ORDER BY w.release_date ASC, w.source_order ASC
        """).fetchall()
        out = []
        lq = q.strip().lower()
        for r in rows:
            d = dict(r)
            if series and not series_matches(d["series"], series):
                continue
            if work_type and d["work_type"] != work_type:
                continue
            if lq and lq not in (d["title"] or "").lower() and lq not in (d["series"] or "").lower():
                continue
            out.append(d)
        return out
    finally:
        conn.close()


def get_anime_detail(work_id: int) -> dict | None:
    conn = open_ro(ANIME_DB)
    try:
        w = conn.execute("SELECT * FROM works WHERE id = ?", (work_id,)).fetchone()
        if not w:
            return None
        credits = [
            dict(r)
            for r in conn.execute("""
                SELECT id, role_norm, role_category, person_order, name_norm, name_raw,
                       entity_type, affiliation, episode_note, source, correction_note
                FROM credits
                WHERE work_id = ?
                ORDER BY
                  CASE role_category
                    WHEN 'executive' THEN 1
                    WHEN 'producer' THEN 2
                    WHEN 'music' THEN 3
                    WHEN 'marketing' THEN 4
                    WHEN 'creative' THEN 5
                    WHEN 'production' THEN 6
                    WHEN 'distribution' THEN 7
                    ELSE 8
                  END, role_norm, person_order
            """, (work_id,))
        ]
        for c in credits:
            c["person_key"] = norm_key(c["name_norm"]) if c["entity_type"] == "person" else None
            c["person_count"] = person_count(c["person_key"])
        ocrs = [
            dict(r)
            for r in conn.execute(
                "SELECT id, image_filename, width, height, ocr_text FROM ocr_transcripts WHERE work_id = ?",
                (work_id,),
            )
        ]
        ksl_menus = [
            dict(r)
            for r in conn.execute(
                """
                SELECT menu_id, menu_order, menu_name, llfans_episode_no,
                       llfans_episode_label, llfans_episode_title, staff_count
                FROM ksl_menus
                WHERE work_id = ?
                ORDER BY menu_order ASC
                """,
                (work_id,),
            )
        ]
        return {"work": dict(w), "credits": credits, "ocr_transcripts": ocrs, "ksl_menus": ksl_menus}
    finally:
        conn.close()


def get_anime_ksl_menu(work_id: int, menu_id: int) -> dict | None:
    conn = open_ro(ANIME_DB)
    try:
        menu = conn.execute(
            "SELECT * FROM ksl_menus WHERE work_id = ? AND menu_id = ?",
            (work_id, menu_id),
        ).fetchone()
        if not menu:
            return None
        staff = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, credit_section, role, name, is_studio, ksl_person_id,
                       comment, affiliation, is_sub_item
                FROM ksl_staff
                WHERE work_id = ? AND menu_id = ?
                ORDER BY credit_order, role_order, person_order
                """,
                (work_id, menu_id),
            )
        ]
        for s in staff:
            s["person_key"] = norm_key(s["name"]) if not s["is_studio"] else None
            s["person_count"] = person_count(s["person_key"])
        return {"menu": dict(menu), "staff": staff}
    finally:
        conn.close()


CORE_HEATMAP_CACHE, SERIES_LAST_CREDITS = build_core_heatmap_cache()


HISTORY_ROLES = {
    'プロデューサー': '制片人', 'チーフプロデューサー': '总制片人',
    'エグゼクティブプロデューサー': '执行制片人', '企画': '企划',
    '企画プロデューサー': '企划制片人', '監督': '监督',
    'アニメーションプロデューサー': '动画制片人', '音楽プロデューサー': '音乐制片人',
    'A&R': 'A&R', 'アーティストマネジメント': '艺人管理',
    'ライブプロモーション': 'Live 宣传', '制作': '制作',
}


def get_leadership(series: str, role: str = '') -> dict:
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    sources = {
        'anime': (ANIME_DB, 'SELECT id, release_date, title FROM works'),
        'live': (LIVE_DB, "SELECT id, event_date_start, title FROM releases WHERE credit_status='complete'"),
        'cd': (CD_DB, "SELECT album_id, release_date, COALESCE(NULLIF(title_ja,''),title_en,catalog_number) FROM albums"),
    }
    target_roles = [role] if role and role in HISTORY_ROLES else list(HISTORY_ROLES.keys())
    role_set = set(target_roles)
    rosters: dict[tuple[str, str], dict[int, set[str]]] = defaultdict(lambda: defaultdict(set))
    needed_items: dict[str, set[int]] = defaultdict(set)
    for medium in sources:
        for _, key, item, credit, *_ in CORE_HEATMAP_CACHE.get((series, medium), ()):
            if credit in role_set:
                rosters[(credit, medium)][item].add(key)
                needed_items[medium].add(item)

    media_rows: dict[str, list[tuple[int, str, str]]] = {}
    for medium, (path, sql) in sources.items():
        if not needed_items[medium]:
            media_rows[medium] = []
            continue
        conn = open_ro(path)
        try:
            media_rows[medium] = [
                (item, date, title)
                for item, date, title in conn.execute(sql + ' ORDER BY 2, 1')
                if item in needed_items[medium] and date and date <= today
            ]
        finally:
            conn.close()

    names: dict[str, str] = {}
    sections = []
    min_date = ''
    max_date = ''
    for rkey in target_roles:
        timelines = {}
        total_works = 0
        for medium in sources:
            roster = rosters.get((rkey, medium))
            periods = []
            timelines[medium] = periods
            if not roster:
                continue
            days = defaultdict(list)
            for item, date, title in media_rows[medium]:
                if item not in roster:
                    continue
                days[date].append(dict(id=item, date=date, title=title, keys=sorted(roster[item])))
            # Compare dates, not arbitrary album IDs within a simultaneous release.
            previous = set()
            for date, works in days.items():
                if not min_date or date < min_date:
                    min_date = date
                if not max_date or date > max_date:
                    max_date = date
                current = set().union(*(w['keys'] for w in works))
                if current != previous:
                    periods.append(dict(
                        start=date,
                        keys=sorted(current),
                        added=sorted(current - previous),
                        absent=sorted(previous - current),
                        works=[],
                    ))
                    for key in current - previous:
                        names[key] = PERSON_INDEX['by_key'][key]['name']
                    previous = current
                periods[-1]['end'] = date
                periods[-1]['works'].extend(works)
                total_works += len(works)
        if total_works > 0 or role:
            sections.append(dict(
                role=rkey,
                label=HISTORY_ROLES[rkey],
                total_works=total_works,
                timelines=timelines,
            ))

    result = dict(
        series=series,
        roles=HISTORY_ROLES,
        sections=sections,
        names=names,
        span=[min_date, max_date] if min_date else [],
    )
    if role and sections:
        result['timelines'] = sections[0]['timelines']
    return result


def _aggregate_series_core(series_key: str, dbs: tuple[str, ...], min_tier: float) -> tuple[list[int], dict[str, dict]]:
    """Aggregate core staff metrics and yearly cells for one sub-series."""
    people: dict[str, dict] = {}
    years_set: set[int] = set()

    for db in dbs:
        for yr, pk, item_id, crole, tier, abbr, aff in CORE_HEATMAP_CACHE.get((series_key, db), ()):
            if tier < min_tier:
                continue
            st = people.get(pk)
            if st is None:
                rec = PERSON_INDEX["by_key"].get(pk)
                st = {
                    "key": pk,
                    "name": rec["name"] if rec else pk,
                    "global_count": person_count(pk),
                    "works": set(),
                    "db_works": {"anime": set(), "live": set(), "cd": set()},
                    "roles": defaultdict(int),
                    "role_max_tier": {},
                    "max_tier": 0.0,
                    "affs": defaultdict(int),
                    "years": {},
                    "first_year": None,
                    "last_year": None,
                }
                people[pk] = st
            st["works"].add((db, item_id))
            st["db_works"][db].add(item_id)
            st["roles"][crole] += 1
            if tier > st["role_max_tier"].get(crole, 0.0):
                st["role_max_tier"][crole] = tier
            if tier > st["max_tier"]:
                st["max_tier"] = tier
            if aff:
                st["affs"][aff] += 1
            if yr is not None:
                years_set.add(yr)
                ycell = st["years"].get(yr)
                if ycell is None:
                    ycell = {"works": set(), "max_tier": 0.0, "top_abbr": "", "roles": defaultdict(int)}
                    st["years"][yr] = ycell
                ycell["works"].add((db, item_id))
                ycell["roles"][crole] += 1
                if tier >= ycell["max_tier"]:
                    ycell["max_tier"] = tier
                    ycell["top_abbr"] = abbr
                if st["first_year"] is None or yr < st["first_year"]:
                    st["first_year"] = yr
                if st["last_year"] is None or yr > st["last_year"]:
                    st["last_year"] = yr

    credits = [SERIES_LAST_CREDITS.get((series_key, db), {}) for db in dbs]
    by_medium = [(c, max(c.values(), default=0)) for c in credits]
    for pk, st in people.items():
        # A gap requires later credits in every medium this person worked in.
        relevant = [(c[pk], end) for c, end in by_medium if pk in c]
        st["gap"] = None
        st["latest_year"] = max((end for _, end in relevant), default=None)
        if relevant and all(last < end for last, end in relevant):
            last = max(year for year, _ in relevant)
            if (st["last_year"] or 0) <= last:
                st["gap"] = {"last": last, "latest": st["latest_year"]}
    years = sorted(years_set)
    return years, people


def _finalize_series_person(st: dict, min_y: int | None, max_y: int | None) -> dict:
    wcnt = len(st["works"])
    active_yrs = len(st["years"])
    total_span = max(1, (max_y - min_y + 1)) if (min_y is not None and max_y is not None) else 1
    db_span = sum(1 for s in st["db_works"].values() if s)
    is_ongoing = (
        st["latest_year"] is not None
        and st["last_year"] is not None
        and (st["gap"] is None or st["last_year"] >= st["latest_year"] - 1)
    )
    is_founding = (
        min_y is not None
        and st["first_year"] is not None
        and st["first_year"] <= min_y + 1
    )
    if is_founding and is_ongoing and (total_span <= 3 or active_yrs / total_span >= 0.5):
        tenure = "all_through"
        tenure_label = "全程"
    elif is_ongoing:
        tenure = "ongoing"
        tenure_label = "在任"
    elif is_founding:
        tenure = "founding"
        tenure_label = "初期"
    else:
        tenure = "phase"
        tenure_label = "阶段"

    score = round(
        st["max_tier"] * 12.0
        + math.log1p(wcnt) * 14.0
        + (active_yrs / total_span) * 20.0
        + (8.0 if is_ongoing else 0.0)
        + max(0, db_span - 1) * 5.0,
        1,
    )
    top_role = sorted(
        st["roles"].items(),
        key=lambda kv: (-st["role_max_tier"].get(kv[0], 0.0), -kv[1], kv[0]),
    )[0][0]
    top_abbr = CORE_ROLE_TIERS[top_role][1]
    top_aff = sorted(st["affs"].items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if st["affs"] else ""
    return {
        "key": st["key"],
        "name": st["name"],
        "global_count": st["global_count"],
        "score": score,
        "max_tier": st["max_tier"],
        "top_role": top_role,
        "top_abbr": top_abbr,
        "affiliation": top_aff,
        "works": wcnt,
        "anime_works": len(st["db_works"]["anime"]),
        "live_works": len(st["db_works"]["live"]),
        "cd_works": len(st["db_works"]["cd"]),
        "db_span": db_span,
        "first_year": st["first_year"],
        "last_year": st["last_year"],
        "active_years": active_yrs,
        "tenure": tenure,
        "tenure_label": tenure_label,
        "gap": st["gap"],
    }


def get_series_core_heatmap(
    series: str = "",
    scope: str = "all",
    min_tier: float = 0.0,
    status: str = "",
    sort: str = "score",
    limit: int = 60,
    page: int = 1,
) -> dict:
    dbs = ("anime", "live", "cd") if scope == "all" else (scope,) if scope in ("anime", "live", "cd") else ("anime", "live", "cd")
    limit = min(150, max(10, limit))
    series_label_map = {s["key"]: s["label"] for s in SERIES_CATALOG}

    # Mode 1: Cross-series comparison overview
    if not series:
        col_keys = [s["key"] for s in SERIES_CATALOG if s["key"] != "series_all"]
        columns = []
        person_rows: dict[str, dict] = {}

        for sk in col_keys:
            years, people = _aggregate_series_core(sk, dbs, min_tier)
            if not people:
                continue
            min_y = years[0] if years else None
            max_y = years[-1] if years else None
            columns.append({
                "key": sk,
                "label": CORE_SERIES_SHORT.get(sk, sk),
                "full_label": series_label_map.get(sk, sk),
                "year_range": f"{min_y}–{max_y}" if min_y and max_y else "",
                "core_count": len(people),
            })
            for pk, st in people.items():
                fin = _finalize_series_person(st, min_y, max_y)
                if status and fin["tenure"] != status:
                    continue
                row = person_rows.get(pk)
                if row is None:
                    row = {
                        "key": pk,
                        "name": fin["name"],
                        "global_count": fin["global_count"],
                        "affiliation": fin["affiliation"],
                        "max_tier": 0.0,
                        "top_role": "",
                        "top_abbr": "",
                        "total_works": 0,
                        "series_span": 0,
                        "max_score": 0.0,
                        "total_score": 0.0,
                        "first_year": None,
                        "last_year": None,
                        "cells": {},
                    }
                    person_rows[pk] = row
                sc = fin["score"]
                level = 4 if sc >= 135 else (3 if sc >= 110 else (2 if sc >= 82 else 1))
                row["cells"][sk] = {
                    "score": sc,
                    "level": level,
                    "top_role": fin["top_role"],
                    "top_abbr": fin["top_abbr"],
                    "works": fin["works"],
                    "first_year": fin["first_year"],
                    "last_year": fin["last_year"],
                    "tenure": fin["tenure"],
                    "tenure_label": fin["tenure_label"],
                    "gap": fin["gap"],
                }
                row["series_span"] += 1
                row["total_works"] += fin["works"]
                row["total_score"] += sc
                if sc > row["max_score"]:
                    row["max_score"] = sc
                if fin["max_tier"] > row["max_tier"] or (fin["max_tier"] == row["max_tier"] and sc >= row["max_score"]):
                    row["max_tier"] = fin["max_tier"]
                    row["top_role"] = fin["top_role"]
                    row["top_abbr"] = fin["top_abbr"]
                if not row["affiliation"] and fin["affiliation"]:
                    row["affiliation"] = fin["affiliation"]
                if fin["first_year"] and (row["first_year"] is None or fin["first_year"] < row["first_year"]):
                    row["first_year"] = fin["first_year"]
                if fin["last_year"] and (row["last_year"] is None or fin["last_year"] > row["last_year"]):
                    row["last_year"] = fin["last_year"]

        rows_list = list(person_rows.values())
        for r in rows_list:
            # Combined cross-series heat: strongest single series + breadth bonus
            r["score"] = round(r["max_score"] + (r["series_span"] - 1) * 14.0 + math.log1p(r["total_works"]) * 4.0, 1)

        if sort == "tier":
            rows_list.sort(key=lambda x: (-x["max_tier"], -x["score"], -x["total_works"], x["name"]))
        elif sort == "works":
            rows_list.sort(key=lambda x: (-x["total_works"], -x["score"], x["name"]))
        elif sort == "span":
            rows_list.sort(key=lambda x: (-x["series_span"], -x["score"], x["name"]))
        elif sort == "earliest":
            rows_list.sort(key=lambda x: (x["first_year"] or 9999, -x["score"], x["name"]))
        elif sort == "recent":
            rows_list.sort(key=lambda x: (-(x["last_year"] or 0), -x["score"], x["name"]))
        else:
            rows_list.sort(key=lambda x: (-x["score"], -x["series_span"], -x["total_works"], x["name"]))

        total_people = len(rows_list)
        total_pages = max(1, (total_people + limit - 1) // limit)
        page = min(total_pages, max(1, page))
        offset = (page - 1) * limit
        page_rows = rows_list[offset : offset + limit]
        for row in page_rows:
            row["label"] = PERSON_INDEX["by_key"].get(row["key"], {}).get("label", "")
            row["peak_series"] = {sk: CORE_SERIES_SHORT.get(sk, sk) for sk, cell in row["cells"].items()
                                  if cell["score"] == row["max_score"]}
        return {
            "mode": "overview",
            "scope": scope,
            "min_tier": min_tier,
            "page": page,
            "per_page": limit,
            "total_pages": total_pages,
            "offset": offset,
            "total_people": total_people,
            "columns": columns,
            "rows": page_rows,
        }

    # Mode 2: Single sub-series yearly heatmap + transition timeline
    years, people = _aggregate_series_core(series, dbs, min_tier)
    min_y = years[0] if years else None
    max_y = years[-1] if years else None

    finalized: list[tuple[dict, dict]] = []
    max_intensity = 1.0
    for pk, st in people.items():
        fin = _finalize_series_person(st, min_y, max_y)
        for yc in st["years"].values():
            inten = len(yc["works"]) * (0.6 + yc["max_tier"] * 0.15)
            if inten > max_intensity:
                max_intensity = inten
        finalized.append((fin, st))

    # Build cells + detect year-over-year role promotions
    all_rows = []
    for fin, st in finalized:
        cells = {}
        prev_max_tier = 0.0
        prev_abbr = ""
        for yr in sorted(st["years"].keys()):
            yc = st["years"][yr]
            w = len(yc["works"])
            inten = w * (0.6 + yc["max_tier"] * 0.15)
            ratio = math.log1p(inten) / math.log1p(max_intensity) if max_intensity > 0 else 0.0
            level = 4 if ratio >= 0.72 else (3 if ratio >= 0.48 else (2 if ratio >= 0.26 else 1))
            promoted = prev_max_tier > 0.0 and yc["max_tier"] > prev_max_tier + 0.05
            roles_sorted = [
                f"{rk} ({rv})" if rv > 1 else rk
                for rk, rv in sorted(yc["roles"].items(), key=lambda kv: (-CORE_ROLE_TIERS[kv[0]][0], -kv[1], kv[0]))
            ]
            cells[str(yr)] = {
                "works": w,
                "max_tier": yc["max_tier"],
                "top_abbr": yc["top_abbr"],
                "roles": roles_sorted,
                "level": level,
                "promoted": promoted,
                "prev_abbr": prev_abbr if promoted else "",
            }
            if yc["max_tier"] > prev_max_tier:
                prev_max_tier = yc["max_tier"]
                prev_abbr = yc["top_abbr"]
        all_rows.append({**fin, "cells": cells})

    # Compute transition timeline across top core cohort (before status filter so transitions stay truthful)
    ranked_for_tl = sorted(all_rows, key=lambda x: (-x["score"], -x["works"], x["name"]))
    cohort = [r for r in ranked_for_tl[:45] if r["works"] >= 2 or r["max_tier"] >= 4.0]
    timeline = []
    for idx, yr in enumerate(years):
        ys = str(yr)
        active = [r for r in cohort if ys in r["cells"]]
        leads = sorted(
            [r for r in active if r["cells"][ys]["max_tier"] >= 4.0],
            key=lambda x: (-x["cells"][ys]["max_tier"], -x["cells"][ys]["works"], -x["score"]),
        )[:8]
        joined = []
        if idx > 0:
            joined = sorted(
                [r for r in active if r["first_year"] == yr],
                key=lambda x: (-x["score"], -x["cells"][ys]["max_tier"]),
            )[:6]
        promoted = sorted(
            [r for r in active if r["cells"][ys]["promoted"]],
            key=lambda x: (-x["cells"][ys]["max_tier"], -x["score"]),
        )[:6]
        departed = []
        if idx > 0 and max_y is not None:
            prev_yr = years[idx - 1]
            if prev_yr < max_y - 1:
                departed = sorted(
                    [r for r in cohort if r["gap"] and r["gap"]["last"] == prev_yr],
                    key=lambda x: (-x["score"], -x["max_tier"]),
                )[:6]
        timeline.append({
            "year": yr,
            "is_launch": idx == 0,
            "active_count": len(active),
            "leads": [
                {"key": r["key"], "name": r["name"], "count": r["global_count"], "abbr": r["cells"][ys]["top_abbr"], "works": r["cells"][ys]["works"]}
                for r in leads
            ],
            "joined": [
                {"key": r["key"], "name": r["name"], "count": r["global_count"], "abbr": r["cells"][ys]["top_abbr"]}
                for r in joined
            ],
            "promoted": [
                {
                    "key": r["key"],
                    "name": r["name"],
                    "count": r["global_count"],
                    "from_abbr": r["cells"][ys]["prev_abbr"],
                    "to_abbr": r["cells"][ys]["top_abbr"],
                }
                for r in promoted
            ],
            "departed": [
                {"key": r["key"], "name": r["name"], "count": r["global_count"], "abbr": r["top_abbr"]}
                for r in departed
            ],
        })

    # Status counts before filtering
    tenure_counts = defaultdict(int)
    for r in all_rows:
        tenure_counts[r["tenure"]] += 1

    filtered = [r for r in all_rows if not status or r["tenure"] == status]
    if sort == "tier":
        filtered.sort(key=lambda x: (-x["max_tier"], -x["score"], -x["works"], x["name"]))
    elif sort == "works":
        filtered.sort(key=lambda x: (-x["works"], -x["score"], x["name"]))
    elif sort == "earliest":
        filtered.sort(key=lambda x: (x["first_year"] or 9999, -x["score"], x["name"]))
    elif sort == "recent":
        filtered.sort(key=lambda x: (-(x["last_year"] or 0), -x["score"], x["name"]))
    else:
        filtered.sort(key=lambda x: (-x["score"], -x["max_tier"], -x["works"], x["name"]))

    total_people = len(filtered)
    total_pages = max(1, (total_people + limit - 1) // limit)
    page = min(total_pages, max(1, page))
    offset = (page - 1) * limit
    page_rows = filtered[offset : offset + limit]

    visible = {row["key"]: row for row in page_rows}
    for row in visible.values():
        row["peak_series"] = {} if series == "series_all" else {series: CORE_SERIES_SHORT.get(series, series)}
        row["label"] = PERSON_INDEX["by_key"].get(row["key"], {}).get("label", "")
    peaks = {pk: row["score"] if row["peak_series"] else 0 for pk, row in visible.items()}
    for sk in series_label_map:
        if sk in (series, "series_all") or not visible:
            continue
        other_years, others = _aggregate_series_core(sk, dbs, min_tier)
        for pk in visible.keys() & others.keys():
            score = _finalize_series_person(others[pk], other_years[0] if other_years else None,
                                            other_years[-1] if other_years else None)["score"]
            if score > peaks[pk]:
                visible[pk]["peak_series"].clear()
                peaks[pk] = score
            if score == peaks[pk]:
                visible[pk]["peak_series"][sk] = CORE_SERIES_SHORT.get(sk, sk)

    return {
        "mode": "series",
        "series": series,
        "series_label": series_label_map.get(series, series),
        "scope": scope,
        "min_tier": min_tier,
        "years": years,
        "page": page,
        "per_page": limit,
        "total_pages": total_pages,
        "offset": offset,
        "total_people": total_people,
        "tenure_counts": {
            "all": len(all_rows),
            "all_through": tenure_counts["all_through"],
            "ongoing": tenure_counts["ongoing"],
            "founding": tenure_counts["founding"],
            "phase": tenure_counts["phase"],
        },
        "rows": page_rows,
        "timeline": timeline,
    }


def get_anime_matrix(series: str = "") -> dict:
    conn = open_ro(ANIME_DB)
    try:
        works = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, series, work_type, release_date FROM works ORDER BY release_date ASC, source_order ASC"
            )
            if not series or series_matches(r["series"], series)
        ]
        by_work_role: dict[tuple[int, str], list[dict]] = defaultdict(list)
        for r in conn.execute("""
            SELECT work_id, role_norm, name_norm, source
            FROM credits
            WHERE entity_type = 'person'
            ORDER BY person_order ASC
        """):
            k = norm_key(r["name_norm"])
            by_work_role[(r["work_id"], r["role_norm"])].append({
                "name": r["name_norm"],
                "key": k,
                "count": person_count(k),
                "source": r["source"],
            })
        rows = []
        for w in works:
            cells = {}
            for role_norm, label in MATRIX_ROLES:
                cells[label] = by_work_role.get((w["id"], role_norm), [])
            rows.append({**w, "cells": cells})
        return {"columns": [label for _, label in MATRIX_ROLES], "rows": rows}
    finally:
        conn.close()


def get_live_list(series: str = "", status: str = "", q: str = "", sort: str = "event") -> dict:
    conn = open_ro(LIVE_DB)
    try:
        releases = []
        lq = q.strip().lower()
        order_sql = (
            "ORDER BY COALESCE(NULLIF(r.release_date, ''), '9999-99-99') ASC, r.event_date_start ASC, r.source_order ASC"
            if sort == "release"
            else "ORDER BY r.event_date_start ASC, COALESCE(NULLIF(r.release_date, ''), '9999-99-99') ASC, r.source_order ASC"
        )
        for r in conn.execute(f"""
            SELECT r.id, r.title, r.series, r.event_date_start, r.event_date_end,
                   r.release_date, r.credit_status, r.notes,
                   r.llfans_videogram_id, r.llfans_url,
                   COUNT(DISTINCT s.id) AS section_count,
                   COUNT(c.id) AS credit_count
            FROM releases r
            LEFT JOIN sections s ON s.release_id = r.id
            LEFT JOIN credits c ON c.release_id = r.id
            GROUP BY r.id
            {order_sql}
        """):
            d = dict(r)
            if series and not series_matches(d["series"], series):
                continue
            if status and d["credit_status"] != status:
                continue
            if lq and lq not in (d["title"] or "").lower() and lq not in (d["series"] or "").lower():
                continue
            releases.append(d)

        alignment = []
        for r in conn.execute("""
            SELECT
              lv.llfans_id,
              lv.videogram_type,
              lv.released_at,
              MIN(r.event_date_start) AS event_date_start,
              MAX(COALESCE(r.event_date_end, r.event_date_start)) AS event_date_end,
              lv.series,
              lv.name AS llfans_name,
              lv.coverage_status,
              lv.matched_release_count,
              GROUP_CONCAT(r.title, ' | ') AS local_titles,
              lv.note,
              lv.llfans_url
            FROM llfans_videograms lv
            LEFT JOIN releases r ON r.llfans_videogram_id = lv.llfans_id
            GROUP BY lv.llfans_id
            ORDER BY lv.released_at, lv.llfans_id
        """):
            d = dict(r)
            if series and not series_matches(d["series"], series):
                continue
            if status and d["coverage_status"] != status:
                continue
            if lq and lq not in (d["llfans_name"] or "").lower() and lq not in (d["local_titles"] or "").lower():
                continue
            d["anilive_links"] = format_pan_links(ANILIVE_LIVE_LINKS.get(d["llfans_id"], []))
            alignment.append(d)

        return {"releases": releases, "alignment": alignment}
    finally:
        conn.close()


def get_live_detail(release_id: int) -> dict | None:
    conn = open_ro(LIVE_DB)
    try:
        rel = conn.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
        if not rel:
            return None
        sections = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sections WHERE release_id = ? ORDER BY section_order ASC",
                (release_id,),
            )
        ]
        credits = [
            dict(r)
            for r in conn.execute("""
                SELECT id, section_id, row_order, person_order, role_norm, role_raw,
                       unit_group, name_norm, name_raw, entity_type, affiliation
                FROM credits
                WHERE release_id = ?
                ORDER BY section_id, row_order, person_order
            """, (release_id,))
        ]
        for c in credits:
            c["person_key"] = norm_key(c["name_norm"]) if c["entity_type"] == "person" else None
            c["person_count"] = person_count(c["person_key"])
        return {"release": dict(rel), "sections": sections, "credits": credits}
    finally:
        conn.close()


CD_IS_BONUS_OR_FC_SQL = """(
    COALESCE(type, '') IN ('アニメBD特典', 'ライブBD特典', '劇場版前売券特典')
    OR COALESCE(type, '') LIKE '%特典%'
    OR COALESCE(vgmdb_missing_reason, '') LIKE 'Fan club%'
    OR COALESCE(vgmdb_missing_reason, '') LIKE 'BD bonus%'
    OR COALESCE(vgmdb_missing_reason, '') LIKE 'Movie ticket bonus%'
    OR UPPER(COALESCE(title, '')) LIKE '%CLUB CD SET%'
)"""


def is_cd_bonus_or_fc(row: dict) -> bool:
    typ = row.get("type") or ""
    reason = row.get("vgmdb_missing_reason") or ""
    title = (row.get("title") or "").upper()
    return (
        typ in ("アニメBD特典", "ライブBD特典", "劇場版前売券特典")
        or "特典" in typ
        or reason.startswith(("Fan club", "BD bonus", "Movie ticket bonus"))
        or "CLUB CD SET" in title
    )


def is_cd_bonus_or_fc_without_credits(row: dict, albums_with_credits: set[int] | None = None) -> bool:
    if not is_cd_bonus_or_fc(row):
        return False
    if row.get("vgmdb_status") == "VGMdb未收录" or not row.get("vgmdb_primary_album_id"):
        return True
    if albums_with_credits is None:
        return True
    return row["vgmdb_primary_album_id"] not in albums_with_credits


def get_cd_list(series: str = "", year: str = "", q: str = "", page: int = 1, page_size: int = 30) -> dict:
    conn = open_ro(CD_DB)
    try:
        where = []
        params: list = []
        if year and year.isdigit():
            where.append("release_year = ?")
            params.append(int(year))
        if q.strip():
            like = f"%{q.strip()}%"
            where.append("(title LIKE ? OR catalog_numbers LIKE ? OR vgmdb_title_ja LIKE ? OR vgmdb_title_en LIKE ?)")
            params.extend([like, like, like, like])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        albums_with_credits = {
            r[0] for r in conn.execute("SELECT DISTINCT album_id FROM credits")
        }
        all_rows = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT llfans_id, release_date, release_year, catalog_numbers, title,
                       series, type, vgmdb_status, vgmdb_missing_reason, vgmdb_primary_album_id,
                       vgmdb_title_ja, llfans_url
                FROM v_llfans_reconciled
                {clause}
                ORDER BY release_date DESC, llfans_id DESC
                """,
                params,
            )
        ]
        if series:
            all_rows = [r for r in all_rows if series_matches(r["series"], series)]
        main_rows = [r for r in all_rows if not is_cd_bonus_or_fc_without_credits(r, albums_with_credits)]
        folded_rows = [r for r in all_rows if is_cd_bonus_or_fc_without_credits(r, albums_with_credits)]
        total = len(main_rows)
        offset = max(0, (page - 1) * page_size)
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": main_rows[offset:offset + page_size],
            "unlisted_total": len(folded_rows),
            "unlisted": folded_rows,
        }
    finally:
        conn.close()


def get_missing_items(db: str = "all", series: str = "", status: str = "", q: str = "") -> dict:
    lq = q.strip().lower()
    ca = open_ro(ANIME_DB)
    cl = open_ro(LIVE_DB)
    cc = open_ro(CD_DB)
    try:
        live_items = []
        for r in cl.execute("""
            SELECT
              lv.llfans_id,
              lv.released_at,
              MIN(r.event_date_start) AS event_date_start,
              MAX(COALESCE(r.event_date_end, r.event_date_start)) AS event_date_end,
              lv.series,
              lv.name AS llfans_name,
              lv.coverage_status,
              lv.note,
              lv.llfans_url
            FROM llfans_videograms lv
            LEFT JOIN releases r ON r.llfans_videogram_id = lv.llfans_id
            WHERE lv.coverage_status NOT IN ('complete', 'copied', 'duplicate_on_llfans')
            GROUP BY lv.llfans_id
            ORDER BY lv.released_at DESC, lv.llfans_id DESC
        """):
            d = dict(r)
            d["anilive_links"] = format_pan_links(ANILIVE_LIVE_LINKS.get(d["llfans_id"], []))
            live_items.append(d)
        for item in missing_local_bds(cl):
            item["anilive_links"] = format_pan_links(ANILIVE_LOCAL_BD_LINKS.get(item["release_id"], []))
            live_items.append(item)
        live_items.sort(key=lambda item: item["released_at"] or "", reverse=True)
        ui_notes = load_ui_notes(cl)
        for item in BLUEBIRD_WEB_LIVES:
            d = dict(item)
            if d["extra_key"] in ui_notes:
                d["note"] = ui_notes[d["extra_key"]]
            d["anilive_links"] = format_pan_links(d.get("anilive_links", []))
            live_items.append(d)

        today_jst = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
        cd_items = []
        for r in cc.execute("""
            SELECT llfans_id, release_date, catalog_numbers, title, series, type,
                   vgmdb_status, vgmdb_missing_reason, vgmdb_primary_album_id, llfans_url
            FROM v_llfans_reconciled
            WHERE vgmdb_primary_album_id IS NULL
               OR vgmdb_primary_album_id NOT IN (SELECT DISTINCT album_id FROM credits)
            ORDER BY release_date DESC, llfans_id DESC
        """):
            d = dict(r)
            d["is_upcoming"] = bool(d["release_date"] and d["release_date"] > today_jst)
            d["is_unlisted"] = is_cd_bonus_or_fc_without_credits(d)
            d["missing_reason"] = (
                "VGMdb 未收录" if not d["vgmdb_primary_album_id"] else "已映射 VGMdb 但无职员表"
            )
            cd_items.append(d)
        cd_actionable = [x for x in cd_items if not x["is_upcoming"] and not x["is_unlisted"]]
        cd_unlisted = [x for x in cd_items if not x["is_upcoming"] and x["is_unlisted"]]
        cd_upcoming = sorted(
            (x for x in cd_items if x["is_upcoming"]),
            key=lambda x: (x["release_date"] or "", x["llfans_id"] or 0),
        )
        cd_items = cd_actionable + cd_unlisted + cd_upcoming

        anime_items = []
        for r in ca.execute("""
            SELECT w.id, w.release_date, w.series, w.work_type, w.title, w.llfans_url, w.seesaawiki_url,
                   (SELECT COUNT(*) FROM credits cr WHERE cr.work_id = w.id) AS plan_count,
                   (SELECT COUNT(*) FROM ksl_menus km WHERE km.work_id = w.id) AS ksl_menus
            FROM works w
            WHERE (SELECT COUNT(*) FROM ksl_menus km WHERE km.work_id = w.id) = 0
               OR (SELECT COUNT(*) FROM credits cr WHERE cr.work_id = w.id) = 0
            ORDER BY w.release_date DESC, w.id DESC
        """):
            d = dict(r)
            d["missing_reason"] = (
                "缺少企划层与 KSL 数据"
                if d["plan_count"] == 0 and d["ksl_menus"] == 0
                else ("缺少 KSL 逐集全量名单" if d["ksl_menus"] == 0 else "缺少企划层名单")
            )
            anime_items.append(d)

        def match_text(*vals) -> bool:
            if not lq:
                return True
            return any(lq in str(v or "").lower() for v in vals)

        live_filtered = [
            x for x in live_items
            if (not series or series_matches(x["series"], series))
            and (not status or x["coverage_status"] == status)
            and match_text(x["llfans_name"], x["series"], x["note"], x["released_at"])
        ]
        cd_filtered = [
            x for x in cd_items
            if (not series or series_matches(x["series"], series))
            and match_text(x["title"], x["catalog_numbers"], x["series"], x["missing_reason"])
        ]
        anime_filtered = [
            x for x in anime_items
            if (not series or series_matches(x["series"], series))
            and match_text(x["title"], x["series"], x["work_type"], x["missing_reason"])
        ]

        cd_actionable_cnt = sum(1 for x in cd_filtered if not x["is_upcoming"] and not x["is_unlisted"])
        cd_unlisted_cnt = sum(1 for x in cd_filtered if not x["is_upcoming"] and x["is_unlisted"])
        cd_upcoming_cnt = sum(1 for x in cd_filtered if x["is_upcoming"])
        return {
            "counts": {
                "live": len(live_filtered),
                "cd": cd_actionable_cnt,
                "cd_unlisted": cd_unlisted_cnt,
                "cd_upcoming": cd_upcoming_cnt,
                "anime": len(anime_filtered),
                "total": len(live_filtered) + cd_actionable_cnt + len(anime_filtered),
            },
            "live": live_filtered if db in ("all", "live") else [],
            "cd": cd_filtered if db in ("all", "cd") else [],
            "anime": anime_filtered if db in ("all", "anime") else [],
        }
    finally:
        ca.close()
        cl.close()
        cc.close()


def get_cd_detail(album_id: int) -> dict | None:
    conn = open_ro(CD_DB)
    try:
        album = conn.execute("SELECT * FROM albums WHERE album_id = ?", (album_id,)).fetchone()
        if not album:
            return None
        llfans = [
            dict(r)
            for r in conn.execute("""
                SELECT l.llfans_id, l.title, l.series, l.type, l.release_date, l.catalog_numbers, l.llfans_url
                FROM llfans_vgmdb_map m
                JOIN llfans_cds l ON l.llfans_id = m.llfans_id
                WHERE m.album_id = ?
            """, (album_id,))
        ]
        credits = [
            dict(r)
            for r in conn.execute("""
                SELECT role_ja, role_en, name_ja, name_en, affiliation_ja, affiliation_en, pair_status
                FROM credits
                WHERE album_id = ?
                ORDER BY row_order, person_order
            """, (album_id,))
        ]
        for c in credits:
            c["person_key"] = norm_key(c["name_ja"] or c["name_en"])
            c["person_count"] = person_count(c["person_key"])
        notes_staff = [
            dict(r)
            for r in conn.execute("""
                SELECT section_or_track, role, name
                FROM staff_credits
                WHERE album_id = ? AND source = 'Notes'
                LIMIT 200
            """, (album_id,))
        ]
        return {
            "album": dict(album),
            "llfans": llfans,
            "credits": credits,
            "notes_staff": notes_staff,
        }
    finally:
        conn.close()


def create_staff_router(require_edit: Callable[[Request], Any]) -> APIRouter:
    router = APIRouter(prefix="/api/staff", tags=["staff"])

    @router.get("/overview")
    def api_staff_overview() -> dict[str, Any]:
        ensure_index()
        return get_overview()

    @router.get("/people")
    def api_staff_people(
        q: str = "",
        scope: str = "all",
        planning_only: str = "",
        series: str = "",
        role: str = "",
        affiliation: str = "",
        sort: str = "default",
        page: int = 1,
        per_page: int | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        ensure_index()
        safe_page = max(1, page)
        raw_per_page = per_page if per_page is not None else (limit if limit is not None else 48)
        safe_per_page = min(120, max(1, raw_per_page))
        return search_people(
            q=q,
            scope=scope,
            planning_only=planning_only == "1",
            series=series,
            role=role,
            affiliation=affiliation,
            sort=sort,
            page=safe_page,
            per_page=safe_per_page,
        )

    @router.get("/missing")
    def api_staff_missing(
        db: str = "all",
        series: str = "",
        status: str = "",
        q: str = "",
    ) -> dict[str, Any]:
        ensure_index()
        return get_missing_items(db, series, status, q)

    @router.get("/person")
    def api_staff_person(key: str = "") -> dict[str, Any]:
        ensure_index()
        res = get_person_detail(key)
        if res is None:
            raise HTTPException(404, "not found")
        return res

    @router.get("/anime")
    def api_staff_anime(
        series: str = "",
        type: str = "",
        q: str = "",
    ) -> dict[str, Any]:
        ensure_index()
        return {"items": get_anime_list(series, type, q)}

    @router.get("/anime/matrix")
    def api_staff_anime_matrix(series: str = "") -> dict[str, Any]:
        ensure_index()
        return get_anime_matrix(series)

    @router.get("/leadership")
    def api_staff_leadership(
        series: str = "nijigasaki",
        role: str = "",
    ) -> dict[str, Any]:
        ensure_index()
        return get_leadership(series, role)

    @router.get("/core-heatmap")
    def api_staff_core_heatmap(
        series: str = "",
        scope: str = "all",
        min_tier: str = "0",
        status: str = "",
        sort: str = "score",
        limit: str = "60",
        page: str = "1",
    ) -> dict[str, Any]:
        ensure_index()
        try:
            mt = float(min_tier or "0")
        except ValueError:
            mt = 0.0
        try:
            lim = int(limit or "60")
        except ValueError:
            lim = 60
        try:
            pg = int(page or "1")
        except ValueError:
            pg = 1
        return get_series_core_heatmap(
            series=series,
            scope=scope,
            min_tier=mt,
            status=status,
            sort=sort,
            limit=lim,
            page=pg,
        )

    @router.get("/anime/{work_id}/menu/{menu_id}")
    def api_staff_anime_menu(work_id: int, menu_id: int) -> dict[str, Any]:
        ensure_index()
        res = get_anime_ksl_menu(work_id, menu_id)
        if res is None:
            raise HTTPException(404, "not found")
        return res

    @router.get("/anime/{work_id}")
    def api_staff_anime_detail(work_id: int) -> dict[str, Any]:
        ensure_index()
        res = get_anime_detail(work_id)
        if res is None:
            raise HTTPException(404, "not found")
        return res

    @router.get("/live")
    def api_staff_live(
        series: str = "",
        status: str = "",
        q: str = "",
        sort: str = "event",
    ) -> dict[str, Any]:
        ensure_index()
        return get_live_list(series, status, q, sort)

    @router.get("/live/{release_id}")
    def api_staff_live_detail(release_id: int) -> dict[str, Any]:
        ensure_index()
        res = get_live_detail(release_id)
        if res is None:
            raise HTTPException(404, "not found")
        return res

    @router.get("/cd")
    def api_staff_cd(
        series: str = "",
        year: str = "",
        q: str = "",
        page: int = 1,
    ) -> dict[str, Any]:
        ensure_index()
        return get_cd_list(series, year, q, page=max(1, page))

    @router.get("/cd/{album_id}")
    def api_staff_cd_detail(album_id: int) -> dict[str, Any]:
        ensure_index()
        res = get_cd_detail(album_id)
        if res is None:
            raise HTTPException(404, "not found")
        return res

    @router.post("/note")
    async def api_staff_note(request: Request) -> JSONResponse:
        if require_edit(request) not in ("admin", "editor"):
            raise HTTPException(403, "仅管理员和编辑者可以修改 Staff 备注和出身／定位")
        ensure_index()
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({"error": "invalid json"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"error": "invalid payload"}, status_code=400)
        target = str(body.get("target") or "").strip()
        item_id = body.get("id")
        note = body.get("note")
        if note is None:
            note = ""
        elif not isinstance(note, str):
            return JSONResponse({"error": "note must be string"}, status_code=400)
        with _INDEX_LOCK:
            status, payload = save_note(target, item_id, note)
        return JSONResponse(payload, status_code=status)

    return router
