from __future__ import annotations

import asyncio
import calendar
import difflib
import hashlib
import hmac
import json
import math
import mimetypes
import re
import os
import secrets
import stat
import sqlite3
import time as time_module
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import ClientError
import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from app.collabo import (
    collaboration_rows,
    collaboration_source,
    collaboration_tags,
    collaboration_years,
    ensure_collaboration_schema,
    find_collaboration,
    image_asset_path,
    migrate_collaboration_sources,
    normalize_collaboration_periods,
    normalize_links,
    text_list,
    upsert_collaboration_item,
    valid_external_url,
)
from app.news import (
    NEWS_EDITABLE_FIELDS,
    NEWS_SOURCE_GROUPS,
    NEWS_SOURCE_LABELS,
    NEWS_SOURCES,
    NEWS_TOPICS_URL,
    clean_news_markdown,
    clean_tag_values,
    ensure_news_schema,
    normalize_news_date,
    news_article_tag_ids,
    news_id,
    news_image_dimensions_allowed,
    news_source_group,
    news_tag_catalog,
    news_tag_id_for_slug,
    normalized_news_tag_key,
    normalized_news_tag_labels,
    resolve_news_tag_values,
    sync_news_article_tags,
    parse_topic_detail,
    parse_topic_listing,
    topic_next_offset,
    truncate_news_summary,
    upsert_news_record,
)
from app.staff import create_staff_router
from app.music import (
    SOURCE_URL as MUSIC_SOURCE_URL,
    add_credit as music_add_credit,
    clean_text,
    parse_extras as parse_music_extras,
    parse_plain_tracks as music_parse_plain_tracks,
    parse_release as parse_music_release,
    release_fingerprint as music_release_fingerprint,
)
from app.news_fetch import (
    NEWS_HEADERS,
    OFFICIAL_BROWSER_HEADERS,
    OFFICIAL_IMAGE_HOSTS,
    describe_news_fetch_error,
    fetch_news_page,
    fetch_public_image_bytes,
    filter_news_images,
    image_dimensions_from_bytes,
    is_allowed_official_image_url,
    is_avif_bytes,
    validate_news_url,
)

from app.program_api_cache import PublicProgramCache, database_revision

SOURCE_URL = MUSIC_SOURCE_URL
EVENTERNOTE_EVENTS_URL = "https://events.nijigaku.fans/api/events"
# The upstream rejects ranges longer than 50 days, so callers must chunk.
EVENTERNOTE_MAX_RANGE_DAYS = 50
MAX_POLL_INTERVAL_MINUTES = 5 * 60
MANUAL_SOURCE_MAX_BYTES = 8 * 1024 * 1024
REMOTE_NEWS_INGEST_MAX_BYTES = 8 * 1024 * 1024
REMOTE_NEWS_INGEST_MAX_IMAGES = 512
REMOTE_NEWS_INGEST_MAX_IMAGE_BYTES = 20 * 1024 * 1024
REMOTE_NEWS_INGEST_API_KEY_ENV = "NIJIDB_INGEST_API_KEY"
REMOTE_MUSIC_INGEST_API_KEY_ENV = "NIJIDB_MUSIC_INGEST_API_KEY"
REMOTE_MUSIC_POLLER_API_KEY_ENV = "NIJIDB_MUSIC_POLLER_API_KEY"
REMOTE_PROGRAM_INGEST_API_KEY_ENV = "NIJIDB_PROGRAM_INGEST_API_KEY"
REMOTE_COLLABO_INGEST_API_KEY_ENV = "NIJIDB_COLLABO_INGEST_API_KEY"
EXTERNAL_INGEST_KEY_CONFIG = {
    "music": {"label": "音乐档案（旧版导入）", "env_name": REMOTE_MUSIC_INGEST_API_KEY_ENV},
    "music_worker": {"label": "音乐自动更新器", "env_name": REMOTE_MUSIC_POLLER_API_KEY_ENV},
    "program": {"label": "节目", "env_name": REMOTE_PROGRAM_INGEST_API_KEY_ENV},
    "collabo": {"label": "联动立绘", "env_name": REMOTE_COLLABO_INGEST_API_KEY_ENV},
    "news": {"label": "新闻", "env_name": REMOTE_NEWS_INGEST_API_KEY_ENV},
}
EXTERNAL_INGEST_RESOURCE_BY_ENV = {
    config["env_name"]: resource for resource, config in EXTERNAL_INGEST_KEY_CONFIG.items()
}
REMOTE_MUSIC_INGEST_MAX_TRACKS = 2000
REMOTE_MUSIC_INGEST_MAX_EXTRAS = 256
REMOTE_PROGRAM_INGEST_MAX_SUBPROGRAMS = 128
REMOTE_COLLABO_INGEST_MAX_IMAGES = 256
REMOTE_INGEST_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
REMOTE_NEWS_SOURCE_HOSTS = {
    "niji_topics": {"www.lovelive-anime.jp", "lovelive-anime.jp"},
    "niji_news": {"www.lovelive-anime.jp", "lovelive-anime.jp"},
    "as_news": {"lovelive-as.bushimo.jp"},
}
OFFICIAL_SITE_403_BACKOFF_SECONDS = 6 * 60 * 60
ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DATA_DIR", "/data")) / "nijidb.sqlite3"
MEDIA_DIR = DB_PATH.parent / "images"
BACKUP_DIR = Path(os.getenv("DATABASE_BACKUP_DIR", str(DB_PATH.parent / "backups")))
COVER_CACHE_VERSION = "source-url-refresh-v1"
COVER_CACHE_VERSION_PATH = DB_PATH.parent / ".cover-cache-version"
FRONTEND_DIST = ROOT / "frontend" / "dist"
# Keep the server-side fallback in sync with the Vue routes. Unknown paths must
# not receive index.html, otherwise scanners can mistake the SPA shell for a
# real endpoint (for example, /phpinfo.php or /wp-admin).
FRONTEND_ROUTE_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^$",
        r"^music$",
        r"^news$",
        r"^news/[^/]+$",
        r"^staff$",
        r"^staff/(?:overview|people|leadership|matrix|core|anime|live|cd|missing)$",
        r"^release/[^/]+$",
        r"^programs$",
        r"^programs/\d{6}$",
        r"^programs/archive$",
        r"^programs/archive/[^/]+$",
        r"^illustrations$",
        r"^collabo$",
        r"^collabo/\d{8}-[a-f0-9]{6}$",
        r"^admin/login$",
        r"^admin$",
        r"^admin/programs$",
        r"^admin/collabo(?:/[^/]+)?$",
    )
)
ILLUSTRATION_LOCAL_DIR = ROOT / "data" / "images" / "illustrations"
ILLUSTRATION_RUNTIME_DIR = MEDIA_DIR / "illustrations"
ILLUSTRATION_DIR = Path(os.getenv(
    "ILLUSTRATION_DIR",
    str(ILLUSTRATION_LOCAL_DIR if (ILLUSTRATION_LOCAL_DIR / "manifest.json").is_file() else ILLUSTRATION_RUNTIME_DIR),
))
ILLUSTRATION_MANIFEST_PATH = ILLUSTRATION_DIR / "manifest.json"
COLLABORATION_INDEX_PATHS = (
    ROOT / "frontend" / "src" / "content" / "collaborationIllustrations.json",
    ILLUSTRATION_DIR / "collaborationIllustrations.json",
    ILLUSTRATION_DIR / "collaboration-index.json",
    ILLUSTRATION_RUNTIME_DIR / "collaborationIllustrations.json",
    ILLUSTRATION_RUNTIME_DIR / "collaboration-index.json",
)
NEWS_ARCHIVE_DEFAULT = Path("/Volumes/SSK/Download/bangumi-parser/ll-offical-site")
NEWS_ARCHIVE_DIR = Path(os.getenv("NEWS_ARCHIVE_DIR", str(NEWS_ARCHIVE_DEFAULT if NEWS_ARCHIVE_DEFAULT.is_dir() else MEDIA_DIR / "news-archive")))
NEWS_RUNTIME_DIR = MEDIA_DIR / "news"


def ensure_runtime_directory(path: Path, label: str) -> None:
    if path.is_symlink():
        raise RuntimeError(f"{label} 不能是符号链接")
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError(f"{label} 不是安全的目录")


PASSWORD_ITERATIONS = 310_000
BACKUP_RETENTION_COUNT = 30
ADMIN_ROLE = "admin"
EDITOR_ROLE = "editor"
EDITOR_USERNAME = "editor"
PROGRAM_JSON_FORMAT = "nijidb-program"
PROGRAM_JSON_VERSION = 7
PROGRAM_IMPORT_MAX_OCCURRENCES = 2000
PROGRAM_IMPORT_PARENT_MARKER = "__nijidb_import_parent__"
PROGRAM_IMAGE_MAX_BYTES = 20 * 1024 * 1024
PROGRAM_IMAGE_MAX_COUNT = 32
PROGRAM_IMAGE_URL_MAX_LENGTH = 2000
NIJIGASAKI_NAME_ALIASES = {
    "大西亚玖璃": "大西亜玖璃",
    "相良茉优": "相良茉優",
    "前田佳织里": "前田佳織里",
    "久保田未梦": "久保田未夢",
    "村上奈津实": "村上奈津実",
    "鬼头明里": "鬼頭明里",
    "楠木灯": "楠木ともり",
    "指出毬亚": "指出毬亜",
    "田中千惠美": "田中ちえ美",
}
# Character ids used by the ICS feed, so a subscription survives a name change.
# 1-13 follow the Nijigasaki cast order; 14 is the former Setsuna voice actor.
# Keep in sync with frontend/src/programCast.js.
NIJIGASAKI_CAST_BY_ID = {
    1: "大西亜玖璃",
    2: "相良茉優",
    3: "前田佳織里",
    4: "久保田未夢",
    5: "村上奈津実",
    6: "鬼頭明里",
    7: "林鼓子",
    8: "指出毬亜",
    9: "田中ちえ美",
    10: "小泉萌香",
    11: "内田秀",
    12: "法元明菜",
    13: "矢野妃菜喜",
    14: "楠木ともり",
}
NIJIGASAKI_CAST_ID_BY_NAME = {
    **{name: cast_id for cast_id, name in NIJIGASAKI_CAST_BY_ID.items()},
    **{
        alias: next(cast_id for cast_id, name in NIJIGASAKI_CAST_BY_ID.items() if name == canonical)
        for alias, canonical in NIJIGASAKI_NAME_ALIASES.items()
    },
}
R2_ENDPOINT = os.getenv("R2_ENDPOINT", "").strip()
R2_BUCKET = os.getenv("R2_BUCKET", "nijidb").strip()
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
R2_PUBLIC_BASE_URL = os.getenv("R2_PUBLIC_BASE_URL", "").strip().rstrip("/")
R2_IMAGE_PREFIX = os.getenv("R2_IMAGE_PREFIX", "images").strip("/")
ensure_runtime_directory(MEDIA_DIR, "媒体目录")
ensure_runtime_directory(NEWS_RUNTIME_DIR, "新闻媒体目录")
ensure_runtime_directory(BACKUP_DIR, "数据库备份目录")
os.chmod(BACKUP_DIR, 0o700)
stop_event = asyncio.Event()
sync_lock = asyncio.Lock()
music_notification_lock = asyncio.Lock()
news_run_lock = asyncio.Lock()
official_site_health_lock = asyncio.Lock()
official_site_backoff_until = 0.0
music_settings_event = asyncio.Event()
news_settings_event = asyncio.Event()
_r2_client: Any | None = None


def db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def remove_file(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def backup_database_to(destination: Path) -> None:
    """Create a snapshot through an exclusive descriptor, never reopening a path."""
    source = db()
    descriptor = -1
    directory_fd = -1
    created = False
    try:
        if destination.parent.is_symlink():
            raise RuntimeError("数据库备份目录不能是符号链接")
        payload = source.serialize()
        directory_fd = _open_directory_chain(destination.parent, (), create=True)
        descriptor = os.open(
            destination.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=directory_fd,
        )
        created = True
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("数据库备份写入失败")
            view = view[written:]
        os.fsync(descriptor)
    except Exception:
        if created:
            try:
                os.unlink(destination.name, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            except OSError:
                remove_file(destination)
        raise
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if directory_fd >= 0:
            os.close(directory_fd)
        source.close()


def prune_database_backups() -> int:
    candidates = []
    for path in BACKUP_DIR.glob("nijidb-backup-*.sqlite3"):
        try:
            metadata = path.lstat()
            if not stat.S_ISREG(metadata.st_mode):
                continue
        except OSError:
            continue
        candidates.append((metadata.st_mtime_ns, path.name, path))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    removed = 0
    for _, _, path in candidates[BACKUP_RETENTION_COUNT:]:
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            print(f"[backup] cleanup failed {path.name}: {type(exc).__name__}", flush=True)
        else:
            removed += 1
    return removed


def create_persistent_database_backup(reason: str) -> Path:
    normalized_reason = re.sub(r"[^a-z0-9]+", "-", reason.lower()).strip("-") or "manual"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = BACKUP_DIR / f"nijidb-backup-{timestamp}-{normalized_reason}.sqlite3"
    temporary_path = BACKUP_DIR / f".nijidb-backup-{secrets.token_hex(6)}.sqlite3"
    try:
        backup_database_to(temporary_path)
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, backup_path)
    except Exception:
        remove_file(temporary_path)
        raise
    prune_database_backups()
    return backup_path


def backup_reason(filename: str) -> str:
    match = re.match(r"^nijidb-backup-\d{8}T\d{12}Z-(.+)\.sqlite3$", filename)
    return match.group(1) if match else "manual"


def list_database_backups() -> list[dict[str, Any]]:
    backups = []
    for path in BACKUP_DIR.glob("nijidb-backup-*.sqlite3"):
        try:
            metadata = path.lstat()
            if not stat.S_ISREG(metadata.st_mode):
                continue
        except OSError:
            continue
        backups.append({
            "filename": path.name,
            "size": metadata.st_size,
            "created_at": datetime.fromtimestamp(metadata.st_mtime, timezone.utc).isoformat(),
            "reason": backup_reason(path.name),
        })
    return sorted(backups, key=lambda item: item["created_at"], reverse=True)


def resolve_database_backup(filename: str) -> Path:
    if Path(filename).name != filename or not filename.endswith(".sqlite3"):
        raise ValueError("数据库备份文件名无效")
    if BACKUP_DIR.is_symlink():
        raise ValueError("数据库备份目录不能是符号链接")
    path = BACKUP_DIR / filename
    try:
        metadata = path.lstat()
    except FileNotFoundError as exc:
        raise FileNotFoundError(filename) from exc
    except OSError as exc:
        raise ValueError("数据库备份文件路径无效") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise FileNotFoundError(filename)
    return path


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(digest.hex(), expected)
    except (TypeError, ValueError):
        return False


def migrate_occurrence_date_time_constraint(conn: sqlite3.Connection) -> None:
    unique_indexes = conn.execute("PRAGMA index_list(program_occurrences)").fetchall()
    has_date_only_constraint = False
    for index in unique_indexes:
        if not index["unique"]:
            continue
        index_name = str(index["name"]).replace('"', '""')
        columns = [row["name"] for row in conn.execute(f'PRAGMA index_info("{index_name}")')]
        if columns == ["program_id", "original_date"]:
            has_date_only_constraint = True
            break
    if not has_date_only_constraint:
        return

    conn.execute("DROP INDEX IF EXISTS idx_program_occurrences_program")
    conn.execute("ALTER TABLE program_occurrences RENAME TO program_occurrences_legacy")
    conn.execute("""
        CREATE TABLE program_occurrences (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          program_id TEXT NOT NULL,
          original_date TEXT NOT NULL,
          title TEXT NOT NULL DEFAULT '',
          generated_date TEXT NOT NULL DEFAULT '',
          original_time TEXT NOT NULL DEFAULT '',
          delivery TEXT NOT NULL DEFAULT '',
          shift_following_days INTEGER NOT NULL DEFAULT 0,
          source_url TEXT NOT NULL DEFAULT '',
          mirror_url TEXT NOT NULL DEFAULT '',
          subtitle_url TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'scheduled',
          adjusted_date TEXT NOT NULL DEFAULT '',
          adjusted_time TEXT NOT NULL DEFAULT '',
          note TEXT NOT NULL DEFAULT '',
          guests TEXT NOT NULL DEFAULT '[]',
          absent_members TEXT NOT NULL DEFAULT '[]',
          special TEXT NOT NULL DEFAULT '',
          is_final INTEGER NOT NULL DEFAULT 0,
          materialized INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          UNIQUE(program_id, original_date, original_time)
        )
    """)
    legacy_columns = {row["name"] for row in conn.execute("PRAGMA table_info(program_occurrences_legacy)")}
    legacy_absent_members = "absent_members" if "absent_members" in legacy_columns else "'[]'"
    legacy_is_final = "is_final" if "is_final" in legacy_columns else "0"
    conn.execute(f"""
        INSERT INTO program_occurrences (
          id, program_id, original_date, title, generated_date, original_time, delivery, shift_following_days,
          source_url, mirror_url, subtitle_url, status, adjusted_date, adjusted_time, note, guests, absent_members, special,
          is_final, materialized, created_at, updated_at
        )
        SELECT
          id, program_id, original_date, title, generated_date, original_time, delivery, shift_following_days,
          source_url, mirror_url, subtitle_url, status, adjusted_date, adjusted_time, note, guests, {legacy_absent_members}, special,
          {legacy_is_final}, materialized, created_at, updated_at
        FROM program_occurrences_legacy
    """)
    conn.execute("DROP TABLE program_occurrences_legacy")
    conn.execute("CREATE INDEX idx_program_occurrences_program ON program_occurrences(program_id, original_date, original_time)")


def init_db() -> None:
    if os.getenv("ADMIN_SECRET", "change-me") == "change-me":
        print("WARNING: ADMIN_SECRET is using the insecure default")
    admin_password = os.getenv("ADMIN_PASSWORD")
    if not admin_password:
        admin_password = "admin"
        print("WARNING: ADMIN_PASSWORD is using the insecure default", flush=True)
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS external_api_keys (
          resource TEXT PRIMARY KEY,
          key_hash TEXT NOT NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS poller_import_receipts (
          event_id TEXT PRIMARY KEY,
          payload_hash TEXT NOT NULL,
          response_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS music_worker_notifications (
          id TEXT PRIMARY KEY, release_id TEXT NOT NULL UNIQUE,
          snapshot TEXT NOT NULL, created_at TEXT NOT NULL,
          suppressed_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS releases (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, subtitle TEXT, artist TEXT,
          release_date TEXT, price TEXT, cover_url TEXT, detail_html TEXT NOT NULL,
          source_url TEXT NOT NULL, fingerprint TEXT NOT NULL, updated_at TEXT NOT NULL,
          position INTEGER NOT NULL DEFAULT 999999, tracks_json TEXT NOT NULL DEFAULT '[]',
          spec_json TEXT NOT NULL DEFAULT '{}', extras_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS sync_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT, checked_at TEXT NOT NULL,
          changed_count INTEGER NOT NULL, error TEXT
        );
        CREATE TABLE IF NOT EXISTS official_site_health (
          id INTEGER PRIMARY KEY CHECK (id = 1), status TEXT NOT NULL DEFAULT 'ok',
          last_error TEXT NOT NULL DEFAULT '', last_source TEXT NOT NULL DEFAULT '',
          checked_at TEXT NOT NULL DEFAULT ''
        );
        INSERT OR IGNORE INTO official_site_health (id, status) VALUES (1, 'ok');
        CREATE TABLE IF NOT EXISTS database_activity_log (
          id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
          category TEXT NOT NULL, summary TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS programs (
          id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'ongoing',
          category TEXT NOT NULL DEFAULT 'personal',
           format TEXT NOT NULL DEFAULT 'video',
           platform TEXT NOT NULL DEFAULT 'network',
           delivery TEXT NOT NULL DEFAULT 'recorded',
          auto_generate INTEGER NOT NULL DEFAULT 1,
          people TEXT NOT NULL DEFAULT '',
          hashtags TEXT NOT NULL DEFAULT '[]',
           official_url TEXT NOT NULL DEFAULT '',
           description TEXT NOT NULL DEFAULT '',
          frequency TEXT NOT NULL DEFAULT 'weekly',
          week_interval INTEGER NOT NULL DEFAULT 1,
          monthly_mode TEXT NOT NULL DEFAULT 'week',
          week_index INTEGER NOT NULL DEFAULT 0,
          day_index INTEGER NOT NULL DEFAULT 0,
          weekday INTEGER NOT NULL DEFAULT 0,
           schedule_time TEXT NOT NULL DEFAULT '',
           start_date TEXT NOT NULL DEFAULT '',
           end_date TEXT NOT NULL DEFAULT '',
           parent_id TEXT NOT NULL DEFAULT '',
           subprogram_name TEXT NOT NULL DEFAULT '主节目',
           episode_start INTEGER NOT NULL DEFAULT 1,
           created_at TEXT NOT NULL,
           updated_at TEXT NOT NULL
         );
         CREATE TABLE IF NOT EXISTS program_periods (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           program_id TEXT NOT NULL,
           start_date TEXT NOT NULL,
           end_date TEXT NOT NULL DEFAULT '',
           frequency TEXT NOT NULL DEFAULT 'weekly',
           monthly_mode TEXT NOT NULL DEFAULT 'week',
           auto_generate INTEGER NOT NULL DEFAULT 1,
           week_interval INTEGER NOT NULL DEFAULT 1,
           week_index INTEGER NOT NULL DEFAULT 0,
           day_index INTEGER NOT NULL DEFAULT 0,
           weekday INTEGER NOT NULL DEFAULT 0,
           schedule_time TEXT NOT NULL DEFAULT '',
           timezone TEXT NOT NULL DEFAULT 'Asia/Tokyo',
           created_at TEXT NOT NULL,
           updated_at TEXT NOT NULL,
           UNIQUE(program_id, start_date)
         );
         CREATE INDEX IF NOT EXISTS idx_program_periods_program ON program_periods(program_id, start_date);
         CREATE TABLE IF NOT EXISTS program_occurrences (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           program_id TEXT NOT NULL,
            original_date TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
             generated_date TEXT NOT NULL DEFAULT '',
             original_time TEXT NOT NULL DEFAULT '',
             delivery TEXT NOT NULL DEFAULT '',
             shift_following_days INTEGER NOT NULL DEFAULT 0,
             source_url TEXT NOT NULL DEFAULT '',
           mirror_url TEXT NOT NULL DEFAULT '',
           subtitle_url TEXT NOT NULL DEFAULT '',
           status TEXT NOT NULL DEFAULT 'scheduled',
           adjusted_date TEXT NOT NULL DEFAULT '',
           adjusted_time TEXT NOT NULL DEFAULT '',
           note TEXT NOT NULL DEFAULT '',
           guests TEXT NOT NULL DEFAULT '[]',
           absent_members TEXT NOT NULL DEFAULT '[]',
           special TEXT NOT NULL DEFAULT '',
           is_final INTEGER NOT NULL DEFAULT 0,
           materialized INTEGER NOT NULL DEFAULT 0,
           created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
           UNIQUE(program_id, original_date, original_time)
         );
         CREATE INDEX IF NOT EXISTS idx_program_occurrences_program ON program_occurrences(program_id, original_date, original_time);
         CREATE TABLE IF NOT EXISTS program_occurrence_images (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           occurrence_id INTEGER NOT NULL,
           position INTEGER NOT NULL DEFAULT 0,
           kind TEXT NOT NULL DEFAULT 'upload',
           local_path TEXT NOT NULL DEFAULT '',
           public_url TEXT NOT NULL DEFAULT '',
           source_url TEXT NOT NULL DEFAULT '',
           alt_text TEXT NOT NULL DEFAULT '',
           width INTEGER NOT NULL DEFAULT 0,
           height INTEGER NOT NULL DEFAULT 0,
           bytes INTEGER NOT NULL DEFAULT 0,
           sha256 TEXT NOT NULL DEFAULT '',
           created_at TEXT NOT NULL
         );
         CREATE INDEX IF NOT EXISTS idx_program_occurrence_images_occurrence
           ON program_occurrence_images(occurrence_id, position, id);
         """)
        ensure_news_schema(conn)
        ensure_news_refresh_queue(conn, recover_processing=True)
        ensure_collaboration_schema(conn)
        collaboration_index_path = next((path for path in COLLABORATION_INDEX_PATHS if path.is_file()), None)
        migrate_collaboration_sources(conn, collaboration_index_path, ILLUSTRATION_MANIFEST_PATH)
        program_columns = {row["name"] for row in conn.execute("PRAGMA table_info(programs)")}
        program_migrations = {
            "status": "TEXT NOT NULL DEFAULT 'ongoing'",
            "week_interval": "INTEGER NOT NULL DEFAULT 1",
            "monthly_mode": "TEXT NOT NULL DEFAULT 'week'",
            "day_index": "INTEGER NOT NULL DEFAULT 0",
            "auto_generate": "INTEGER NOT NULL DEFAULT 1",
            "parent_id": "TEXT NOT NULL DEFAULT ''",
            "subprogram_name": "TEXT NOT NULL DEFAULT '主节目'",
            "episode_start": "INTEGER NOT NULL DEFAULT 1",
            "hashtags": "TEXT NOT NULL DEFAULT '[]'",
        }
        for name, definition in program_migrations.items():
            if name not in program_columns:
                conn.execute(f"ALTER TABLE programs ADD COLUMN {name} {definition}")
        conn.execute("UPDATE programs SET parent_id = '' WHERE parent_id IS NULL")
        conn.execute("UPDATE programs SET subprogram_name = '主节目' WHERE trim(coalesce(subprogram_name, '')) = ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_programs_parent ON programs(parent_id, title)")
        period_columns = {row["name"] for row in conn.execute("PRAGMA table_info(program_periods)")}
        if "monthly_mode" not in period_columns:
            conn.execute("ALTER TABLE program_periods ADD COLUMN monthly_mode TEXT NOT NULL DEFAULT 'week'")
        if "auto_generate" not in period_columns:
            conn.execute("ALTER TABLE program_periods ADD COLUMN auto_generate INTEGER NOT NULL DEFAULT 1")
        if "day_index" not in period_columns:
            conn.execute("ALTER TABLE program_periods ADD COLUMN day_index INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            "UPDATE program_periods SET monthly_mode = 'week' WHERE COALESCE(monthly_mode, '') NOT IN ('week', 'day', 'irregular')"
        )
        conn.execute(
            """UPDATE programs
               SET frequency = 'monthly', monthly_mode = 'irregular', week_index = 0, weekday = 0
               WHERE frequency = 'irregular'"""
        )
        conn.execute(
            """UPDATE program_periods
               SET frequency = 'monthly', monthly_mode = 'irregular', week_index = 0, weekday = 0
               WHERE frequency = 'irregular'"""
        )
        # Older versions represented monthly/irregular as a single period and
        # stored the distinction only on programs. Restore that meaning before
        # the new period-level field is exposed to the editor.
        conn.execute(
            """UPDATE program_periods
               SET frequency = 'monthly', monthly_mode = 'irregular', end_date = COALESCE(
                   (SELECT end_date FROM programs WHERE programs.id = program_periods.program_id), ''
               ), week_index = 0, weekday = 0
               WHERE program_id IN (SELECT id FROM programs WHERE monthly_mode = 'irregular')
                 AND monthly_mode = 'week'
                 AND frequency IN ('single', 'monthly')"""
        )
        conn.execute(
            """UPDATE programs
               SET frequency = 'monthly', week_index = 0, weekday = 0
               WHERE monthly_mode = 'irregular' AND frequency IN ('single', 'monthly')"""
        )
        conn.execute(
            """UPDATE program_periods
               SET week_index = 0, weekday = 0
               WHERE frequency = 'monthly' AND monthly_mode = 'irregular'"""
        )
        # Individual periods are manual-only; older versions used this flag for
        # monthly placeholders, which now have an explicit monthly/irregular mode.
        conn.execute(
            "UPDATE program_periods SET auto_generate = 0, week_index = 0, weekday = 0 WHERE frequency = 'individual'"
        )
        if "timezone" not in period_columns:
            conn.execute("ALTER TABLE program_periods ADD COLUMN timezone TEXT NOT NULL DEFAULT 'Asia/Tokyo'")
        occurrence_columns = {row["name"] for row in conn.execute("PRAGMA table_info(program_occurrences)")}
        if "title" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN title TEXT NOT NULL DEFAULT ''")
        if "generated_date" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN generated_date TEXT NOT NULL DEFAULT ''")
        if "guests" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN guests TEXT NOT NULL DEFAULT '[]'")
        if "absent_members" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN absent_members TEXT NOT NULL DEFAULT '[]'")
        if "is_final" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN is_final INTEGER NOT NULL DEFAULT 0")
        if "materialized" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN materialized INTEGER NOT NULL DEFAULT 0")
        if "special" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN special TEXT NOT NULL DEFAULT ''")
        if "source_url" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")
        if "mirror_url" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN mirror_url TEXT NOT NULL DEFAULT ''")
        if "subtitle_url" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN subtitle_url TEXT NOT NULL DEFAULT ''")
        if "delivery" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN delivery TEXT NOT NULL DEFAULT ''")
        if "shift_following_days" not in occurrence_columns:
            conn.execute("ALTER TABLE program_occurrences ADD COLUMN shift_following_days INTEGER NOT NULL DEFAULT 0")
        migrate_occurrence_date_time_constraint(conn)
        conn.execute(
            "DELETE FROM program_occurrence_images WHERE occurrence_id NOT IN (SELECT id FROM program_occurrences)"
        )
        normalize_legacy_cast_names(conn)
        seed_program_periods(conn)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(releases)")}
        if "position" not in columns:
            conn.execute("ALTER TABLE releases ADD COLUMN position INTEGER NOT NULL DEFAULT 999999")
        if "tracks_json" not in columns:
            conn.execute("ALTER TABLE releases ADD COLUMN tracks_json TEXT NOT NULL DEFAULT '[]'")
        if "spec_json" not in columns:
            conn.execute("ALTER TABLE releases ADD COLUMN spec_json TEXT NOT NULL DEFAULT '{}'")
        if "extras_json" not in columns:
            conn.execute("ALTER TABLE releases ADD COLUMN extras_json TEXT NOT NULL DEFAULT '[]'")
        defaults = {
            "interval_minutes": os.getenv("CHECK_INTERVAL_MINUTES", "10"),
            "detail_interval_minutes": os.getenv("DETAIL_CHECK_INTERVAL_MINUTES", "5"),
            "music_auto_sync": os.getenv("MUSIC_AUTO_SYNC", "1"),
            "news_interval_minutes": os.getenv("NEWS_CHECK_INTERVAL_MINUTES", "30"),
            "news_auto_sync": os.getenv("NEWS_AUTO_SYNC", "1"),
            "news_slow_refresh_enabled": os.getenv("NEWS_SLOW_REFRESH", "0"),
            "news_slow_refresh_delay_seconds": os.getenv("NEWS_SLOW_REFRESH_DELAY_SECONDS", "10"),
            "onebot_url": os.getenv("ONEBOT_URL", ""),
            "onebot_token": os.getenv("ONEBOT_TOKEN", ""),
            "onebot_target": os.getenv("ONEBOT_TARGET", ""),
            "onebot_profile": os.getenv("ONEBOT_PROFILE", "bot"),
            "admin_password_hash": hash_password(admin_password),
        }
        for key, value in defaults.items():
            conn.execute("INSERT OR IGNORE INTO settings VALUES (?, ?)", (key, value))
        if not conn.execute("SELECT 1 FROM settings WHERE key = 'editor_password_hash'").fetchone():
            admin_hash = conn.execute("SELECT value FROM settings WHERE key = 'admin_password_hash'").fetchone()[0]
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('editor_password_hash', ?)",
                (admin_hash,),
            )
        notification_setting = conn.execute(
            "SELECT value FROM settings WHERE key = 'poller_update_notifications_enabled'"
        ).fetchone()
        if not notification_setting:
            conn.execute(
                "INSERT INTO settings(key,value) VALUES ('poller_update_notifications_enabled','1')"
            )
        notification_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(music_worker_notifications)")
        }
        if "suppressed_at" not in notification_columns:
            conn.execute(
                "ALTER TABLE music_worker_notifications ADD COLUMN suppressed_at TEXT NOT NULL DEFAULT ''"
            )
        individual_time_migration_key = "program_individual_time_migration_v1"
        if not conn.execute("SELECT 1 FROM settings WHERE key = ?", (individual_time_migration_key,)).fetchone():
            # The previous migration cleared individual period times. Restore the
            # old program-level default once, without overwriting later edits.
            conn.execute(
                """UPDATE program_periods
                   SET schedule_time = (
                       SELECT TRIM(schedule_time)
                       FROM programs
                       WHERE programs.id = program_periods.program_id
                   )
                   WHERE frequency = 'individual'
                     AND COALESCE(TRIM(schedule_time), '') = ''
                     AND program_id IN (
                         SELECT id FROM programs WHERE COALESCE(TRIM(schedule_time), '') != ''
                     )"""
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)",
                (individual_time_migration_key, "1"),
            )


def settings() -> dict[str, str]:
    with db() as conn:
        return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM settings")}


def public_settings() -> dict[str, str]:
    values = settings()
    values.pop("admin_password_hash", None)
    values.pop("editor_password_hash", None)
    # OneBot credentials are only needed by the server-side notifier. Never
    # return the token to a browser, even on an authenticated admin request.
    values.pop("onebot_token", None)
    return values


def log_database_activity(category: str, summary: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO database_activity_log(created_at, category, summary) VALUES (?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), category, summary),
        )


def recent_database_logs(limit: int = 20) -> list[dict[str, Any]]:
    with db() as conn:
        sync_rows = conn.execute(
            "SELECT id, checked_at, changed_count, error FROM sync_log WHERE changed_count > 0 OR (error IS NOT NULL AND error != '') ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        activity_rows = conn.execute(
            "SELECT id, created_at, category, summary FROM database_activity_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        news_rows = conn.execute(
            "SELECT id, checked_at, discovered_count, changed_count, error FROM news_sync_log WHERE changed_count > 0 OR (error IS NOT NULL AND error != '') ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    logs = [
        {
            "id": f"music-{row['id']}",
            "checked_at": row["checked_at"],
            "category": "music",
            "summary": f"发现 {row['changed_count']} 项变化",
            "changed_count": row["changed_count"],
            "error": row["error"],
        }
        for row in sync_rows
    ]
    logs.extend(
        {
            "id": f"activity-{row['id']}",
            "checked_at": row["created_at"],
            "category": row["category"],
            "summary": row["summary"],
            "changed_count": 1,
            "error": None,
        }
        for row in activity_rows
    )
    logs.extend(
        {
            "id": f"news-{row['id']}",
            "checked_at": row["checked_at"],
            "category": "news",
            "summary": f"发现 {row['changed_count']} 项变化（检查 {row['discovered_count']} 条 Topics）",
            "changed_count": row["changed_count"],
            "error": row["error"],
        }
        for row in news_rows
    )
    logs.sort(key=lambda row: row["checked_at"], reverse=True)
    return logs[:limit]


def configured_admin_username() -> str:
    return str(os.getenv("ADMIN_USERNAME", "admin") or "admin").strip() or "admin"


def auth_cookie_value(username: str, password_hash: str) -> str:
    secret = os.getenv("ADMIN_SECRET", "change-me")
    return hmac.new(secret.encode(), f"nijidb:{username}:{password_hash}".encode(), hashlib.sha256).hexdigest()


def legacy_admin_cookie_value(password_hash: str) -> str:
    secret = os.getenv("ADMIN_SECRET", "change-me")
    return hmac.new(secret.encode(), f"admin:{password_hash}".encode(), hashlib.sha256).hexdigest()


def admin_cookie_value(password_hash: str) -> str:
    return auth_cookie_value(configured_admin_username(), password_hash)


def editor_cookie_value(password_hash: str) -> str:
    return auth_cookie_value(EDITOR_USERNAME, password_hash)


def decode_json(value: str | None, fallback: Any) -> Any:
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return fallback


def valid_official_image_url(value: Any) -> bool:
    return is_allowed_official_image_url(value)


def release_payload(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    payload["tracks"] = decode_json(payload.pop("tracks_json", ""), [])
    payload["specs"] = decode_json(payload.pop("spec_json", ""), {})
    raw_extras = decode_json(payload.pop("extras_json", ""), [])
    payload["extras"] = [
        {
            **extra,
            "url": safe_program_link(extra.get("url")),
        }
        for extra in raw_extras
        if isinstance(extra, dict)
    ] if isinstance(raw_extras, list) else []
    payload["cover_url"] = safe_program_link(payload.get("cover_url"))
    payload["source_url"] = safe_program_link(payload.get("source_url"))
    return payload


def release_summary(row: sqlite3.Row) -> dict[str, Any]:
    payload = release_payload(row)
    payload.pop("detail_html", None)
    payload.pop("fingerprint", None)
    payload.pop("tracks", None)
    payload.pop("specs", None)
    payload.pop("extras", None)
    return payload


JAPAN_TZ = ZoneInfo("Asia/Tokyo")
PROGRAM_CATEGORIES = {"official", "personal"}
PROGRAM_FORMATS = {"video", "radio"}
PROGRAM_PLATFORMS = {"tv", "network"}
PROGRAM_DELIVERIES = {"live", "recorded"}
PROGRAM_FREQUENCIES = {"weekly", "monthly", "individual", "single"}
PROGRAM_MONTHLY_MODES = {"week", "day", "irregular"}
OCCURRENCE_STATUSES = {"scheduled", "rescheduled", "cancelled", "deleted"}
EPISODE_START_MAX = 9999
PROGRAM_FORECAST_DAYS = 183
PROGRAM_SUMMARY_OCCURRENCE_COLUMNS = (
    "id, program_id, original_date, title, generated_date, original_time, shift_following_days, "
    "status, adjusted_date, adjusted_time, special, is_final, materialized"
)
PROGRAM_TIMEZONES = {
    "Asia/Tokyo": "东京时间",
    "Asia/Shanghai": "中国标准时间",
    "Asia/Seoul": "韩国时间",
    "UTC": "协调世界时",
    "America/Los_Angeles": "美国太平洋时间",
    "America/New_York": "美国东部时间",
}
BILIBILI_BV_PATTERN = re.compile(r"(?<![A-Za-z0-9])(BV[0-9A-Za-z]{10})(?![A-Za-z0-9])", re.IGNORECASE)


def boolean_value(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "off"}
    return bool(value)


def integer_value(value: Any, label: str, minimum: int, maximum: int) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, bool) or (
        isinstance(value, float) and (not math.isfinite(value) or not value.is_integer())
    ):
        raise ValueError(f"{label}必须是数字")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label}必须是数字") from exc
    if not minimum <= result <= maximum:
        raise ValueError(f"{label}范围为 {minimum}–{maximum}")
    return result


def stored_episode_start(value: Any) -> int:
    try:
        return integer_value(value, "首集编号", 0, EPISODE_START_MAX)
    except ValueError:
        return 1


def occurrence_shift_days(value: Any) -> int:
    try:
        value = int(value or 0)
        return value if value in {-7, 7} else 0
    except (TypeError, ValueError):
        return 0


def normalized_people(value: Any) -> str:
    source = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            source = parsed if isinstance(parsed, list) else value
        except json.JSONDecodeError:
            pass
    if not isinstance(source, list):
        source = re.split(r"[,，、\n]+", str(source or ""))
    people: list[str] = []
    for item in source:
        name = str(item or "").strip()
        if name and name not in people:
            people.append(name)
    return json.dumps(people, ensure_ascii=False)


def normalized_program_link(value: Any, label: str, allow_bilibili_id: bool = False) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if allow_bilibili_id and BILIBILI_BV_PATTERN.fullmatch(raw):
        return f"BV{raw[2:]}"
    try:
        # Program links are rendered for visitors; never persist credentials,
        # invalid ports, control characters, or ambiguous backslash URLs.
        if not valid_external_url(raw):
            raise ValueError
    except ValueError as exc:
        raise ValueError(f"{label}需要填写完整的无凭据 HTTP/HTTPS 地址或有效的 BV 号") from exc
    return raw


def safe_program_link(value: Any, allow_bilibili_id: bool = False) -> str:
    raw = str(value or "").strip()
    if allow_bilibili_id and BILIBILI_BV_PATTERN.fullmatch(raw):
        return f"BV{raw[2:]}"
    return raw if valid_external_url(raw) else ""


def normalized_occurrence_images(value: Any) -> list[dict[str, str]]:
    source = value
    if isinstance(value, str):
        try:
            source = json.loads(value)
        except json.JSONDecodeError:
            source = [value] if value.strip() else []
    if source in (None, ""):
        return []
    if not isinstance(source, list):
        raise ValueError("返图必须是数组")
    if len(source) > PROGRAM_IMAGE_MAX_COUNT:
        raise ValueError(f"每期最多保存 {PROGRAM_IMAGE_MAX_COUNT} 张返图")
    images: list[dict[str, str]] = []
    for index, item in enumerate(source, start=1):
        if isinstance(item, dict):
            url = str(item.get("url") or item.get("source_url") or item.get("public_url") or "").strip()
            alt_text = str(item.get("alt_text") or item.get("alt") or "").strip()[:500]
        else:
            url = str(item or "").strip()
            alt_text = ""
        if not valid_external_url(url):
            raise ValueError(f"第 {index} 张返图需要填写完整的 HTTP/HTTPS 地址")
        if len(url) > PROGRAM_IMAGE_URL_MAX_LENGTH:
            raise ValueError(f"第 {index} 张返图地址不能超过 {PROGRAM_IMAGE_URL_MAX_LENGTH} 个字符")
        images.append({"url": url, "alt_text": alt_text})
    return images


def normalized_hashtags(value: Any) -> str:
    """节目级 hashtag 只保留去 # 后的短标签，最多 12 个。"""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = re.split(r"[,，、\s]+", value)
    elif isinstance(value, (list, tuple)):
        parsed = list(value)
    else:
        parsed = []
    if not isinstance(parsed, list):
        parsed = []
    tags: list[str] = []
    for item in parsed:
        tag = str(item or "").strip().lstrip("#＃").strip()
        if not tag or len(tag) > 60 or tag in tags:
            continue
        tags.append(tag)
    return json.dumps(tags[:12], ensure_ascii=False)


def program_hashtags(value: Any) -> list[str]:
    try:
        parsed = json.loads(value or "[]") if isinstance(value, str) else value
    except json.JSONDecodeError:
        parsed = []
    if not isinstance(parsed, list):
        parsed = []
    return [str(item).strip().lstrip("#＃") for item in parsed if str(item).strip()][:12]


def program_people(value: Any) -> list[str]:
    try:
        parsed = json.loads(value or "[]") if isinstance(value, str) else value
    except json.JSONDecodeError:
        parsed = value
    if not isinstance(parsed, list):
        parsed = re.split(r"[,，、\n]+", str(parsed or ""))
    return [str(item).strip() for item in parsed if str(item).strip()]


def normalize_legacy_cast_names(conn: sqlite3.Connection) -> int:
    updated = 0
    for table, key_column, value_column in (
        ("programs", "id", "people"),
        ("program_occurrences", "id", "guests"),
        ("program_occurrences", "id", "absent_members"),
    ):
        rows = conn.execute(f"SELECT {key_column}, {value_column} FROM {table}").fetchall()
        for row in rows:
            people = program_people(row[value_column])
            canonical = []
            changed = False
            for person in people:
                name = NIJIGASAKI_NAME_ALIASES.get(person, person)
                changed = changed or name != person
                if name not in canonical:
                    canonical.append(name)
            if not changed:
                continue
            conn.execute(
                f"UPDATE {table} SET {value_column} = ? WHERE {key_column} = ?",
                (json.dumps(canonical, ensure_ascii=False), row[key_column]),
            )
            updated += 1
    if updated:
        print(f"[migration] normalized {updated} cast-name fields", flush=True)
    return updated


def program_occurrence_image_target(row: sqlite3.Row | dict[str, Any]) -> Path | None:
    local_path = str(row.get("local_path", "") if isinstance(row, dict) else row["local_path"] or "").strip()
    if not local_path:
        return None
    raw_parts = local_path.split("/")
    relative = Path(local_path)
    if (
        relative.is_absolute()
        or any(not part or part in {".", ".."} for part in raw_parts)
        or "\x00" in local_path
        or "?" in local_path
        or "#" in local_path
        or "\\" in local_path
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in local_path)
    ):
        return None
    root = MEDIA_DIR.resolve()
    target = root / relative
    for index, _ in enumerate(relative.parts, start=1):
        target_part = root.joinpath(*relative.parts[:index])
        try:
            if target_part.is_symlink():
                return None
        except OSError:
            return None
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target if target.is_file() else None


def _relative_path_parts(relative: Path) -> tuple[str, ...]:
    parts = tuple(relative.parts)
    if (
        not parts
        or relative.is_absolute()
        or any(
            not part
            or part in {".", ".."}
            or "\\" in part
            or "\x00" in part
            or any(ord(character) < 0x20 or ord(character) == 0x7F for character in part)
            for part in parts
        )
    ):
        raise ValueError("本地图片路径格式无效")
    return parts


def _open_directory_chain(root: Path, parts: tuple[str, ...], *, create: bool = False) -> int:
    """Open a directory and its children without following database-controlled symlinks."""
    root_path = root.absolute()
    if root_path.is_symlink():
        raise ValueError("本地文件根目录不能是符号链接")
    if create:
        root_path.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    directory_fd = os.open(root_path, flags)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, 0o755, dir_fd=directory_fd)
                except FileExistsError:
                    pass
            next_fd = os.open(part, flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        return directory_fd
    except Exception:
        os.close(directory_fd)
        raise


def write_new_local_file(root: Path, relative: Path, content: bytes) -> tuple[Path, bool]:
    """Create a content-addressed file under ``root`` using no-follow directory FDs."""
    parts = _relative_path_parts(relative)
    root_path = root.resolve()
    if root.is_symlink():
        raise ValueError("图片保存目录不能包含符号链接")
    directory_fd = _open_directory_chain(root_path, parts[:-1], create=True)
    target = root_path.joinpath(*parts)
    temporary_name = f".{parts[-1]}.{os.getpid()}.{secrets.token_hex(12)}.tmp"
    temporary_fd = -1
    created = False
    try:
        try:
            existing_fd = os.open(parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        else:
            try:
                if not stat.S_ISREG(os.fstat(existing_fd).st_mode):
                    raise ValueError("图片目标不是普通文件")
            finally:
                os.close(existing_fd)
            return target, False

        temporary_fd = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=directory_fd,
        )
        with os.fdopen(temporary_fd, "wb") as handle:
            temporary_fd = -1
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary_name, parts[-1], src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            created = True
        except FileExistsError:
            # Another request won the same digest race. Keep its file and do
            # not let a failed upload from this request remove it later.
            existing_stat = os.stat(parts[-1], dir_fd=directory_fd, follow_symlinks=False)
            if stat.S_ISLNK(existing_stat.st_mode) or not stat.S_ISREG(existing_stat.st_mode):
                raise ValueError("图片目标不是普通文件")
        os.fsync(directory_fd)
        return target, created
    finally:
        if temporary_fd >= 0:
            os.close(temporary_fd)
        try:
            os.unlink(temporary_name, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        finally:
            os.close(directory_fd)


def replace_local_file(root: Path, relative: Path, content: bytes) -> None:
    """Atomically replace one regular file without following database-controlled symlinks."""
    parts = _relative_path_parts(relative)
    if root.is_symlink():
        raise ValueError("图片保存目录不能包含符号链接")
    directory_fd = _open_directory_chain(root, parts[:-1], create=True)
    temporary_name = f".{parts[-1]}.{os.getpid()}.{secrets.token_hex(12)}.tmp"
    temporary_fd = -1
    try:
        temporary_fd = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=directory_fd,
        )
        with os.fdopen(temporary_fd, "wb") as handle:
            temporary_fd = -1
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, parts[-1], src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    finally:
        if temporary_fd >= 0:
            os.close(temporary_fd)
        try:
            os.unlink(temporary_name, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        finally:
            os.close(directory_fd)


def unlink_local_file(root: Path, relative: Path) -> None:
    """Unlink one local file without following a replaced parent directory."""
    parts = _relative_path_parts(relative)
    directory_fd = -1
    try:
        directory_fd = _open_directory_chain(root, parts[:-1])
        try:
            os.unlink(parts[-1], dir_fd=directory_fd)
        except FileNotFoundError:
            pass
    except (OSError, ValueError):
        pass
    finally:
        if directory_fd >= 0:
            os.close(directory_fd)


def _open_relative_regular_file(root: Path, relative: Path) -> tuple[int, os.stat_result] | None:
    parts = _relative_path_parts(relative)
    directory_fd = -1
    file_fd = -1
    try:
        directory_fd = _open_directory_chain(root, parts[:-1])
        file_fd = os.open(parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory_fd)
        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            os.close(file_fd)
            file_fd = -1
            return None
        return file_fd, metadata
    except (OSError, ValueError):
        if file_fd >= 0:
            os.close(file_fd)
        return None
    finally:
        if directory_fd >= 0:
            os.close(directory_fd)


class DescriptorFileResponse(FileResponse):
    """Serve an already-open descriptor so validation cannot race with opening."""

    def __init__(self, descriptor: int, metadata: os.stat_result, **kwargs: Any):
        self._descriptor = descriptor
        fd_root = Path("/dev/fd") if Path("/dev/fd").is_dir() else Path("/proc/self/fd")
        if not fd_root.is_dir():
            raise OSError("当前系统没有可用的文件描述符路径")
        super().__init__(fd_root / str(descriptor), stat_result=metadata, **kwargs)

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        # Uvicorn's pathsend extension would make the server open the path
        # after the response returns. Stream through Starlette instead while
        # the descriptor remains owned by this response.
        extensions = scope.get("extensions")
        if extensions and "http.response.pathsend" in extensions:
            scope = dict(scope)
            scope["extensions"] = {key: value for key, value in extensions.items() if key != "http.response.pathsend"}
        try:
            return await super().__call__(scope, receive, send)
        finally:
            try:
                os.close(self._descriptor)
            except OSError:
                pass


def secure_file_response(
    target: Path,
    root: Path,
    *,
    status_code: int = 200,
    media_type: str | None = None,
    filename: str | None = None,
) -> FileResponse | None:
    try:
        if root.is_symlink():
            return None
        lexical_target = target.absolute()
        lexical_root = root.absolute()
        try:
            relative = lexical_target.relative_to(lexical_root)
        except ValueError:
            # StaticFiles may return a realpath while the configured directory
            # still contains a macOS /var -> /private/var alias.
            relative = lexical_target.parent.resolve().relative_to(lexical_root.resolve()) / lexical_target.name
        opened = _open_relative_regular_file(lexical_root, relative)
        if not opened:
            return None
        descriptor, metadata = opened
        try:
            return DescriptorFileResponse(
                descriptor,
                metadata,
                status_code=status_code,
                media_type=media_type or mimetypes.guess_type(target.name)[0],
                filename=filename,
            )
        except Exception:
            os.close(descriptor)
            raise
    except (OSError, ValueError):
        return None


def program_occurrence_image_url(row: sqlite3.Row | dict[str, Any]) -> str:
    public_url = str(row.get("public_url", "") if isinstance(row, dict) else row["public_url"] or "").strip()
    if public_url and valid_external_url(public_url):
        return public_url
    target = program_occurrence_image_target(row)
    if target:
        local_path = str(row.get("local_path", "") if isinstance(row, dict) else row["local_path"] or "").strip()
        if local_path and r2_is_configured():
            return r2_public_image_url(local_path)
        if local_path:
            return f"/media/{quote(local_path, safe='/')}"
    source_url = str(row.get("source_url", "") if isinstance(row, dict) else row["source_url"] or "").strip()
    return source_url if valid_external_url(source_url) else ""


def program_occurrence_image_payload(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    alt_text = str(row.get("alt_text", "") if isinstance(row, dict) else row["alt_text"] or "").strip()
    url = program_occurrence_image_url(row)
    return {
        "id": row["id"],
        "position": row["position"],
        "kind": str(row.get("kind", "") if isinstance(row, dict) else row["kind"] or ""),
        "url": url,
        "source_url": (
            str(row.get("source_url", "") if isinstance(row, dict) else row["source_url"] or "")
            if valid_external_url(row.get("source_url", "") if isinstance(row, dict) else row["source_url"])
            else ""
        ),
        "local_path": str(row.get("local_path", "") if isinstance(row, dict) else row["local_path"] or ""),
        "public_url": (
            str(row.get("public_url", "") if isinstance(row, dict) else row["public_url"] or "")
            if valid_external_url(row.get("public_url", "") if isinstance(row, dict) else row["public_url"])
            else ""
        ),
        "alt_text": alt_text,
        "alt": alt_text,
        "width": row["width"],
        "height": row["height"],
        "bytes": row["bytes"],
        "sha256": str(row.get("sha256", "") if isinstance(row, dict) else row["sha256"] or ""),
        "available": bool(url),
    }


def occurrence_payload(row: sqlite3.Row | dict[str, Any], *, include_details: bool = True) -> dict[str, Any]:
    payload = dict(row)
    if not include_details:
        # Summary queries already select only schedule/numbering fields. Do not
        # decode guest JSON or validate nonexistent links for every stored row.
        payload["title"] = str(payload.get("title") or "").strip()
        payload["special"] = str(payload.get("special") or "").strip().upper()
        payload["is_final"] = boolean_value(payload.get("is_final"), False)
        payload["materialized"] = boolean_value(payload.get("materialized"), False)
        payload["shift_following_days"] = occurrence_shift_days(payload.get("shift_following_days"))
        if payload.get("status") == "scheduled" and payload.get("adjusted_date"):
            payload["status"] = "rescheduled"
        return payload
    payload["images"] = [item for item in payload.get("images", []) if isinstance(item, dict)]
    payload["title"] = str(payload.get("title") or "").strip()
    payload["guests"] = program_people(payload.get("guests", "[]"))
    payload["absent_members"] = program_people(payload.get("absent_members", "[]"))
    payload["special"] = str(payload.get("special") or "").strip().upper()
    payload["is_final"] = boolean_value(payload.get("is_final"), False)
    delivery = str(payload.get("delivery") or "").strip()
    payload["delivery"] = delivery if delivery in PROGRAM_DELIVERIES else ""
    payload["shift_following_days"] = occurrence_shift_days(payload.get("shift_following_days"))
    payload["source_url"] = safe_program_link(payload.get("source_url"))
    payload["mirror_url"] = safe_program_link(payload.get("mirror_url"), True)
    payload["subtitle_url"] = safe_program_link(payload.get("subtitle_url"), True)
    payload["materialized"] = boolean_value(payload.get("materialized"), False)
    if payload.get("status") == "scheduled" and payload.get("adjusted_date"):
        payload["status"] = "rescheduled"
    return payload


def period_payload(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    payload = dict(row)
    raw_frequency = str(payload.get("frequency") or "weekly").strip()
    legacy_irregular = raw_frequency == "irregular"
    payload["frequency"] = "monthly" if legacy_irregular else raw_frequency
    monthly_mode = str(payload.get("monthly_mode") or ("irregular" if legacy_irregular else "week")).strip()
    payload["monthly_mode"] = (
        monthly_mode if payload["frequency"] == "monthly" and monthly_mode in PROGRAM_MONTHLY_MODES else "week"
    )
    payload["auto_generate"] = (
        False
        if payload["frequency"] == "individual"
        else True
        if payload["frequency"] == "single"
        else boolean_value(payload.get("auto_generate"), True)
    )
    payload["week_interval"] = int(payload.get("week_interval") or 1)
    payload["week_index"] = int(payload.get("week_index") or 0)
    payload["day_index"] = int(payload.get("day_index") or 0)
    payload["weekday"] = int(payload.get("weekday") or 0)
    if payload["frequency"] == "individual" or (
        payload["frequency"] == "monthly" and payload["monthly_mode"] == "irregular"
    ):
        payload["week_index"] = 0
        payload["day_index"] = 0
        payload["weekday"] = 0
    elif payload["frequency"] == "monthly" and payload["monthly_mode"] == "day":
        payload["week_index"] = 0
        payload["weekday"] = 0
    elif payload["frequency"] != "monthly" or payload["monthly_mode"] == "week":
        payload["day_index"] = 0
    payload["timezone"] = payload.get("timezone") or "Asia/Tokyo"
    return payload


def period_summary(period: dict[str, Any]) -> dict[str, Any]:
    return {
        key: period[key]
        for key in (
            "id",
            "start_date",
            "end_date",
            "frequency",
            "monthly_mode",
            "auto_generate",
            "week_interval",
            "week_index",
            "day_index",
            "weekday",
            "schedule_time",
            "timezone",
        )
        if key in period
    }


def occurrence_timezone(value: Any) -> ZoneInfo:
    timezone = str(value or "Asia/Tokyo")
    return ZoneInfo(timezone if timezone in PROGRAM_TIMEZONES else "Asia/Tokyo")


def legacy_period(values: dict[str, Any]) -> dict[str, Any]:
    raw_frequency = str(values.get("frequency") or "weekly").strip()
    raw_monthly_mode = str(values.get("monthly_mode") or "").strip()
    legacy_irregular = raw_frequency in {"irregular"} or (
        raw_frequency in {"monthly", "single"} and raw_monthly_mode == "irregular"
    )
    frequency = "monthly" if legacy_irregular else raw_frequency
    monthly_mode = "irregular" if legacy_irregular else raw_monthly_mode or "week"
    if frequency != "monthly" or monthly_mode not in PROGRAM_MONTHLY_MODES:
        monthly_mode = "week"
    week_index = int(values.get("week_index") or 0)
    day_index = int(values.get("day_index") or 0)
    start_date = str(values.get("start_date") or "").strip()
    end_date = str(values.get("end_date") or "").strip()
    if frequency == "single":
        end_date = start_date
        week_index = 0
        day_index = 0
    if frequency == "monthly" and monthly_mode == "irregular":
        week_index = 0
        day_index = 0
    if frequency == "individual":
        week_index = 0
        day_index = 0
    if frequency != "monthly" or monthly_mode == "week":
        day_index = 0
    if frequency == "monthly" and monthly_mode == "day":
        week_index = 0
    weekday = int(values.get("weekday") or 0)
    schedule_time = str(values.get("schedule_time") or "").strip()
    if frequency == "individual" or (
        frequency == "monthly" and monthly_mode in {"irregular", "day"}
    ):
        weekday = 0
    return {
        "start_date": start_date,
        "end_date": end_date,
        "frequency": frequency,
        "monthly_mode": monthly_mode,
        "auto_generate": (
            False
            if frequency == "individual"
            else True
            if frequency == "single"
            else boolean_value(values.get("auto_generate"), True)
        ),
        "week_interval": int(values.get("week_interval") or 1),
        "week_index": week_index,
        "day_index": day_index,
        "weekday": weekday,
        "schedule_time": schedule_time,
        "timezone": str(values.get("timezone") or "Asia/Tokyo").strip(),
    }


def program_payload(
    row: sqlite3.Row | dict[str, Any],
    occurrences: list[dict[str, Any]] | None = None,
    periods: list[dict[str, Any]] | None = None,
    include_occurrences: bool = True,
    record_range_end: date | None = None,
    record_sets: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    payload = dict(row)
    payload.pop("duration_minutes", None)
    payload.pop("episode_count", None)
    payload.pop("mirror_url", None)
    payload.pop("subtitle_url", None)
    payload["people"] = program_people(payload.get("people", ""))
    payload["hashtags"] = program_hashtags(payload.get("hashtags", ""))
    payload["official_url"] = safe_program_link(payload.get("official_url"))
    payload["auto_generate"] = boolean_value(payload.get("auto_generate"), True)
    payload["week_interval"] = int(payload.get("week_interval") or 1)
    payload["monthly_mode"] = (
        payload.get("monthly_mode") if payload.get("monthly_mode") in PROGRAM_MONTHLY_MODES else "week"
    )
    payload["week_index"] = int(payload.get("week_index") or 0)
    payload["day_index"] = int(payload.get("day_index") or 0)
    payload["weekday"] = int(payload.get("weekday") or 0)
    payload["parent_id"] = str(payload.get("parent_id") or "").strip()
    payload["subprogram_name"] = str(payload.get("subprogram_name") or "主节目").strip() or "主节目"
    raw_episode_start = payload.get("episode_start", 1)
    payload["episode_start"] = 1 if raw_episode_start in (None, "") else stored_episode_start(raw_episode_start)
    payload["occurrences"] = occurrences or []
    payload["periods"] = periods if periods else ([legacy_period(payload)] if payload.get("start_date") else [])
    payload["timezone"] = payload["periods"][0].get("timezone", "Asia/Tokyo") if payload["periods"] else "Asia/Tokyo"
    payload["status"] = inferred_program_status(payload)
    records = program_statistic_records(payload, record_range_end)
    payload["episode_count"] = program_episode_count(payload, records)
    payload["update_status"] = program_update_status(payload, records)
    if record_sets is not None:
        record_sets[str(payload["id"])] = (
            project_program_records(payload, records, record_range_end) if record_range_end is not None else records
        )
    if not include_occurrences:
        payload.pop("occurrences", None)
        payload.pop("created_at", None)
        payload.pop("updated_at", None)
        payload["periods"] = [period_summary(period) for period in payload["periods"]]
    return payload


def inferred_program_status(program: dict[str, Any]) -> str:
    if program.get("end_date"):
        return "completed"
    periods = program.get("periods", [])
    single_periods = [period for period in periods if period.get("frequency") == "single" and period.get("start_date")]
    if periods and len(single_periods) == len(periods):
        latest_period = max(single_periods, key=lambda period: period.get("end_date") or period["start_date"])
        latest = date.fromisoformat(latest_period.get("end_date") or latest_period["start_date"])
        return "completed" if latest < datetime.now(occurrence_timezone(latest_period.get("timezone"))).date() else "ongoing"
    return "ongoing"


def program_display_name(program: dict[str, Any]) -> str:
    if not program.get("parent_id"):
        return program["title"]
    subprogram_name = str(program.get("subprogram_name") or "").strip()
    return f"{program['title']} · {subprogram_name}" if subprogram_name else program["title"]


def normalized_period(values: dict[str, Any], program_start: date, program_end: date | None) -> dict[str, Any]:
    start_date = str(values.get("start_date") or "").strip()
    if not start_date:
        raise ValueError("每个时期都需要填写开始日期")
    frequency = str(values.get("frequency") or "weekly").strip()
    legacy_irregular = frequency == "irregular"
    if legacy_irregular:
        frequency = "monthly"
    if frequency not in PROGRAM_FREQUENCIES:
        raise ValueError("时期更新方式无效")
    period_auto_generate = boolean_value(values.get("auto_generate"), frequency not in {"individual", "single"})
    try:
        parsed_start = date.fromisoformat(start_date)
        parsed_end = date.fromisoformat(str(values.get("end_date") or "").strip()) if values.get("end_date") else None
    except ValueError as exc:
        raise ValueError("时期日期格式无效") from exc
    if parsed_start < program_start:
        raise ValueError("时期开始日期不能早于节目开始日期")
    if program_end and parsed_start > program_end:
        raise ValueError("时期开始日期不能晚于节目结束日期")
    if frequency == "single":
        parsed_end = parsed_start
    if parsed_end and parsed_start > parsed_end:
        raise ValueError("时期开始日期不能晚于时期结束日期")
    if program_end and parsed_end and parsed_end > program_end:
        raise ValueError("时期结束日期不能晚于节目结束日期")
    week_interval = integer_value(values.get("week_interval"), "每隔几周", 1, 52)
    week_index = integer_value(values.get("week_index"), "第几周", -5, 5)
    monthly_mode = str(values.get("monthly_mode") or ("irregular" if legacy_irregular else "week")).strip()
    day_index = (
        integer_value(values.get("day_index"), "第几天", -28, 28)
        if frequency == "monthly" and monthly_mode == "day"
        else 0
    )
    if frequency == "monthly":
        if monthly_mode not in PROGRAM_MONTHLY_MODES:
            raise ValueError("月更规律设置无效")
        if monthly_mode == "week" and week_index == 0:
            raise ValueError("周次计算需要填写第几周，支持 1–5 或 -1–-5")
        if monthly_mode == "day":
            if not (1 <= day_index <= 28 or -14 <= day_index <= -1):
                raise ValueError("按日计算需要填写顺数 1–28 或倒数 -1–-14")
            week_index = 0
        elif monthly_mode == "irregular":
            week_index = 0
            day_index = 0
        else:
            day_index = 0
    else:
        monthly_mode = "week"
        day_index = 0
    if frequency != "weekly":
        week_interval = 1
    if frequency != "monthly":
        week_index = 0
    weekday = integer_value(values.get("weekday"), "星期", 0, 6)
    if frequency == "individual" or (
        frequency == "monthly" and monthly_mode in {"irregular", "day"}
    ):
        weekday = 0
    schedule_time = str(values.get("schedule_time") or "").strip()
    if schedule_time and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", schedule_time):
        raise ValueError("播出时间格式应为 HH:MM")
    timezone = str(values.get("timezone") or "Asia/Tokyo").strip()
    if timezone not in PROGRAM_TIMEZONES:
        raise ValueError("更新时间时区无效")
    if frequency == "individual":
        period_auto_generate = False
    elif frequency == "single":
        period_auto_generate = True
    return {
        "start_date": parsed_start.isoformat(),
        "end_date": parsed_end.isoformat() if parsed_end else "",
        "frequency": frequency,
        "monthly_mode": monthly_mode,
        "auto_generate": period_auto_generate,
        "week_interval": week_interval,
        "week_index": week_index,
        "day_index": day_index,
        "weekday": weekday,
        "schedule_time": schedule_time,
        "timezone": timezone,
    }


def normalized_periods(values: dict[str, Any], program_start: date, program_end: date | None) -> list[dict[str, Any]]:
    raw_periods = values.get("periods")
    if not isinstance(raw_periods, list) or not raw_periods:
        raw_periods = [legacy_period(values)]
    if not all(isinstance(item, dict) for item in raw_periods):
        raise ValueError("时期格式无效")
    periods = [normalized_period(item, program_start, program_end) for item in raw_periods]
    periods.sort(key=lambda item: item["start_date"])
    if len({item["start_date"] for item in periods}) != len(periods):
        raise ValueError("时期开始日期不能相同")
    for index, period in enumerate(periods):
        next_period = periods[index + 1] if index + 1 < len(periods) else None
        if next_period:
            next_start = date.fromisoformat(next_period["start_date"])
            if not period["end_date"]:
                period["end_date"] = (next_start - timedelta(days=1)).isoformat()
            if date.fromisoformat(period["end_date"]) >= next_start:
                raise ValueError("时期之间不能重叠")
        elif not period["end_date"] and program_end:
            period["end_date"] = program_end.isoformat()
    return periods


def normalized_program(values: dict[str, Any]) -> dict[str, Any]:
    title = str(values.get("title") or "").strip()
    if not title:
        raise ValueError("节目名称不能为空")
    category = str(values.get("category") or "personal").strip()
    if category not in PROGRAM_CATEGORIES:
        raise ValueError("节目类型无效")
    program_format = str(values.get("format") or "video").strip()
    if program_format not in PROGRAM_FORMATS:
        raise ValueError("节目形式无效")
    platform = str(values.get("platform") or "network").strip()
    if platform not in PROGRAM_PLATFORMS:
        raise ValueError("播出平台无效")
    delivery = str(values.get("delivery") or "recorded").strip()
    if delivery not in PROGRAM_DELIVERIES:
        raise ValueError("播放方式无效")
    auto_generate = boolean_value(values.get("auto_generate"), True)
    start_date = str(values.get("start_date") or "").strip()
    end_date = str(values.get("end_date") or "").strip()
    parent_id = str(values.get("parent_id") or "").strip()
    subprogram_name = str(values.get("subprogram_name") or "").strip()
    raw_episode_start = values.get("episode_start", 1)
    episode_start = 1 if raw_episode_start in (None, "") else integer_value(raw_episode_start, "首集编号", 0, EPISODE_START_MAX)
    if not parent_id:
        subprogram_name = "主节目"
    elif not subprogram_name or subprogram_name == "主节目":
        raise ValueError("子节目名称不能为空且不能使用“主节目”")
    raw_periods = values.get("periods")
    if not start_date and isinstance(raw_periods, list) and raw_periods and isinstance(raw_periods[0], dict):
        start_date = str(raw_periods[0].get("start_date") or "").strip()
    if not start_date:
        raise ValueError("开始日期不能为空")
    try:
        parsed_start = date.fromisoformat(start_date)
        parsed_end = date.fromisoformat(end_date) if end_date else None
    except ValueError as exc:
        raise ValueError("开始日期或结束日期格式无效") from exc
    single_period_set = isinstance(raw_periods, list) and bool(raw_periods) and all(
        isinstance(item, dict) and str(item.get("frequency") or "") == "single"
        for item in raw_periods
    )
    if single_period_set:
        end_date = ""
        parsed_end = None
    elif not end_date and isinstance(raw_periods, list) and raw_periods and isinstance(raw_periods[-1], dict):
        candidate_end = str(raw_periods[-1].get("end_date") or "").strip()
        if candidate_end:
            try:
                parsed_end = date.fromisoformat(candidate_end)
            except ValueError as exc:
                raise ValueError("时期日期格式无效") from exc
            end_date = candidate_end
    if parsed_end and parsed_start > parsed_end:
        raise ValueError("开始日期不能晚于结束日期")
    periods = normalized_periods(values, parsed_start, parsed_end)
    first_period = periods[0]
    all_single = all(period["frequency"] == "single" for period in periods)
    if len(periods) == 1 and first_period["frequency"] not in {"individual", "single"}:
        # With one recurring period, the period-level setting is the program's
        # only effective setting. Honor the legacy program field when callers
        # omit the new period field, then keep both fields synchronized.
        raw_first_period = raw_periods[0] if isinstance(raw_periods, list) and raw_periods else {}
        if "auto_generate" not in raw_first_period:
            first_period["auto_generate"] = auto_generate
        auto_generate = auto_generate and first_period["auto_generate"]
        first_period["auto_generate"] = auto_generate
    normalized_end = "" if all_single else periods[-1]["end_date"]
    status = inferred_program_status({"end_date": normalized_end, "periods": periods})
    return {
        "title": title,
        "status": status,
        "category": category,
        "format": program_format,
        "platform": platform,
        "delivery": delivery,
        "auto_generate": auto_generate,
        "people": normalized_people(values.get("people")),
        "hashtags": normalized_hashtags(values.get("hashtags")),
        "official_url": normalized_program_link(values.get("official_url"), "相关链接"),
        "description": str(values.get("description") or "").strip(),
        "frequency": first_period["frequency"],
        "week_interval": first_period["week_interval"],
        "monthly_mode": first_period["monthly_mode"],
        "week_index": first_period["week_index"],
        "day_index": first_period.get("day_index", 0),
        "weekday": first_period["weekday"],
        "schedule_time": first_period["schedule_time"],
        "start_date": periods[0]["start_date"],
        "end_date": normalized_end,
        "parent_id": parent_id,
        "subprogram_name": subprogram_name,
        "episode_start": episode_start,
        "periods": periods,
    }


def import_choice(value: Any, aliases: dict[str, str]) -> str:
    raw = str(value or "").strip()
    return aliases.get(raw.lower(), aliases.get(raw, raw))


def import_date(value: Any, label: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    raw = re.split(r"[T ]", raw, maxsplit=1)[0]
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError as exc:
        raise ValueError(f"{label}格式无效：{raw}") from exc


def import_payload_options(payload: dict[str, Any]) -> dict[str, str]:
    raw_program = payload.get("program") if isinstance(payload.get("program"), dict) else payload
    raw_options = payload.get("import_options")
    if raw_options is None:
        raw_options = {}
    if not isinstance(raw_options, dict):
        raise ValueError("import_options 必须是对象")

    try:
        version = integer_value(payload.get("_version") or 1, "_version", 1, 1_000_000)
    except ValueError:
        version = 1
    schedule_mode = import_choice(raw_options.get("schedule_mode"), {
        "当前设置": "current", "current": "current",
        "逐期准确": "individual", "逐期数据": "individual", "individual": "individual",
        "自动生成": "generated", "规则生成": "generated", "generated": "generated",
    })
    if not schedule_mode:
        schedule_mode = "generated" if version < 2 else "individual"
    if schedule_mode not in {"current", "individual", "generated"}:
        raise ValueError("import_options.schedule_mode 必须是 current、individual 或 generated")

    program_scope = import_choice(payload.get("_program_scope"), {
        "主节目": "main", "主节目组": "main", "main": "main",
        "子节目": "subprogram", "subprogram": "subprogram",
    }) or "main"
    if program_scope not in {"main", "subprogram"}:
        raise ValueError("_program_scope 必须是 main 或 subprogram")

    target_mode = import_choice(raw_options.get("target_mode"), {
        "新建": "new", "new": "new", "覆盖": "overwrite", "覆盖已有": "overwrite", "overwrite": "overwrite",
    }) or "new"
    if target_mode not in {"new", "overwrite"}:
        raise ValueError("import_options.target_mode 必须是 new 或 overwrite")
    source_program_id = str(raw_program.get("id") or "").strip() if isinstance(raw_program, dict) else ""
    target_program_id = str(raw_options.get("target_program_id") or "").strip()
    target_parent_program_id = str(raw_options.get("target_parent_program_id") or "").strip()
    return {
        "schedule_mode": schedule_mode,
        "target_mode": target_mode,
        "target_program_id": target_program_id,
        "target_parent_program_id": target_parent_program_id,
        "program_scope": program_scope,
        "source_program_id": source_program_id,
    }


def program_json_metadata() -> dict[str, Any]:
    return {
        "_format": PROGRAM_JSON_FORMAT,
        "_version": PROGRAM_JSON_VERSION,
        "_description": "Nijidb 节目导入导出格式；一个 JSON 文件描述一个主节目、其子节目及单集资料。",
        "_field_notes": {
            "import_options.schedule_mode": "current：按每个 program 的 auto_generate 还原导出时的当前设置；individual：以 occurrences 为最终逐期数据，不自动生成；generated：按 periods 自动生成，occurrences 只作为已保存的覆盖和例外。",
            "import_options.target_mode": "new（默认）：新建节目；overwrite：覆盖 target_program_id 指定的已有节目。覆盖前必须在网页预览中再次确认。",
            "import_options.target_parent_program_id": "仅用于子节目 JSON；指定导入后所属的主节目 ID。",
            "_program_scope": "main（默认）：program 加 subprograms 组成一个主节目组；subprogram：program 仅描述一个子节目，并通过 parent_program 定位原主节目。",
            "program.id": "导出时保留的节目 ID，仅用于预览匹配覆盖目标或识别组合文件中的子节目；新建导入时会忽略。",
            "program": "主节目基本资料和排期时期；规范 JSON 至少提供一个 periods，按 start_date 分段。",
            "subprograms": "子节目数组；每项包含 program 和 occurrences，并在导入时自动挂到本文件的主节目下。没有子节目时为空数组。",
            "parent_program": "子节目 JSON 的原主节目定位信息；导入时可以在预览中改选实际所属主节目。",
            "program.delivery": "默认播出方式：live 或 recorded。",
            "program.episode_start": "首集编号支持 0 到 9999，默认是 1；第一个非 EX 单集从该编号开始，之后按规则递增。EX 始终不占期。",
            "program.hashtags": "节目级 hashtag 数组，用于站内搜索和联动匹配；填写不带 # 的短标签，最多 12 个。",
            "program.people": "节目固定参与成员、主持人或常驻嘉宾数组。推荐使用以下 14 个虹咲成员日文原名以启用成员筛选和彩色标记：大西亜玖璃、相良茉優、前田佳織里、久保田未夢、村上奈津実、鬼頭明里、楠木ともり、林鼓子、指出毬亜、田中ちえ美、小泉萌香、内田秀、法元明菜、矢野妃菜喜。其他主持人或嘉宾也可直接填写姓名，会被保存和显示，但不会被识别为虹咲成员。",
            "program.periods[].frequency": "weekly、monthly、individual 或 single。monthly 还需要通过 monthly_mode 区分有规律和无规律。",
            "program.periods[].monthly_mode": "仅 monthly 使用：week 表示按周次计算，day 表示按日计算，irregular 表示每月更新一期但日期未知。",
            "program.periods[].auto_generate": "是否按本时期的排期规则自动生成后续单集；individual 不生成后续单集，monthly/irregular 开启后按每月 1 日生成占位。仅新建且未提供单集的节目创建首期；读取、更新、切换开关和覆盖导入不补建首期。",
            "program.periods[].week_interval": "周更间隔；填写 2 表示隔周。",
            "program.periods[].week_index": "周次计算时的第几周，1–5 表示顺数，-1–-5 表示倒数；按日计算时填 0。",
            "program.periods[].day_index": "按日计算时的第几天；1–28 表示顺数，-1–-14 表示倒数；周次计算和无规律月更填 0。",
            "program.periods[].start_date": "时期开始日期必填；仅新建且未提供单集的节目使用它初始化首期，已有单集的日期以保存值为准。",
            "program.periods[].end_date": "时期结束日期可空；留空表示该时期或节目仍在连载，不要把最后一条单集日期误填为结束日期。显式标记 is_final=true 后，以该时期有效完结期中最新的实际播出日期自动更新。",
            "program.periods[].schedule_time": "时期默认播出时间，格式 HH:MM；monthly 时期可设置默认时间并在单集列表中逐期修改，individual 逐期设置也可作为新增单集的默认时间；所有 period 的日期和时间按 timezone 解释。",
            "program.periods[].timezone": "规范 JSON 统一使用 Asia/Tokyo（UTC+09:00）；period 的日期和时间必须与该时区一致。",
            "occurrences[].episode_number（系统推导）": "occurrences 没有显式期数字段；系统按非 EX 单集的原定日期升序、同日按原定时间升序计算运行序号。EX 不占期。",
            "occurrences[].original_date": "单集原定日期，必填；支持 YYYY-MM-DD。同一节目同一天允许多个单集，但播出时间必须不同；按匹配 period 的 timezone 解释。",
            "occurrences[].original_time": "单集原定时间，可选，格式 HH:MM；同一节目同一天的多个单集必须填写不同时间，留空时间不能与同日其他单集并列。按匹配 period 的 timezone 解释。",
            "occurrences[].title": "单集标题，可选；有值时会显示在日历和单集详情中。标题若包含【#N】，可将 N 与系统按日期、时间推导的期数进行提示性核对，但【#N】不是结构化期数字段。",
            "occurrences[].adjusted_date": "改期后的实际日期；status 为 rescheduled 时必填。",
            "occurrences[].adjusted_time": "改期后的时间；留空表示沿用原定时间。同一天的多个单集必须使用不同的有效播出时间，仍按匹配 period 的 timezone 解释。",
            "occurrences[].shift_following_days": "改期后后续隔周排期的偏移，只能填写 -7、0 或 7；只有 rescheduled 单集可以填写。individual 模式不会再次级联。",
            "occurrences[].generated": "导出标记；true 表示本期由 periods 自动生成，false 表示已有保存记录。generated 模式导入时，未补充内容的 generated=true 记录不会重复保存，仍由 periods 生成；补充内容后会保存为覆盖。",
            "occurrences[].materialized": "true 表示自动生成单集曾被保存为数据库记录；仅作来源说明。",
            "occurrences[].delivery": "本期播出方式：live、recorded 或空字符串表示跟随节目默认。实际直播场次和直播存档（VOD archive）都使用 live；recorded 表示预先录制或录播。",
            "occurrences[].special": "普通单集使用空字符串；番外、アフタートーク、特別版、公开录音、guest 加更等统一使用 EX。EX 不占系统期数。",
            "occurrences[].is_final": "true 表示本期为所属排期时期的完结期；时期结束自动取有效完结期中最新的实际播出日期（改期时取 adjusted_date）。未标记时不推断完结，也不补建单集。",
            "occurrences[].status": "scheduled、rescheduled、cancelled 或 deleted。deleted 会保留为不显示的删除记录。",
            "occurrences[].note": "补充来源或播出语义；直播回看建议写明“生配信アーカイブ”，以区别于预直播 live 单集。",
            "occurrences[].guests": "本期临时嘉宾数组，不会修改节目固定成员；虹咲成员使用规范日文原名。",
            "occurrences[].absent_members": "本期明确缺席的虹咲成员数组；仅记录节目固定成员本期缺席，不要把未被邀请的非固定成员填写在这里。",
            "occurrences[].images": "当期节目返图数组；每项使用 url（HTTP/HTTPS 图片直链）和可选 alt_text。上传到本地或 R2 的图片导出为可访问的 public URL。",
        },
        "_import_notes": [
            "期数不是 occurrences 的输入字段；EX 不占期。允许空号：不要为了补齐 #5/#7 之间的编号而伪造没有内容的单集或强行补连号，真实日期占位和后续单集按系统规则自然处理。标题中的【#N】只能作为核对提示。",
            "所有 JSON 日期和时间规范上均使用 Asia/Tokyo（UTC+09:00）；occurrences 不单独声明 timezone，使用其匹配 period 的 timezone。外部 API 若返回 UTC，必须先转换为东京时间再导入；跨午夜要进位日期，例如 UTC 15:30 是次日 00:30（Asia/Tokyo）。",
            "规范 JSON 至少提供一段 periods；第一段 periods[0].start_date 是节目第一期日期且不能为空，后续时期按 start_date 分段。end_date 可空表示连载中，不要填写最后一条单集日期。",
            "episode_start 支持非负自定义编号，适用于首集不是第 0 或第 1 期的节目；普通单集从该编号开始递增，EX 仍不占期。不要为了修改编号而修改日期或伪造单集。",
            "EX 统一用于番外、アフタートーク、特別版、公开录音和 guest 加更，不占期；普通期的 special 使用空字符串。直播场次和直播存档使用 delivery=live，并可在 note 写“生配信アーカイブ”；不要把直播回看误标为 recorded。",
            "一个 JSON 文件描述一个主节目及其子节目；不属于该主节目系列的内容（例如“ふわふわ曖昧dream”）应拆分为独立文件。",
            "program.people 用于节目级固定成员、主持人和常驻嘉宾；单期临时嘉宾使用 occurrences[].guests，固定虹咲成员本期缺席使用 occurrences[].absent_members。",
            "schedule_mode 缺省为 individual：导入的 occurrences 是准确的最终逐期数据，program.auto_generate 会被关闭，不会凭 periods 生成额外单集。",
            "需要手动指定导入行为时，可将 schedule_mode 设置为 individual 或 generated；current 由导出文件使用，按每个 program 的 auto_generate 还原当前设置。",
            "导出 JSON 会根据当前节目设置保留 auto_generate、periods（包括每个时期的 auto_generate）和当前生效的 occurrences；自动生成节目按系统现有约半年的生成窗口导出。",
            "仅新建且未提供单集的节目，为 individual、monthly/irregular、single 时期创建初始首期。已有节目的读取、更新、切换开关和覆盖导入均不补建首期；导入已整理的 occurrences 时以其为准。monthly/week 按周次计算，monthly/day 按日计算（顺数 1–28 日或倒数 1–14 日），monthly/irregular 开启后按每月 1 日生成后续占位；individual 不生成后续单集。",
            "target_mode 缺省为 new；覆盖导入必须指定 target_program_id，并在网页导入预览中明确选择覆盖目标。",
            "子节目 JSON 导入必须在预览中选择一个已有的主节目；new 会在该主节目下新建子节目，overwrite 会覆盖该主节目下同名或同 ID 的子节目。",
            "JSON 可以保留这些说明字段；导入器也兼容 // 和 /* */ 注释。",
        ],
    }


def program_json_template() -> dict[str, Any]:
    payload = program_json_metadata()
    payload["import_options"] = {
        "schedule_mode": "individual",
        "target_mode": "new",
        "target_program_id": "",
        "target_parent_program_id": "",
    }
    payload["program"] = {
        "title": "示例节目",
        "category": "personal",
        "format": "video",
        "platform": "network",
        "delivery": "recorded",
        "auto_generate": False,
        "episode_start": 1,
        "people": ["成员姓名"],
        "hashtags": ["示例tag"],
        "official_url": "https://example.com/program",
        "description": "节目简介。",
        "periods": [
            {
                "start_date": "2026-01-01",
                "end_date": "2026-06-30",
                "frequency": "weekly",
                "auto_generate": True,
                "week_interval": 2,
                "week_index": 0,
                "day_index": 0,
                "weekday": 2,
                "schedule_time": "20:00",
                "timezone": "Asia/Tokyo",
            },
            {
                "start_date": "2026-07-01",
                "end_date": "",
                "frequency": "monthly",
                "monthly_mode": "week",
                "auto_generate": True,
                "week_interval": 1,
                "week_index": 1,
                "day_index": 0,
                "weekday": 2,
                "schedule_time": "20:00",
                "timezone": "Asia/Tokyo",
            },
        ],
    }
    payload["occurrences"] = [
        {
            "original_date": "2026-01-07",
            "title": "普通单集示例标题",
            "original_time": "20:00",
            "delivery": "live",
            "status": "scheduled",
            "special": "",
            "generated": False,
            "materialized": False,
            "source_url": "https://example.com/episode-1",
            "mirror_url": "",
            "subtitle_url": "",
            "note": "普通单集示例。",
            "images": [],
            "guests": ["本期嘉宾"],
            "absent_members": [],
        },
        {
            "original_date": "2026-02-04",
            "title": "顺延单集示例标题",
            "original_time": "20:00",
            "delivery": "recorded",
            "status": "rescheduled",
            "adjusted_date": "2026-02-11",
            "adjusted_time": "20:00",
            "shift_following_days": 7,
            "special": "",
            "generated": False,
            "materialized": False,
            "source_url": "https://example.com/episode-2",
            "mirror_url": "",
            "subtitle_url": "",
            "note": "本期顺延一周，后续隔周排期同步顺延。",
            "guests": [],
            "absent_members": [],
        },
        {
            "original_date": "2026-02-18",
            "title": "取消单集示例标题",
            "original_time": "20:00",
            "delivery": "",
            "status": "cancelled",
            "special": "",
            "generated": False,
            "materialized": False,
            "source_url": "",
            "mirror_url": "",
            "subtitle_url": "",
            "note": "因故取消，保留记录。",
            "guests": [],
            "absent_members": [],
        },
        {
            "original_date": "2026-02-25",
            "title": "EX 特别单集示例标题",
            "original_time": "20:00",
            "delivery": "",
            "status": "deleted",
            "special": "EX",
            "generated": False,
            "materialized": False,
            "source_url": "https://example.com/episode-ex",
            "mirror_url": "",
            "subtitle_url": "",
            "note": "EX 特别单集示例。",
            "guests": [],
            "absent_members": [],
        },
    ]
    payload["subprograms"] = []
    return payload


def normalize_import_periods(values: dict[str, Any]) -> dict[str, Any]:
    source = dict(values)
    raw_frequency = str(source.get("frequency") or "").strip().lower()
    source["frequency"] = import_choice(source.get("frequency"), {
        "每周": "weekly", "周更": "weekly", "weekly": "weekly",
        "每月": "monthly", "月更": "monthly", "monthly": "monthly",
        "逐期设置": "individual", "individual": "individual",
        "单次": "single", "single": "single", "irregular": "monthly",
    })
    if isinstance(source.get("weekday"), str):
        source["weekday"] = import_choice(source["weekday"], {
            "周一": "0", "周二": "1", "周三": "2", "周四": "3",
            "周五": "4", "周六": "5", "周日": "6",
        })
    if source["frequency"] == "monthly":
        source["monthly_mode"] = import_choice(source.get("monthly_mode"), {
            "有规律": "week", "规律": "week", "固定": "week", "week": "week", "fixed": "week",
            "周次计算": "week", "周次": "week",
            "按日计算": "day", "按日": "day", "day": "day", "date": "day",
            "无规律": "irregular", "不规律": "irregular", "日期未知": "irregular", "irregular": "irregular",
        }) or ("irregular" if raw_frequency == "irregular" else "week")
        if source["monthly_mode"] == "irregular":
            source["week_index"] = 0
            source["day_index"] = 0
        elif source["monthly_mode"] == "day":
            source["week_index"] = 0
            source["weekday"] = 0
            if "day_index" not in source:
                raw_day_number = source.get("day_number")
                number = integer_value(
                    1 if raw_day_number in (None, "") else raw_day_number,
                    "第几天",
                    1,
                    28,
                )
                direction = str(source.get("day_direction") or "first").strip().lower()
                if direction in {"last", "倒数"}:
                    if number > 14:
                        raise ValueError("按日计算倒数最多支持 14 天")
                    source["day_index"] = -number
                else:
                    source["day_index"] = number
        else:
            source["day_index"] = 0
            if "week_index" not in source:
                number = integer_value(source.get("week_number") or 1, "第几周", 1, 5)
                source["week_index"] = -number if str(source.get("week_direction") or "first") in {"last", "倒数"} else number
    else:
        source["monthly_mode"] = "week"
        source["day_index"] = 0
    return source


def normalize_import_payload(
    payload: dict[str, Any],
    raw_program_override: dict[str, Any] | None = None,
    raw_occurrences_override: list[Any] | None = None,
    parent_id_override: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    if not isinstance(payload, dict):
        raise ValueError("JSON 根对象格式无效")
    options = import_payload_options(payload)
    raw_program = raw_program_override if raw_program_override is not None else (payload.get("program") if isinstance(payload.get("program"), dict) else payload)
    if not isinstance(raw_program, dict):
        raise ValueError("JSON 中缺少 program 对象")
    program_source = dict(raw_program)
    raw_occurrences = raw_occurrences_override if raw_occurrences_override is not None else payload.get("occurrences")
    if raw_occurrences is None:
        raw_occurrences = payload.get("episodes", program_source.pop("occurrences", []))
    if not isinstance(raw_occurrences, list):
        raise ValueError("occurrences 必须是数组")
    if len(raw_occurrences) > PROGRAM_IMPORT_MAX_OCCURRENCES:
        raise ValueError(f"单次导入最多支持 {PROGRAM_IMPORT_MAX_OCCURRENCES} 期单集")

    program_source.pop("id", None)
    schedule_mode = options["schedule_mode"]
    if schedule_mode == "current":
        schedule_mode = "generated" if boolean_value(program_source.get("auto_generate"), True) else "individual"
    program_source["auto_generate"] = schedule_mode == "generated"
    if parent_id_override is None or not parent_id_override:
        program_source["parent_id"] = ""
        program_source["subprogram_name"] = "主节目"
    else:
        program_source["parent_id"] = parent_id_override
    program_source["category"] = import_choice(program_source.get("category"), {
        "官方": "official", "官方节目": "official", "official": "official",
        "个人": "personal", "个人节目": "personal", "personal": "personal",
    })
    program_source["format"] = import_choice(program_source.get("format"), {
        "视频": "video", "有画面": "video", "video": "video",
        "广播": "radio", "无画面": "radio", "radio": "radio",
    })
    program_source["platform"] = import_choice(program_source.get("platform"), {
        "电视": "tv", "电视台": "tv", "tv": "tv",
        "网络": "network", "network": "network",
    })
    program_source["delivery"] = import_choice(program_source.get("delivery"), {
        "直播": "live", "live": "live", "录播": "recorded", "recorded": "recorded",
    })
    if "periods" in program_source:
        if not isinstance(program_source["periods"], list) or not all(isinstance(item, dict) for item in program_source["periods"]):
            raise ValueError("periods 必须是对象数组")
        program_source["periods"] = [normalize_import_periods(item) for item in program_source["periods"]]
    program_values = normalized_program(program_source)

    delivery_aliases = {"直播": "live", "live": "live", "录播": "recorded", "recorded": "recorded", "跟随默认": ""}
    status_aliases = {"正常": "scheduled", "正常播出": "scheduled", "scheduled": "scheduled", "取消": "cancelled", "因故取消": "cancelled", "cancelled": "cancelled", "改期": "rescheduled", "已改期": "rescheduled", "rescheduled": "rescheduled", "删除": "deleted", "已删除": "deleted", "deleted": "deleted"}
    special_aliases = {"普通": "", "普通单集": "", "": "", "ex": "EX", "EX": "EX", "EX单集": "EX", "EX 单集": "EX", "EX 特别节目": "EX", "特别节目": "EX"}
    weekday_periods = program_values["periods"]
    occurrences: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_slots: set[tuple[str, str]] = set()
    skipped_generated = 0
    for index, raw_occurrence in enumerate(raw_occurrences, start=1):
        if not isinstance(raw_occurrence, dict):
            raise ValueError(f"第 {index} 期单集格式无效")
        item = dict(raw_occurrence)
        original_date = import_date(item.get("original_date") or item.get("date"), f"第 {index} 期原定日期")
        if not original_date:
            raise ValueError(f"第 {index} 期原定日期不能为空")
        original_time = str(item.get("original_time") or item.get("time") or "").strip()
        slot = (original_date, original_time)
        if slot in seen_slots or (not original_time and any(date_value == original_date for date_value, _ in seen_slots)) or any(
            date_value == original_date and not time_value for date_value, time_value in seen_slots
        ):
            raise ValueError(f"第 {index} 期与其他单集重复使用播出日期和时间：{original_date} {original_time or '未设置时间'}")
        seen_slots.add(slot)
        generated_date = import_date(item.get("generated_date"), f"第 {index} 期生成日期")
        matching_period = next(
            (
                period for period in weekday_periods
                if date.fromisoformat(period["start_date"]) <= date.fromisoformat(original_date)
                and (not period.get("end_date") or date.fromisoformat(original_date) <= date.fromisoformat(period["end_date"]))
            ),
            None,
        )
        if (
            matching_period
            and schedule_mode != "individual"
            and matching_period["frequency"] == "monthly"
            and matching_period.get("monthly_mode") == "irregular"
            and not generated_date
        ):
            original = date.fromisoformat(original_date)
            generated_date = date(original.year, original.month, 1).isoformat()
        status = import_choice(item.get("status") or "scheduled", status_aliases)
        special_value = item.get("special") or item.get("type")
        if item.get("is_ex") is True:
            special_value = "EX"
        generated_marker = boolean_value(item.get("generated"), False)
        has_override_content = any((
            item.get("title"),
            item.get("delivery") not in (None, "", "跟随默认"),
            item.get("source_url"),
            item.get("mirror_url"),
            item.get("subtitle_url"),
            item.get("status") not in (None, "", "scheduled", "正常", "正常播出"),
            item.get("special"),
            item.get("type"),
            item.get("is_ex") is True,
            boolean_value(item.get("is_final"), False),
            item.get("adjusted_date"),
            item.get("adjusted_time"),
            item.get("shift_following_days") not in (None, "", 0),
            item.get("note"),
            item.get("guests"),
            item.get("absent_members"),
            item.get("images"),
        ))
        if schedule_mode == "generated" and generated_marker and not has_override_content:
            skipped_generated += 1
            continue
        occurrence_values = {
            "original_date": original_date,
            "title": str(item.get("title") or "").strip(),
            "generated_date": generated_date,
            "original_time": original_time,
            "delivery": import_choice(item.get("delivery"), delivery_aliases),
            "shift_following_days": item.get("shift_following_days", 0),
            "source_url": item.get("source_url", ""),
            "mirror_url": item.get("mirror_url", ""),
            "subtitle_url": item.get("subtitle_url", ""),
            "status": status,
            "special": import_choice(special_value, special_aliases),
            "is_final": item.get("is_final", False),
            "adjusted_date": import_date(item.get("adjusted_date"), f"第 {index} 期调整日期"),
            "adjusted_time": str(item.get("adjusted_time") or "").strip(),
            "note": item.get("note", ""),
            "guests": item.get("guests", []),
            "absent_members": item.get("absent_members", []),
            "images": item.get("images", []),
            "materialized": item.get("materialized", False),
        }
        occurrences.append(normalized_occurrence(occurrence_values))
    if skipped_generated:
        warnings.append(f"已跳过 {skipped_generated} 条未补充内容的自动生成单集，导入后仍由 periods 自动生成。")
    if schedule_mode == "individual":
        warnings.append("已按逐期准确模式导入：不会根据 periods 自动生成额外单集，也不会再次级联提前或顺延。")
    else:
        warnings.append("已按自动生成模式导入：periods 会生成排期，occurrences 中的记录作为覆盖或例外。")
    program_values = program_with_final_occurrence_dates(program_values, occurrences)
    return program_values, occurrences, warnings


def import_payload_entries(payload: dict[str, Any]) -> list[tuple[dict[str, Any], list[Any], bool]]:
    if not isinstance(payload, dict):
        raise ValueError("JSON 根对象格式无效")
    raw_program = payload.get("program") if isinstance(payload.get("program"), dict) else payload
    if not isinstance(raw_program, dict):
        raise ValueError("JSON 中缺少 program 对象")
    raw_occurrences = payload.get("occurrences")
    if raw_occurrences is None:
        raw_occurrences = payload.get("episodes", raw_program.get("occurrences", []))
    if import_payload_options(payload)["program_scope"] == "subprogram":
        if payload.get("subprograms"):
            raise ValueError("子节目 JSON 不能再包含 subprograms")
        return [(raw_program, raw_occurrences, True)]
    entries: list[tuple[dict[str, Any], list[Any], bool]] = [(raw_program, raw_occurrences, False)]
    raw_subprograms = payload.get("subprograms", [])
    if not isinstance(raw_subprograms, list):
        raise ValueError("subprograms 必须是对象数组")
    for index, raw_subprogram in enumerate(raw_subprograms, start=1):
        if not isinstance(raw_subprogram, dict):
            raise ValueError(f"第 {index} 个子节目格式无效")
        child_program = raw_subprogram.get("program") if isinstance(raw_subprogram.get("program"), dict) else raw_subprogram
        if not isinstance(child_program, dict):
            raise ValueError(f"第 {index} 个子节目缺少 program 对象")
        child_occurrences = raw_subprogram.get("occurrences")
        if child_occurrences is None:
            child_occurrences = child_program.get("episodes", child_program.get("occurrences", []))
        entries.append((child_program, child_occurrences, True))
    return entries


def normalize_import_bundle(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    entries = import_payload_entries(payload)
    raw_occurrence_count = sum(len(occurrences) for _, occurrences, _ in entries if isinstance(occurrences, list))
    if raw_occurrence_count > PROGRAM_IMPORT_MAX_OCCURRENCES:
        raise ValueError(f"单次导入最多支持 {PROGRAM_IMPORT_MAX_OCCURRENCES} 期单集")
    normalized_entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    for index, (raw_program, raw_occurrences, is_subprogram) in enumerate(entries):
        program, occurrences, entry_warnings = normalize_import_payload(
            payload,
            raw_program_override=raw_program,
            raw_occurrences_override=raw_occurrences,
            parent_id_override=PROGRAM_IMPORT_PARENT_MARKER if is_subprogram else "",
        )
        if is_subprogram:
            prefix = f"子节目「{program['subprogram_name']}」："
            warnings.extend(f"{prefix}{warning}" for warning in entry_warnings)
        else:
            warnings.extend(entry_warnings)
        normalized_entries.append({
            "program": program,
            "occurrences": occurrences,
            "is_subprogram": is_subprogram,
            "source_program_id": str(raw_program.get("id") or "").strip(),
        })
    return normalized_entries, warnings


def import_preview_entry(program: dict[str, Any], occurrences: list[dict[str, Any]]) -> dict[str, Any]:
    preview_program = {
        key: program[key]
        for key in ("title", "status", "category", "format", "platform", "delivery", "auto_generate", "episode_start", "hashtags", "official_url", "description", "periods")
    }
    preview_program["hashtags"] = program_hashtags(program.get("hashtags", []))
    if program.get("parent_id"):
        preview_program["subprogram_name"] = program.get("subprogram_name") or ""
    preview_occurrences = []
    episode_numbers = import_occurrence_episode_numbers(occurrences, program_episode_start(program))
    for index, occurrence in enumerate(occurrences):
        item = {
            key: occurrence.get(key, "")
            for key in ("original_date", "title", "generated_date", "original_time", "delivery", "status", "special", "is_final", "adjusted_date", "adjusted_time", "shift_following_days", "source_url", "mirror_url", "subtitle_url", "note")
        }
        item["images"] = [dict(image) for image in occurrence.get("images", []) if isinstance(image, dict)]
        item["episode"] = episode_numbers[index]
        item["guests"] = program_people(occurrence.get("guests", []))
        item["absent_members"] = program_people(occurrence.get("absent_members", []))
        preview_occurrences.append(item)
    return {
        "program": preview_program,
        "occurrences": preview_occurrences,
        "counts": {"periods": len(program["periods"]), "occurrences": len(occurrences)},
    }


def import_preview_payload(
    program: dict[str, Any],
    occurrences: list[dict[str, Any]],
    warnings: list[str],
    options: dict[str, str],
    matches: list[dict[str, Any]],
    subprogram_entries: list[dict[str, Any]] | None = None,
    scope: str = "main",
    parent_program: dict[str, Any] | None = None,
    parent_choices: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload = program_json_metadata()
    payload["_program_scope"] = scope
    payload["import_options"] = {
        "schedule_mode": options["schedule_mode"],
        "target_mode": "new",
        "target_program_id": "",
        "target_parent_program_id": options.get("target_parent_program_id", ""),
    }
    if scope == "subprogram" and parent_choices and not payload["import_options"]["target_parent_program_id"]:
        payload["import_options"]["target_parent_program_id"] = parent_choices[0]["id"]
    payload["source_program_id"] = options["source_program_id"]
    payload["matches"] = matches
    payload["parent_program"] = parent_program or {}
    payload["parent_choices"] = parent_choices or []
    root_preview = import_preview_entry(program, occurrences)
    root_preview["program"]["people"] = program_people(program.get("people", []))
    payload.update(root_preview)
    payload["subprograms"] = []
    for entry in subprogram_entries or []:
        child_preview = import_preview_entry(entry["program"], entry["occurrences"])
        child_preview["program"]["people"] = program_people(entry["program"].get("people", []))
        payload["subprograms"].append(child_preview)
    payload["warnings"] = warnings
    payload["counts"]["programs"] = 1 + len(payload["subprograms"])
    payload["counts"]["subprograms"] = len(payload["subprograms"])
    payload["counts"]["occurrences_total"] = sum(item["counts"]["occurrences"] for item in [root_preview, *payload["subprograms"]])
    return payload


def program_import_matches(source_program_id: str, title: str) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            """SELECT id, title, subprogram_name, parent_id
               FROM programs
               WHERE (? != '' AND id = ?) OR title = ?
               ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END, title COLLATE NOCASE, subprogram_name COLLATE NOCASE""",
            (source_program_id, source_program_id, title, source_program_id),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "subprogram_name": row["subprogram_name"] or "主节目",
            "display_name": f"{row['title']} · {row['subprogram_name']}" if row["parent_id"] else row["title"],
            "match": "id" if source_program_id and row["id"] == source_program_id else "title",
        }
        for row in rows
    ]


def main_program_import_choices(source_program_id: str, title: str) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            """SELECT id, title
               FROM programs
               WHERE parent_id = ''
               ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END,
                        CASE WHEN title = ? THEN 0 ELSE 1 END,
                        title COLLATE NOCASE""",
            (source_program_id, title),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "display_name": row["title"],
            "match": "id" if source_program_id and row["id"] == source_program_id else "title" if row["title"] == title else "available",
        }
        for row in rows
    ]


def validate_program_group(conn: sqlite3.Connection, values: dict[str, Any], current_id: str = "") -> dict[str, Any]:
    parent_id = values["parent_id"]
    if current_id:
        current = conn.execute("SELECT parent_id FROM programs WHERE id = ?", (current_id,)).fetchone()
        if current and (current["parent_id"] or "") != parent_id:
            raise ValueError("不能修改节目所属关系，请新建子节目")
    if not parent_id:
        values["subprogram_name"] = "主节目"
        return values
    if parent_id == current_id:
        raise ValueError("子节目不能挂在自己下面")
    parent = conn.execute("SELECT id, title, parent_id FROM programs WHERE id = ?", (parent_id,)).fetchone()
    if not parent:
        raise ValueError("所属主节目不存在")
    if parent["parent_id"]:
        raise ValueError("子节目只能挂在主节目下")
    values["title"] = parent["title"]
    sibling = conn.execute(
        "SELECT id FROM programs WHERE parent_id = ? AND subprogram_name = ? AND id != ?",
        (parent_id, values["subprogram_name"], current_id),
    ).fetchone()
    if sibling:
        raise ValueError("同一个主节目下不能重复使用子节目名称")
    return values


def prepare_import_bundle(
    conn: sqlite3.Connection,
    entries: list[dict[str, Any]],
    options: dict[str, str],
) -> list[dict[str, Any]]:
    overwrite = options["target_mode"] == "overwrite"
    if entries[0]["is_subprogram"]:
        parent_id = options["target_parent_program_id"]
        parent = conn.execute("SELECT id, title, parent_id FROM programs WHERE id = ?", (parent_id,)).fetchone() if parent_id else None
        if not parent:
            raise ValueError("子节目导入需要选择一个存在的主节目")
        if parent["parent_id"]:
            raise ValueError("子节目只能挂在主节目下")
        entry = entries[0]
        child_values = {
            **entry["program"],
            "parent_id": parent["id"],
            "title": parent["title"],
        }
        existing_children = conn.execute(
            "SELECT id, subprogram_name, created_at FROM programs WHERE parent_id = ?",
            (parent["id"],),
        ).fetchall()
        target_child = next(
            (row for row in existing_children if row["id"] == entry["source_program_id"]),
            None,
        )
        if not target_child:
            target_child = next((row for row in existing_children if row["subprogram_name"] == child_values["subprogram_name"]), None)
        if overwrite and not target_child:
            raise ValueError("覆盖导入没有找到该主节目下对应的子节目")
        target_child_id = target_child["id"] if target_child else f"program-{secrets.token_hex(6)}"
        if target_child:
            child_values = validate_program_group(conn, {**child_values, "id": target_child_id}, target_child_id)
        else:
            child_values = validate_program_group(conn, {**child_values, "id": target_child_id})
        return [{
            "program": child_values,
            "occurrences": entry["occurrences"],
            "overwrite": bool(target_child),
            "created_at": target_child["created_at"] if target_child else "",
            "is_subprogram": True,
        }]

    root_target_id = options["target_program_id"] if overwrite else f"program-{secrets.token_hex(6)}"
    existing_root = conn.execute("SELECT id, created_at FROM programs WHERE id = ?", (root_target_id,)).fetchone() if overwrite else None
    if overwrite and not existing_root:
        raise ValueError("覆盖导入需要选择一个存在的目标节目")

    root_values = {**entries[0]["program"], "parent_id": "", "id": root_target_id}
    root_values = validate_program_group(conn, root_values, root_target_id if overwrite else "")
    prepared = [{
        "program": root_values,
        "occurrences": entries[0]["occurrences"],
        "overwrite": overwrite,
        "created_at": existing_root["created_at"] if existing_root else "",
        "is_subprogram": False,
    }]

    existing_children = conn.execute(
        "SELECT id, subprogram_name, created_at FROM programs WHERE parent_id = ?",
        (root_target_id,),
    ).fetchall() if overwrite else []
    used_names: set[str] = set()
    for entry in entries[1:]:
        child_values = {**entry["program"], "parent_id": root_target_id, "title": root_values["title"]}
        child_name = child_values["subprogram_name"]
        if child_name in used_names:
            raise ValueError(f"组合导入包含重复的子节目名称：{child_name}")
        used_names.add(child_name)
        target_child = next(
            (row for row in existing_children if row["id"] == entry["source_program_id"]),
            None,
        )
        if not target_child:
            target_child = next((row for row in existing_children if row["subprogram_name"] == child_name), None)
        target_child_id = target_child["id"] if target_child else f"program-{secrets.token_hex(6)}"
        if target_child:
            child_values = validate_program_group(conn, {**child_values, "id": target_child_id}, target_child_id)
        else:
            child_values["id"] = target_child_id
        prepared.append({
            "program": child_values,
            "occurrences": entry["occurrences"],
            "overwrite": bool(target_child),
            "created_at": target_child["created_at"] if target_child else "",
            "is_subprogram": True,
        })
    return prepared


def seed_program_periods(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT * FROM programs").fetchall()
    now = datetime.now(timezone.utc).isoformat()
    for row in rows:
        if not row["start_date"]:
            continue
        if conn.execute("SELECT 1 FROM program_periods WHERE program_id = ? LIMIT 1", (row["id"],)).fetchone():
            continue
        period = legacy_period(dict(row))
        if period["frequency"] not in PROGRAM_FREQUENCIES:
            period["frequency"] = "weekly"
        conn.execute("""INSERT INTO program_periods (
            program_id, start_date, end_date, frequency, monthly_mode, auto_generate, week_interval, week_index, day_index, weekday, schedule_time, timezone, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
            row["id"], period["start_date"], period["end_date"], period["frequency"], period["monthly_mode"], period["auto_generate"],
            period["week_interval"], period["week_index"], period["day_index"], period["weekday"], period["schedule_time"], period["timezone"],
            row["created_at"] or now, row["updated_at"] or now,
        ))


def normalized_occurrence(values: dict[str, Any]) -> dict[str, Any]:
    original_date = str(values.get("original_date") or "").strip()
    if not original_date:
        raise ValueError("原定日期不能为空")
    generated_date = str(values.get("generated_date") or "").strip()
    adjusted_date = str(values.get("adjusted_date") or "").strip()
    for label, value in (("原定日期", original_date), ("生成日期", generated_date), ("调整日期", str(values.get("adjusted_date") or "").strip())):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(f"{label}格式无效") from exc
    status = str(values.get("status") or "scheduled").strip()
    if status not in OCCURRENCE_STATUSES:
        raise ValueError("排期状态无效")
    special = str(values.get("special") or "").strip().upper()
    if special not in {"", "EX"}:
        raise ValueError("特殊节目类型无效")
    if status == "scheduled" and adjusted_date:
        status = "rescheduled"
    if status == "rescheduled" and not adjusted_date:
        raise ValueError("已改期单集需要填写调整日期")
    delivery = str(values.get("delivery") or "").strip()
    if delivery and delivery not in PROGRAM_DELIVERIES:
        raise ValueError("单集播出方式无效")
    shift_following_days = integer_value(values.get("shift_following_days"), "后续排期偏移天数", -7, 7)
    if shift_following_days not in {-7, 0, 7}:
        raise ValueError("后续排期偏移只能为 -7、0 或 7 天")
    if shift_following_days and status != "rescheduled":
        raise ValueError("只有已改期单集可以顺延后续排期")
    original_time = str(values.get("original_time") or "").strip()
    adjusted_time = str(values.get("adjusted_time") or "").strip()
    for label, value in (("原定时间", original_time), ("调整时间", adjusted_time)):
        if value and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
            raise ValueError(f"{label}格式应为 HH:MM")
    return {
        "original_date": original_date,
        "title": str(values.get("title") or "").strip(),
        "generated_date": generated_date,
        "original_time": original_time,
        "delivery": delivery,
        "shift_following_days": shift_following_days,
        "source_url": normalized_program_link(values.get("source_url"), "源地址"),
        "mirror_url": normalized_program_link(values.get("mirror_url"), "搬运地址", True),
        "subtitle_url": normalized_program_link(values.get("subtitle_url"), "字幕地址", True),
        "status": status,
        "special": special,
        "is_final": boolean_value(values.get("is_final"), False),
        "adjusted_date": adjusted_date if status == "rescheduled" else "",
        "adjusted_time": adjusted_time if status == "rescheduled" else "",
        "note": str(values.get("note") or "").strip(),
        "guests": normalized_people(values.get("guests")),
        "absent_members": normalized_people(values.get("absent_members")),
        "images": normalized_occurrence_images(values.get("images")),
        "materialized": boolean_value(values.get("materialized"), False),
    }


def insert_occurrence_row(conn: sqlite3.Connection, values: dict[str, Any]) -> sqlite3.Cursor:
    values = {"materialized": 0, "is_final": False, **values}
    return conn.execute("""INSERT INTO program_occurrences (
        program_id, original_date, title, generated_date, original_time, delivery, shift_following_days, source_url, mirror_url, subtitle_url, status,
        adjusted_date, adjusted_time, note, guests, absent_members, special, is_final, materialized, created_at, updated_at
    ) VALUES (
        :program_id, :original_date, :title, :generated_date, :original_time, :delivery, :shift_following_days, :source_url, :mirror_url, :subtitle_url, :status,
        :adjusted_date, :adjusted_time, :note, :guests, :absent_members, :special, :is_final, :materialized, :created_at, :updated_at
    )""", values)


def insert_occurrence_images(
    conn: sqlite3.Connection,
    occurrence_id: int,
    images: list[dict[str, str]] | None,
    created_at: str,
) -> None:
    for position, image in enumerate(images or []):
        url = str(image.get("url") or "").strip()
        if not valid_external_url(url):
            continue
        conn.execute(
            """INSERT OR IGNORE INTO program_occurrence_images
               (occurrence_id, position, kind, local_path, public_url, source_url, alt_text, bytes, sha256, created_at)
               VALUES (?, ?, 'external', '', ?, ?, ?, 0, '', ?)""",
            (occurrence_id, position, url, url, str(image.get("alt_text") or "").strip()[:500], created_at),
        )


def calendar_date(value: str, fallback: date) -> date:
    try:
        return date.fromisoformat(value.split("T", 1)[0]) if value else fallback
    except ValueError as exc:
        raise HTTPException(400, "日历日期格式无效") from exc


def monthly_weekday(year: int, month: int, week_index: int, weekday: int) -> date | None:
    last_day = calendar.monthrange(year, month)[1]
    if week_index > 0:
        first = date(year, month, 1)
        day = 1 + (weekday - first.weekday()) % 7 + (week_index - 1) * 7
        return date(year, month, day) if day <= last_day else None
    last = date(year, month, last_day)
    day = last_day - (last.weekday() - weekday) % 7 + (week_index + 1) * 7
    return date(year, month, day) if day >= 1 else None


def monthly_day(year: int, month: int, day_index: int) -> date | None:
    last_day = calendar.monthrange(year, month)[1]
    day = day_index if day_index > 0 else last_day + day_index + 1
    return date(year, month, day) if 1 <= day <= last_day else None


def period_has_flexible_dates(period: dict[str, Any]) -> bool:
    return period.get("frequency") == "individual" or (
        period.get("frequency") == "monthly" and str(period.get("monthly_mode") or "week") == "irregular"
    )


def period_recurring_dates(period: dict[str, Any], range_end: date) -> list[date]:
    if not period.get("start_date"):
        return []
    period_start = date.fromisoformat(period["start_date"])
    if period["frequency"] == "single":
        # A single episode is seeded only on the new-program creation path;
        # reads must not invent it for an existing program.
        return []
    if period["frequency"] == "weekly":
        current = period_start + timedelta(days=(period["weekday"] - period_start.weekday()) % 7)
        step = timedelta(days=7 * period["week_interval"])
        dates: list[date] = []
        while current <= range_end:
            dates.append(current)
            current += step
        return dates
    if period["frequency"] == "individual":
        return []
    monthly_mode = str(period.get("monthly_mode") or "week").strip()
    if period["frequency"] != "monthly":
        return []
    if monthly_mode == "irregular":
        # Initial episodes are stored only at creation, never synthesized on
        # reads. Keep the existing first-of-month recurrence for later episodes.
        current = date(period_start.year, period_start.month, 1)
        if current < period_start:
            current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
        dates = []
        while current <= range_end:
            dates.append(current)
            current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
        return dates
    if monthly_mode == "week" and not period.get("week_index"):
        return []
    if monthly_mode == "day" and not period.get("day_index"):
        return []
    dates = []
    current = date(period_start.year, period_start.month, 1)
    while current <= range_end:
        if monthly_mode == "day":
            occurrence = monthly_day(current.year, current.month, period["day_index"])
        else:
            occurrence = monthly_weekday(current.year, current.month, period["week_index"], period["weekday"])
        if occurrence and period_start <= occurrence <= range_end:
            dates.append(occurrence)
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
    return dates


def occurrence_record(
    program: dict[str, Any],
    original: date,
    override: dict[str, Any] | None = None,
    schedule_time: str = "",
    timezone: str = "Asia/Tokyo",
    frequency: str = "",
    manual: bool = False,
    schedule_shift_days: int = 0,
    monthly_mode: str = "week",
    include_details: bool = True,
) -> dict[str, Any]:
    has_override = bool(override)
    override = override or {}
    individual = frequency == "individual" or (frequency == "monthly" and monthly_mode == "irregular")
    generated_date = str(override.get("generated_date") or "").strip() if individual else ""
    base_original_date = original.isoformat()
    effective_original_date = str(override.get("original_date") or base_original_date).strip() if has_override else base_original_date
    default_time = schedule_time or program.get("schedule_time", "")
    effective_original_time = str(override.get("original_time") or default_time) if has_override else default_time
    delivery_override = str(override.get("delivery") or "").strip() if has_override else ""
    if delivery_override not in PROGRAM_DELIVERIES:
        delivery_override = ""
    delivery = delivery_override or str(program.get("delivery") or "recorded")
    shift_following_days = occurrence_shift_days(override.get("shift_following_days")) if has_override else 0
    explicit_adjusted_date = str(override.get("adjusted_date") or "").strip()
    event_date = explicit_adjusted_date or effective_original_date
    shifted_by_reschedule = False
    if not explicit_adjusted_date and schedule_shift_days:
        event_date = (date.fromisoformat(event_date) + timedelta(days=schedule_shift_days)).isoformat()
        shifted_by_reschedule = True
    event_time = override.get("adjusted_time") or effective_original_time
    status = override.get("status", "scheduled")
    if status == "scheduled" and override.get("adjusted_date"):
        status = "rescheduled"
    special = str(override.get("special") or "").strip().upper()
    record = {
        "id": override.get("id"),
        "generated": not has_override and not manual,
        "individual": individual,
        "original_date": effective_original_date,
        "title": str(override.get("title") or "").strip() if has_override else "",
        "generated_date": generated_date or (base_original_date if individual else ""),
        "original_time": effective_original_time,
        "delivery": delivery,
        "delivery_override": delivery_override,
        "shift_following_days": shift_following_days,
        "schedule_shift_days": schedule_shift_days,
        "shifted_by_reschedule": shifted_by_reschedule,
        "source_url": safe_program_link(override.get("source_url")) if include_details else "",
        "mirror_url": safe_program_link(override.get("mirror_url"), True) if include_details else "",
        "subtitle_url": safe_program_link(override.get("subtitle_url"), True) if include_details else "",
        "date": date.fromisoformat(event_date),
        "time": event_time,
        "timezone": timezone or program.get("timezone", "Asia/Tokyo"),
        "status": status,
        "special": special,
        "is_final": boolean_value(override.get("is_final"), False),
        "adjusted_date": override.get("adjusted_date", ""),
        "adjusted_time": override.get("adjusted_time", ""),
        "note": override.get("note", "") if include_details else "",
        "guests": program_people(override.get("guests", [])) if include_details else [],
        "absent_members": program_people(override.get("absent_members", [])) if include_details else [],
        "images": [item for item in override.get("images", []) if isinstance(item, dict)] if include_details else [],
        "materialized": boolean_value(override.get("materialized"), False),
        "manual": manual,
    }
    record["aired"] = record["status"] not in {"cancelled", "deleted"} and occurrence_has_passed(record)
    return record


def occurrence_period_index(periods: list[dict[str, Any]], occurrence: dict[str, Any]) -> int | None:
    # Associate saved episodes by their stable anchor and period starts, not the
    # current end. A final episode may move beyond a previously stored end date.
    anchor = str(occurrence.get("generated_date") or occurrence.get("original_date") or "")
    candidates = [
        index for index, period in enumerate(periods) if period.get("start_date") and period["start_date"] <= anchor
    ]
    return max(candidates, key=lambda index: periods[index]["start_date"]) if candidates else None


def active_final_occurrences(occurrences: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        occurrence
        for occurrence in occurrences
        if boolean_value(occurrence.get("is_final"), False) and occurrence.get("status") not in {"cancelled", "deleted"}
    ]


def program_with_final_occurrence_dates(program: dict[str, Any], occurrences: list[dict[str, Any]]) -> dict[str, Any]:
    finals = active_final_occurrences(occurrences)
    if not finals:
        # No inferred final episodes; explicit/manual period ends stay untouched.
        return program
    periods = [dict(period) for period in program.get("periods", [])]
    if not periods:
        raise ValueError("完结期需要所属排期时期")
    for occurrence in finals:
        if occurrence_period_index(periods, occurrence) is None:
            raise ValueError("完结期不能早于时期开始日期")
    final_program = {**program, "periods": periods, "occurrences": occurrences}
    range_start, range_end = occurrence_validation_range(final_program)
    records = program_occurrence_records(final_program, range_start, range_end)
    final_records = active_final_occurrences(records)
    for index, period in enumerate(periods):
        matching = [record for record in final_records if occurrence_period_index(periods, record) == index]
        if not matching:
            continue
        end = max(record["date"] for record in matching).isoformat()
        next_start = min(
            (item["start_date"] for item in periods if item["start_date"] > period["start_date"]), default=""
        )
        if end < period["start_date"]:
            raise ValueError("完结日期不能早于所属时期开始日期")
        if next_start and end >= next_start:
            raise ValueError("完结日期不能进入下一个排期时期，请先调整时期划分")
        period["end_date"] = end
    final_program["end_date"] = (
        "" if all(period["frequency"] == "single" for period in periods) else periods[-1]["end_date"]
    )
    final_program["status"] = inferred_program_status(final_program)
    return final_program


def sync_final_occurrence_dates(conn: sqlite3.Connection, program_id: str, updated_at: str) -> None:
    row = conn.execute("SELECT * FROM programs WHERE id = ?", (program_id,)).fetchone()
    if not row:
        return
    periods = [
        period_payload(item)
        for item in conn.execute(
            "SELECT * FROM program_periods WHERE program_id = ? ORDER BY start_date, id", (program_id,)
        )
    ]
    occurrences = [
        occurrence_payload(item)
        for item in conn.execute(
            "SELECT * FROM program_occurrences WHERE program_id = ? ORDER BY original_date, original_time, id",
            (program_id,),
        )
    ]
    if not active_final_occurrences(occurrences):
        return
    program = program_with_final_occurrence_dates(dict(row) | {"periods": periods}, occurrences)
    for previous, period in zip(periods, program["periods"]):
        if previous["end_date"] != period["end_date"]:
            conn.execute(
                "UPDATE program_periods SET end_date = ?, updated_at = ? WHERE id = ? AND program_id = ?",
                (period["end_date"], updated_at, period["id"], program_id),
            )
    if row["end_date"] != program["end_date"] or row["status"] != program["status"]:
        conn.execute(
            "UPDATE programs SET end_date = ?, status = ?, updated_at = ? WHERE id = ?",
            (program["end_date"], program["status"], updated_at, program_id),
        )


def stored_occurrence_record(
    program: dict[str, Any], row: dict[str, Any], periods: list[dict[str, Any]], *, include_details: bool = True
) -> dict[str, Any]:
    stored_anchor = str(row.get("generated_date") or "").strip()
    generated_date = stored_anchor or row["original_date"]
    anchor = date.fromisoformat(generated_date)
    final_index = occurrence_period_index(periods, row) if boolean_value(row.get("is_final"), False) else None
    period = (
        periods[final_index]
        if final_index is not None
        else next(
            (
                item
                for item in periods
                if date.fromisoformat(item["start_date"]) <= anchor
                and (not item.get("end_date") or anchor <= date.fromisoformat(item["end_date"]))
            ),
            periods[0] if periods else {},
        )
    )
    return occurrence_record(
        program,
        date.fromisoformat(row["original_date"]),
        row,
        period.get("schedule_time", ""),
        period.get("timezone", "Asia/Tokyo"),
        period.get("frequency", "weekly"),
        manual=not stored_anchor and not boolean_value(row.get("materialized"), False),
        monthly_mode=period.get("monthly_mode", "week"),
        include_details=include_details,
    )


def project_program_records(
    program: dict[str, Any], records: list[dict[str, Any]], range_end: date
) -> list[dict[str, Any]]:
    """Preserve how saved future anchors are exposed by a shorter generation window.

    A saved override consumed in the shared horizon can instead be an unconsumed
    stored row in the original short-window algorithm. Rebuild only those rows
    with its original fallback semantics (not a later inherited weekly shift).
    """
    end = range_end.isoformat()
    rows_by_id = None
    periods = program.get("periods") or ([legacy_period(program)] if program.get("start_date") else [])
    projected = []
    for record in records:
        slot = record.get("_generation_slot")
        if slot is not None and slot > end:
            if not record["id"]:
                continue
            if rows_by_id is None:
                rows_by_id = {row.get("id"): row for row in program.get("occurrences", [])}
            row = rows_by_id.get(record["id"])
            if row is not None:
                projected.append(stored_occurrence_record(program, row, periods, include_details=False))
                continue
        elif record["generated"] and record["original_date"] > end:
            continue
        projected.append(record)
    return projected


def program_occurrence_records(
    program: dict[str, Any], range_start: date, range_end: date, *, include_details: bool = True
) -> list[dict[str, Any]]:
    program_start = date.fromisoformat(program["start_date"]) if program.get("start_date") else range_start
    program_end = date.fromisoformat(program["end_date"]) if program.get("end_date") else None
    forecast_end = datetime.now(occurrence_timezone(program.get("timezone"))).date() + timedelta(days=PROGRAM_FORECAST_DAYS)
    generation_end = min(range_end, program_end) if program_end else min(range_end, forecast_end)
    override_rows = program.get("occurrences", [])
    overrides = {
        (str(row.get("generated_date") or row["original_date"]), str(row.get("original_time") or "").strip()): row
        for row in override_rows
    }
    # Flexible schedules use generated_date as the stable anchor. Manual initial
    # anchors have no generated_date, so fall back to their original date too; this
    # keeps an edited initial time attached to the required start-date episode.
    flexible_overrides_by_anchor: dict[str, list[dict[str, Any]]] = {}
    for row in override_rows:
        generated_date = str(row.get("generated_date") or "").strip()
        anchor = generated_date or str(row.get("original_date") or "").strip()
        if anchor:
            flexible_overrides_by_anchor.setdefault(anchor, []).append(row)
    periods = program.get("periods") or ([legacy_period(program)] if program.get("start_date") else [])
    records: list[dict[str, Any]] = []
    base_date_keys: set[tuple[str, str]] = set()
    consumed_override_ids: set[int] = set()
    program_auto_generate = boolean_value(program.get("auto_generate"), True)
    finals = active_final_occurrences(override_rows)
    for period_index, period in enumerate(periods):
        period_auto_generate = boolean_value(period.get("auto_generate"), True)
        frequency = str(period.get("frequency") or "weekly").strip()
        period_start = date.fromisoformat(period["start_date"])
        period_end = date.fromisoformat(period["end_date"]) if period.get("end_date") else program_end
        period_generation_end = min(generation_end, period_end) if period_end else generation_end
        final_anchors = [
            date.fromisoformat(str(row.get("generated_date") or row["original_date"]))
            for row in finals if occurrence_period_index(periods, row) == period_index
        ]
        if final_anchors:
            # The final's effective date controls the displayed end, but its
            # anchor stops recurring generation. A delayed final must not invent
            # additional weekly/monthly episodes between those two dates.
            period_generation_end = min(range_end, max(final_anchors))
        future_generation_disabled = frequency == "individual" or not program_auto_generate or (
            not period_auto_generate and frequency != "single"
        )
        if period_generation_end < period_start or future_generation_disabled:
            # Manual schedules and disabled generation expose stored rows only.
            # Reading an existing program must never create an initial episode.
            continue
        base_dates = period_recurring_dates(period, period_generation_end)
        schedule_time = str(period.get("schedule_time") or "").strip()
        base_date_keys.update((item.isoformat(), schedule_time) for item in base_dates)
        schedule_shift_days = 0
        can_shift_following = period.get("frequency") == "weekly" and int(period.get("week_interval") or 1) == 2
        for original in base_dates:
            override = None
            if period_has_flexible_dates(period):
                anchored_overrides = flexible_overrides_by_anchor.get(original.isoformat(), [])
                if anchored_overrides:
                    active_overrides = [row for row in anchored_overrides if row.get("status") != "deleted"]
                    exact_overrides = [
                        row for row in active_overrides
                        if str(row.get("original_time") or "").strip() == schedule_time
                    ]
                    if exact_overrides:
                        override = exact_overrides[-1]
                    elif len(active_overrides) == 1:
                        override = active_overrides[0]
                    elif len(anchored_overrides) == 1:
                        override = anchored_overrides[0]
            if override is None:
                override = overrides.get((original.isoformat(), schedule_time)) or overrides.get((original.isoformat(), ""))
            if override is not None:
                consumed_override_ids.add(id(override))
            record = occurrence_record(
                program,
                original,
                override,
                schedule_time,
                period.get("timezone", "Asia/Tokyo"),
                period.get("frequency", "weekly"),
                schedule_shift_days=schedule_shift_days,
                monthly_mode=period.get("monthly_mode", "week"),
                include_details=include_details,
            )
            if not include_details:
                record["_generation_slot"] = original.isoformat()
            records.append(record)
            if can_shift_following and record["status"] == "rescheduled":
                schedule_shift_days += record.get("shift_following_days", 0)
    for row in override_rows:
        stored_generated_date = str(row.get("generated_date") or "").strip()
        generated_date = stored_generated_date or row["original_date"]
        row_time = str(row.get("original_time") or "").strip()
        if id(row) in consumed_override_ids or (generated_date, row_time) in base_date_keys or (not row_time and any(
            date_value == generated_date for date_value, _ in base_date_keys
        )):
            continue
        records.append(stored_occurrence_record(program, row, periods, include_details=include_details))
    return records


def effective_program_occurrences(
    program: dict[str, Any], range_start: date, range_end: date,
    records: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if records is None:
        records = program_occurrence_records(program, range_start, range_end)
    else:
        records = project_program_records(program, records, range_end)
    return sorted(
        [
            record for record in records
            if record["status"] not in {"cancelled", "deleted"}
            and range_start <= record["date"] <= range_end
        ],
        key=lambda record: (record["date"], record["time"], record["original_date"]),
    )


def occurrence_effective_slot(values: dict[str, Any]) -> tuple[str, str]:
    if isinstance(values.get("date"), date):
        return values["date"].isoformat(), str(values.get("time") or "").strip()
    return (
        str(values.get("adjusted_date") or values.get("original_date") or "").strip(),
        str(values.get("adjusted_time") or values.get("original_time") or "").strip(),
    )


def occurrence_anchor_slot(values: dict[str, Any]) -> tuple[str, str]:
    return (
        str(values.get("original_date") or "").strip(),
        str(values.get("original_time") or "").strip(),
    )


def validate_occurrence_anchors(occurrences: list[dict[str, Any]]) -> None:
    seen_slots: set[tuple[str, str]] = set()
    for occurrence in occurrences:
        date_value, time_value = occurrence_anchor_slot(occurrence)
        slot = (date_value, time_value)
        if slot in seen_slots:
            raise ValueError(f"同一节目同一天的单集必须使用不同的播出时间：{date_value} {time_value or '未设置时间'}")
        seen_slots.add(slot)


def occurrence_slots_conflict(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if left.get("status") in {"cancelled", "deleted"} or right.get("status") in {"cancelled", "deleted"}:
        return False
    left_date, left_time = occurrence_effective_slot(left)
    right_date, right_time = occurrence_effective_slot(right)
    if not left_date or left_date != right_date:
        return False
    return not left_time or not right_time or left_time == right_time


def validate_occurrence_slots(
    occurrences: list[dict[str, Any]],
    candidate: dict[str, Any] | None = None,
    exclude_id: int | None = None,
) -> None:
    items = [
        occurrence
        for occurrence in occurrences
        if exclude_id is None or str(occurrence.get("id") or "") != str(exclude_id)
    ]
    if candidate is not None:
        items.append(candidate)
    for index, occurrence in enumerate(items):
        for previous in items[:index]:
            if occurrence_slots_conflict(previous, occurrence):
                date_value, time_value = occurrence_effective_slot(occurrence)
                raise ValueError(f"同一节目同一天的单集必须使用不同的播出时间：{date_value} {time_value or '未设置时间'}")


def occurrence_validation_range(
    program: dict[str, Any],
    candidate: dict[str, Any] | None = None,
) -> tuple[date, date]:
    values = [program, *(program.get("periods") or []), *(program.get("occurrences") or [])]
    if candidate is not None:
        values.append(candidate)
    dates = []
    for value in values:
        for key in ("start_date", "end_date", "original_date", "adjusted_date", "generated_date"):
            date_value = str(value.get(key) or "").strip()
            if date_value:
                dates.append(date.fromisoformat(date_value))
    if not dates:
        today = datetime.now(JAPAN_TZ).date()
        return today, today
    return min(dates), max(dates)


def validate_program_occurrence_slots(
    program: dict[str, Any],
    candidate: dict[str, Any] | None = None,
    exclude_id: int | None = None,
) -> None:
    occurrences = [
        dict(item)
        for item in program.get("occurrences") or []
        if exclude_id is None or str(item.get("id") or "") != str(exclude_id)
    ]
    if candidate is not None:
        occurrences.append(candidate)
    validate_occurrence_anchors(occurrences)
    validation_program = program_with_final_occurrence_dates(program, occurrences)
    validation_program = {**validation_program, "occurrences": occurrences}
    range_start, range_end = occurrence_validation_range(validation_program)
    records = program_occurrence_records(validation_program, range_start, range_end)
    validate_occurrence_slots(records)


def occurrence_episode_numbers(records: list[dict[str, Any]], episode_start: int = 1) -> list[int]:
    episode = episode_start
    numbers = []
    for record in records:
        if record["status"] in {"cancelled", "deleted"}:
            numbers.append(episode)
            continue
        numbers.append(episode)
        if record.get("special") != "EX":
            episode += 1
    return numbers


def import_occurrence_episode_numbers(records: list[dict[str, Any]], episode_start: int = 1) -> list[int]:
    ordered = sorted(
        enumerate(records),
        key=lambda item: (item[1]["original_date"], item[1].get("original_time", ""), item[0]),
    )
    ordered_numbers = occurrence_episode_numbers([record for _, record in ordered], episode_start)
    numbers = [0] * len(records)
    for (index, _), number in zip(ordered, ordered_numbers):
        numbers[index] = number
    return numbers


def program_episode_start(program: dict[str, Any]) -> int:
    return stored_episode_start(program.get("episode_start", 1))


def program_statistic_records(program: dict[str, Any], range_end: date | None = None) -> list[dict[str, Any]]:
    if not program.get("start_date"):
        return []
    today = datetime.now(occurrence_timezone(program.get("timezone"))).date()
    limit = (
        date.fromisoformat(program["end_date"])
        if program.get("status") == "completed" and program.get("end_date")
        else today
    )
    horizon = max(limit, range_end) if range_end is not None else limit
    return program_occurrence_records(
        program, date.fromisoformat(program["start_date"]), horizon, include_details=False
    )


def program_update_status(program: dict[str, Any], records: list[dict[str, Any]] | None = None) -> str:
    if program.get("status") == "completed" or not program.get("start_date"):
        return "completed" if program.get("status") == "completed" else "not_updated"
    today = datetime.now(occurrence_timezone(program.get("timezone"))).date()
    start = date.fromisoformat(program["start_date"])
    if today < start:
        return "not_updated"
    occurrences = effective_program_occurrences(program, start, today, records)
    if not occurrences:
        return "not_updated"
    latest = max(occurrences, key=lambda item: item["date"])
    original_date = date.fromisoformat(latest.get("generated_date") or latest["original_date"])
    periods = program.get("periods") or []
    period = next(
        (
            item
            for item in periods
            if date.fromisoformat(item["start_date"]) <= original_date
            and (not item.get("end_date") or original_date <= date.fromisoformat(item["end_date"]))
        ),
        {},
    )
    if period.get("frequency") == "weekly":
        cadence_days = 7 * max(int(period.get("week_interval") or 1), 1)
    elif period.get("frequency") in {"monthly", "individual"}:
        cadence_days = 31
    else:
        cadence_days = 1
    return "not_updated" if today > latest["date"] + timedelta(days=cadence_days * 2) else "updated"


def occurrence_has_passed(occurrence: dict[str, Any]) -> bool:
    current = datetime.now(occurrence_timezone(occurrence["timezone"]))
    return occurrence["date"] < current.date() or (
        occurrence["date"] == current.date()
        and (not occurrence["time"] or occurrence["time"] <= current.strftime("%H:%M"))
    )


def occurrence_start_jst(occurrence: dict[str, Any]) -> datetime:
    occurrence_time = time.fromisoformat(str(occurrence.get("time") or "00:00"))
    local_start = datetime.combine(
        occurrence["date"], occurrence_time,
        tzinfo=occurrence_timezone(occurrence.get("timezone")),
    )
    return local_start.astimezone(JAPAN_TZ)


def program_episode_count(program: dict[str, Any], records: list[dict[str, Any]] | None = None) -> int:
    if not program.get("start_date"):
        return 0
    program_start = date.fromisoformat(program["start_date"])
    today = datetime.now(occurrence_timezone(program.get("timezone"))).date()
    program_end = date.fromisoformat(program["end_date"]) if program.get("end_date") else None
    limit = program_end if program.get("status") == "completed" and program_end else today
    if program_end:
        limit = min(limit, program_end)
    if limit < program_start:
        return 0
    occurrences = effective_program_occurrences(program, program_start, limit, records)
    if program.get("status") == "completed":
        return sum(1 for item in occurrences if item.get("special") != "EX")
    return sum(1 for item in occurrences if item.get("special") != "EX" and item["aired"])


def materialize_generated_occurrences(conn: sqlite3.Connection, program: dict[str, Any]) -> int:
    if not program.get("start_date"):
        return 0
    program_start = date.fromisoformat(program["start_date"])
    program_end = date.fromisoformat(program["end_date"]) if program.get("end_date") else None
    range_end = program_end or datetime.now(occurrence_timezone(program.get("timezone"))).date() + timedelta(days=PROGRAM_FORECAST_DAYS)
    if range_end < program_start:
        return 0

    # Japanese broadcast days extend through 28:00 (04:00 the following date).
    # Persist all active generated episodes scheduled before that JST cutoff,
    # including episodes whose broadcast time has not arrived yet.
    cutoff_date = datetime.now(JAPAN_TZ).date() + timedelta(days=1)
    materialize_through = datetime.combine(
        cutoff_date, time(4, 0), tzinfo=JAPAN_TZ
    )
    records = program_occurrence_records(program, program_start, range_end)
    now = datetime.now(timezone.utc).isoformat()
    rows = [
        (
            program["id"],
            record["original_date"],
            record.get("title", ""),
            record.get("generated_date", ""),
            record.get("original_time", ""),
            record.get("delivery_override", ""),
            0,
            record.get("source_url", ""),
            record.get("mirror_url", ""),
            record.get("subtitle_url", ""),
            "rescheduled" if record["date"].isoformat() != record["original_date"] else record.get("status", "scheduled"),
            record["date"].isoformat() if record["date"].isoformat() != record["original_date"] else "",
            record["time"] if record["time"] != record.get("original_time", "") else "",
            "",
            json.dumps([], ensure_ascii=False),
            json.dumps([], ensure_ascii=False),
            record.get("special", ""),
            1,
            now,
            now,
        )
        for record in records
        if record["generated"]
        and record["status"] not in {"cancelled", "deleted"}
        and (
            record["aired"]
            or occurrence_start_jst(record) <= materialize_through
        )
    ]
    if not rows:
        return 0

    before = conn.total_changes
    conn.executemany(
        """INSERT OR IGNORE INTO program_occurrences (
            program_id, original_date, title, generated_date, original_time, delivery, shift_following_days, source_url, mirror_url, subtitle_url, status,
            adjusted_date, adjusted_time, note, guests, absent_members, special, materialized, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    return conn.total_changes - before


def materialize_all_aired_generated_occurrences() -> int:
    """落库已播期及当前 JST 播出日 28:00 以前的自动生成单集，赋予真实 ID。"""
    total = 0
    with db() as conn:
        programs = program_rows(include_occurrences=True)
        for program in programs:
            try:
                total += materialize_generated_occurrences(conn, program)
            except (ValueError, sqlite3.Error) as exc:
                print(
                    f"[programs] materialize skipped {program.get('id')}: "
                    f"{type(exc).__name__}: {exc}",
                    flush=True,
                )
    return total


def backfill_individual_occurrence_anchors(
    conn: sqlite3.Connection,
    program_id: str,
    old_periods: list[dict[str, Any]],
    new_periods: list[dict[str, Any]],
) -> None:
    converted_periods = {
        period["start_date"]: period
        for period in new_periods
        if period.get("frequency") == "individual"
    }
    monthly_periods = [
        period
        for period in old_periods
        if period.get("frequency") == "monthly"
        and period.get("monthly_mode", "week") == "week"
        and period.get("start_date") in converted_periods
    ]
    if not monthly_periods:
        return

    rows = conn.execute(
        "SELECT id, original_date, generated_date FROM program_occurrences WHERE program_id = ? ORDER BY original_date, id",
        (program_id,),
    ).fetchall()
    used_anchors = {
        str(row["generated_date"]).strip()
        for row in rows
        if str(row["generated_date"] or "").strip()
    }
    for row in rows:
        if str(row["generated_date"] or "").strip():
            continue
        original = date.fromisoformat(row["original_date"])
        old_period = next(
            (
                period
                for period in monthly_periods
                if date.fromisoformat(period["start_date"]) <= original
                and (not period.get("end_date") or original <= date.fromisoformat(period["end_date"]))
            ),
            None,
        )
        if not old_period:
            continue
        anchor = date(original.year, original.month, 1)
        period_start = date.fromisoformat(old_period["start_date"])
        period_end = date.fromisoformat(old_period["end_date"]) if old_period.get("end_date") else None
        anchor_value = anchor.isoformat()
        if anchor < period_start or (period_end and anchor > period_end) or anchor_value in used_anchors:
            anchor_value = original.isoformat()
        if anchor_value in used_anchors:
            continue
        conn.execute(
            "UPDATE program_occurrences SET generated_date = ? WHERE id = ? AND program_id = ?",
            (anchor_value, row["id"], program_id),
        )
        used_anchors.add(anchor_value)


def replace_program_periods(conn: sqlite3.Connection, program_id: str, periods: list[dict[str, Any]], timestamp: str) -> None:
    conn.execute("DELETE FROM program_periods WHERE program_id = ?", (program_id,))
    conn.executemany("""INSERT INTO program_periods (
        program_id, start_date, end_date, frequency, monthly_mode, auto_generate, week_interval, week_index, day_index, weekday, schedule_time, timezone, created_at, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", [
        (
            program_id,
            period["start_date"],
            period["end_date"],
            period["frequency"],
            period["monthly_mode"],
            period["auto_generate"],
            period["week_interval"],
            period["week_index"],
            period.get("day_index", 0),
            period["weekday"],
            period["schedule_time"],
            period["timezone"],
            timestamp,
            timestamp,
        )
        for period in periods
    ])


def seed_new_program_occurrences(
    conn: sqlite3.Connection,
    program_id: str,
    periods: list[dict[str, Any]],
    timestamp: str,
) -> int:
    """Seed first episodes only when creating a new program without episodes.

    Callers must be on a creation path, never update, overwrite-import, startup
    or toggle paths. Supplied/imported episodes (including deleted rows) are
    authoritative and must not be supplemented with guessed initial episodes.
    """
    if conn.execute(
        "SELECT 1 FROM program_occurrences WHERE program_id = ? LIMIT 1", (program_id,)
    ).fetchone():
        return 0
    initial_periods = []
    for period in periods:
        frequency = str(period.get("frequency") or "").strip()
        monthly_irregular = frequency == "monthly" and str(period.get("monthly_mode") or "week") == "irregular"
        needs_initial = frequency in {"individual", "single"} or monthly_irregular
        if needs_initial:
            initial_periods.append(period)
    if not initial_periods:
        return 0

    existing_dates = {
        str(row["original_date"] or "").strip()
        for row in conn.execute(
            "SELECT original_date FROM program_occurrences WHERE program_id = ?",
            (program_id,),
        ).fetchall()
    }
    created = 0
    for period in initial_periods:
        original_date = str(period.get("start_date") or "").strip()
        if not original_date or original_date in existing_dates:
            continue
        occurrence = normalized_occurrence({
            "original_date": original_date,
            "original_time": str(period.get("schedule_time") or "").strip(),
        })
        occurrence.update({
            "program_id": program_id,
            "created_at": timestamp,
            "updated_at": timestamp,
        })
        try:
            insert_occurrence_row(conn, occurrence)
        except sqlite3.IntegrityError:
            # A concurrent save may have inserted the same start slot after
            # the lookup. The existing occurrence is the desired result.
            continue
        existing_dates.add(original_date)
        created += 1
    return created


def insert_program_row(conn: sqlite3.Connection, values: dict[str, Any]) -> None:
    conn.execute("""INSERT INTO programs (
        id, title, status, category, format, platform, delivery, auto_generate, people, hashtags, official_url, description,
        frequency, week_interval, monthly_mode, week_index, day_index, weekday, schedule_time,
        start_date, end_date, parent_id, subprogram_name, episode_start, created_at, updated_at
    ) VALUES (
        :id, :title, :status, :category, :format, :platform, :delivery, :auto_generate, :people, :hashtags, :official_url, :description,
        :frequency, :week_interval, :monthly_mode, :week_index, :day_index, :weekday, :schedule_time,
        :start_date, :end_date, :parent_id, :subprogram_name, :episode_start, :created_at, :updated_at
    )""", values)
    replace_program_periods(conn, values["id"], values["periods"], values["updated_at"])


def replace_imported_program_row(
    conn: sqlite3.Connection,
    values: dict[str, Any],
    target_id: str,
    created_at: str,
    updated_at: str,
) -> list[str]:
    values = {**values, "id": target_id, "created_at": created_at, "updated_at": updated_at}
    conn.execute("""UPDATE programs SET
        title=:title, status=:status, category=:category, format=:format, platform=:platform, delivery=:delivery, auto_generate=:auto_generate,
        people=:people, hashtags=:hashtags, official_url=:official_url, description=:description,
        frequency=:frequency, week_interval=:week_interval, monthly_mode=:monthly_mode,
        week_index=:week_index, day_index=:day_index, weekday=:weekday, schedule_time=:schedule_time,
        start_date=:start_date, end_date=:end_date, parent_id=:parent_id, subprogram_name=:subprogram_name, episode_start=:episode_start, updated_at=:updated_at
        WHERE id=:id""", values)
    if not values["parent_id"]:
        conn.execute(
            "UPDATE programs SET title = ?, updated_at = ? WHERE parent_id = ?",
            (values["title"], updated_at, target_id),
        )
    image_rows = conn.execute(
        "SELECT local_path FROM program_occurrence_images WHERE occurrence_id IN (SELECT id FROM program_occurrences WHERE program_id = ?)",
        (target_id,),
    ).fetchall()
    image_paths = [str(row["local_path"] or "").strip() for row in image_rows if str(row["local_path"] or "").strip()]
    conn.execute(
        "DELETE FROM program_occurrence_images WHERE occurrence_id IN (SELECT id FROM program_occurrences WHERE program_id = ?)",
        (target_id,),
    )
    conn.execute("DELETE FROM program_occurrences WHERE program_id = ?", (target_id,))
    replace_program_periods(conn, target_id, values["periods"], updated_at)
    return image_paths


def text_search_sql(alias: str, fields: tuple[str, ...]) -> str:
    text = " || ' ' || ".join(f"coalesce({alias}.{field}, '')" for field in fields)
    return f"instr(lower({text}), lower(?)) > 0"


def program_rows(
    query: str = "",
    *,
    include_occurrences: bool = True,
    program_ids: set[str] | None = None,
    record_range_end: date | None = None,
    record_sets: dict[str, list[dict[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    search = query.strip()
    program_search_sql = text_search_sql("p", ("title", "subprogram_name", "description", "people", "hashtags", "official_url"))
    occurrence_search_sql = text_search_sql("o", ("title", "note", "guests", "source_url", "mirror_url", "subtitle_url"))
    matched_occurrence_ids: dict[str, set[int]] = {}
    program_id_values = sorted(str(program_id) for program_id in program_ids) if program_ids is not None else []
    if program_ids is not None and not program_id_values:
        return []
    program_id_placeholders = ", ".join("?" for _ in program_id_values)
    with db() as conn:
        filters: list[str] = []
        params: list[Any] = []
        if program_id_values:
            filters.append(f"p.id IN ({program_id_placeholders})")
            params.extend(program_id_values)
        if search:
            filters.append(f"""(
                {program_search_sql}
                OR EXISTS (
                    SELECT 1
                    FROM program_occurrences AS o
                    WHERE o.program_id = p.id
                      AND o.status != 'deleted'
                      AND {occurrence_search_sql}
                )
            )""")
            params.extend((search, search))
            matched_filter = ["o.status != 'deleted'", occurrence_search_sql]
            matched_params: list[Any] = [search]
            if program_id_values:
                matched_filter.insert(0, f"o.program_id IN ({program_id_placeholders})")
                matched_params = [*program_id_values, search]
            matched_rows = conn.execute(
                f"SELECT o.program_id, o.id FROM program_occurrences AS o WHERE {' AND '.join(matched_filter)}",
                matched_params,
            ).fetchall()
            for row in matched_rows:
                matched_occurrence_ids.setdefault(row["program_id"], set()).add(row["id"])
        where_sql = f"WHERE {' AND '.join(filters)}" if filters else ""
        program_db_rows = conn.execute(
            f"SELECT p.* FROM programs AS p {where_sql} ORDER BY p.category, p.title COLLATE NOCASE, CASE WHEN p.parent_id = '' THEN 0 ELSE 1 END, p.subprogram_name COLLATE NOCASE",
            params,
        ).fetchall()
        selected_program_ids = [row["id"] for row in program_db_rows]
        selected_id_placeholders = ", ".join("?" for _ in selected_program_ids)
        period_sql = "SELECT * FROM program_periods"
        occurrence_columns = "*" if include_occurrences else PROGRAM_SUMMARY_OCCURRENCE_COLUMNS
        occurrence_sql = f"SELECT {occurrence_columns} FROM program_occurrences"
        if selected_program_ids:
            period_sql += f" WHERE program_id IN ({selected_id_placeholders})"
            occurrence_sql += f" WHERE program_id IN ({selected_id_placeholders})"
        else:
            period_sql += " WHERE 1 = 0"
            occurrence_sql += " WHERE 1 = 0"
        period_rows = conn.execute(f"{period_sql} ORDER BY start_date, id", selected_program_ids).fetchall()
        occurrence_rows = conn.execute(f"{occurrence_sql} ORDER BY original_date, id", selected_program_ids).fetchall()
        if selected_program_ids and include_occurrences:
            occurrence_image_rows = conn.execute(
                f"""SELECT i.*
                    FROM program_occurrence_images AS i
                    JOIN program_occurrences AS o ON o.id = i.occurrence_id
                   WHERE o.program_id IN ({selected_id_placeholders})
                   ORDER BY i.occurrence_id, i.position, i.id""",
                selected_program_ids,
            ).fetchall()
        else:
            occurrence_image_rows = []
    periods_grouped: dict[str, list[dict[str, Any]]] = {}
    for row in period_rows:
        periods_grouped.setdefault(row["program_id"], []).append(period_payload(row))
    images_grouped: dict[int, list[dict[str, Any]]] = {}
    for row in occurrence_image_rows:
        images_grouped.setdefault(row["occurrence_id"], []).append(program_occurrence_image_payload(row))
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in occurrence_rows:
        occurrence = occurrence_payload(row, include_details=include_occurrences)
        occurrence["images"] = images_grouped.get(row["id"], [])
        grouped.setdefault(row["program_id"], []).append(occurrence)
    results = []
    for row in program_db_rows:
        occurrence_values = grouped.get(row["id"], [])
        payload = program_payload(
            row,
            occurrence_values,
            periods_grouped.get(row["id"]),
            include_occurrences=include_occurrences,
            record_range_end=record_range_end,
            record_sets=record_sets,
        )
        if search:
            matched_ids = matched_occurrence_ids.get(row["id"], set())
            episode_numbers = import_occurrence_episode_numbers(occurrence_values, program_episode_start(payload))
            payload["search_hits"] = [
                {
                    "id": occurrence["id"],
                    "episode": episode_numbers[index],
                    "special": occurrence.get("special", ""),
                    "title": occurrence.get("title", ""),
                }
                for index, occurrence in enumerate(occurrence_values)
                if occurrence["id"] in matched_ids
            ]
        results.append(payload)
    return results


def program_summary(program: dict[str, Any]) -> dict[str, Any]:
    summary = dict(program)
    summary.pop("occurrences", None)
    summary.pop("created_at", None)
    summary.pop("updated_at", None)
    summary["periods"] = [period_summary(period) for period in summary.get("periods", [])]
    return summary


def program_json_occurrence_item(occurrence: dict[str, Any], freeze_effective_date: bool) -> dict[str, Any]:
    original_date = occurrence.get("original_date", "")
    effective_date = occurrence.get("date")
    effective_date = effective_date.isoformat() if isinstance(effective_date, date) else str(effective_date or original_date)
    status = occurrence.get("status", "scheduled")
    adjusted_date = occurrence.get("adjusted_date", "")
    adjusted_time = occurrence.get("adjusted_time", "")
    if freeze_effective_date and status not in {"cancelled", "deleted"} and effective_date != original_date:
        status = "rescheduled"
        adjusted_date = effective_date
        adjusted_time = occurrence.get("time", "") if occurrence.get("time", "") != occurrence.get("original_time", "") else ""
    item = {
        "original_date": original_date,
        "title": str(occurrence.get("title") or "").strip(),
        "original_time": occurrence.get("original_time", ""),
        "delivery": occurrence.get("delivery_override", occurrence.get("delivery", "")),
        "status": status,
        "special": occurrence.get("special", ""),
        "is_final": boolean_value(occurrence.get("is_final"), False),
        "generated": boolean_value(occurrence.get("generated"), False),
        "materialized": boolean_value(occurrence.get("materialized"), False),
        "source_url": occurrence.get("source_url", ""),
        "mirror_url": occurrence.get("mirror_url", ""),
        "subtitle_url": occurrence.get("subtitle_url", ""),
        "note": occurrence.get("note", ""),
        "images": [
            {
                "url": str(image.get("url") or image.get("source_url") or image.get("public_url") or "").strip(),
                "alt_text": str(image.get("alt_text") or image.get("alt") or "").strip()[:500],
            }
            for image in occurrence.get("images", [])
            if isinstance(image, dict)
            and valid_external_url(image.get("url") or image.get("source_url") or image.get("public_url"))
        ],
        "guests": occurrence.get("guests", []),
        "absent_members": occurrence.get("absent_members", []),
    }
    if occurrence.get("generated_date"):
        item["generated_date"] = occurrence["generated_date"]
    if status == "rescheduled":
        item["adjusted_date"] = adjusted_date
        item["adjusted_time"] = adjusted_time
        item["shift_following_days"] = 0 if freeze_effective_date else occurrence.get("shift_following_days", 0)
    elif not freeze_effective_date and occurrence.get("shift_following_days"):
        item["shift_following_days"] = occurrence["shift_following_days"]
    return item


def program_json_export_entry(program: dict[str, Any], today: date) -> dict[str, Any]:
    auto_generate = boolean_value(program.get("auto_generate"), True)
    exported_program = {
        key: program.get(key)
        for key in ("title", "category", "format", "platform", "delivery", "episode_start", "people", "hashtags", "official_url", "description", "periods")
    }
    exported_program["auto_generate"] = auto_generate
    exported_program["id"] = program.get("id", "")
    exported_program["parent_id"] = program.get("parent_id", "")
    exported_program["subprogram_name"] = program.get("subprogram_name") or "主节目"
    start = calendar_date(program.get("start_date", ""), today)
    end = calendar_date(program.get("end_date", ""), today + timedelta(days=PROGRAM_FORECAST_DAYS))
    records = program_occurrence_list({**program, "auto_generate": auto_generate}, start.isoformat(), end.isoformat())["occurrences"]
    occurrences = [program_json_occurrence_item(record, False) for record in records]
    return {"program": exported_program, "occurrences": occurrences}


def program_json_export(
    program: dict[str, Any],
    program_group: list[dict[str, Any]] | None = None,
    scope: str = "main",
    parent_program: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if scope not in {"main", "subprogram"}:
        raise ValueError("导出范围必须是 main 或 subprogram")
    group = program_group or [program]
    root = program if scope == "subprogram" else next((item for item in group if not item.get("parent_id")), program)
    children = sorted(
        [item for item in group if item.get("id") != root.get("id")],
        key=lambda item: str(item.get("subprogram_name") or ""),
    ) if scope == "main" else []
    today = datetime.now(JAPAN_TZ).date()
    root_entry = program_json_export_entry(root, today)
    payload = program_json_metadata()
    payload["_exported_at"] = datetime.now(timezone.utc).isoformat()
    payload["_program_scope"] = scope
    payload["import_options"] = {
        "schedule_mode": "current",
        "target_mode": "new",
        "target_program_id": "",
        "target_parent_program_id": parent_program.get("id", "") if scope == "subprogram" and parent_program else "",
    }
    payload["program"] = root_entry["program"]
    payload["occurrences"] = root_entry["occurrences"]
    payload["subprograms"] = [program_json_export_entry(child, today) for child in children]
    if scope == "subprogram":
        parent = parent_program or {}
        payload["parent_program"] = {
            "id": parent.get("id", ""),
            "title": parent.get("title", root.get("title", "")),
        }
    payload["_export_notes"] = [
        "这是根据导出时当前节目设置生成的 JSON；auto_generate、periods（包括每个时期的 auto_generate）和当前生效的 occurrences 均按当前状态导出。",
        "导入此文件时会按每个 program 和 period 的 auto_generate 还原当前设置；开启自动生成的时期仍按自身 periods 规则生成，occurrences 作为覆盖或例外。",
        "开启自动生成的节目按系统现有约半年的生成窗口导出。",
    ]
    return payload


def occurrence_start_value(value_date: date, value_time: str, timezone_value: str) -> str:
    if not value_time:
        return value_date.isoformat()
    start = datetime.combine(value_date, time.fromisoformat(value_time), tzinfo=occurrence_timezone(timezone_value))
    return start.isoformat(timespec="minutes")


def program_calendar_events(
    program: dict[str, Any], range_start: date, range_end: date,
    records: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    program_start = date.fromisoformat(program["start_date"]) if program.get("start_date") else range_start
    if records is None:
        records = program_occurrence_records(program, program_start, range_end)
    else:
        records = project_program_records(program, records, range_end)
    records = sorted(records, key=lambda record: (record["original_date"], record["original_time"], record["id"] or 0))
    episode_numbers = occurrence_episode_numbers(records, program_episode_start(program))
    events = []
    for index, record in enumerate(records):
        if record["status"] == "deleted":
            continue
        if not range_start <= record["date"] <= range_end:
            continue
        episode_number = episode_numbers[index]
        update_suffix = " · 未更新" if program.get("update_status") == "not_updated" else ""
        if record.get("special") == "EX":
            episode_label = "EX 特别节目"
        elif record["status"] == "cancelled":
            episode_label = f"原定第{episode_number}期"
        else:
            episode_label = f"第{episode_number}期"
        occurrence_title = str(record.get("title") or "").strip()
        event_title = f"{program_display_name(program)} · {episode_label}"
        if occurrence_title:
            event_title += f" · {occurrence_title}"
        event_title += " · 已取消" if record["status"] == "cancelled" else update_suffix
        event: dict[str, Any] = {
            "id": f"{program['id']}-{record['original_date']}-{record['original_time'] or 'all-day'}-{record['id'] or 'generated'}",
            "title": event_title,
            "start": occurrence_start_value(record["date"], record["time"], record["timezone"]),
            "allDay": not bool(record["time"]),
            "extendedProps": {
                "programId": program["id"],
                "programTitle": program["title"],
                "subprogramName": program.get("subprogram_name") or "主节目",
                "episode": episode_number,
                "occurrenceTitle": occurrence_title,
                "special": record.get("special", ""),
                "source_url": record.get("source_url", ""),
                "mirror_url": record.get("mirror_url", ""),
                "subtitle_url": record.get("subtitle_url", ""),
                "category": program["category"],
                "status": program["status"],
                "format": program["format"],
                "delivery": record.get("delivery", program.get("delivery", "recorded")),
                "occurrenceId": record["id"],
                "originalDate": record["original_date"],
                "originalTime": record["original_time"],
                "originalStart": occurrence_start_value(
                    date.fromisoformat(record["original_date"]),
                    record["original_time"],
                    record["timezone"],
                ),
                "adjustedDate": record["adjusted_date"],
                "adjustedTime": record["adjusted_time"],
                "adjustedStart": occurrence_start_value(
                    date.fromisoformat(record["adjusted_date"]),
                    record["adjusted_time"] or record["original_time"],
                    record["timezone"],
                ) if record["adjusted_date"] else "",
                "timezone": record["timezone"],
                "occurrenceStatus": record["status"],
                "aired": record["aired"],
                "updateStatus": program.get("update_status", "updated"),
                "note": record["note"],
                "guests": record["guests"],
                "absentMembers": record["absent_members"],
                "images": record.get("images", []),
                "people": program_people(program.get("people", [])),
            },
        }
        events.append(event)
    return events


def eventernote_event_payload(item: dict[str, Any]) -> dict[str, Any]:
    performers = []
    for performer in item.get("performers") or []:
        if not isinstance(performer, dict):
            continue
        actor = performer.get("actor") or {}
        if not isinstance(actor, dict):
            actor = {}
        name = str(actor.get("name") or performer.get("source_name") or "").strip()
        if name and name not in performers:
            performers.append(name)
    return {
        "id": str(item.get("id") or item.get("eventernote_event_id") or "").strip(),
        "title": str(item.get("title") or "").strip(),
        "event_date": str(item.get("event_date") or "").strip(),
        "open_time": str(item.get("open_time") or "").strip(),
        "start_time": str(item.get("start_time") or "").strip(),
        "end_time": str(item.get("end_time") or "").strip(),
        "raw_time_text": str(item.get("raw_time_text") or "").strip(),
        "place_name": str(item.get("place_name") or "").strip(),
        "timezone": str(item.get("timezone") or "Asia/Tokyo").strip() or "Asia/Tokyo",
        "source_url": str(item.get("source_url") or "").strip(),
        "performers": performers,
    }


def authenticated_role(request: Request) -> str | None:
    raw = request.cookies.get("nijidb_admin", "")
    if not raw:
        return None
    values = settings()
    candidates = (
        (ADMIN_ROLE, configured_admin_username(), values.get("admin_password_hash", "")),
        (EDITOR_ROLE, EDITOR_USERNAME, values.get("editor_password_hash", "")),
    )
    for role, username, password_hash in candidates:
        if password_hash and hmac.compare_digest(raw, auth_cookie_value(username, password_hash)):
            return role
    # Accept an existing administrator cookie until the next login/password change.
    admin_hash = values.get("admin_password_hash", "")
    if admin_hash and hmac.compare_digest(raw, legacy_admin_cookie_value(admin_hash)):
        return ADMIN_ROLE
    return None


def admin_cookie(request: Request) -> bool:
    return authenticated_role(request) is not None


def editor_request_allowed(request: Request) -> bool:
    path = request.url.path
    method = request.method.upper()
    if path == "/api/admin/settings":
        return method == "GET"
    if path == "/api/admin/backup":
        return method == "GET"
    if path == "/api/admin/backups":
        return method == "GET"
    if path.startswith("/api/admin/backups/") and path.endswith("/download"):
        return method == "GET"
    if path == "/api/admin/program-json-template":
        return True
    if path == "/api/admin/programs" or path.startswith("/api/admin/programs/"):
        return True
    if path == "/api/admin/collabo" or path.startswith("/api/admin/collabo/"):
        return True
    if path == "/api/staff/note":
        return True
    return False


def require_api_admin(request: Request) -> str:
    role = authenticated_role(request)
    if role is None:
        raise HTTPException(401, "需要管理员登录")
    if role == EDITOR_ROLE and not editor_request_allowed(request):
        raise HTTPException(403, "编辑者只能管理节目、联动或下载数据库")
    return role


def require_admin_role(request: Request) -> None:
    role = authenticated_role(request)
    if role is None:
        raise HTTPException(401, "需要管理员登录")
    if role != ADMIN_ROLE:
        raise HTTPException(403, "只有管理员可以修改账户密码")


def set_auth_cookie(response: JSONResponse, role: str) -> None:
    values = settings()
    if role == EDITOR_ROLE:
        username = EDITOR_USERNAME
        password_hash = values.get("editor_password_hash", "")
    else:
        username = configured_admin_username()
        password_hash = values.get("admin_password_hash", "")
    response.set_cookie("nijidb_admin", auth_cookie_value(username, password_hash), httponly=True, samesite="strict")


def set_admin_cookie(response: JSONResponse) -> None:
    set_auth_cookie(response, ADMIN_ROLE)


def normalized_settings(values: dict[str, Any], *, include_onebot_token: bool = True) -> dict[str, str]:
    try:
        interval = max(5, min(MAX_POLL_INTERVAL_MINUTES, int(str(values.get("interval_minutes", "10")))))
    except ValueError:
        interval = 10
    try:
        detail_interval = max(1, min(MAX_POLL_INTERVAL_MINUTES, int(str(values.get("detail_interval_minutes", "5")))))
    except ValueError:
        detail_interval = 5
    try:
        news_interval = max(10, min(MAX_POLL_INTERVAL_MINUTES, int(str(values.get("news_interval_minutes", "30")))))
    except ValueError:
        news_interval = 30
    try:
        news_slow_refresh_delay = max(
            5, min(60, int(str(values.get("news_slow_refresh_delay_seconds", "10"))))
        )
    except ValueError:
        news_slow_refresh_delay = 10
    music_auto_sync = "1" if boolean_value(values.get("music_auto_sync"), True) else "0"
    news_auto_sync = "1" if boolean_value(values.get("news_auto_sync"), True) else "0"
    news_slow_refresh_enabled = "1" if boolean_value(values.get("news_slow_refresh_enabled"), False) else "0"
    poller_update_notifications_enabled = "1" if boolean_value(values.get("poller_update_notifications_enabled"), True) else "0"
    normalized = {
        "interval_minutes": str(interval),
        "detail_interval_minutes": str(detail_interval),
        "music_auto_sync": music_auto_sync,
        "news_interval_minutes": str(news_interval),
        "news_auto_sync": news_auto_sync,
        "news_slow_refresh_enabled": news_slow_refresh_enabled,
        "news_slow_refresh_delay_seconds": str(news_slow_refresh_delay),
        "poller_update_notifications_enabled": poller_update_notifications_enabled,
        "onebot_url": str(values.get("onebot_url", "") or "").strip(),
        "onebot_target": str(values.get("onebot_target", "") or "").strip(),
        "onebot_profile": str(values.get("onebot_profile", "bot") or "").strip() or "bot",
    }
    if include_onebot_token:
        normalized["onebot_token"] = str(values.get("onebot_token", "") or "").strip()
    return normalized


def save_settings(values: dict[str, str]) -> None:
    with db() as conn:
        conn.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", values.items())



def parse_release(release_id: str, content: Any, entry_image: Any = None) -> dict[str, str]:
    """Backward-compatible alias for the shared app.music parser."""
    return parse_music_release(release_id, content, entry_image, source_url=SOURCE_URL)


def parse_plain_tracks(spec) -> list[dict[str, object]]:
    """Backward-compatible alias for the shared app.music parser."""
    return music_parse_plain_tracks(spec)


def add_credit(credits: dict[str, str], key: str, value: str) -> None:
    """Backward-compatible alias for the shared app.music parser."""
    music_add_credit(credits, key, value)


def parse_extras(content) -> list[dict[str, object]]:
    """Backward-compatible alias for the shared app.music parser."""
    return parse_music_extras(content, SOURCE_URL)


def release_fingerprint(record: dict[str, Any]) -> str:
    """Backward-compatible alias for the shared app.music fingerprint."""
    return music_release_fingerprint(record)


def sync_exception_label(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    suffix = f" HTTP {status_code}" if status_code is not None else ""
    return f"{type(exc).__name__}{suffix}"


def http_response_is_redirect(response: Any) -> bool:
    try:
        status_code = int(getattr(response, "status_code", 0))
    except (TypeError, ValueError, OverflowError):
        return False
    return 300 <= status_code < 400


async def scrape() -> list[dict[str, str]]:
    print(f"[sync] fetching {SOURCE_URL}", flush=True)
    headers = {
        **OFFICIAL_BROWSER_HEADERS,
        "Referer": "https://www.lovelive-anime.jp/nijigasaki/",
    }
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, headers=headers, trust_env=False) as client:
        response = await client.get(SOURCE_URL)
        if http_response_is_redirect(response):
            raise ValueError("官网音乐目录不应重定向到未验证的地址")
        response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    result = []
    boxes = {box.get("id"): box for box in soup.select(".box[id]")}
    source_list = soup.select_one("ul.list")
    if not source_list:
        raise ValueError("官网音乐目录无法解析")
    missing_detail_ids = []
    for link in source_list.select("a[href^='#']"):
        release_id = link["href"][1:].strip()
        if not REMOTE_INGEST_ID_PATTERN.fullmatch(release_id):
            continue
        box = boxes.get(release_id)
        if not box or not box.select_one(".title"):
            missing_detail_ids.append(release_id)
    dynamic_details: dict[str, BeautifulSoup] = {}
    failed_detail_ids: set[str] = set()
    if missing_detail_ids:
        detail_headers = {**headers, "Content-Type": "application/json"}
        async with httpx.AsyncClient(
            timeout=30, follow_redirects=False, headers=detail_headers, trust_env=False
        ) as detail_client:
            for release_id in missing_detail_ids:
                try:
                    detail_response = await detail_client.post(
                        urljoin(SOURCE_URL, "cd_detail.php"),
                        json=release_id.removeprefix("cd"),
                    )
                    if http_response_is_redirect(detail_response):
                        raise ValueError("官网音乐详情不应重定向到未验证的地址")
                    detail_response.raise_for_status()
                    dynamic_details[release_id] = BeautifulSoup(detail_response.json(), "html.parser")
                except Exception as exc:
                    failed_detail_ids.add(release_id)
                    print(f"[sync] detail unavailable {release_id}: {sync_exception_label(exc)}", flush=True)
        print(f"[sync] loaded {len(dynamic_details)}/{len(missing_detail_ids)} deferred details", flush=True)

    preserved_records: dict[str, dict[str, Any]] = {}
    if failed_detail_ids:
        placeholders = ", ".join("?" for _ in failed_detail_ids)
        with db() as conn:
            preserved_records = {
                row["id"]: dict(row)
                for row in conn.execute(
                    f"SELECT * FROM releases WHERE id IN ({placeholders})",
                    sorted(failed_detail_ids),
                ).fetchall()
            }
    for entry in source_list.find_all("li", recursive=False):
        link = entry.find("a", href=True)
        if not link or not link["href"].startswith("#"):
            continue
        release_id = link["href"][1:].strip()
        if not REMOTE_INGEST_ID_PATTERN.fullmatch(release_id):
            continue
        if release_id in failed_detail_ids:
            if release_id in preserved_records:
                result.append(preserved_records[release_id])
                print(f"[sync] preserved previous detail {release_id}", flush=True)
            else:
                print(f"[sync] skipped incomplete new release {release_id}", flush=True)
            continue
        box = boxes.get(release_id)
        content = dynamic_details.get(release_id) or box
        entry_image = entry.find("img", src=True)
        result.append(parse_release(release_id, content, entry_image))
    print(f"[sync] parsed {len(result)} releases", flush=True)
    return result


def parse_music_source_html(html: str) -> list[dict[str, str]]:
    """Parse a browser-supplied music catalog without making follow-up requests."""
    soup = BeautifulSoup(html, "html.parser")
    source_list = soup.select_one("ul.list")
    if not source_list:
        raise ValueError("手动源代码中没有找到官网音乐目录")
    boxes = {box.get("id"): box for box in soup.select(".box[id]")}
    entries: list[tuple[str, Any, Any]] = []
    for entry in source_list.find_all("li", recursive=False):
        link = entry.find("a", href=True)
        href = str(link.get("href") or "") if link else ""
        if not link or not href.startswith("#") or len(href) <= 1:
            continue
        release_id = href[1:].strip()
        if REMOTE_INGEST_ID_PATTERN.fullmatch(release_id):
            entries.append((release_id, boxes.get(release_id), entry.find("img", src=True)))
    if not entries:
        raise ValueError("手动源代码中没有解析到音乐发行条目")

    previous_records: dict[str, dict[str, Any]] = {}
    release_ids = list(dict.fromkeys(release_id for release_id, _, _ in entries))
    placeholders = ", ".join("?" for _ in release_ids)
    with db() as conn:
        previous_records = {
            str(row["id"]): dict(row)
            for row in conn.execute(f"SELECT * FROM releases WHERE id IN ({placeholders})", release_ids).fetchall()
        }

    result: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for release_id, box, entry_image in entries:
        if release_id in seen_ids:
            continue
        seen_ids.add(release_id)
        if not box or not box.select_one(".title"):
            previous = previous_records.get(release_id)
            if previous:
                result.append(previous)
            continue
        result.append(parse_release(release_id, box, entry_image))
    if not result:
        raise ValueError("手动源代码中没有可保存的完整音乐发行资料")
    return result


def preserve_cached_music_covers(records: list[dict[str, Any]]) -> None:
    """Do not replace a cached cover when HTML contains only its source URL."""
    if not records:
        return
    with db() as conn:
        for item in records:
            previous = conn.execute("SELECT cover_url FROM releases WHERE id = ?", (item["id"],)).fetchone()
            previous_cover = str(previous["cover_url"] or "") if previous else ""
            source_cover = str(item.get("cover_url") or "")
            if not previous_cover or previous_cover == source_cover:
                continue
            item["cover_url"] = previous_cover
            if source_cover:
                item["detail_html"] = str(item.get("detail_html") or "").replace(source_cover, previous_cover)
            item["fingerprint"] = release_fingerprint(item)


def validate_onebot_url(value: Any) -> str:
    raw = str(value or "").strip()
    try:
        parsed = urlparse(raw)
        port = parsed.port
        decoded_path = unquote(parsed.path)
        path_parts = decoded_path.split("/")
    except (TypeError, ValueError) as exc:
        raise ValueError("OneBot 地址格式无效") from exc
    if (
        not raw
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or any(character.isspace() for character in parsed.hostname)
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or "?" in raw
        or "#" in raw
        or "?" in decoded_path
        or "#" in decoded_path
        or "\\" in raw
        or "\\" in decoded_path
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in raw)
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in decoded_path)
        or parsed.netloc.endswith(":")
        or (port is not None and not 1 <= port <= 65535)
        or any(part in {".", ".."} for part in path_parts if part)
        or any(not part for part in path_parts[1:-1])
    ):
        raise ValueError("OneBot 地址必须是无凭据、无查询参数的 HTTP/HTTPS 地址")
    return raw.rstrip("/")


def validate_onebot_target(value: Any) -> tuple[str, str, int]:
    raw = str(value or "").strip()
    if raw.startswith("private:"):
        key, target = "user_id", raw.removeprefix("private:").strip()
        path = "/send_private_msg"
    elif raw.startswith("group:"):
        key, target = "group_id", raw.removeprefix("group:").strip()
        path = "/send_group_msg"
    else:
        key, target = "group_id", raw
        path = "/send_group_msg"
    if not re.fullmatch(r"[1-9][0-9]{0,18}", target):
        raise ValueError("OneBot 接收目标必须是正整数")
    target_id = int(target)
    if target_id > 2**63 - 1:
        raise ValueError("OneBot 接收目标超出范围")
    return path, key, target_id


async def send_onebot(message: str, config: dict[str, str]) -> None:
    if not config.get("onebot_url") or not config.get("onebot_target"):
        raise ValueError("OneBot 地址或接收目标未设置")
    onebot_url = validate_onebot_url(config["onebot_url"])
    path, key, target = validate_onebot_target(config["onebot_target"])
    headers = {"Content-Type": "application/json"}
    if config.get("onebot_token"):
        headers["Authorization"] = f"Bearer {config['onebot_token']}"
    async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
        response = await client.post(onebot_url + path, json={key: target, "message": message}, headers=headers)
        response.raise_for_status()


NOTIFICATION_VALUE_LIMIT = 180
NOTIFICATION_DIFF_LINE_LIMIT = 18


def notification_value(value: Any, limit: int = NOTIFICATION_VALUE_LIMIT) -> str:
    if isinstance(value, (dict, list)):
        try:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except TypeError:
            text = str(value)
    elif value is None:
        text = ""
    else:
        text = str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "（空）"
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def notification_text_lines(value: Any) -> list[str]:
    return [
        re.sub(r"[ \t]+", " ", line).strip()
        for line in str(value or "").replace("\r\n", "\n").replace("\r", "\n").splitlines()
        if line.strip()
    ]


def official_site_health_message(success: bool, source: str, error: str = "") -> str:
    if success:
        return "[官网状态]\n官网访问已恢复。\n检测来源：" + notification_value(source)
    return (
        "[官网状态]\n官网访问失败（本轮故障首次）。\n"
        f"检测来源：{notification_value(source)}\n错误：{notification_value(error or '未知的官网读取错误')}"
    )


async def record_official_site_health(success: bool, source: str, error: str = "") -> None:
    """Persist the official-site state and notify only on ok/error transitions."""
    notification: str | None = None
    try:
        async with official_site_health_lock:
            checked_at = datetime.now(timezone.utc).isoformat()
            next_status = "ok" if success else "error"
            with db() as conn:
                row = conn.execute("SELECT status FROM official_site_health WHERE id = 1").fetchone()
                previous_status = str(row["status"] if row else "ok")
                conn.execute(
                    """INSERT INTO official_site_health (id, status, last_error, last_source, checked_at)
                       VALUES (1, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET status = excluded.status,
                         last_error = excluded.last_error, last_source = excluded.last_source,
                         checked_at = excluded.checked_at""",
                    (next_status, "" if success else notification_value(error), str(source), checked_at),
                )
            if previous_status == next_status:
                return
            if next_status == "error" and previous_status != "error":
                notification = official_site_health_message(False, source, error)
            elif next_status == "ok" and previous_status == "error":
                notification = official_site_health_message(True, source)

        if not notification:
            return
        config = settings()
        if not config.get("onebot_url") or not config.get("onebot_target"):
            return
        try:
            await send_onebot(notification, config)
        except Exception as exc:
            # A Bot delivery failure must not turn a successful site check into a site failure.
            print(f"[site-health] notification failed: {type(exc).__name__}", flush=True)
    except Exception as exc:
        # Health reporting is best-effort and must never break a scrape or refresh.
        print(f"[site-health] state update failed: {type(exc).__name__}", flush=True)


def notification_sequence_diff(
    old_values: list[str], new_values: list[str], limit: int = NOTIFICATION_DIFF_LINE_LIMIT
) -> list[str]:
    changed: list[str] = []
    matcher = difflib.SequenceMatcher(a=old_values, b=new_values, autojunk=False)
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        changed.extend(f"- {notification_value(value)}" for value in old_values[old_start:old_end])
        changed.extend(f"+ {notification_value(value)}" for value in new_values[new_start:new_end])
    if len(changed) > limit:
        omitted = len(changed) - limit
        changed = changed[:limit] + [f"…省略其余 {omitted} 项"]
    return changed


def notification_text_diff(old_value: Any, new_value: Any, limit: int = NOTIFICATION_DIFF_LINE_LIMIT) -> list[str]:
    changed = notification_sequence_diff(notification_text_lines(old_value), notification_text_lines(new_value), limit)
    if not changed and str(old_value or "") != str(new_value or ""):
        return [f"- {notification_value(old_value)}", f"+ {notification_value(new_value)}"]
    return changed


def append_notification_pair(
    details: list[str], label: str, old_value: Any, new_value: Any, has_previous: bool
) -> None:
    if has_previous:
        details.append(f"- {label}：{notification_value(old_value)}")
    details.append(f"+ {label}：{notification_value(new_value)}")


def append_notification_content_diff(
    details: list[str],
    heading: str,
    old_value: Any,
    new_value: Any,
    has_previous: bool,
    limit: int = NOTIFICATION_DIFF_LINE_LIMIT,
) -> None:
    details.append(heading)
    if has_previous:
        changed = notification_text_diff(old_value, new_value, limit)
    else:
        changed = [f"+ {notification_value(line)}" for line in notification_text_lines(new_value)[:limit]]
        if len(notification_text_lines(new_value)) > limit:
            changed.append(f"…省略其余 {len(notification_text_lines(new_value)) - limit} 行")
        if not changed and new_value:
            changed = [f"+ {notification_value(new_value)}"]
    details.extend(changed or [f"+ {notification_value(new_value)}"])


def release_track_value(track: Any) -> str:
    if not isinstance(track, dict):
        return notification_value(track)
    number = track.get("number")
    try:
        number_text = f"{int(number):02d}"
    except (TypeError, ValueError):
        number_text = str(number or "").strip()
    disc = str(track.get("disc") or "").strip()
    title = str(track.get("title") or "").strip() or "（无标题）"
    credits = track.get("credits")
    if isinstance(credits, dict) and credits:
        credit_text = "；".join(f"{key}:{value}" for key, value in credits.items() if str(value).strip())
        if credit_text:
            title = f"{title}（{credit_text}）"
    return notification_value(" ".join(part for part in (disc, number_text, title) if part))


def release_extra_value(extra: Any) -> str:
    if not isinstance(extra, dict):
        return notification_value(extra)
    title = str(extra.get("title") or "相关项目").strip()
    url = str(extra.get("url") or "").strip()
    entries = extra.get("entries")
    entry_text = (
        "；".join(str(entry).strip() for entry in entries if str(entry).strip())
        if isinstance(entries, list)
        else ""
    )
    suffix = url or entry_text
    return notification_value(f"{title}：{suffix}" if suffix else title)


def notification_mapping_diff(
    details: list[str],
    heading: str,
    old_values: dict[str, Any],
    new_values: dict[str, Any],
    labels: dict[str, str] | None = None,
    excluded: set[str] | frozenset[str] = frozenset(),
    has_previous: bool = True,
) -> None:
    labels = labels or {}
    keys = list(dict.fromkeys([*old_values.keys(), *new_values.keys()]))
    changed = [key for key in keys if key not in excluded and old_values.get(key) != new_values.get(key)]
    if not has_previous:
        changed = [key for key in keys if key not in excluded and new_values.get(key)]
    if not changed:
        return
    details.append(heading)
    for key in changed:
        label = labels.get(key, key)
        append_notification_pair(details, label, old_values.get(key), new_values.get(key), has_previous)


def release_change_details(item: dict[str, Any]) -> list[str]:
    previous = item.get("_previous")
    has_previous = previous is not None
    previous = previous or {}
    details: list[str] = []
    if not has_previous:
        details.append("+ 新增 CD/资料")

    if item.get("_cover_changed"):
        details.append("封面")
        old_cover = previous.get("cover_url", "")
        new_cover = item.get("cover_url", "")
        if has_previous and old_cover != new_cover:
            append_notification_pair(details, "封面", old_cover, new_cover, True)
        elif has_previous:
            details.append("+ 封面：图片内容已更新")
        else:
            details.append(f"+ 封面：{notification_value(new_cover)}")

    basic_labels = {
        "title": "标题",
        "subtitle": "副标题",
        "artist": "艺人",
        "release_date": "发售日",
        "price": "价格",
    }
    changed_basic = (
        [key for key in basic_labels if previous.get(key, "") != item.get(key, "")]
        if has_previous
        else [key for key in basic_labels if item.get(key, "")]
    )
    if changed_basic:
        details.append("基本信息")
        for key in changed_basic:
            append_notification_pair(details, basic_labels[key], previous.get(key, ""), item.get(key, ""), has_previous)

    old_tracks = decode_json(previous.get("tracks_json"), []) if has_previous else []
    new_tracks = decode_json(item.get("tracks_json"), [])
    if not isinstance(old_tracks, list):
        old_tracks = []
    if not isinstance(new_tracks, list):
        new_tracks = []
    if (has_previous and old_tracks != new_tracks) or (not has_previous and new_tracks):
        old_track_values = [release_track_value(track) for track in old_tracks]
        new_track_values = [release_track_value(track) for track in new_tracks]
        heading = (
            f"曲目（{len(old_tracks)} 首 → {len(new_tracks)} 首）"
            if has_previous
            else f"曲目（新增 {len(new_tracks)} 首）"
        )
        details.append(heading)
        details.extend(notification_sequence_diff(old_track_values, new_track_values) or ["+ 曲目资料已更新"])

    spec_labels = {
        "仕様": "收录/规格",
        "収録内容": "收录内容",
        "収録曲": "收录曲目",
    }
    old_specs = decode_json(previous.get("spec_json"), {}) if has_previous else {}
    new_specs = decode_json(item.get("spec_json"), {})
    if not isinstance(old_specs, dict):
        old_specs = {}
    if not isinstance(new_specs, dict):
        new_specs = {}
    notification_mapping_diff(
        details,
        "资料字段",
        old_specs,
        new_specs,
        spec_labels,
        {"アーティスト", "発売日", "一般発売日", "劇場先行発売日", "価格"},
        has_previous,
    )

    old_extras = decode_json(previous.get("extras_json"), []) if has_previous else []
    new_extras = decode_json(item.get("extras_json"), [])
    if not isinstance(old_extras, list):
        old_extras = []
    if not isinstance(new_extras, list):
        new_extras = []
    if (has_previous and old_extras != new_extras) or (not has_previous and new_extras):
        details.append(
            f"特典/相关链接（{len(old_extras)} 项 → {len(new_extras)} 项）"
            if has_previous
            else f"特典/相关链接（新增 {len(new_extras)} 项）"
        )
        details.extend(
            notification_sequence_diff(
                [release_extra_value(extra) for extra in old_extras],
                [release_extra_value(extra) for extra in new_extras],
            )
            or ["+ 特典/相关链接已更新"]
        )

    if has_previous and previous.get("detail_html", "") != item.get("detail_html", "") and not details:
        details.extend(["详情页面内容", "- 详情页面：旧版本", "+ 详情页面：新版本"])
    return details[:48]


def onebot_result(response: httpx.Response) -> Any:
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("status") != "ok" or result.get("retcode") != 0:
        raise ValueError("OneBot 返回发送失败")
    return result.get("data")


async def notify(changed: list[dict[str, Any]], config: dict[str, str], category: str) -> None:
    if not changed or not config.get("onebot_url") or not config.get("onebot_target"):
        return
    onebot_url = validate_onebot_url(config["onebot_url"])
    _path, target_key, target = validate_onebot_target(config["onebot_target"])
    action = "/send_group_forward_msg" if target_key == "group_id" else "/send_private_forward_msg"
    headers = {"Authorization": f"Bearer {config['onebot_token']}"} if config.get("onebot_token") else {}
    async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
        identity = onebot_result(await client.post(onebot_url + "/get_login_info", json={}, headers=headers))
        sender = str(identity.get("user_id") or "") if isinstance(identity, dict) else ""
        if not re.fullmatch(r"[1-9][0-9]{0,18}", sender):
            raise ValueError("OneBot 未返回有效的机器人账号")

        def node(content: list[dict[str, Any]]) -> dict[str, Any]:
            return {"type": "node", "data": {"name": config.get("onebot_profile") or "Nijidb", "uin": sender, "content": content}}
        for offset in range(0, len(changed), 10):
            nodes = []
            for item in changed[offset:offset + 10]:
                lines = [f"[{category}]", str(item["title"]), *release_change_details(item)]
                if valid_external_url(item.get("source_url")):
                    lines.append(str(item["source_url"]))
                nodes.append(node([{"type": "text", "data": {"text": "\\n".join(lines)}}]))
                cover = item.get("cover_url")
                if valid_r2_public_image_url(cover):
                    nodes.append(node([{"type": "image", "data": {"file": cover}}]))
            response = await client.post(onebot_url + action, json={target_key: target, "messages": nodes}, headers=headers)
            onebot_result(response)


def news_image_value(image: Any) -> str:
    if not isinstance(image, dict):
        return notification_value(image)
    value = str(image.get("source_url") or image.get("public_url") or image.get("local_path") or "").strip()
    alt_text = str(image.get("alt_text") or "").strip()
    return notification_value(f"{value}（{alt_text}）" if alt_text else value)


def news_tags_value(value: Any) -> str:
    tags = decode_json(value, []) if isinstance(value, str) else value
    if not isinstance(tags, list):
        tags = clean_tag_values(tags)
    return notification_value("、".join(str(tag).strip() for tag in tags if str(tag).strip()))


def news_change_details(item: dict[str, Any]) -> list[str]:
    previous = item.get("_previous")
    has_previous = previous is not None
    previous = previous or {}
    details: list[str] = []
    if not has_previous:
        details.append("+ 新增新闻")

    basic_labels = {
        "title": "标题",
        "published_at": "发布日期",
        "category": "分类",
        "source_url": "来源链接",
    }
    changed_basic = (
        [key for key in basic_labels if previous.get(key, "") != item.get(key, "")]
        if has_previous
        else [key for key in basic_labels if item.get(key, "")]
    )
    if changed_basic:
        details.append("基本信息")
        for key in changed_basic:
            append_notification_pair(details, basic_labels[key], previous.get(key, ""), item.get(key, ""), has_previous)

    old_tags = previous.get("tags_json", "[]") if has_previous else "[]"
    new_tags = item.get("tags_json", "[]")
    if (
        (has_previous and news_tags_value(old_tags) != news_tags_value(new_tags))
        or (not has_previous and news_tags_value(new_tags) != "（空）")
    ):
        details.append("标签")
        append_notification_pair(details, "标签", news_tags_value(old_tags), news_tags_value(new_tags), has_previous)

    old_summary = previous.get("summary", "")
    new_summary = item.get("summary", "")
    if (has_previous and old_summary != new_summary) or (not has_previous and new_summary):
        append_notification_content_diff(details, "摘要", old_summary, new_summary, has_previous)

    old_body = previous.get("body_markdown", "")
    new_body = item.get("body_markdown", "")
    if (has_previous and old_body != new_body) or (not has_previous and new_body):
        append_notification_content_diff(details, "正文", old_body, new_body, has_previous, 24)

    old_images = previous.get("_images", []) if has_previous else []
    new_images = item.get("_images", [])
    old_image_values = [news_image_value(image) for image in old_images]
    new_image_values = [news_image_value(image) for image in new_images]
    if (has_previous and old_image_values != new_image_values) or (not has_previous and new_image_values):
        details.append(
            f"图片（{len(old_image_values)} 张 → {len(new_image_values)} 张）"
            if has_previous
            else f"图片（新增 {len(new_image_values)} 张）"
        )
        details.extend(notification_sequence_diff(old_image_values, new_image_values) or ["+ 图片内容已更新"])

    if not details:
        details.append("+ 新闻内容已更新")
    return details[:48]


def news_notification_items(
    news_ids: list[str], previous_by_id: dict[str, dict[str, Any] | None] | None = None
) -> list[dict[str, Any]]:
    unique_ids = list(dict.fromkeys(str(news_id) for news_id in news_ids if str(news_id).strip()))
    if not unique_ids:
        return []
    placeholders = ", ".join("?" for _ in unique_ids)
    with db() as conn:
        rows = conn.execute(f"SELECT * FROM news_articles WHERE id IN ({placeholders})", unique_ids).fetchall()
        images_by_id: dict[str, list[dict[str, Any]]] = {news_id: [] for news_id in unique_ids}
        image_rows = conn.execute(
            f"SELECT * FROM news_images WHERE news_id IN ({placeholders}) ORDER BY news_id, position, id", unique_ids
        ).fetchall()
        for row in image_rows:
            images_by_id.setdefault(str(row["news_id"]), []).append(dict(row))
    result: list[dict[str, Any]] = []
    for row in rows:
        news_id_value = str(row["id"])
        item = dict(row)
        item["_images"] = images_by_id.get(news_id_value, [])
        if previous_by_id is not None:
            item["_previous"] = previous_by_id.get(news_id_value)
        result.append(item)
    return [item for news_id_value in unique_ids for item in result if str(item["id"]) == news_id_value]


async def notify_news(changed: list[dict[str, Any]], config: dict[str, str]) -> None:
    if not changed or not config.get("onebot_url") or not config.get("onebot_target"):
        return
    lines = ["[官网新闻更新]", f"官网新闻有 {len(changed)} 项更新："]
    for item in changed[:10]:
        title = re.sub(r"\s+", " ", str(item.get("title") or "未命名新闻")).strip()[:160]
        lines.append(f"• {title or '未命名新闻'}")
        lines.extend(f"  {detail}" for detail in news_change_details(item))
    if len(changed) > 10:
        lines.append(f"以及其他 {len(changed) - 10} 项")
    await send_onebot("\n".join(lines), config)


def cover_cache_is_current() -> bool:
    try:
        return COVER_CACHE_VERSION_PATH.read_text(encoding="utf-8").strip() == COVER_CACHE_VERSION
    except OSError:
        return False


def mark_cover_cache_current() -> None:
    temporary = COVER_CACHE_VERSION_PATH.with_name(f".{COVER_CACHE_VERSION_PATH.name}.{secrets.token_hex(6)}.tmp")
    try:
        temporary.write_text(f"{COVER_CACHE_VERSION}\n", encoding="utf-8")
        temporary.replace(COVER_CACHE_VERSION_PATH)
    finally:
        temporary.unlink(missing_ok=True)


def cover_refresh_ids(records: list[dict[str, str]]) -> set[str]:
    if not records:
        return set()
    with db() as conn:
        existing = {row["id"]: row["fingerprint"] for row in conn.execute("SELECT id, fingerprint FROM releases")}
    return {item["id"] for item in records if existing.get(item["id"]) != item["fingerprint"]}


def r2_upload_is_configured() -> bool:
    return bool(R2_ENDPOINT and R2_BUCKET and R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY)


def r2_is_configured() -> bool:
    if not r2_upload_is_configured() or not R2_PUBLIC_BASE_URL:
        return False
    return valid_r2_public_image_url(r2_public_image_url("healthcheck.png"))


def r2_object_key(relative_path: str) -> str:
    raw_path = str(relative_path or "")
    decoded_path = unquote(raw_path)
    if (
        "?" in raw_path
        or "#" in raw_path
        or "\\" in raw_path
        or "?" in decoded_path
        or "#" in decoded_path
        or "\\" in decoded_path
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in decoded_path)
    ):
        raise ValueError("R2 图片对象路径格式无效")
    clean_path = raw_path.lstrip("/")
    prefix = R2_IMAGE_PREFIX.strip("/")
    decoded_prefix = unquote(prefix)
    if (
        "?" in decoded_prefix
        or "#" in decoded_prefix
        or "\\" in decoded_prefix
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in decoded_prefix)
        or any(part in {"", ".", ".."} for part in decoded_prefix.split("/") if decoded_prefix)
    ):
        raise ValueError("R2 图片对象路径格式无效")
    path_parts = clean_path.split("/") if clean_path else []
    prefix_parts = prefix.split("/") if prefix else []
    if (
        not clean_path
        or len(clean_path) > 900
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in clean_path)
        or "\\" in prefix
        or any(part in {"", ".", ".."} for part in (*prefix_parts, *path_parts))
        or any(
            part in {"", ".", ".."}
            for part in unquote(clean_path).lstrip("/").split("/")
            if clean_path
        )
        or len(prefix) > 100
    ):
        raise ValueError("R2 图片对象路径格式无效")
    return f"{prefix}/{clean_path}" if prefix else clean_path


def r2_public_image_url(relative_path: str) -> str:
    try:
        key = r2_object_key(relative_path)
    except ValueError:
        return ""
    return f"{R2_PUBLIC_BASE_URL}/{quote(key, safe='/')}"


def effective_http_port(parsed) -> int:
    if parsed.port is not None:
        return parsed.port
    return 443 if parsed.scheme == "https" else 80


def same_http_origin(first: str, second: str) -> bool:
    try:
        first_parsed = urlparse(first)
        second_parsed = urlparse(second)
        first_port = effective_http_port(first_parsed)
        second_port = effective_http_port(second_parsed)
    except (TypeError, ValueError):
        return False
    return (
        first_parsed.scheme == second_parsed.scheme
        and (first_parsed.hostname or "").lower() == (second_parsed.hostname or "").lower()
        and first_port == second_port
    )


def valid_r2_public_image_url(value: Any) -> bool:
    """Accept only image URLs under this instance's configured R2 public base."""
    raw = str(value or "").strip()
    if not raw or not R2_PUBLIC_BASE_URL:
        return False
    if R2_ENDPOINT and same_http_origin(R2_PUBLIC_BASE_URL, R2_ENDPOINT):
        return False
    try:
        base = urlparse(R2_PUBLIC_BASE_URL)
        candidate = urlparse(raw)
        base.port
        candidate.port
    except (TypeError, ValueError):
        return False
    base_path = unquote(base.path).rstrip("/")
    candidate_path = unquote(candidate.path)
    prefix = unquote(R2_IMAGE_PREFIX.strip("/"))
    base_parts = base_path.strip("/").split("/") if base_path.strip("/") else []
    prefix_parts = prefix.split("/") if prefix else []
    candidate_parts = candidate_path.strip("/").split("/") if candidate_path.strip("/") else []
    if (
        any(ord(character) < 0x20 or ord(character) == 0x7F for character in raw)
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in base_path)
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in prefix)
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in candidate_path)
        or "#" in raw
        or "?" in raw
        or "?" in base_path
        or "#" in base_path
        or "?" in prefix
        or "#" in prefix
        or "?" in candidate_path
        or "#" in candidate_path
        or "\\" in raw
        or "\\" in base_path
        or "\\" in prefix
        or "\\" in candidate_path
        or candidate_path.endswith("/")
        or any(part in {"", ".", ".."} for part in (*base_parts, *prefix_parts, *candidate_parts))
    ):
        return False
    if (
        base.scheme not in {"http", "https"}
        or not base.hostname
        or any(character.isspace() for character in base.hostname)
        or base.port == 0
        or not base.netloc
        or base.netloc.endswith(":")
        or base.port == 0
        or base.username
        or base.password
        or base.query
        or base.fragment
        or candidate.scheme != base.scheme
        or candidate.netloc != base.netloc
        or candidate.netloc.endswith(":")
        or candidate.port == 0
        or candidate.username
        or candidate.password
        or candidate.query
        or candidate.fragment
    ):
        return False
    expected_prefix = f"{base_path}/{prefix}" if prefix else base_path
    if expected_prefix:
        expected_prefix = expected_prefix.rstrip("/")
        if not candidate_path.startswith(f"{expected_prefix}/"):
            return False
    elif not candidate_parts:
        return False
    return bool(candidate_parts)


def public_image_url(filename: str) -> str:
    if not r2_is_configured():
        return f"/media/{filename}"
    return r2_public_image_url(filename)


def r2_object_exists(relative_path: str, expected_size: int) -> bool:
    global _r2_client
    if not r2_upload_is_configured() or expected_size < 0:
        return False
    if _r2_client is None:
        _r2_client = boto3.client(
            "s3",
            endpoint_url=R2_ENDPOINT,
            aws_access_key_id=R2_ACCESS_KEY_ID,
            aws_secret_access_key=R2_SECRET_ACCESS_KEY,
            region_name=os.getenv("R2_REGION", "auto"),
        )
    try:
        response = _r2_client.head_object(Bucket=R2_BUCKET, Key=r2_object_key(relative_path))
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise RuntimeError("R2 对象检查失败") from exc
    except Exception as exc:
        raise RuntimeError("R2 对象检查失败") from exc
    try:
        return int(response.get("ContentLength") or -1) == expected_size
    except (TypeError, ValueError, OverflowError):
        return False


def _open_upload_file(path: Path) -> tuple[int, os.stat_result] | None:
    # Resolve the parent only: resolving the final component would follow a
    # database-controlled symlink before the no-follow open below.
    lexical_path = path.parent.resolve() / path.name
    for root in (MEDIA_DIR, NEWS_RUNTIME_DIR, ILLUSTRATION_RUNTIME_DIR):
        if root.is_symlink():
            continue
        lexical_root = root.resolve()
        try:
            relative = lexical_path.relative_to(lexical_root)
        except ValueError:
            continue
        return _open_relative_regular_file(lexical_root, relative)
    return None


def upload_image_to_r2(path: Path, relative_path: str | None = None) -> None:
    global _r2_client
    if _r2_client is None:
        _r2_client = boto3.client(
            "s3",
            endpoint_url=R2_ENDPOINT,
            aws_access_key_id=R2_ACCESS_KEY_ID,
            aws_secret_access_key=R2_SECRET_ACCESS_KEY,
            region_name=os.getenv("R2_REGION", "auto"),
        )
    object_name = relative_path or path.name
    object_key = r2_object_key(object_name)
    opened = _open_upload_file(path)
    if not opened:
        raise RuntimeError("图片文件不存在或不是普通文件")
    descriptor, _ = opened
    try:
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = -1
            _r2_client.upload_fileobj(
                handle,
                R2_BUCKET,
                object_key,
                ExtraArgs={
                    "ContentType": mimetypes.guess_type(object_name)[0] or "application/octet-stream",
                    "CacheControl": "no-cache",
                },
            )
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def upload_cover_to_r2(path: Path) -> None:
    upload_image_to_r2(path)


def delete_image_from_r2(relative_path: str) -> None:
    global _r2_client
    if not r2_upload_is_configured() or not relative_path:
        return
    if _r2_client is None:
        _r2_client = boto3.client(
            "s3",
            endpoint_url=R2_ENDPOINT,
            aws_access_key_id=R2_ACCESS_KEY_ID,
            aws_secret_access_key=R2_SECRET_ACCESS_KEY,
            region_name=os.getenv("R2_REGION", "auto"),
        )
    _r2_client.delete_object(Bucket=R2_BUCKET, Key=r2_object_key(relative_path))


async def cleanup_program_image_storage(relative_paths: list[str]) -> None:
    unique_paths = list(dict.fromkeys(str(path or "").strip() for path in relative_paths if str(path or "").strip()))
    if not unique_paths:
        return
    placeholders = ", ".join("?" for _ in unique_paths)
    with db() as conn:
        used_paths = {
            str(row["local_path"] or "").strip()
            for row in conn.execute(
                f"SELECT DISTINCT local_path FROM program_occurrence_images WHERE local_path IN ({placeholders})",
                unique_paths,
            ).fetchall()
            if str(row["local_path"] or "").strip()
        }
    for relative_path in unique_paths:
        if relative_path in used_paths:
            continue
        target = program_occurrence_image_target({"local_path": relative_path})
        if target:
            unlink_local_file(MEDIA_DIR, Path(relative_path))
        if r2_upload_is_configured():
            try:
                await asyncio.to_thread(delete_image_from_r2, relative_path)
            except Exception as exc:
                print(f"[program-image] R2 cleanup failed: {type(exc).__name__}", flush=True)


async def cache_cover(item: dict[str, str], client: httpx.AsyncClient, force_refresh: bool = False) -> bool:
    if not item["cover_url"] or not valid_official_image_url(item["cover_url"]):
        return False
    requested_extension = Path(urlparse(item["cover_url"]).path).suffix.lower()
    if requested_extension not in {".jpg", ".jpeg", ".png", ".webp", ".avif"}:
        requested_extension = ".jpg"
    release_id = str(item.get("id") or "").strip()
    if not REMOTE_INGEST_ID_PATTERN.fullmatch(release_id):
        raise ValueError("音乐发行 ID 格式无效")
    if MEDIA_DIR.is_symlink():
        raise ValueError("封面保存目录不能是符号链接")
    media_root = MEDIA_DIR.resolve()

    def target_for(extension: str) -> Path:
        target = media_root / f"{release_id}{extension}"
        try:
            target.relative_to(media_root)
        except ValueError as exc:  # pragma: no cover - release_id is validated above
            raise ValueError("封面保存路径无效") from exc
        return target

    def read_existing(target: Path) -> tuple[bool, bytes | None, int]:
        try:
            target_stat = target.lstat()
        except FileNotFoundError:
            return False, None, 0
        if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(target_stat.st_mode):
            raise ValueError("封面目标不是普通文件")
        opened = _open_relative_regular_file(media_root, Path(target.name))
        if not opened:
            raise ValueError("封面目标不能是符号链接")
        descriptor, metadata = opened
        try:
            content = bytearray()
            while True:
                chunk = os.read(descriptor, PROGRAM_IMAGE_MAX_BYTES + 1 - len(content))
                if not chunk:
                    break
                content.extend(chunk)
                if len(content) > PROGRAM_IMAGE_MAX_BYTES:
                    raise ValueError("官方封面超过 20 MB 限制")
            return True, bytes(content), metadata.st_size
        finally:
            os.close(descriptor)

    target = target_for(requested_extension)
    target_is_file, previous_bytes, _ = read_existing(target)
    downloaded = False
    cover_changed = not target_is_file
    # A legacy cache entry must be validated before it is reused or uploaded.
    needs_download = force_refresh or not target_is_file
    if target_is_file and (
        not news_upload_extension("", previous_bytes or b"", target.name)
        or not image_dimensions_from_bytes(previous_bytes or b"")
    ):
        needs_download = True
    if needs_download:
        async with client.stream("GET", item["cover_url"], follow_redirects=False) as response:
            if http_response_is_redirect(response):
                raise ValueError("官方封面不应重定向到未验证的地址")
            response.raise_for_status()
            content_length = response.headers.get("content-length", "")
            try:
                announced_length = int(content_length) if content_length else 0
            except (TypeError, ValueError, OverflowError):
                announced_length = 0
            if announced_length > PROGRAM_IMAGE_MAX_BYTES:
                raise ValueError("官方封面超过 20 MB 限制")
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            content = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                if not isinstance(chunk, (bytes, bytearray)):
                    raise ValueError("官方封面响应格式无效")
                remaining = PROGRAM_IMAGE_MAX_BYTES - len(content)
                if len(chunk) > remaining:
                    raise ValueError("官方封面超过 20 MB 限制")
                content.extend(chunk)
        content_bytes = bytes(content)
        actual_extension = news_upload_extension(content_type, content_bytes, item["cover_url"])
        dimensions = image_dimensions_from_bytes(content_bytes)
        if not actual_extension or not dimensions or any(value > 10000 for value in dimensions):
            raise ValueError("官方封面不是有效的支持图片")
        target = target_for(actual_extension)
        target_is_file, previous_bytes, _ = read_existing(target)
        cover_changed = not target_is_file or previous_bytes != content_bytes
        replace_local_file(media_root, Path(target.name), content_bytes)
        downloaded = True
    if r2_upload_is_configured():
        needs_upload = force_refresh or downloaded
        if not needs_upload:
            opened = _open_relative_regular_file(media_root, Path(target.name))
            if not opened:
                raise RuntimeError("封面文件不存在或不是普通文件")
            descriptor, metadata = opened
            os.close(descriptor)
            needs_upload = not await asyncio.to_thread(r2_object_exists, target.name, metadata.st_size)
        if needs_upload:
            try:
                await asyncio.to_thread(upload_cover_to_r2, target)
            except Exception:
                if previous_bytes is None:
                    unlink_local_file(media_root, Path(target.name))
                else:
                    try:
                        replace_local_file(media_root, Path(target.name), previous_bytes)
                    except OSError:
                        # Keep the newly downloaded file if restoration itself fails;
                        # never delete a previously valid local cover on an R2 error.
                        pass
                raise
    source_url = item["cover_url"]
    item["cover_url"] = public_image_url(target.name)
    item["detail_html"] = item["detail_html"].replace(source_url, item["cover_url"])
    return cover_changed


async def store_manual_release_cover(release_id: str, content: bytes) -> dict[str, Any]:
    if len(content) > PROGRAM_IMAGE_MAX_BYTES:
        raise HTTPException(413, "音乐封面不能超过 20 MB")
    if not REMOTE_INGEST_ID_PATTERN.fullmatch(release_id):
        raise HTTPException(400, "音乐发行 ID 格式无效")
    extension = news_upload_extension("", content, "release-cover")
    dimensions = image_dimensions_from_bytes(content)
    if not extension or not dimensions or any(value > 10000 for value in dimensions):
        raise HTTPException(415, "图片内容或尺寸无效")
    if not r2_is_configured():
        raise HTTPException(503, "R2 未配置，无法上传音乐封面")
    if MEDIA_DIR.is_symlink():
        raise HTTPException(400, "封面保存目录不能是符号链接")
    media_root = MEDIA_DIR.resolve()
    relative = Path(f"{release_id}{extension}")
    target = media_root / relative
    previous_bytes: bytes | None = None
    try:
        opened = _open_relative_regular_file(media_root, relative)
        if opened:
            descriptor, metadata = opened
            try:
                previous_bytes = os.read(descriptor, PROGRAM_IMAGE_MAX_BYTES + 1)
                if metadata.st_size > PROGRAM_IMAGE_MAX_BYTES or len(previous_bytes) > PROGRAM_IMAGE_MAX_BYTES:
                    previous_bytes = None
            finally:
                os.close(descriptor)
        replace_local_file(media_root, relative, content)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "封面保存目录不能包含符号链接") from exc
    try:
        await asyncio.to_thread(upload_cover_to_r2, target)
    except Exception as exc:
        if previous_bytes is None:
            unlink_local_file(media_root, relative)
        else:
            try:
                replace_local_file(media_root, relative, previous_bytes)
            except OSError:
                pass
        raise HTTPException(502, "音乐封面上传到 R2 失败，请稍后重试") from exc
    public_url = public_image_url(relative.name)
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        row = conn.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
        if not row:
            raise HTTPException(404, "音乐发行不存在")
        values = dict(row)
        values["cover_url"] = public_url
        values["fingerprint"] = release_fingerprint(values)
        conn.execute(
            "UPDATE releases SET cover_url = ?, fingerprint = ?, updated_at = ? WHERE id = ?",
            (public_url, values["fingerprint"], now, release_id),
        )
        updated = conn.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
    log_database_activity("music", f"上传音乐封面：{str(updated['title'] or '')[:80]}")
    return release_summary(updated)


async def store_records(
    records: list[dict[str, str]],
    assign_positions: bool = False,
    refreshed_cover_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    changed: list[dict[str, Any]] = []
    refreshed_cover_ids = refreshed_cover_ids or set()
    with db() as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0]
        for position, item in enumerate(records):
            if assign_positions:
                item["position"] = position
            old = conn.execute("SELECT * FROM releases WHERE id = ?", (item["id"],)).fetchone()
            if old and old["fingerprint"] != item["fingerprint"]:
                changed.append({**item, "_previous": dict(old), "_cover_changed": item["id"] in refreshed_cover_ids})
            elif not old and existing_count > 0:
                changed.append({**item, "_previous": None, "_cover_changed": item["id"] in refreshed_cover_ids})
            conn.execute("""INSERT INTO releases (id,title,subtitle,artist,release_date,price,cover_url,detail_html,source_url,fingerprint,updated_at,position,tracks_json,spec_json,extras_json)
                VALUES (:id,:title,:subtitle,:artist,:release_date,:price,:cover_url,:detail_html,:source_url,:fingerprint,:updated_at,:position,:tracks_json,:spec_json,:extras_json)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title, subtitle=excluded.subtitle, artist=excluded.artist, release_date=excluded.release_date, price=excluded.price, cover_url=excluded.cover_url, detail_html=excluded.detail_html, source_url=excluded.source_url, fingerprint=excluded.fingerprint, updated_at=excluded.updated_at, position=excluded.position, tracks_json=excluded.tracks_json, spec_json=excluded.spec_json, extras_json=excluded.extras_json""", {**item, "updated_at": datetime.now(timezone.utc).isoformat()})
        conn.execute("INSERT INTO sync_log(checked_at, changed_count) VALUES (?, ?)", (datetime.now(timezone.utc).isoformat(), len(changed)))
    return changed


async def sync_once() -> tuple[int, str | None]:
    print("[sync] started", flush=True)
    async with sync_lock:
        site_checked = False
        try:
            records = await scrape()
            site_checked = True
            await record_official_site_health(True, "音乐目录")
            refresh_ids = cover_refresh_ids(records)
            refresh_all = not cover_cache_is_current()
            image_headers = {
                **OFFICIAL_BROWSER_HEADERS,
                "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
                "Referer": SOURCE_URL,
            }
            image_errors = 0
            refreshed_cover_ids: set[str] = set()
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=False, headers=image_headers, trust_env=False
            ) as image_client:
                for item in records:
                    try:
                        if await cache_cover(item, image_client, force_refresh=refresh_all or item["id"] in refresh_ids):
                            refreshed_cover_ids.add(item["id"])
                    except Exception as exc:
                        image_errors += 1
                        print(f"[sync] cover failed {item['id']}: {sync_exception_label(exc)}", flush=True)
            changed = await store_records(records, assign_positions=True, refreshed_cover_ids=refreshed_cover_ids)
            if records and not image_errors:
                mark_cover_cache_current()
            config = settings()
            await notify([item for item in changed if "_" not in item["id"]], config, "目录更新")
            await notify([item for item in changed if "_" in item["id"]], config, "异步详情更新")
            print(f"[sync] completed: {len(changed)} changed, {len(records) - image_errors} covers cached", flush=True)
            return len(changed), None
        except Exception as exc:
            error_label = sync_exception_label(exc)
            if not site_checked:
                await record_official_site_health(False, "音乐目录", error_label)
            print(f"[sync] failed: {error_label}", flush=True)
            with db() as conn:
                conn.execute("INSERT INTO sync_log(checked_at, changed_count, error) VALUES (?, 0, ?)", (datetime.now(timezone.utc).isoformat(), error_label))
            return 0, error_label


async def refresh_deferred_once() -> tuple[int, str | None]:
    print("[detail-sync] started", flush=True)
    async with sync_lock:
        site_checked = False
        health_recorded = False
        try:
            with db() as conn:
                rows = conn.execute("SELECT id, position FROM releases WHERE id LIKE '%\\_%' ESCAPE '\\' ORDER BY position").fetchall()
            if not rows:
                print("[detail-sync] no deferred releases", flush=True)
                return 0, None
            site_checked = True
            headers = {
                **OFFICIAL_BROWSER_HEADERS,
                "Accept": "application/json, text/plain, */*",
                "Referer": SOURCE_URL,
                "Content-Type": "application/json",
            }
            records = []
            detail_errors = 0
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=False, headers=headers, trust_env=False
            ) as client:
                for row in rows:
                    try:
                        response = await client.post(urljoin(SOURCE_URL, "cd_detail.php"), json=row["id"].removeprefix("cd"))
                        if http_response_is_redirect(response):
                            raise ValueError("官网音乐详情不应重定向到未验证的地址")
                        response.raise_for_status()
                        item = parse_release(row["id"], BeautifulSoup(response.json(), "html.parser"))
                        item["position"] = row["position"]
                        records.append(item)
                    except Exception as exc:
                        detail_errors += 1
                        print(f"[detail-sync] detail unavailable {row['id']}: {sync_exception_label(exc)}", flush=True)
            if detail_errors:
                await record_official_site_health(
                    False,
                    "音乐详情",
                    f"{detail_errors} 条音乐详情读取失败，下次检查将重试",
                )
            else:
                await record_official_site_health(True, "音乐详情")
            health_recorded = True
            if not records:
                print(f"[detail-sync] no details fetched; failed={detail_errors}", flush=True)
                return 0, None
            image_errors = 0
            refreshed_cover_ids: set[str] = set()
            refresh_ids = cover_refresh_ids(records)
            refresh_all = not cover_cache_is_current()
            image_headers = {
                **OFFICIAL_BROWSER_HEADERS,
                "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
                "Referer": SOURCE_URL,
            }
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=False, headers=image_headers, trust_env=False
            ) as image_client:
                for item in records:
                    try:
                        if await cache_cover(item, image_client, force_refresh=refresh_all or item["id"] in refresh_ids):
                            refreshed_cover_ids.add(item["id"])
                    except Exception as exc:
                        image_errors += 1
                        print(f"[detail-sync] cover failed {item['id']}: {sync_exception_label(exc)}", flush=True)
            changed = await store_records(records, refreshed_cover_ids=refreshed_cover_ids)
            await notify(changed, settings(), "异步详情更新")
            print(f"[detail-sync] completed: {len(changed)} changed, {len(records) - image_errors} checked, {detail_errors} detail failures", flush=True)
            return len(changed), None
        except Exception as exc:
            error_label = sync_exception_label(exc)
            if site_checked and not health_recorded:
                await record_official_site_health(False, "音乐详情", error_label)
            print(f"[detail-sync] failed: {error_label}", flush=True)
            return 0, error_label


def news_image_target(row: sqlite3.Row | dict[str, Any]) -> Path | None:
    local_path = str(row.get("local_path", "") if isinstance(row, dict) else row["local_path"] or "").strip()
    if not local_path:
        return None
    if local_path.startswith("runtime:"):
        raw_root = NEWS_RUNTIME_DIR
        relative = local_path.removeprefix("runtime:").lstrip("/")
    else:
        raw_root = NEWS_ARCHIVE_DIR
        relative = local_path.removeprefix("archive:").lstrip("/")
    if raw_root.is_symlink():
        return None
    root = raw_root.resolve()
    if (
        not relative
        or "\\" in relative
        or "?" in relative
        or "#" in relative
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in relative)
    ):
        return None
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return None

    # Do not follow database-controlled symlinks. Resolving first prevents
    # traversal through a link outside the approved root, while the
    # component-by-component check also rejects links that happen to point back
    # inside the root.
    target = root
    for part in parts:
        target = target / part
        try:
            if target.is_symlink():
                return None
        except OSError:
            return None
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target if target.is_file() else None


def news_image_source_url(row: sqlite3.Row | dict[str, Any]) -> str:
    source_url = str(row.get("source_url", "") if isinstance(row, dict) else row["source_url"] or "").strip()
    is_remote = str(row.get("kind", "") if isinstance(row, dict) else row["kind"] or "") == "remote"
    source_valid = is_allowed_official_image_url(source_url) if is_remote else valid_external_url(source_url)
    return source_url if source_valid else ""


def news_image_url(row: sqlite3.Row | dict[str, Any]) -> str:
    stored_public_url = str(row.get("public_url", "") if isinstance(row, dict) else row["public_url"] or "").strip()
    if stored_public_url and valid_r2_public_image_url(stored_public_url):
        return stored_public_url
    target = news_image_target(row)
    if target:
        try:
            relative = target.relative_to(MEDIA_DIR.resolve()).as_posix()
        except ValueError:
            relative = ""
        if relative and r2_is_configured():
            return r2_public_image_url(relative)
        image_id = row["id"]
        return f"/api/news/images/{image_id}"
    # Keep the original image visible until the worker archives this specific
    # image. Once archived, the R2 URL above replaces it independently.
    return news_image_source_url(row)


def news_image_payload(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    stored_public_url = str(row["public_url"] or "").strip()
    payload = {
        "id": row["id"],
        "position": row["position"],
        "kind": row["kind"],
        "url": news_image_url(row),
        "source_url": news_image_source_url(row),
        "local_path": str(row["local_path"] or ""),
        "public_url": (
            stored_public_url
            if valid_r2_public_image_url(stored_public_url)
            else ""
        ),
        "alt_text": str(row["alt_text"] or ""),
        "width": row["width"],
        "height": row["height"],
        "bytes": row["bytes"],
        "available": bool(news_image_target(row)) or bool(news_image_url(row)),
    }
    return payload


def news_summary_payload(
    row: sqlite3.Row | dict[str, Any],
    image_counts: dict[str, int] | None = None,
    tag_ids: list[str] | None = None,
) -> dict[str, Any]:
    article_id = str(row["id"])
    count = image_counts.get(article_id, 0) if image_counts is not None else 0
    payload = {
        "id": article_id,
        "source": row["source"],
        "source_label": NEWS_SOURCE_LABELS.get(str(row["source"]), str(row["source"])),
        "source_group": news_source_group(str(row["source"])),
        "page_name": row["page_name"],
        "title": row["title"],
        "published_at": row["published_at"],
        "category": row["category"],
        "tags": clean_tag_values(decode_json(row["tags_json"], row["tags_json"])),
        "summary": truncate_news_summary(row["summary"]),
        "source_url": (
            str(row["source_url"] or "")
            if valid_external_url(row["source_url"])
            else ""
        ),
        "image_count": count,
        "edited": bool(decode_json(row["manual_fields_json"], [])),
        "updated_at": row["updated_at"],
    }
    if tag_ids is not None:
        payload["tag_ids"] = tag_ids
    return payload


def news_query_rows(conn: sqlite3.Connection, q: str = "", tags: str = "", source: str = "") -> list[sqlite3.Row]:
    conditions = []
    parameters: list[Any] = []
    normalized_source = source.strip()
    if normalized_source in NEWS_SOURCE_GROUPS:
        members = NEWS_SOURCE_GROUPS[normalized_source]
        conditions.append(f"source IN ({','.join('?' for _ in members)})")
        parameters.extend(members)
    elif normalized_source in NEWS_SOURCES:
        conditions.append("source = ?")
        parameters.append(normalized_source)
    query = q.strip()
    if query:
        conditions.append(
            "(title LIKE ? OR summary LIKE ? OR body_markdown LIKE ? OR category LIKE ? OR page_name LIKE ? OR tags_json LIKE ?)"
        )
        pattern = f"%{query}%"
        parameters.extend([pattern] * 6)
    sql = "SELECT * FROM news_articles"
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += " ORDER BY CASE WHEN published_at = '' THEN 1 ELSE 0 END, published_at DESC, id DESC"
    rows = conn.execute(sql, parameters).fetchall()
    requested_tags = clean_tag_values(tags)
    if not requested_tags:
        return rows
    _, selected_ids, _ = resolve_news_tag_values(conn, requested_tags)
    if not selected_ids:
        return []
    selected = set(selected_ids)
    article_ids = {
        row["news_id"]
        for row in conn.execute(
            f"SELECT news_id FROM news_article_tags WHERE tag_id IN ({','.join('?' for _ in selected)})",
            list(selected),
        ).fetchall()
    }
    return [row for row in rows if row["id"] in article_ids]


def news_tag_counts(
    rows: list[sqlite3.Row], tag_catalog: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for row in rows:
        for tag in clean_tag_values(decode_json(row["tags_json"], row["tags_json"])):
            counts[tag] = counts.get(tag, 0) + 1
    definitions = {str(item["name"]): item for item in tag_catalog or []}
    result = []
    for tag in sorted(counts, key=lambda value: (-counts[value], value)):
        item = {"name": tag, "count": counts[tag]}
        definition = definitions.get(tag)
        if definition:
            item.update({key: definition[key] for key in ("id", "labels", "label", "sort_order") if key in definition})
        result.append(item)
    return result


def news_sync_status(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute("SELECT checked_at, discovered_count, changed_count, error FROM news_sync_log ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def ensure_news_refresh_queue(conn: sqlite3.Connection, recover_processing: bool = False) -> None:
    now = datetime.now(timezone.utc).isoformat()
    if recover_processing:
        conn.execute(
            "UPDATE news_refresh_queue SET status = 'pending', updated_at = ? WHERE status = 'processing'",
            (now,),
        )
    articles = conn.execute("SELECT id, source_url FROM news_articles").fetchall()
    queued_by_id = {
        row["news_id"]: row["source_url"]
        for row in conn.execute("SELECT news_id, source_url FROM news_refresh_queue").fetchall()
    }
    for article in articles:
        source_url = str(article["source_url"] or "").strip()
        queued_source_url = queued_by_id.get(article["id"])
        if queued_source_url is None:
            conn.execute(
                """INSERT INTO news_refresh_queue
                (news_id, source_url, status, created_at, updated_at)
                VALUES (?, ?, 'pending', ?, ?)""",
                (article["id"], source_url, now, now),
            )
        elif str(queued_source_url or "") != source_url:
            conn.execute(
                """UPDATE news_refresh_queue
                   SET source_url = ?, status = 'pending', attempts = 0, risk = 0,
                       last_attempt_at = '', last_success_at = '', next_attempt_at = '', last_error = ?, updated_at = ?
                 WHERE news_id = ? AND source_url != ?""",
                (source_url, "来源地址已变化，等待重新刷新", now, article["id"], queued_source_url),
            )
    conn.execute(
        "DELETE FROM news_refresh_queue WHERE news_id NOT IN (SELECT id FROM news_articles)"
    )


def news_slow_refresh_status(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure_news_refresh_queue(conn)
    rows = conn.execute("SELECT status, risk FROM news_refresh_queue").fetchall()
    counts = {status: 0 for status in ("pending", "processing", "completed", "failed", "skipped")}
    risk_failed = 0
    for row in rows:
        status = str(row["status"] or "pending")
        counts[status] = counts.get(status, 0) + 1
        if status == "failed" and row["risk"]:
            risk_failed += 1
    failed_rows = conn.execute(
        """SELECT q.news_id, q.source_url, q.status, q.attempts, q.risk, q.last_error,
                  q.last_attempt_at, q.next_attempt_at, q.updated_at, a.title
             FROM news_refresh_queue q
             JOIN news_articles a ON a.id = q.news_id
            WHERE q.status IN ('failed', 'skipped')
            ORDER BY q.risk DESC, q.updated_at DESC, q.news_id
            LIMIT 30"""
    ).fetchall()
    failed_pages = [
        {
            "id": str(row["news_id"]),
            "title": str(row["title"] or ""),
            "source_url": str(row["source_url"] or ""),
            "status": str(row["status"] or "failed"),
            "attempts": int(row["attempts"] or 0),
            "risk": bool(row["risk"]),
            "error": str(row["last_error"] or ""),
            "last_attempt_at": str(row["last_attempt_at"] or ""),
            "next_attempt_at": str(row["next_attempt_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }
        for row in failed_rows
    ]
    latest = conn.execute(
        """SELECT q.news_id, q.last_attempt_at, q.last_success_at, q.status, a.title
             FROM news_refresh_queue q
             JOIN news_articles a ON a.id = q.news_id
            WHERE q.last_attempt_at != ''
            ORDER BY q.last_attempt_at DESC
            LIMIT 1"""
    ).fetchone()
    return {
        "total": len(rows),
        "pending": counts["pending"],
        "processing": counts["processing"],
        "completed": counts["completed"],
        "failed": counts["failed"],
        "skipped": counts["skipped"],
        "remaining": counts["pending"] + counts["processing"] + counts["failed"],
        "risk_failed": risk_failed,
        "failed_pages": failed_pages,
        "last_page": (
            {
                "id": str(latest["news_id"]),
                "title": str(latest["title"] or ""),
                "status": str(latest["status"] or ""),
                "attempted_at": str(latest["last_attempt_at"] or ""),
                "succeeded_at": str(latest["last_success_at"] or ""),
            }
            if latest
            else None
        ),
        "running": news_run_lock.locked(),
    }


def official_site_http_status(error: Exception) -> int | None:
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def official_site_backoff_remaining() -> int:
    return max(0, int(official_site_backoff_until - time_module.time()))


def note_official_site_403(error: Exception) -> int:
    global official_site_backoff_until
    if official_site_http_status(error) != 403:
        return 0
    official_site_backoff_until = max(
        official_site_backoff_until,
        time_module.time() + OFFICIAL_SITE_403_BACKOFF_SECONDS,
    )
    return official_site_backoff_remaining()


def clear_official_site_backoff() -> None:
    global official_site_backoff_until
    official_site_backoff_until = 0.0


def news_refresh_error_is_risk(error: Exception, reason: str) -> bool:
    response = getattr(error, "response", None)
    status_code = getattr(response, "status_code", None)
    if status_code in {401, 403, 429}:
        return True
    text = f"{reason} {error}".lower()
    return any(marker in text for marker in ("access denied", "just a moment", "verify you are human", "风控", "访问被拒绝"))


def news_refresh_error_is_permanent(error: Exception) -> bool:
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None) in {404, 410}


def news_refresh_retry_at(attempts: int, risk: bool) -> str:
    base = 30 * 60 if risk else 5 * 60
    seconds = min(24 * 60 * 60, base * (2 ** min(max(attempts - 1, 0), 4)))
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


async def news_slow_refresh_once() -> dict[str, Any]:
    """Refresh one archived article using official image URLs, then pause in the scheduler."""
    if news_run_lock.locked():
        return {"processed": False, "busy": True}
    backoff_seconds = official_site_backoff_remaining()
    if backoff_seconds:
        return {"processed": False, "backoff": True, "backoff_seconds": backoff_seconds}
    async with news_run_lock:
        now = datetime.now(timezone.utc).isoformat()
        with db() as conn:
            # Claim the row inside a write transaction. The asyncio lock only
            # protects one process; SQLite must also prevent two workers from
            # refreshing the same article in separate ASGI processes.
            conn.execute("BEGIN IMMEDIATE")
            ensure_news_refresh_queue(conn)
            row = conn.execute(
                """SELECT q.*, a.title
                     FROM news_refresh_queue q
                     JOIN news_articles a ON a.id = q.news_id
                    WHERE q.status = 'pending'
                       OR (q.status = 'failed' AND q.next_attempt_at != '' AND q.next_attempt_at <= ?)
                    ORDER BY CASE WHEN q.status = 'pending' THEN 0 ELSE 1 END,
                             CASE WHEN a.published_at = '' THEN 1 ELSE 0 END,
                             a.published_at ASC, q.news_id
                    LIMIT 1""",
                (now,),
            ).fetchone()
            if row is None:
                return {"processed": False, "idle": True}
            attempts = int(row["attempts"] or 0) + 1
            queue_source_url = str(row["source_url"] or "")
            claimed = conn.execute(
                """UPDATE news_refresh_queue
                   SET status = 'processing', attempts = ?, last_attempt_at = ?, updated_at = ?
                 WHERE news_id = ? AND source_url = ? AND status IN ('pending', 'failed')""",
                (attempts, now, now, row["news_id"], queue_source_url),
            ).rowcount
            if claimed != 1:
                return {"processed": False, "busy": True}

        record_id = str(row["news_id"])
        source_url = queue_source_url.strip()
        try:
            source_url = validate_news_url(source_url)
        except ValueError as exc:
            reason = describe_news_fetch_error(exc)
            with db() as conn:
                updated = conn.execute(
                    """UPDATE news_refresh_queue
                       SET status = 'skipped', risk = 0, last_error = ?, next_attempt_at = '', updated_at = ?
                     WHERE news_id = ? AND source_url = ? AND status = 'processing'""",
                    (reason, datetime.now(timezone.utc).isoformat(), record_id, queue_source_url),
                ).rowcount
            return {
                "processed": True,
                "status": "skipped" if updated else "stale",
                "news_id": record_id,
                "error": reason,
            }

        try:
            async with httpx.AsyncClient(timeout=30, headers=NEWS_HEADERS, trust_env=False) as client:
                changed = await refresh_news_record(
                    client,
                    record_id,
                    source_url,
                    force=True,
                    remote_only=True,
                )
        except Exception as exc:
            reason = describe_news_fetch_error(exc)
            note_official_site_403(exc)
            await record_official_site_health(False, "新闻慢速刷新", reason)
            risk = news_refresh_error_is_risk(exc, reason)
            permanent = news_refresh_error_is_permanent(exc)
            next_attempt_at = "" if permanent else news_refresh_retry_at(attempts, risk)
            with db() as conn:
                updated = conn.execute(
                    """UPDATE news_refresh_queue
                       SET status = ?, risk = ?, last_error = ?, next_attempt_at = ?, updated_at = ?
                     WHERE news_id = ? AND source_url = ? AND status = 'processing'""",
                    (
                        "skipped" if permanent else "failed",
                        int(risk),
                        reason,
                        next_attempt_at,
                        datetime.now(timezone.utc).isoformat(),
                        record_id,
                        queue_source_url,
                    ),
                ).rowcount
            print(f"[news-slow-refresh] failed {record_id}: {reason}", flush=True)
            return {
                "processed": True,
                "status": ("skipped" if permanent else "failed") if updated else "stale",
                "news_id": record_id,
                "error": reason,
                "risk": risk,
                "next_attempt_at": next_attempt_at,
            }

        clear_official_site_backoff()
        await record_official_site_health(True, "新闻慢速刷新")
        completed_at = datetime.now(timezone.utc).isoformat()
        with db() as conn:
            updated = conn.execute(
                """UPDATE news_refresh_queue
                   SET status = 'completed', risk = 0, last_success_at = ?, next_attempt_at = '',
                       last_error = '', updated_at = ?
                 WHERE news_id = ? AND source_url = ? AND status = 'processing'""",
                (completed_at, completed_at, record_id, queue_source_url),
            ).rowcount
        if changed:
            log_database_activity("news", f"慢速刷新官网新闻：{str(row['title'] or '')[:80]}")
        print(f"[news-slow-refresh] completed {record_id}", flush=True)
        return {
            "processed": True,
            "status": "completed" if updated else "stale",
            "news_id": record_id,
            "changed": changed,
        }


def normalized_news_edit_value(field: str, value: Any) -> str:
    if field == "tags_json":
        return json.dumps(clean_tag_values(value), ensure_ascii=False)
    if field == "published_at":
        raw = str(value or "").strip()
        if raw:
            try:
                if date.fromisoformat(raw).isoformat() != raw:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("发布日期格式无效") from exc
        return raw
    result = str(value or "").strip()
    limits = {"title": 500, "category": 100, "summary": 200, "body_markdown": 500000, "source_url": 2000}
    if field == "summary":
        return truncate_news_summary(result)
    if len(result) > limits.get(field, 500000):
        raise ValueError(f"{field}内容过长")
    if field == "source_url" and result and not valid_external_url(result):
        raise ValueError("来源地址需要填写完整的无凭据 HTTP/HTTPS 地址")
    return result


async def read_manual_source_request(request: Request) -> tuple[dict[str, Any], str]:
    maximum = MANUAL_SOURCE_MAX_BYTES * 2
    content_length = request.headers.get("content-length", "")
    try:
        if content_length and int(content_length) > maximum:
            raise HTTPException(413, "网页源代码请求过大")
    except ValueError:
        pass
    body = bytearray()
    try:
        async for chunk in request.stream():
            remaining = maximum - len(body)
            if len(chunk) > remaining:
                raise HTTPException(413, "网页源代码请求过大")
            body.extend(chunk)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, "请求格式无效") from exc
    try:
        payload = json.loads(
            body.decode("utf-8"),
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {value}")),
        )
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    html = payload.get("html")
    if not isinstance(html, str) or not html.strip():
        raise HTTPException(400, "网页源代码不能为空")
    if len(html.encode("utf-8")) > MANUAL_SOURCE_MAX_BYTES:
        raise HTTPException(413, "网页源代码不能超过 8 MB")
    return payload, html


def external_api_key_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def poller_event_request(request: Request, payload: dict[str, Any]) -> tuple[str, str]:
    event_id = str(request.headers.get("X-Nijidb-Poller-Event-ID", "")).strip()
    if not event_id:
        return "", ""
    if request.headers.get("X-Nijidb-Poller") != "1":
        raise HTTPException(400, "Poller 事件头无效")
    if not re.fullmatch(r"[0-9a-f]{64}", event_id):
        raise HTTPException(400, "Poller 事件 ID 格式无效")
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return event_id, hashlib.sha256(encoded).hexdigest()


def poller_event_receipt(
    conn: sqlite3.Connection, event_id: str, payload_hash: str
) -> dict[str, Any] | None:
    if not event_id:
        return None
    row = conn.execute(
        "SELECT payload_hash,response_json FROM poller_import_receipts WHERE event_id=?",
        (event_id,),
    ).fetchone()
    if not row:
        return None
    if not hmac.compare_digest(str(row["payload_hash"]), payload_hash):
        raise HTTPException(409, "Poller 事件 ID 已用于不同内容")
    try:
        result = json.loads(str(row["response_json"]))
    except (ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise HTTPException(500, "Poller 导入回执损坏") from exc
    return result if isinstance(result, dict) else None


def save_poller_event_receipt(
    conn: sqlite3.Connection,
    event_id: str,
    payload_hash: str,
    response: dict[str, Any],
    created_at: str,
) -> None:
    if event_id:
        conn.execute(
            "INSERT INTO poller_import_receipts(event_id,payload_hash,response_json,created_at) VALUES (?,?,?,?)",
            (event_id, payload_hash, json.dumps(response, ensure_ascii=False), created_at),
        )


def external_api_key_matches(resource: str, supplied: str) -> bool:
    supplied = str(supplied or "").strip()
    if not supplied or len(supplied) > 256:
        return False
    stored = external_api_key_record(resource)
    if stored:
        return hmac.compare_digest(external_api_key_digest(supplied), stored["key_hash"])
    config = EXTERNAL_INGEST_KEY_CONFIG.get(resource)
    expected = os.getenv(config["env_name"], "").strip() if config else ""
    return bool(expected) and hmac.compare_digest(supplied, expected)


def external_api_key_config(resource: str) -> dict[str, str]:
    config = EXTERNAL_INGEST_KEY_CONFIG.get(resource)
    if not config:
        raise HTTPException(404, "外部 API 资源不存在")
    return config


def external_api_key_record(resource: str) -> dict[str, str] | None:
    with db() as conn:
        row = conn.execute(
            "SELECT resource, key_hash, created_at, updated_at FROM external_api_keys WHERE resource = ?",
            (resource,),
        ).fetchone()
    return dict(row) if row else None


def external_api_key_status(resource: str) -> dict[str, Any]:
    config = external_api_key_config(resource)
    stored = external_api_key_record(resource)
    if stored:
        return {"configured": True, "source": "database", "updated_at": stored["updated_at"]}
    configured = bool(os.getenv(config["env_name"], "").strip())
    return {
        "configured": configured,
        "source": "environment" if configured else "none",
        "updated_at": None,
    }


def generate_external_api_key(resource: str) -> dict[str, Any]:
    config = external_api_key_config(resource)
    value = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        existing = conn.execute(
            "SELECT created_at FROM external_api_keys WHERE resource = ?", (resource,)
        ).fetchone()
        conn.execute(
            """INSERT INTO external_api_keys(resource, key_hash, created_at, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(resource) DO UPDATE SET
                 key_hash = excluded.key_hash,
                 updated_at = excluded.updated_at""",
            (resource, external_api_key_digest(value), existing["created_at"] if existing else now, now),
        )
    log_database_activity("security", f"生成外部{config['label']} API 密钥")
    return {"key": value, "created_at": existing["created_at"] if existing else now, "updated_at": now}


def require_external_ingest_key(request: Request, env_name: str, resource_label: str) -> None:
    supplied = str(request.headers.get("x-nijidb-api-key", "")).strip()
    resource = EXTERNAL_INGEST_RESOURCE_BY_ENV.get(env_name)
    stored = external_api_key_record(resource) if resource else None
    if stored:
        if len(supplied) <= 256 and supplied and hmac.compare_digest(
            external_api_key_digest(supplied), stored["key_hash"]
        ):
            return
        raise HTTPException(401, "API Key 无效")
    expected = os.getenv(env_name, "").strip()
    if not expected:
        raise HTTPException(503, f"远程{resource_label}导入未配置")
    if len(supplied) > 256 or not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "API Key 无效")


def require_remote_news_ingest_key(request: Request) -> None:
    # Keep the original helper and error text for the existing news worker.
    require_external_ingest_key(request, REMOTE_NEWS_INGEST_API_KEY_ENV, "新闻")


async def read_external_ingest_request(request: Request, resource_label: str) -> dict[str, Any]:
    content_length = request.headers.get("content-length", "")
    try:
        if content_length and int(content_length) > REMOTE_NEWS_INGEST_MAX_BYTES:
            raise HTTPException(413, f"远程{resource_label}导入请求过大")
    except ValueError:
        pass
    body = bytearray()
    try:
        async for chunk in request.stream():
            remaining = REMOTE_NEWS_INGEST_MAX_BYTES - len(body)
            if len(chunk) > remaining:
                raise HTTPException(413, f"远程{resource_label}导入请求不能超过 8 MB")
            body.extend(chunk)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, "请求格式无效") from exc
    try:
        payload = json.loads(
            body.decode("utf-8"),
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {value}")),
        )
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError, RecursionError) as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    return payload


async def read_remote_news_request(request: Request) -> dict[str, Any]:
    return await read_external_ingest_request(request, "新闻")


def remote_news_integer(value: Any, field: str, maximum: int) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, bool) or (
        isinstance(value, float) and (not math.isfinite(value) or not value.is_integer())
    ):
        raise HTTPException(400, f"{field}格式无效")
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(400, f"{field}格式无效") from exc
    if number < 0 or number > maximum:
        raise HTTPException(400, f"{field}超出范围")
    return number


def remote_news_image(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise HTTPException(400, "新闻图片格式无效")
    kind = str(value.get("kind") or "remote").strip().lower()
    if kind != "remote":
        raise HTTPException(400, "远程导入只能写入 remote 新闻图片")
    for field in ("path", "asset_path", "local_path", "thumbnail_path"):
        if str(value.get(field) or "").strip():
            message = (
                "远程导入不接受本地图片路径"
                if field == "local_path"
                else f"远程导入不接受本地图片路径（{field}）"
            )
            raise HTTPException(400, message)
    source_url = str(value.get("source_url") or "").strip()
    if len(source_url) > 2000:
        raise HTTPException(400, "新闻图片来源地址过长")
    if not valid_external_url(source_url):
        raise HTTPException(400, "新闻图片来源地址必须是无凭据且不带片段的 HTTPS 地址")
    parsed_source_url = urlparse(source_url)
    if (
        parsed_source_url.scheme != "https"
        or parsed_source_url.fragment
        or parsed_source_url.hostname not in OFFICIAL_IMAGE_HOSTS
        or not is_allowed_official_image_url(source_url)
    ):
        raise HTTPException(400, "新闻图片来源地址必须是白名单内无凭据且不带片段的 HTTPS 地址")
    public_url = str(value.get("public_url") or "").strip()
    if public_url:
        if not R2_PUBLIC_BASE_URL:
            raise HTTPException(503, "R2 公开地址未配置")
        if len(public_url) > 2000 or not valid_r2_public_image_url(public_url):
            raise HTTPException(400, "新闻图片公开地址必须位于当前实例的 R2 图片地址下")
    alt_text = str(value.get("alt_text") or "").strip()
    if len(alt_text) > 500:
        raise HTTPException(400, "新闻图片说明过长")
    sha256 = str(value.get("sha256") or "").strip().lower()
    if sha256 and not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise HTTPException(400, "新闻图片 SHA-256 格式无效")
    return {
        "kind": "remote",
        "source_url": source_url,
        "public_url": public_url,
        "alt_text": alt_text,
        "width": remote_news_integer(value.get("width"), "图片宽度", 100000),
        "height": remote_news_integer(value.get("height"), "图片高度", 100000),
        "bytes": remote_news_integer(value.get("bytes"), "图片大小", REMOTE_NEWS_INGEST_MAX_IMAGE_BYTES),
        "sha256": sha256,
    }


def remote_news_record(payload: dict[str, Any]) -> dict[str, Any]:
    article = payload.get("article", payload)
    if not isinstance(article, dict):
        raise HTTPException(400, "新闻内容格式无效")
    source = str(article.get("source") or "").strip().lower()
    if source not in NEWS_SOURCES:
        raise HTTPException(400, "新闻来源类型无效")
    page_name = str(article.get("page_name") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", page_name):
        raise HTTPException(400, "新闻页面名称格式无效")
    source_url = str(article.get("source_url") or "").strip()
    try:
        source_url = validate_news_url(source_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        source_host = urlparse(source_url).hostname
    except ValueError as exc:
        raise HTTPException(400, "新闻来源地址无效") from exc
    if source_host not in REMOTE_NEWS_SOURCE_HOSTS[source]:
        raise HTTPException(400, "新闻来源地址与来源类型不匹配")
    expected_id = news_id(source, page_name, source_url)
    supplied_id = str(article.get("id") or "").strip()
    record_id = expected_id
    if supplied_id:
        if not re.fullmatch(r"[0-9a-f]{16}", supplied_id):
            raise HTTPException(400, "新闻 ID 格式无效")
        if supplied_id != expected_id:
            # source_url is an editable field. Allow a worker to update the
            # stable existing article ID when an administrator changed only
            # that field, but never let it overwrite an unrelated article.
            with db() as conn:
                existing = conn.execute(
                    "SELECT id, source, page_name FROM news_articles WHERE id = ?", (supplied_id,)
                ).fetchone()
                if existing is None:
                    existing = conn.execute(
                        "SELECT id, source, page_name FROM news_articles WHERE source = ? AND page_name = ? ORDER BY updated_at DESC, id LIMIT 1",
                        (source, page_name),
                    ).fetchone()
            if not existing or existing["source"] != source or existing["page_name"] != page_name:
                raise HTTPException(400, "新闻 ID 与来源信息不匹配")
            record_id = str(existing["id"])
    else:
        # The ID is optional in the documented API. Reuse an existing
        # source/page record when it is omitted, otherwise repeated imports
        # would silently create duplicate articles after a source URL changes.
        with db() as conn:
            existing = conn.execute(
                "SELECT id FROM news_articles WHERE source = ? AND page_name = ? ORDER BY updated_at DESC, id LIMIT 1",
                (source, page_name),
            ).fetchone()
        if existing:
            record_id = str(existing["id"])

    title = str(article.get("title") or "").strip()
    if not title:
        raise HTTPException(400, "新闻标题不能为空")
    if len(title) > 500:
        raise HTTPException(400, "新闻标题过长")
    published_raw = str(article.get("published_at") or "").strip()
    published_at = normalize_news_date(published_raw)
    if published_raw and not published_at:
        raise HTTPException(400, "发布日期格式无效")
    category = str(article.get("category") or "").strip()
    if len(category) > 100:
        raise HTTPException(400, "新闻分类过长")
    summary = str(article.get("summary") or "").strip()
    body_markdown = str(article.get("body_markdown") or "")
    if len(body_markdown.encode("utf-8")) > 500000:
        raise HTTPException(400, "新闻正文不能超过 500 KB")
    tags = article.get("tags", [])
    if not isinstance(tags, list) or len(tags) > 64 or any(not isinstance(tag, str) for tag in tags):
        raise HTTPException(400, "新闻标签格式无效")
    source_hash = str(article.get("source_hash") or "").strip()
    if len(source_hash) > 256:
        raise HTTPException(400, "新闻来源摘要过长")

    record: dict[str, Any] = {
        "id": record_id,
        "source": source,
        "page_name": page_name,
        "title": title,
        "published_at": published_at,
        "category": category,
        "tags": tags,
        "summary": truncate_news_summary(summary),
        "body_markdown": body_markdown,
        "source_url": source_url,
        "source_file": "",
        "source_hash": source_hash,
    }
    if "images" in article:
        images = article.get("images")
        if not isinstance(images, list) or len(images) > REMOTE_NEWS_INGEST_MAX_IMAGES:
            raise HTTPException(400, "新闻图片数量超出限制")
        normalized_images = [remote_news_image(image) for image in images]
        image_sources = [image["source_url"] for image in normalized_images]
        if len(set(image_sources)) != len(image_sources):
            raise HTTPException(400, "新闻图片来源地址不能重复")
        record["images"] = normalized_images
    return record


def remote_ingest_text(value: Any, field: str, maximum: int, *, strip: bool = True) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple, set)):
        raise HTTPException(400, f"{field}格式无效")
    result = str(value)
    if strip:
        result = result.strip()
    if len(result.encode("utf-8")) > maximum:
        raise HTTPException(400, f"{field}过长")
    return result


def remote_ingest_url(value: Any, field: str, maximum: int = 2000) -> str:
    result = remote_ingest_text(value, field, maximum)
    if result and not valid_external_url(result):
        raise HTTPException(400, f"{field}必须是无凭据的 HTTP/HTTPS 地址")
    return result


def remote_ingest_json_value(value: Any, field: str, expected_type: type, default: Any) -> Any:
    if value in (None, ""):
        return default
    parsed = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise HTTPException(400, f"{field}格式无效") from exc
    if not isinstance(parsed, expected_type):
        raise HTTPException(400, f"{field}格式无效")
    return parsed


def remote_music_tracks(article: dict[str, Any]) -> list[dict[str, Any]]:
    value = article.get("tracks", article.get("tracklist", article.get("tracks_json", [])))
    source = remote_ingest_json_value(value, "曲目", list, [])
    if len(source) > REMOTE_MUSIC_INGEST_MAX_TRACKS:
        raise HTTPException(400, f"曲目数量不能超过 {REMOTE_MUSIC_INGEST_MAX_TRACKS} 条")
    tracks: list[dict[str, Any]] = []
    for index, item in enumerate(source, start=1):
        if not isinstance(item, dict):
            raise HTTPException(400, f"第 {index} 条曲目格式无效")
        credits_value = remote_ingest_json_value(item.get("credits", {}), f"第 {index} 条曲目作词作曲信息", dict, {})
        credits: dict[str, str] = {}
        for key, value in credits_value.items():
            credit_key = remote_ingest_text(key, f"第 {index} 条曲目作词作曲字段", 200)
            credit_value = remote_ingest_text(value, f"第 {index} 条曲目作词作曲内容", 1000)
            if credit_key:
                credits[credit_key] = credit_value
        number = remote_news_integer(item.get("number", index), f"第 {index} 条曲目编号", 9999)
        tracks.append(
            {
                "disc": remote_ingest_text(item.get("disc"), f"第 {index} 条曲目碟片名称", 200),
                "number": number,
                "title": remote_ingest_text(item.get("title"), f"第 {index} 条曲目标题", 1000),
                "credits": credits,
            }
        )
    return tracks


def remote_music_specs(article: dict[str, Any]) -> dict[str, str]:
    value = article.get("specs", article.get("spec", article.get("spec_json", {})))
    source = remote_ingest_json_value(value, "规格", dict, {})
    specs: dict[str, str] = {}
    for key, value in source.items():
        spec_key = remote_ingest_text(key, "规格字段", 200)
        spec_value = remote_ingest_text(value, "规格内容", 4000)
        if spec_key:
            specs[spec_key] = spec_value
    return specs


def remote_music_extras(article: dict[str, Any]) -> list[dict[str, Any]]:
    value = article.get("extras", article.get("extras_json", []))
    source = remote_ingest_json_value(value, "特典信息", list, [])
    if len(source) > REMOTE_MUSIC_INGEST_MAX_EXTRAS:
        raise HTTPException(400, f"特典信息数量不能超过 {REMOTE_MUSIC_INGEST_MAX_EXTRAS} 条")
    extras: list[dict[str, Any]] = []
    for index, item in enumerate(source, start=1):
        if not isinstance(item, dict):
            raise HTTPException(400, f"第 {index} 条特典信息格式无效")
        extra_type = remote_ingest_text(item.get("type"), f"第 {index} 条特典信息类型", 50) or "notice"
        if extra_type not in {"bonus", "notice", "link"}:
            raise HTTPException(400, f"第 {index} 条特典信息类型无效")
        entry_value = item.get("entries", [])
        entries = remote_ingest_json_value(entry_value, f"第 {index} 条特典信息条目", list, [])
        if len(entries) > 256:
            raise HTTPException(400, f"第 {index} 条特典信息条目过多")
        normalized_entries = [remote_ingest_text(entry, f"第 {index} 条特典信息条目", 2000) for entry in entries]
        extra: dict[str, Any] = {
            "type": extra_type,
            "title": remote_ingest_text(item.get("title"), f"第 {index} 条特典信息标题", 500),
            "entries": normalized_entries,
        }
        if extra_type == "link":
            extra["url"] = remote_ingest_url(item.get("url"), f"第 {index} 条特典信息链接")
            if not extra["url"]:
                raise HTTPException(400, f"第 {index} 条特典信息链接不能为空")
        extras.append(extra)
    return extras


def remote_music_record(payload: dict[str, Any]) -> dict[str, Any]:
    release = payload.get("release", payload)
    if not isinstance(release, dict):
        raise HTTPException(400, "音乐发行内容格式无效")
    release_id = remote_ingest_text(release.get("id"), "音乐发行 ID", 128)
    if not release_id or not REMOTE_INGEST_ID_PATTERN.fullmatch(release_id):
        raise HTTPException(400, "音乐发行 ID 格式无效")
    title = remote_ingest_text(release.get("title"), "音乐发行标题", 1000)
    if not title:
        raise HTTPException(400, "音乐发行标题不能为空")
    detail_html = remote_ingest_text(release.get("detail_html"), "音乐发行详情 HTML", 2 * 1024 * 1024, strip=False)
    cover_url = remote_ingest_url(release.get("cover_url"), "音乐发行封面地址")
    record: dict[str, Any] = {
        "id": release_id,
        "title": title,
        "subtitle": remote_ingest_text(release.get("subtitle"), "音乐发行副标题", 1000),
        "artist": remote_ingest_text(release.get("artist"), "音乐发行艺术家", 1000),
        "release_date": remote_ingest_text(release.get("release_date"), "音乐发行日期", 200),
        "price": remote_ingest_text(release.get("price"), "音乐发行价格", 500),
        "cover_url": cover_url,
        "detail_html": detail_html,
        "source_url": remote_ingest_url(release.get("source_url"), "音乐发行来源地址"),
        "tracks_json": json.dumps(remote_music_tracks(release), ensure_ascii=False),
        "spec_json": json.dumps(remote_music_specs(release), ensure_ascii=False),
        "extras_json": json.dumps(remote_music_extras(release), ensure_ascii=False),
        "position": 999999,
    }
    position = release.get("position")
    if position not in (None, ""):
        record["position"] = remote_news_integer(position, "音乐发行排序", 1_000_000_000)
    record["fingerprint"] = release_fingerprint(record)
    return record


def external_program_id(value: Any, field: str) -> str:
    if value in (None, ""):
        return ""
    result = remote_ingest_text(value, field, 128)
    if not REMOTE_INGEST_ID_PATTERN.fullmatch(result):
        raise HTTPException(400, f"{field}格式无效")
    return result


def remote_program_payload(payload: dict[str, Any]) -> dict[str, Any]:
    raw_program = payload.get("program") if isinstance(payload.get("program"), dict) else payload
    if not isinstance(raw_program, dict):
        raise HTTPException(400, "节目内容格式无效")
    scope = str(payload.get("_program_scope") or "").strip().lower()
    if scope not in {"", "main", "主节目", "主节目组"}:
        raise HTTPException(400, "外部节目导入只接受主节目组 JSON")
    raw_options = payload.get("import_options", {})
    if raw_options is None:
        raw_options = {}
    if not isinstance(raw_options, dict):
        raise HTTPException(400, "import_options 必须是对象")
    # The external API deliberately ignores target IDs supplied by the caller.
    # Existing records are selected only by the source IDs in the payload.
    normalized: dict[str, Any] = dict(payload)
    normalized["_program_scope"] = "main"
    normalized["import_options"] = {
        "schedule_mode": raw_options.get("schedule_mode", "individual"),
        "target_mode": "new",
        "target_program_id": "",
        "target_parent_program_id": "",
    }
    program = dict(raw_program)
    if "id" in program:
        external_program_id(program.get("id"), "主节目 ID")
    normalized["program"] = program
    subprograms = normalized.get("subprograms", [])
    if subprograms is None:
        subprograms = []
    if not isinstance(subprograms, list) or len(subprograms) > REMOTE_PROGRAM_INGEST_MAX_SUBPROGRAMS:
        raise HTTPException(400, "子节目数量超出限制")
    normalized_subprograms: list[dict[str, Any]] = []
    for index, raw_subprogram in enumerate(subprograms, start=1):
        if not isinstance(raw_subprogram, dict):
            raise HTTPException(400, f"第 {index} 个子节目格式无效")
        child = dict(raw_subprogram)
        child_program = child.get("program") if isinstance(child.get("program"), dict) else child
        if not isinstance(child_program, dict):
            raise HTTPException(400, f"第 {index} 个子节目缺少 program 对象")
        child_program = dict(child_program)
        if "id" in child_program:
            external_program_id(child_program.get("id"), f"第 {index} 个子节目 ID")
        child["program"] = child_program
        normalized_subprograms.append(child)
    normalized["subprograms"] = normalized_subprograms
    return normalized


def reject_external_program_local_images(payload: dict[str, Any]) -> None:
    raw_program = payload.get("program") if isinstance(payload.get("program"), dict) else payload
    entries: list[tuple[dict[str, Any], Any]] = []
    root_occurrences = payload.get("occurrences")
    if root_occurrences is None:
        root_occurrences = payload.get("episodes", raw_program.get("occurrences", []))
    entries.append((raw_program, root_occurrences))
    for raw_subprogram in payload.get("subprograms", []):
        if not isinstance(raw_subprogram, dict):
            continue
        child_program = raw_subprogram.get("program") if isinstance(raw_subprogram.get("program"), dict) else raw_subprogram
        child_occurrences = raw_subprogram.get("occurrences")
        if child_occurrences is None:
            child_occurrences = child_program.get("episodes", child_program.get("occurrences", []))
        if isinstance(child_program, dict):
            entries.append((child_program, child_occurrences))
    for _, occurrences in entries:
        if not isinstance(occurrences, list):
            continue
        for occurrence in occurrences:
            if not isinstance(occurrence, dict) or not isinstance(occurrence.get("images"), list):
                continue
            for image in occurrence["images"]:
                if not isinstance(image, dict):
                    continue
                for field in ("path", "asset_path", "local_path", "thumbnail_path"):
                    if str(image.get(field) or "").strip():
                        raise HTTPException(400, f"外部节目 API 不接受本地图片路径（{field}）")


def apply_external_program_ids(
    conn: sqlite3.Connection,
    entries: list[dict[str, Any]],
    prepared: list[dict[str, Any]],
) -> None:
    """Keep source IDs stable for external upserts without accepting a target override."""
    if not prepared or len(prepared) != len(entries):
        raise ValueError("节目导入内容无效")
    old_root_id = prepared[0]["program"]["id"]
    root_source_id = entries[0]["source_program_id"]
    if root_source_id and not prepared[0]["overwrite"]:
        conflict = conn.execute("SELECT id FROM programs WHERE id = ?", (root_source_id,)).fetchone()
        if conflict:
            raise ValueError("主节目 ID 已被其他节目占用")
        prepared[0]["program"]["id"] = root_source_id
    root_id = prepared[0]["program"]["id"]
    seen_ids = {root_id}
    for index, (entry, prepared_entry) in enumerate(zip(entries[1:], prepared[1:]), start=1):
        if prepared_entry["program"].get("parent_id") == old_root_id:
            prepared_entry["program"]["parent_id"] = root_id
        source_id = entry["source_program_id"]
        if not source_id or prepared_entry["overwrite"]:
            seen_ids.add(prepared_entry["program"]["id"])
            continue
        if source_id in seen_ids:
            raise ValueError(f"第 {index} 个子节目 ID 与其他节目重复")
        conflict = conn.execute("SELECT id FROM programs WHERE id = ?", (source_id,)).fetchone()
        if conflict:
            raise ValueError(f"第 {index} 个子节目 ID 已被其他节目占用")
        prepared_entry["program"]["id"] = source_id
        seen_ids.add(source_id)


def remote_collabo_image(value: Any, index: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise HTTPException(400, f"第 {index} 张联动立绘格式无效")
    for field in ("path", "asset_path", "local_path", "thumbnail_path"):
        if str(value.get(field) or "").strip():
            raise HTTPException(400, f"外部联动 API 不接受本地图片路径（{field}）")
    source_url = remote_ingest_url(value.get("source_url"), f"第 {index} 张联动立绘来源地址")
    public_url = remote_ingest_url(value.get("public_url"), f"第 {index} 张联动立绘 R2 地址")
    if public_url and not valid_r2_public_image_url(public_url):
        raise HTTPException(400, f"第 {index} 张联动立绘 R2 地址必须位于当前实例的图片地址下")
    url = remote_ingest_url(value.get("url") or public_url or source_url, f"第 {index} 张联动立绘地址")
    if not url:
        raise HTTPException(400, f"第 {index} 张联动立绘需要填写图片地址")
    sha256 = remote_ingest_text(value.get("sha256"), f"第 {index} 张联动立绘 SHA-256", 64).lower()
    if sha256 and not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise HTTPException(400, f"第 {index} 张联动立绘 SHA-256 格式无效")
    result: dict[str, Any] = {
        "url": url,
        "source_url": source_url,
        "public_url": public_url,
        "source_page": remote_ingest_url(value.get("source_page"), f"第 {index} 张联动立绘来源页面地址"),
        "source_title": remote_ingest_text(value.get("source_title"), f"第 {index} 张联动立绘来源标题", 500),
        "caption": remote_ingest_text(value.get("caption"), f"第 {index} 张联动立绘说明", 2000),
        "alt": remote_ingest_text(value.get("alt"), f"第 {index} 张联动立绘替代文本", 500),
        "width": remote_news_integer(value.get("width"), f"第 {index} 张联动立绘宽度", 100000),
        "height": remote_news_integer(value.get("height"), f"第 {index} 张联动立绘高度", 100000),
        "bytes": remote_news_integer(value.get("bytes"), f"第 {index} 张联动立绘大小", REMOTE_NEWS_INGEST_MAX_IMAGE_BYTES),
        "sha256": sha256,
        "kind": remote_ingest_text(value.get("kind"), f"第 {index} 张联动立绘类型", 50) or "remote",
    }
    if value.get("id") not in (None, ""):
        result["id"] = remote_ingest_text(value.get("id"), f"第 {index} 张联动立绘 ID", 128)
    return result


def remote_collabo_id(value: Any) -> str:
    result = remote_ingest_text(value, "联动记录 ID", 64)
    if not re.fullmatch(r"[a-fA-F0-9]{16,64}", result):
        raise HTTPException(400, "联动记录 ID 格式无效")
    return result.lower()


def remote_collabo_record(payload: dict[str, Any]) -> dict[str, Any]:
    item = payload.get("item", payload.get("collabo", payload))
    if not isinstance(item, dict):
        raise HTTPException(400, "联动立绘内容格式无效")
    record = dict(item)
    requested_id = remote_collabo_id(record.get("id")) if record.get("id") not in (None, "") else ""
    source_id = remote_ingest_text(record.get("source_id"), "联动来源 ID", 256)
    if requested_id:
        record["id"] = requested_id.lower()
    elif source_id:
        record["id"] = hashlib.sha256(f"nijidb-collabo:{source_id}".encode("utf-8")).hexdigest()[:16]
    if "images" in record:
        images = record.get("images")
        if not isinstance(images, list) or len(images) > REMOTE_COLLABO_INGEST_MAX_IMAGES:
            raise HTTPException(400, "联动立绘图片数量超出限制")
        record["images"] = [remote_collabo_image(image, index) for index, image in enumerate(images, start=1)]
    return record


def external_ingest_api_docs() -> dict[str, Any]:
    key_statuses = {
        resource: external_api_key_status(resource) for resource in EXTERNAL_INGEST_KEY_CONFIG
    }
    return {
        "header": "X-Nijidb-API-Key",
        "content_type": "application/json",
        "notes": [
            "每个资源使用独立密钥；管理员生成的密钥哈希保存在数据卷，明文只在生成或轮换时显示一次。",
            "没有管理员生成的数据库密钥时，接口才使用对应环境变量中的密钥。",
            "请求只允许新增或按资源 ID 更新，不接受数据库文件、数据库路径或管理员 Cookie。",
            "图片应先由外部任务上传到当前实例的 R2，再把 public_url 写入请求；未归档图片可以保留 source_url。",
        ],
        "resources": [
            {
                "id": "music",
                "label": "音乐档案（兼容导入）",
                "method": "POST",
                "path": "/api/ingest/music",
                "key_env": REMOTE_MUSIC_INGEST_API_KEY_ENV,
                "configured": key_statuses["music"]["configured"],
                "key_source": key_statuses["music"]["source"],
                "key_updated_at": key_statuses["music"]["updated_at"],
                "description": "兼容已有音乐导入客户端；新音乐监控 worker 使用独立的“音乐监控”密钥。",
                "fields": [
                    {"name": "release.id", "required": True, "description": "稳定的发行 ID，只能使用字母、数字、下划线和连字符。"},
                    {"name": "release.title", "required": True, "description": "发行标题。"},
                    {"name": "release.subtitle / artist / release_date / price", "required": False, "description": "发行基本资料。"},
                    {"name": "release.cover_url", "required": False, "description": "封面 HTTP/HTTPS 地址，推荐使用 R2 公开地址。"},
                    {"name": "release.detail_html", "required": False, "description": "详情 HTML；前端显示时会再次清理。"},
                    {"name": "release.source_url", "required": False, "description": "来源页面 HTTP/HTTPS 地址。"},
                    {"name": "release.tracks / specs / extras", "required": False, "description": "曲目数组、规格对象和特典数组。"},
                    {"name": "release.position", "required": False, "description": "可选排序值；省略时保留原值，新发行排到最前。"},
                ],
                "example": {
                    "release": {
                        "id": "cd_external_001",
                        "title": "外部同步的音乐发行",
                        "subtitle": "初回限定版",
                        "artist": "虹ヶ咲学園スクールアイドル同好会",
                        "release_date": "2026-09-20",
                        "price": "¥3,300",
                        "cover_url": "https://images.example.com/images/music/cd_external_001.jpg",
                        "detail_html": "<p>发行详情。</p>",
                        "source_url": "https://www.example.com/music/cd_external_001",
                        "tracks": [{"disc": "", "number": 1, "title": "曲目标题", "credits": {}}],
                        "specs": {"规格": "CD"},
                        "extras": [],
                    }
                },
            },
            {
                "id": "music_worker",
                "label": "音乐监控",
                "method": "POST",
                "path": "/api/ingest/music-worker",
                "key_env": REMOTE_MUSIC_POLLER_API_KEY_ENV,
                "configured": key_statuses["music_worker"]["configured"],
                "key_source": key_statuses["music_worker"]["source"],
                "key_updated_at": key_statuses["music_worker"]["updated_at"],
                "description": "用于同容器音乐监控 worker 的单发行快照导入；变化时由网站使用保存的 OneBot 配置发送更新通知。",
                "fields": [
                    {"name": "release.id / release.title", "required": True, "description": "官网发行 ID 和标题。"},
                    {"name": "release.subtitle / artist / release_date / price", "required": False, "description": "发行基本资料。"},
                    {"name": "release.cover_url", "required": False, "description": "先归档至本实例 R2 的封面公开地址；原始封面 URL 保存在 worker 独立状态文件中。"},
                    {"name": "release.detail_html", "required": False, "description": "详情 HTML，引用图片使用当前可访问的公开地址。"},
                    {"name": "release.source_url", "required": False, "description": "官网目录详情链接。"},
                    {"name": "release.tracks / specs / extras", "required": False, "description": "曲目数组、规格对象和特典数组。"},
                    {"name": "release.position", "required": False, "description": "Worker 预留为 999999；服务端保留现有顺序，新发行排到最前。"},
                ],
                "example": {
                    "release": {
                        "id": "cd01_9999",
                        "title": "虹咲音乐发行",
                        "artist": "虹ヶ咲学園スクールアイドル同好会",
                        "release_date": "2026年9月20日(日)",
                        "price": "￥3,300",
                        "cover_url": "https://images.alanwanco.xyz/images/cd01_9999.jpg",
                        "detail_html": "<div class=\"box\"><img src=\"https://images.alanwanco.xyz/images/cd01_9999.jpg\"></div>",
                        "source_url": "https://www.lovelive-anime.jp/nijigasaki/cd.php#cd01_9999",
                        "tracks": [{"disc": "", "number": 1, "title": "曲目标题", "credits": {}}],
                        "specs": {"规格": "CD"},
                        "extras": [],
                    }
                },
            },
            {
                "id": "program",
                "label": "节目档案",
                "method": "POST",
                "path": "/api/ingest/program",
                "key_env": REMOTE_PROGRAM_INGEST_API_KEY_ENV,
                "configured": key_statuses["program"]["configured"],
                "key_source": key_statuses["program"]["source"],
                "key_updated_at": key_statuses["program"]["updated_at"],
                "description": "提交一个主节目组的完整 JSON 快照；主节目及子节目按来源 ID 幂等新增或更新。",
                "fields": [
                    {"name": "program.id", "required": False, "description": "稳定的主节目来源 ID；存在时更新，不存在时按此 ID 新增。"},
                    {"name": "program.title / category / format / platform / delivery", "required": True, "description": "节目基本资料；category 为 official 或 personal。"},
                    {"name": "program.periods", "required": True, "description": "排期时期数组，至少包含一段 start_date。"},
                    {"name": "occurrences", "required": False, "description": "完整的单集数组；更新时会替换该节目的现有单集。"},
                    {"name": "subprograms", "required": False, "description": "子节目数组，每项包含 program 和 occurrences。"},
                    {"name": "import_options.schedule_mode", "required": False, "description": "individual（默认）、generated 或 current。目标 ID 等覆盖选项会被忽略。"},
                ],
                "example": {
                    "program": {
                        "id": "program_external_001",
                        "title": "外部同步节目",
                        "category": "personal",
                        "format": "video",
                        "platform": "network",
                        "delivery": "recorded",
                        "periods": [{"start_date": "2026-09-20", "end_date": "", "frequency": "individual", "timezone": "Asia/Tokyo"}],
                        "people": ["成员姓名"],
                        "official_url": "https://www.example.com/program",
                        "description": "节目简介。",
                    },
                    "occurrences": [{"original_date": "2026-09-20", "original_time": "20:00", "status": "scheduled", "images": []}],
                    "subprograms": [],
                },
            },
            {
                "id": "collabo",
                "label": "联动立绘",
                "method": "POST",
                "path": "/api/ingest/collabo",
                "key_env": REMOTE_COLLABO_INGEST_API_KEY_ENV,
                "configured": key_statuses["collabo"]["configured"],
                "key_source": key_statuses["collabo"]["source"],
                "key_updated_at": key_statuses["collabo"]["updated_at"],
                "description": "提交一个联动记录和可选的完整图片数组；推荐使用 source_id 保持外部来源幂等。",
                "fields": [
                    {"name": "item.id", "required": False, "description": "已有记录的 16–64 位十六进制 ID。"},
                    {"name": "item.source_id", "required": False, "description": "外部来源稳定 ID；没有 item.id 时会生成稳定记录 ID。"},
                    {"name": "item.title / date", "required": True, "description": "联动标题和日期（YYYY-MM-DD）。"},
                    {"name": "item.tags / partners / periods / links", "required": False, "description": "角色标签、合作方、时间段和相关链接。"},
                    {"name": "item.images[].url", "required": False, "description": "图片 HTTP/HTTPS 地址；不能填写本地路径。"},
                    {"name": "item.images[].public_url", "required": False, "description": "当前实例 R2 图片公开地址；归档成功后填写。"},
                ],
                "example": {
                    "item": {
                        "source_id": "campaign_external_001",
                        "title": "外部同步联动",
                        "date": "2026-09-20",
                        "date_kind": "announced",
                        "partners": ["合作方"],
                        "tags": ["ayumu"],
                        "collection_status": "complete",
                        "images": [
                            {
                                "url": "https://images.example.com/images/collabo/campaign_external_001.jpg",
                                "source_url": "https://images.example.com/images/collabo/campaign_external_001.jpg",
                                "source_page": "https://www.example.com/campaign_external_001",
                                "public_url": "https://images.example.com/images/collabo/campaign_external_001.jpg",
                                "alt": "联动立绘",
                            }
                        ],
                    }
                },
            },
            {
                "id": "news",
                "label": "官网新闻",
                "method": "POST",
                "path": "/api/ingest/news",
                "key_env": REMOTE_NEWS_INGEST_API_KEY_ENV,
                "configured": key_statuses["news"]["configured"],
                "key_source": key_statuses["news"]["source"],
                "key_updated_at": key_statuses["news"]["updated_at"],
                "description": "提交一篇已经解析的新闻；图片应先归档到 R2，再提交 public_url。",
                "fields": [
                    {"name": "source / page_name / source_url", "required": True, "description": "来源类型、页面名称和受白名单限制的来源地址。"},
                    {"name": "title", "required": True, "description": "新闻标题。"},
                    {"name": "published_at / category / tags / summary", "required": False, "description": "新闻元数据。"},
                    {"name": "body_markdown", "required": False, "description": "Markdown 正文，最多 500 KB。"},
                    {"name": "images[]", "required": False, "description": "remote 图片对象，source_url 必填，public_url 只能是当前实例 R2 地址。"},
                ],
                "example": {
                    "article": {
                        "source": "niji_topics",
                        "page_name": "01_123",
                        "title": "外部同步新闻",
                        "published_at": "2026-09-20",
                        "category": "goods",
                        "tags": ["goods"],
                        "summary": "新闻摘要。",
                        "body_markdown": "新闻正文。",
                        "source_url": "https://www.lovelive-anime.jp/nijigasaki/news/01_123.html",
                        "images": [{"source_url": "https://www.lovelive-anime.jp/nijigasaki/images/01_123.jpg", "public_url": "https://images.example.com/images/news/01_123.jpg"}],
                    }
                },
            },
        ],
    }


def news_listing_url(offset: int) -> str:
    separator = "&" if "?" in NEWS_TOPICS_URL else "?"
    return f"{NEWS_TOPICS_URL}{separator}offset={offset}"


def news_upload_extension(content_type: str, content: bytes, filename: str) -> str | None:
    signatures = (
        (b"\xff\xd8\xff", ".jpg"),
        (b"\x89PNG\r\n\x1a\n", ".png"),
        (b"GIF87a", ".gif"),
        (b"GIF89a", ".gif"),
        (b"BM", ".bmp"),
    )
    for signature, extension in signatures:
        if content.startswith(signature):
            return extension
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp"
    if is_avif_bytes(content):
        return ".avif"
    return None


def collaboration_upload_extension(content_type: str, content: bytes, filename: str) -> str | None:
    extension = news_upload_extension(content_type, content, filename)
    return extension if extension in {".jpg", ".png", ".gif", ".webp", ".bmp"} else None


async def refresh_news_record(
    client: httpx.AsyncClient,
    record_id: str,
    source_url: str,
    listing: dict[str, str] | None = None,
    force: bool = False,
    remote_only: bool = False,
) -> bool:
    with db() as conn:
        old = conn.execute("SELECT * FROM news_articles WHERE id = ?", (record_id,)).fetchone()
        old_images = (
            conn.execute("SELECT * FROM news_images WHERE news_id = ? AND kind = 'remote'", (record_id,)).fetchall()
            if old
            else []
        )
        state = conn.execute("SELECT * FROM news_fetch_state WHERE news_id = ?", (record_id,)).fetchone()
    headers = {}
    if state and state["source_url"] == source_url and not force:
        if state["etag"]:
            headers["If-None-Match"] = state["etag"]
        if state["last_modified"]:
            headers["If-Modified-Since"] = state["last_modified"]
    response = await fetch_news_page(client, source_url, headers)
    timestamp = datetime.now(timezone.utc).isoformat()
    record = None
    if response.status_code != 304:
        record = parse_topic_detail(response.text, source_url, listing)
        if old is None:
            with db() as conn:
                identity_row = conn.execute(
                    "SELECT * FROM news_articles WHERE source = ? AND page_name = ? ORDER BY updated_at DESC, id LIMIT 1",
                    (record.get("source"), record.get("page_name")),
                ).fetchone()
                if identity_row:
                    old = identity_row
                    old_images = conn.execute(
                        "SELECT * FROM news_images WHERE news_id = ? AND kind = 'remote'",
                        (identity_row["id"],),
                    ).fetchall()
                    record_id = str(identity_row["id"])
        original_images = [
            image for image in (record.get("images") or []) if isinstance(image, dict) and image.get("source_url")
        ]
        filtered_images = await filter_news_images(client, original_images)
        filtered_by_source = {str(image.get("source_url")): image for image in filtered_images}
        old_remote_sources = {str(image["source_url"] or "") for image in old_images}
        record["images"] = [
            filtered_by_source.get(str(image["source_url"]))
            or (
                {
                    **image,
                    "width": image.get("width") or 0,
                    "height": image.get("height") or 0,
                    "bytes": 0,
                    "sha256": "",
                    "public_url": "",
                }
                if str(image["source_url"]) in old_remote_sources
                else None
            )
            for image in original_images
        ]
        record["images"] = [image for image in record["images"] if image]
        record["id"] = record_id
        # A manual refresh of an old news.php/AS article never creates a Topics clone.
        if old:
            record.update(source=old["source"], page_name=old["page_name"])
            if not record["published_at"]:
                record["published_at"] = old["published_at"]
    # No DB transaction or global sync lock is held while waiting on the network.
    async with sync_lock:
        with db() as conn:
            changed = upsert_news_record(conn, record, timestamp)[0] if record else False
            if response.status_code == 304:
                conn.execute("UPDATE news_articles SET last_seen_at = ? WHERE id = ?", (timestamp, record_id))
            if remote_only and record and record.get("images"):
                removed = conn.execute(
                    "DELETE FROM news_images WHERE news_id = ? AND kind = 'archive' AND local_path != ''",
                    (record_id,),
                ).rowcount
                changed = changed or bool(removed)
            conn.execute(
                """INSERT INTO news_fetch_state (news_id, source_url, etag, last_modified, checked_at)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT(news_id) DO UPDATE SET source_url=excluded.source_url,
                etag=excluded.etag, last_modified=excluded.last_modified, checked_at=excluded.checked_at""",
                (
                    record_id,
                    source_url,
                    response.headers.get("etag", state["etag"] if state and record is None else ""),
                    response.headers.get("last-modified", state["last_modified"] if state and record is None else ""),
                    timestamp,
                ),
            )
    return changed


async def news_sync_once() -> dict[str, Any]:
    """Revalidate recent Topics details, including edits with unchanged listing titles."""
    if news_run_lock.locked():
        raise HTTPException(409, "新闻检查正在进行，请稍后再试")
    backoff_seconds = official_site_backoff_remaining()
    if backoff_seconds:
        return {
            "discovered_count": 0,
            "changed_count": 0,
            "error": f"官网曾返回 HTTP 403，暂停请求中（剩余约 {backoff_seconds // 60} 分钟）",
            "backoff": True,
            "backoff_seconds": backoff_seconds,
        }
    async with news_run_lock:
        print("[news-sync] started", flush=True)
        discovered_count = changed_count = detail_errors = 0
        changed_news_ids: list[str] = []
        previous_news: dict[str, dict[str, Any] | None] = {}
        error_message = None
        site_checked = False
        try:
            async with httpx.AsyncClient(timeout=30, headers=NEWS_HEADERS, trust_env=False) as client:
                seen_urls: set[str] = set()
                offset = 0
                for _ in range(4):
                    site_checked = True
                    response = await fetch_news_page(client, news_listing_url(offset))
                    clear_official_site_backoff()
                    entries = parse_topic_listing(response.text, NEWS_TOPICS_URL)
                    if not entries:
                        raise ValueError("Topics 页面没有解析到新闻条目")
                    fresh_entries = [entry for entry in entries if entry["source_url"] not in seen_urls]
                    if not fresh_entries:
                        break
                    for entry in fresh_entries:
                        seen_urls.add(entry["source_url"])
                        discovered_count += 1
                        record_id = news_id("niji_topics", entry["page_name"], entry["source_url"])
                        with db() as conn:
                            previous_row = conn.execute(
                                "SELECT * FROM news_articles WHERE id = ?", (record_id,)
                            ).fetchone()
                            if previous_row is None:
                                previous_row = conn.execute(
                                    "SELECT * FROM news_articles WHERE source = ? AND page_name = ? "
                                    "ORDER BY updated_at DESC, id LIMIT 1",
                                    ("niji_topics", entry["page_name"]),
                                ).fetchone()
                                if previous_row is not None:
                                    record_id = str(previous_row["id"])
                            previous = dict(previous_row) if previous_row else None
                            if previous is not None:
                                previous["_images"] = [
                                    dict(image)
                                    for image in conn.execute(
                                        "SELECT * FROM news_images WHERE news_id = ? ORDER BY position, id",
                                        (record_id,),
                                    ).fetchall()
                                ]
                            previous_news[record_id] = previous
                        try:
                            changed = await refresh_news_record(client, record_id, entry["source_url"], entry)
                            if changed:
                                changed_count += 1
                                changed_news_ids.append(record_id)
                        except Exception as exc:
                            detail_errors += 1
                            if note_official_site_403(exc):
                                raise
                            print(f"[news-sync] detail failed {record_id}: {describe_news_fetch_error(exc)}", flush=True)
                    next_offset = topic_next_offset(response.text, offset)
                    if next_offset is None:
                        if len(entries) < 6:
                            break
                        next_offset = offset + len(entries)
                    offset = next_offset
            if detail_errors:
                error_message = f"{detail_errors} 条详情读取失败，下次检查将重试"
        except Exception as exc:
            reason = describe_news_fetch_error(exc)
            backoff_seconds = note_official_site_403(exc)
            if backoff_seconds:
                reason = f"{reason}，已暂停官网请求约 {backoff_seconds // 60} 分钟"
            error_message = f"{reason}，已保留已有新闻"
            print(f"[news-sync] failed: {reason}", flush=True)
        if site_checked:
            await record_official_site_health(not error_message, "官网新闻", error_message or "")
        with db() as conn:
            conn.execute(
                "INSERT INTO news_sync_log(checked_at, discovered_count, changed_count, error) VALUES (?, ?, ?, ?)",
                (datetime.now(timezone.utc).isoformat(), discovered_count, changed_count, error_message),
            )
        if changed_news_ids:
            try:
                await notify_news(news_notification_items(changed_news_ids, previous_news), settings())
            except Exception as exc:
                print(f"[news-sync] notification failed: {type(exc).__name__}", flush=True)
        print(f"[news-sync] completed: {changed_count} changed, {discovered_count} topics checked", flush=True)
        backoff_seconds = official_site_backoff_remaining()
        return {
            "discovered_count": discovered_count,
            "changed_count": changed_count,
            "error": error_message,
            "backoff": bool(backoff_seconds),
            "backoff_seconds": backoff_seconds,
        }


async def wait_or_stop(seconds: int) -> None:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def wait_for_setting_or_stop(seconds: int, setting_event: asyncio.Event) -> None:
    stop_task = asyncio.create_task(stop_event.wait())
    setting_task = asyncio.create_task(setting_event.wait())
    try:
        await asyncio.wait(
            {stop_task, setting_task},
            timeout=seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        for task in (stop_task, setting_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(stop_task, setting_task, return_exceptions=True)


async def source_scheduler() -> None:
    while not stop_event.is_set():
        music_settings_event.clear()
        config = normalized_settings(settings())
        if boolean_value(config.get("music_auto_sync"), True):
            await sync_once()
        config = normalized_settings(settings())
        music_settings_event.clear()
        try:
            seconds = max(300, min(MAX_POLL_INTERVAL_MINUTES * 60, int(float(config.get("interval_minutes", "10")) * 60)))
        except (TypeError, ValueError):
            seconds = 600
        await wait_for_setting_or_stop(seconds, music_settings_event)


async def detail_scheduler() -> None:
    music_settings_event.clear()
    await wait_for_setting_or_stop(30, music_settings_event)
    while not stop_event.is_set():
        music_settings_event.clear()
        config = normalized_settings(settings())
        if boolean_value(config.get("music_auto_sync"), True):
            await refresh_deferred_once()
        config = normalized_settings(settings())
        music_settings_event.clear()
        try:
            seconds = max(60, min(MAX_POLL_INTERVAL_MINUTES * 60, int(float(config.get("detail_interval_minutes", "5")) * 60)))
        except (TypeError, ValueError):
            seconds = 300
        await wait_for_setting_or_stop(seconds, music_settings_event)


async def news_scheduler() -> None:
    await wait_or_stop(20)
    while not stop_event.is_set():
        news_settings_event.clear()
        config = settings()
        interval = int(normalized_settings(config)["news_interval_minutes"]) * 60
        with db() as conn:
            last = news_sync_status(conn)
        try:
            elapsed = (
                (datetime.now(timezone.utc) - datetime.fromisoformat(last["checked_at"])).total_seconds()
                if last
                else interval
            )
        except (ValueError, TypeError):
            elapsed = interval
        if boolean_value(config.get("news_auto_sync"), True) and elapsed >= interval and not news_run_lock.locked():
            try:
                await news_sync_once()
            except Exception as exc:
                print(f"[news-sync] scheduler error: {type(exc).__name__}", flush=True)
        # Settings wake the scheduler immediately; short waits also observe shutdown
        # and manual sync timestamps, so neither creates a duplicate run.
        try:
            await asyncio.wait_for(news_settings_event.wait(), timeout=5)
        except asyncio.TimeoutError:
            pass


async def news_slow_refresh_scheduler() -> None:
    """Run the opt-in migration queue at a polite, administrator-controlled pace."""
    await wait_or_stop(45)
    while not stop_event.is_set():
        config = normalized_settings(settings())
        delay = int(config["news_slow_refresh_delay_seconds"])
        if boolean_value(config.get("news_slow_refresh_enabled"), False):
            try:
                result = await news_slow_refresh_once()
                if result.get("busy"):
                    delay = min(delay, 5)
                elif result.get("backoff"):
                    delay = max(30, int(result.get("backoff_seconds") or 300))
                elif not result.get("processed"):
                    delay = 30
            except Exception as exc:
                print(f"[news-slow-refresh] scheduler error: {type(exc).__name__}", flush=True)
                delay = max(delay, 30)
        else:
            delay = 15
        await wait_or_stop(delay)


def next_daily_backup_at(current: datetime) -> datetime:
    return (current + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def next_aired_materialize_at(current: datetime) -> datetime:
    candidate = current.replace(minute=5, second=0, microsecond=0)
    if candidate <= current:
        candidate += timedelta(hours=1)
    return candidate


async def program_materialize_scheduler() -> None:
    while not stop_event.is_set():
        current = datetime.now(JAPAN_TZ)
        next_run = next_aired_materialize_at(current)
        await wait_or_stop(max(1, int((next_run - current).total_seconds())))
        if stop_event.is_set():
            return
        try:
            async with sync_lock:
                count = await asyncio.to_thread(
                    materialize_all_aired_generated_occurrences
                )
            if count:
                print(
                    f"[programs] materialized {count} generated occurrences",
                    flush=True,
                )
        except Exception as exc:  # noqa: BLE001 - scheduler must keep running
            print(
                f"[programs] materialize scheduler error: "
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )


async def database_backup_scheduler() -> None:
    while not stop_event.is_set():
        current = datetime.now(JAPAN_TZ)
        next_run = next_daily_backup_at(current)
        await wait_or_stop(max(1, int((next_run - current).total_seconds())))
        if stop_event.is_set():
            return
        try:
            async with sync_lock:
                backup_path = create_persistent_database_backup("daily")
            print(f"[backup] daily backup created: {backup_path.name}", flush=True)
        except Exception as exc:
            print(f"[backup] daily backup failed: {type(exc).__name__}: {exc}", flush=True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    prune_database_backups()
    try:
        materialized = materialize_all_aired_generated_occurrences()
        if materialized:
            print(f"[programs] materialized {materialized} generated occurrences", flush=True)
    except Exception as exc:  # noqa: BLE001 - startup must not be blocked by this
        print(
            f"[programs] initial materialize failed: "
            f"{type(exc).__name__}: {exc}",
            flush=True,
        )
    source_task = asyncio.create_task(source_scheduler())
    detail_task = asyncio.create_task(detail_scheduler())
    news_task = asyncio.create_task(news_scheduler())
    news_slow_task = asyncio.create_task(news_slow_refresh_scheduler())
    backup_task = asyncio.create_task(database_backup_scheduler())
    materialize_task = asyncio.create_task(program_materialize_scheduler())
    yield
    stop_event.set()
    await asyncio.gather(
        source_task,
        detail_task,
        news_task,
        news_slow_task,
        backup_task,
        materialize_task,
    )


class SafeStaticFiles(StaticFiles):
    def file_response(
        self, full_path: str, stat_result, scope: Any, status_code: int = 200
    ):  # type: ignore[no-untyped-def]
        response = secure_file_response(
            Path(full_path),
            Path(self.directory),
            status_code=status_code,
        )
        if response is None:
            raise HTTPException(404, "文件不存在")
        return response


app = FastAPI(title="Nijigasaki DB", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=6)
app.include_router(create_staff_router(require_api_admin))
app.mount("/media", SafeStaticFiles(directory=str(MEDIA_DIR)), name="media")
if FRONTEND_DIST.is_dir():
    app.mount("/assets", SafeStaticFiles(directory=str(FRONTEND_DIST / "assets")), name="frontend-assets")


def collaboration_asset_target(asset_path: str) -> Path | None:
    relative = image_asset_path(asset_path)
    if not relative:
        return None
    roots: list[Path] = []
    for root in (ILLUSTRATION_RUNTIME_DIR, ILLUSTRATION_DIR):
        resolved = root.resolve()
        if resolved not in {candidate.resolve() for candidate in roots}:
            roots.append(root)
    for root in roots:
        target = (root / relative).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            continue
        if target.is_file():
            return target
    return None


def collaboration_image_url(row: sqlite3.Row | dict[str, Any], thumbnail: bool = False) -> str:
    public_url = str(row["public_url"] or "").strip()
    if public_url and valid_external_url(public_url):
        return public_url
    path_key = "thumbnail_path" if thumbnail else "path"
    local_path = str(row[path_key] or "")
    if local_path:
        target = collaboration_asset_target(local_path)
        if target:
            relative = image_asset_path(local_path)
            if relative:
                return f"/api/collabo/assets/{quote(relative, safe='/')}"
    if thumbnail and str(row["path"] or ""):
        return collaboration_image_url(row, thumbnail=False)
    source_url = str(row["source_url"] or "").strip()
    return source_url if valid_external_url(source_url) else ""


def collaboration_image_payload(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    url = collaboration_image_url(row)
    thumbnail_url = collaboration_image_url(row, thumbnail=True)
    return {
        "id": str(row["id"]),
        "position": row["position"],
        "path": url,
        "asset_path": str(row["path"] or ""),
        "public_url": (
            str(row["public_url"] or "")
            if valid_external_url(row["public_url"])
            else ""
        ),
        "thumbnail_path": str(row["thumbnail_path"] or ""),
        "url": url,
        "thumbnail_url": thumbnail_url,
        "source_url": (
            str(row["source_url"] or "")
            if valid_external_url(row["source_url"])
            else ""
        ),
        "source_page": (
            str(row["source_page"] or "")
            if valid_external_url(row["source_page"])
            else ""
        ),
        "source_title": str(row["source_title"] or ""),
        "caption": str(row["caption"] or ""),
        "alt": str(row["alt"] or ""),
        "width": row["width"],
        "height": row["height"],
        "bytes": row["bytes"],
        "sha256": str(row["sha256"] or ""),
        "kind": str(row["kind"] or ""),
        "score": row["score"],
        "context": str(row["context"] or ""),
        "available": bool(url),
    }


def collaboration_item_payload(conn: sqlite3.Connection, row: sqlite3.Row, detail: bool = False, admin: bool = False) -> dict[str, Any]:
    image_rows = conn.execute(
        "SELECT * FROM collaboration_images WHERE item_id = ? ORDER BY position, id",
        (row["id"],),
    ).fetchall()
    # Image-level review was removed; every stored image is published and can be selected as cover.
    visible_images = image_rows
    image_payloads = [collaboration_image_payload(image) for image in visible_images]
    available_images = [image for image in image_payloads if image["available"]]
    cover = next((image for image in visible_images if image["id"] == row["cover_image_id"]), None)
    if not cover:
        cover = visible_images[0] if visible_images else None
    cover_url = collaboration_image_url(cover) if cover else ""
    thumbnail_url = collaboration_image_url(cover, thumbnail=True) if cover else ""
    payload = {
        "id": str(row["id"]),
        "slug": str(row["slug"]),
        "title": str(row["title"] or ""),
        "date": str(row["date"] or ""),
        "date_kind": str(row["date_kind"] or "first_seen"),
        "partners": text_list(row["partners_json"]),
        "tags": collaboration_tags(row["tags_json"]),
        "periods": normalize_collaboration_periods(row["periods_json"]),
        "credit": str(row["credit"] or ""),
        "note": str(row["note"] or ""),
        "links": normalize_links(row["links_json"]),
        "collection_status": str(row["collection_status"] or "unavailable"),
        "cover_image_id": str(row["cover_image_id"] or ""),
        "cover_url": cover_url,
        "thumbnail_url": thumbnail_url,
        "image_count": len(visible_images),
        "available_image_count": len(available_images),
        "updated_at": row["updated_at"],
    }
    if detail:
        payload["images"] = image_payloads
    return payload


def collaboration_source_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    source = collaboration_source(conn)
    return source if source else {
        "title": "Nijigasaki Collaboration Illustration Archive",
        "site": "Nijigasaki DB",
    }


def collaboration_list_payload(
    conn: sqlite3.Connection,
    q: str = "",
    year: str = "",
    page: int = 1,
    page_size: int = 24,
    admin: bool = False,
    tags: Any = "",
    group: Any = "",
) -> dict[str, Any]:
    rows = collaboration_rows(conn, q, year, tags, group)
    page_size = max(1, min(60, page_size))
    pages = max(1, (len(rows) + page_size - 1) // page_size)
    page = min(max(1, page), pages)
    page_rows = rows[(page - 1) * page_size : page * page_size]
    return {
        "items": [collaboration_item_payload(conn, row, admin=admin) for row in page_rows],
        "total": len(rows),
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "years": collaboration_years(conn),
        "source": collaboration_source_payload(conn),
        "mode": "database",
    }


def collaboration_detail_payload(
    conn: sqlite3.Connection,
    identifier: str,
    q: str = "",
    year: str = "",
    admin: bool = False,
    tags: Any = "",
    group: Any = "",
) -> dict[str, Any]:
    row = find_collaboration(conn, identifier, admin=admin)
    if not row:
        raise HTTPException(404, "联动记录不存在")
    rows = collaboration_rows(conn, q, year, tags, group)
    index = next((index for index, candidate in enumerate(rows) if candidate["id"] == row["id"]), -1)
    previous = collaboration_item_payload(conn, rows[index - 1]) if index > 0 else None
    following = collaboration_item_payload(conn, rows[index + 1]) if index >= 0 and index + 1 < len(rows) else None
    return {
        "item": collaboration_item_payload(conn, row, detail=True, admin=admin),
        "previous": previous,
        "following": following,
        "source": collaboration_source_payload(conn),
        "mode": "database",
    }


def serve_collaboration_asset(asset_path: str) -> FileResponse:
    target = collaboration_asset_target(asset_path)
    if not target:
        raise HTTPException(404, "联动立绘资源不存在")
    for root in (ILLUSTRATION_RUNTIME_DIR, ILLUSTRATION_DIR):
        resolved_root = root.resolve()
        try:
            target.relative_to(resolved_root)
        except ValueError:
            continue
        response = secure_file_response(target, root, media_type=mimetypes.guess_type(target.name)[0])
        if response:
            return response
    raise HTTPException(404, "联动立绘资源不存在")


@app.get("/api/collabo")
async def api_collabo(
    q: str = "", year: str = "", tags: str = "", group: str = "", page: int = 1, page_size: int = 24
) -> dict[str, Any]:
    with db() as conn:
        return collaboration_list_payload(conn, q, year, page, page_size, tags=tags, group=group)


@app.get("/api/collabo/assets/{asset_path:path}", include_in_schema=False)
async def collabo_asset(asset_path: str):
    return serve_collaboration_asset(asset_path)


@app.get("/api/collabo/{identifier}")
async def api_collabo_detail(identifier: str, q: str = "", year: str = "", tags: str = "", group: str = "") -> dict[str, Any]:
    with db() as conn:
        return collaboration_detail_payload(conn, identifier, q, year, tags=tags, group=group)


@app.get("/api/collaboration-illustrations")
async def api_collaboration_illustrations() -> dict[str, Any]:
    with db() as conn:
        rows = conn.execute("SELECT * FROM collaboration_items ORDER BY date DESC, id DESC").fetchall()
        items = {}
        total_images = 0
        for row in rows:
            payload = collaboration_item_payload(conn, row, detail=True)
            images = payload.get("images", [])
            total_images += len(images)
            items[row["id"]] = {
                "status": row["collection_status"],
                "images": images,
            }
        return {
            "available": bool(rows),
            "generated_at": None,
            "items": items,
            "total_images": total_images,
        }


@app.get("/api/collaboration-illustrations/assets/{asset_path:path}", include_in_schema=False)
async def collaboration_illustration_asset(asset_path: str):
    return serve_collaboration_asset(asset_path)


def news_article_payload(conn: sqlite3.Connection, row: sqlite3.Row, detail: bool = False) -> dict[str, Any]:
    image_rows = conn.execute(
        "SELECT id, position, kind, local_path, public_url, source_url, alt_text, width, height, bytes, sha256 FROM news_images WHERE news_id = ? ORDER BY position, id",
        (row["id"],),
    ).fetchall()
    payload = news_summary_payload(row, {str(row["id"]): len(image_rows)}, news_article_tag_ids(conn, str(row["id"])))
    cover = next((image for image in image_rows if news_image_url(image)), None)
    payload["cover_url"] = news_image_url(cover) if cover else ""
    payload["available_image_count"] = sum(1 for image in image_rows if news_image_url(image))
    payload["r2_image_count"] = sum(1 for image in image_rows if valid_r2_public_image_url(image["public_url"]))
    if detail:
        payload.update({
            "body_markdown": clean_news_markdown(row["body_markdown"]),
            "last_seen_at": row["last_seen_at"],
            "source_file": row["source_file"],
            "source_hash": row["source_hash"],
            "manual_fields": decode_json(row["manual_fields_json"], []),
            "images": [news_image_payload(image) for image in image_rows],
            "tag_options": news_tag_catalog(conn),
        })
    return payload


@app.get("/api/news/images/{image_id}", include_in_schema=False)
async def api_news_image(image_id: int):
    with db() as conn:
        image = conn.execute("SELECT * FROM news_images WHERE id = ?", (image_id,)).fetchone()
    if not image:
        raise HTTPException(404, "新闻图片不存在")
    target = news_image_target(image)
    if target:
        local_path = str(image["local_path"] or "")
        root = NEWS_RUNTIME_DIR if local_path.startswith("runtime:") else NEWS_ARCHIVE_DIR
        response = secure_file_response(target, root, media_type=mimetypes.guess_type(target.name)[0])
        if response:
            return response
    public_url = str(image["public_url"] or "").strip()
    if public_url and valid_r2_public_image_url(public_url):
        return RedirectResponse(public_url)
    # Do not turn this endpoint into a proxy or redirect to an official image.
    # The external worker must archive it locally or to R2 first.
    raise HTTPException(404, "新闻图片资源不存在")


@app.get("/api/news")
async def api_news(
    q: str = "", tags: str = "", source: str = "", page: int = 1, page_size: int = 24, tag: str = ""
) -> dict[str, Any]:
    tags = tags or tag
    page = max(1, page)
    page_size = max(6, min(60, page_size))
    with db() as conn:
        rows = news_query_rows(conn, q, tags, source)
        total = len(rows)
        page_count = max(1, (total + page_size - 1) // page_size)
        page = min(page, page_count)
        page_rows = rows[(page - 1) * page_size : page * page_size]
        image_counts = {
            str(row["news_id"]): row["count"]
            for row in conn.execute("SELECT news_id, COUNT(*) AS count FROM news_images GROUP BY news_id").fetchall()
        }
        article_ids = [row["id"] for row in page_rows]
        covers: dict[str, sqlite3.Row] = {}
        available_counts: dict[str, int] = {}
        r2_counts: dict[str, int] = {}
        if article_ids:
            placeholders = ",".join("?" for _ in article_ids)
            for image in conn.execute(
                f"SELECT * FROM news_images WHERE news_id IN ({placeholders}) ORDER BY position, id",
                article_ids,
            ).fetchall():
                article_key = str(image["news_id"])
                if news_image_url(image):
                    available_counts[article_key] = available_counts.get(article_key, 0) + 1
                    if valid_r2_public_image_url(image["public_url"]):
                        r2_counts[article_key] = r2_counts.get(article_key, 0) + 1
                    if article_key not in covers:
                        covers[article_key] = image
        tag_catalog = news_tag_catalog(conn)
        payloads = []
        for row in page_rows:
            payload = news_summary_payload(row, image_counts, news_article_tag_ids(conn, str(row["id"])))
            cover = covers.get(str(row["id"]))
            payload["cover_url"] = news_image_url(cover) if cover else ""
            payload["available_image_count"] = available_counts.get(str(row["id"]), 0)
            payload["r2_image_count"] = r2_counts.get(str(row["id"]), 0)
            payloads.append(payload)
        last = news_sync_status(conn)
        source_rows = news_query_rows(conn, q, tags)
    return {
        "items": payloads,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": page_count,
        "q": q,
        "tags": clean_tag_values(tags),
        "source": source if source in NEWS_SOURCES or source in NEWS_SOURCE_GROUPS else "",
        "tag_options": news_tag_counts(rows, tag_catalog),
        "tag_catalog": tag_catalog,
        "source_options": [
            {
                "name": group,
                "label": NEWS_SOURCE_LABELS[group],
                "count": sum(1 for row in source_rows if row["source"] in members),
            }
            for group, members in NEWS_SOURCE_GROUPS.items()
        ],
        "last_sync": last,
    }


@app.get("/api/news/{news_id}")
async def api_news_detail(news_id: str, q: str = "", tags: str = "", source: str = "", tag: str = "") -> dict[str, Any]:
    tags = tags or tag
    with db() as conn:
        article = conn.execute("SELECT * FROM news_articles WHERE id = ?", (news_id,)).fetchone()
        if not article:
            raise HTTPException(404, "新闻不存在")
        rows = news_query_rows(conn, q, tags, source)
        index = next((index for index, row in enumerate(rows) if row["id"] == news_id), -1)
        previous = rows[index - 1] if index > 0 else None
        following = rows[index + 1] if index >= 0 and index + 1 < len(rows) else None
        article_payload = news_article_payload(conn, article, detail=True)
        previous_payload = news_article_payload(conn, previous) if previous else None
        following_payload = news_article_payload(conn, following) if following else None
    return {
        "article": article_payload,
        "previous": previous_payload,
        "following": following_payload,
        "filter": {
            "q": q,
            "tags": clean_tag_values(tags),
            "source": source if source in NEWS_SOURCES or source in NEWS_SOURCE_GROUPS else "",
        },
    }


@app.get("/api/releases")
async def api_releases(q: str = "") -> dict[str, Any]:
    with db() as conn:
        releases = conn.execute("SELECT * FROM releases WHERE title LIKE ? OR artist LIKE ? ORDER BY position", (f"%{q}%", f"%{q}%")).fetchall()
        last = conn.execute("SELECT * FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
    return {"releases": [release_summary(row) for row in releases], "last": dict(last) if last else None, "q": q, "source_url": SOURCE_URL}


@app.get("/api/releases/{release_id}")
async def api_release_detail(release_id: str) -> dict[str, Any]:
    with db() as conn:
        release = conn.execute("SELECT * FROM releases WHERE id = ?", (release_id,)).fetchone()
        previous = conn.execute("SELECT id, title FROM releases WHERE position < ? ORDER BY position DESC LIMIT 1", (release["position"],)).fetchone() if release else None
        following = conn.execute("SELECT id, title FROM releases WHERE position > ? ORDER BY position LIMIT 1", (release["position"],)).fetchone() if release else None
    if not release:
        raise HTTPException(404, "Release not found")
    return {
        "release": release_payload(release),
        "previous": dict(previous) if previous else None,
        "following": dict(following) if following else None,
        "source_url": SOURCE_URL,
    }


@app.post("/api/admin/releases/{release_id}/cover")
async def api_admin_release_cover(release_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    with db() as conn:
        if not conn.execute("SELECT id FROM releases WHERE id = ?", (release_id,)).fetchone():
            raise HTTPException(404, "音乐发行不存在")
    if not r2_is_configured():
        raise HTTPException(503, "R2 未配置，无法上传音乐封面")
    request_type = str(request.headers.get("content-type", "")).split(";", 1)[0].strip().lower()
    if request_type == "application/json" or request_type.endswith("+json"):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 16 * 1024:
                raise HTTPException(413, "图片直链请求过大")
            body.extend(chunk)
        try:
            payload = json.loads(bytes(body).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "图片直链格式无效") from exc
        if not isinstance(payload, dict) or not str(payload.get("url") or "").strip():
            raise HTTPException(400, "图片直链不能为空")
        try:
            content, _ = await fetch_public_image_bytes(str(payload["url"]).strip(), PROGRAM_IMAGE_MAX_BYTES)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "音乐封面直链读取失败，请稍后重试") from exc
    else:
        content_length = request.headers.get("content-length", "")
        try:
            if content_length and int(content_length) > PROGRAM_IMAGE_MAX_BYTES:
                raise HTTPException(413, "音乐封面不能超过 20 MB")
        except ValueError:
            pass
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > PROGRAM_IMAGE_MAX_BYTES:
                raise HTTPException(413, "音乐封面不能超过 20 MB")
            chunks.append(chunk)
        content = b"".join(chunks)
        if not content:
            raise HTTPException(400, "没有收到图片")
    return {"release": await store_manual_release_cover(release_id, content)}


program_api_cache = PublicProgramCache()
# Feed URLs vary per filter and are polled by calendar apps; keep them from evicting page responses.
program_ics_cache = PublicProgramCache()


def program_api_revision() -> str | None:
    return database_revision(DB_PATH, ("program-api-v1", PROGRAM_JSON_VERSION, R2_PUBLIC_BASE_URL, R2_IMAGE_PREFIX))


async def cached_program_api_response(
    request: Request,
    key: str,
    build: Callable[[], dict[str, Any] | bytes],
    media_type: str = "application/json",
    extra_headers: dict[str, str] | None = None,
    cache: PublicProgramCache | None = None,
) -> Response:
    result = await asyncio.to_thread(
        (cache or program_api_cache).response, key, program_api_revision, build, request.headers.get("if-none-match", "")
    )
    headers = {**(extra_headers or {}), "Cache-Control": "private, no-cache" if result.etag else "no-store"}
    if result.etag:
        headers["ETag"] = result.etag
    return Response(result.body, status_code=result.status, media_type=media_type, headers=headers)


@app.get("/api/programs")
async def api_programs(request: Request, q: str = "") -> Response:
    query = q.strip()
    return await cached_program_api_response(
        request, "programs:" + query, lambda: {"programs": program_rows(query, include_occurrences=False), "q": query}
    )


def hydrate_calendar_records(record_sets: dict[str, list[dict[str, Any]]], range_start: date, range_end: date) -> None:
    visible = [
        record
        for records in record_sets.values()
        for record in records
        if record["id"] and record["status"] != "deleted" and range_start <= record["date"] <= range_end
    ]
    identifiers = sorted({record["id"] for record in visible})
    details: dict[int, dict[str, Any]] = {}
    images: dict[int, list[dict[str, Any]]] = {}
    with db() as conn:
        for offset in range(0, len(identifiers), 400):
            chunk = identifiers[offset : offset + 400]
            placeholders = ",".join("?" for _ in chunk)
            for row in conn.execute(f"SELECT * FROM program_occurrences WHERE id IN ({placeholders})", chunk):
                details[row["id"]] = occurrence_payload(row)
            for row in conn.execute(
                f"SELECT * FROM program_occurrence_images WHERE occurrence_id IN ({placeholders}) ORDER BY occurrence_id, position, id",
                chunk,
            ):
                images.setdefault(row["occurrence_id"], []).append(program_occurrence_image_payload(row))
    for record in visible:
        saved = details.get(record["id"])
        if saved is None:
            continue
        for key in ("source_url", "mirror_url", "subtitle_url", "note", "guests", "absent_members"):
            record[key] = saved[key]
        record["delivery_override"] = saved["delivery"]
        record["delivery"] = saved["delivery"] or record["delivery"]
        record["images"] = images.get(record["id"], [])


def build_program_calendar(range_start: date, range_end: date, program_ids: set[str] | None = None) -> dict[str, Any]:
    records: dict[str, list[dict[str, Any]]] = {}
    programs = program_rows(
        include_occurrences=False, program_ids=program_ids, record_range_end=range_end, record_sets=records
    )
    hydrate_calendar_records(records, range_start, range_end)
    events = [
        event
        for program in programs
        for event in program_calendar_events(program, range_start, range_end, records[program["id"]])
    ]
    return {"events": events, "programs": programs, "start": range_start.isoformat(), "end": range_end.isoformat()}


@app.get("/api/programs/calendar")
async def api_program_calendar(request: Request, start: str = "", end: str = "") -> Response:
    today = datetime.now(JAPAN_TZ).date()
    default_start = date(today.year, today.month, 1)
    range_start = calendar_date(start, default_start)
    range_end = calendar_date(end, range_start + timedelta(days=42))
    if end:
        range_end -= timedelta(days=1)
    if range_end < range_start:
        raise HTTPException(400, "日历结束日期不能早于开始日期")
    return await cached_program_api_response(
        request,
        f"calendar:{range_start.isoformat()}:{range_end.isoformat()}",
        lambda: build_program_calendar(range_start, range_end),
    )


PROGRAM_ICS_DELIVERIES = ("live", "recorded", "event")
PROGRAM_ICS_MAX_DAYS = 2 * PROGRAM_FORECAST_DAYS
PROGRAM_ICS_MAX_PROGRAMS = 100
PROGRAM_CATEGORY_LABELS = {"official": "官方节目", "personal": "个人节目"}
PROGRAM_DELIVERY_LABELS = {"live": "直播", "recorded": "录播"}
ICS_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def query_list(request: Request, name: str) -> list[str]:
    return [item.strip() for value in request.query_params.getlist(name) for item in value.split(",") if item.strip()]


def program_ics_filters(request: Request) -> dict[str, list[str]]:
    """Parse cast ids or names, the category/delivery values used by /programs, and program IDs."""
    cast = set()
    for value in query_list(request, "cast"):
        # Accept the stable id first, then fall back to a member name or its alias
        # so subscriptions created before ids existed keep working.
        if value.isascii() and value.isdecimal() and int(value) in NIJIGASAKI_CAST_BY_ID:
            cast.add(int(value))
            continue
        cast_id = NIJIGASAKI_CAST_ID_BY_NAME.get(value)
        if cast_id is None:
            raise HTTPException(400, f"未知的 Cast：{value}")
        cast.add(cast_id)
    categories = {value.lower() for value in query_list(request, "category")}
    if unknown := categories - PROGRAM_CATEGORIES:
        raise HTTPException(400, f"未知的节目类型：{'、'.join(sorted(unknown))}")
    deliveries = {value.lower() for value in query_list(request, "delivery")} or PROGRAM_DELIVERIES
    if "none" in deliveries:
        deliveries = set()
    elif unknown := deliveries - set(PROGRAM_ICS_DELIVERIES):
        raise HTTPException(400, f"未知的播出方式：{'、'.join(sorted(unknown))}")
    # Program IDs from external imports may contain commas; keep each raw value as a candidate too.
    programs = {value.strip() for value in [*request.query_params.getlist("program"), *query_list(request, "program")]}
    programs.discard("")
    if len(programs) > PROGRAM_ICS_MAX_PROGRAMS:
        raise HTTPException(400, f"一次最多筛选 {PROGRAM_ICS_MAX_PROGRAMS} 个节目")
    return {
        # Selecting every member or category is the same as not filtering, as on the calendar page.
        "cast": [] if len(cast) == len(NIJIGASAKI_CAST_BY_ID) else sorted(cast),
        "category": [] if categories == PROGRAM_CATEGORIES else sorted(categories),
        "delivery": [value for value in PROGRAM_ICS_DELIVERIES if value in deliveries],
        "program": sorted(programs),
    }


def program_ics_program_ids(identifiers: list[str]) -> set[str]:
    """Selecting a main program also selects its subprograms."""
    placeholders = ", ".join("?" for _ in identifiers)
    with db() as conn:
        rows = conn.execute(
            f"SELECT id FROM programs WHERE id IN ({placeholders}) OR parent_id IN ({placeholders})",
            [*identifiers, *identifiers],
        ).fetchall()
    return {row["id"] for row in rows}


def nijigasaki_cast(people: list[str], absent: list[str] | None = None) -> list[int]:
    def cast_ids(names: list[str]) -> set[int]:
        return {
            NIJIGASAKI_CAST_ID_BY_NAME[name]
            for name in (NIJIGASAKI_NAME_ALIASES.get(item, item) for item in names)
            if name in NIJIGASAKI_CAST_ID_BY_NAME
        }

    present = cast_ids(people) - cast_ids(absent or [])
    return sorted(present)


def ics_text(value: Any) -> str:
    text = ICS_CONTROL_CHARACTERS.sub("", str(value).replace("\r\n", "\n").replace("\r", "\n"))
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics_line(name: str, value: str) -> str:
    """Fold at 75 octets without splitting UTF-8 characters (RFC 5545 section 3.1)."""
    lines = [""]
    size = 0
    for char in f"{name}:{value}":
        width = len(char.encode())
        if size + width > 75:
            lines.append(" ")
            size = 1
        lines[-1] += char
        size += width
    return "\r\n".join(lines)


def ics_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def ics_event(
    uid: str,
    stamp: str,
    start: date | datetime,
    summary: str,
    *,
    end: datetime | None = None,
    description: str = "",
    location: str = "",
    url: str = "",
    categories: list[str] | None = None,
    cancelled: bool = False,
) -> list[str]:
    lines = ["BEGIN:VEVENT", ics_line("UID", ics_text(uid)), f"DTSTAMP:{stamp}"]
    if isinstance(start, datetime):
        # Programs have no stored duration, so timed events without an end are instantaneous.
        lines.append(f"DTSTART:{ics_utc(start)}")
        if end:
            lines.append(f"DTEND:{ics_utc(end)}")
    else:
        lines += [f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{start + timedelta(days=1):%Y%m%d}"]
    lines.append(ics_line("SUMMARY", ics_text(summary)))
    if description:
        lines.append(ics_line("DESCRIPTION", ics_text(description)))
    if location:
        lines.append(ics_line("LOCATION", ics_text(location)))
    if url:
        lines.append(ics_line("URL", url))
    if categories:
        lines.append(ics_line("CATEGORIES", ",".join(ics_text(item) for item in categories)))
    if cancelled:
        lines.append("STATUS:CANCELLED")
    # Broadcasts are informational and should not mark subscribers as busy.
    lines += ["TRANSP:TRANSPARENT", "END:VEVENT"]
    return lines


def program_ics_link(value: str) -> str:
    return f"https://www.bilibili.com/video/{value}" if BILIBILI_BV_PATTERN.fullmatch(value) else value


def program_event_ics(event: dict[str, Any], program: dict[str, Any], stamp: str) -> list[str]:
    props = event["extendedProps"]
    start = datetime.fromisoformat(event["start"]) if "T" in event["start"] else date.fromisoformat(event["start"])
    category = PROGRAM_CATEGORY_LABELS.get(props["category"], props["category"])
    delivery = PROGRAM_DELIVERY_LABELS.get(props["delivery"], props["delivery"])
    details = [f"{category} · {delivery}"]
    for label, people in (("出演", props["people"]), ("嘉宾", props["guests"]), ("缺席", props["absentMembers"])):
        if people:
            details.append(f"{label}：{'、'.join(people)}")
    if props["occurrenceStatus"] == "rescheduled":
        original = " ".join(value for value in (props["originalDate"], props["originalTime"]) if value)
        details.append(f"原定：{original}（{PROGRAM_TIMEZONES.get(props['timezone'], props['timezone'])}）")
    if props["note"]:
        details.append(f"备注：{props['note']}")
    official_url = program.get("official_url", "")
    for label, link in (
        ("源地址", props["source_url"]),
        ("搬运地址", props["mirror_url"]),
        ("字幕地址", props["subtitle_url"]),
        ("相关链接", official_url),
    ):
        if link:
            details.append(f"{label}：{program_ics_link(link)}")
    return ics_event(
        f"{props['programId']}/{props['originalDate']}/{props['originalTime'] or 'all-day'}@nijidb",
        stamp,
        start,
        event["title"],
        description="\n".join(details),
        url=props["source_url"] or official_url,
        categories=[category, delivery],
        cancelled=props["occurrenceStatus"] == "cancelled",
    )


def eventernote_clock(value: str) -> timedelta | None:
    """Offset from midnight; Japanese listings write after-midnight times as 24:00-29:59."""
    match = re.match(r"(\d{1,2}):(\d{2})", value)
    if not match or int(match[1]) > 29 or int(match[2]) > 59:
        return None
    return timedelta(hours=int(match[1]), minutes=int(match[2]))


def eventernote_event_ics(item: dict[str, Any], day: date, stamp: str) -> list[str]:
    zone = occurrence_timezone(item["timezone"])
    start_time = eventernote_clock(item["start_time"])
    end_time = eventernote_clock(item["end_time"])
    midnight = datetime.combine(day, time(), tzinfo=zone)
    start = midnight + start_time if start_time is not None else day
    end = midnight + end_time if start_time is not None and end_time is not None and end_time > start_time else None
    source_url = item["source_url"] if valid_external_url(item["source_url"]) else ""
    details = []
    if item["performers"]:
        details.append(f"出演：{'、'.join(item['performers'])}")
    if item["raw_time_text"]:
        details.append(f"时间：{item['raw_time_text']}")
    if source_url:
        details.append(f"来源：{source_url}")
    identifier = item["id"] or f"{day.isoformat()}-{item['title']}"
    return ics_event(
        f"eventernote-{identifier}@nijidb",
        stamp,
        start,
        item["title"],
        end=end,
        description="\n".join(details),
        location=item["place_name"],
        url=source_url,
        categories=["线下活动"],
    )


def build_program_ics(
    range_start: date, range_end: date, filters: dict[str, list[str]], eventernote_items: list[dict[str, Any]]
) -> bytes:
    stamp = ics_utc(datetime.now(timezone.utc))
    selected_cast = set(filters["cast"])
    calendar_name = "Nijigasaki DB 节目档案"
    events: list[str] = []
    if PROGRAM_DELIVERIES.intersection(filters["delivery"]):
        program_ids = program_ics_program_ids(filters["program"]) if filters["program"] else None
        payload = build_program_calendar(range_start, range_end, program_ids)
        programs = {program["id"]: program for program in payload["programs"]}
        titles = {program["title"] for program in programs.values()}
        if filters["program"] and len(titles) == 1:
            calendar_name = f"{titles.pop()} · Nijigasaki DB"
        for event in payload["events"]:
            props = event["extendedProps"]
            cast = nijigasaki_cast([*props["people"], *props["guests"]], props["absentMembers"])
            # Like the calendar page, hide events without any Nijigasaki member unless programs are chosen explicitly.
            if not filters["program"] and not cast and not nijigasaki_cast(props["people"]):
                continue
            if props["delivery"] not in filters["delivery"]:
                continue
            if filters["category"] and props["category"] not in filters["category"]:
                continue
            if selected_cast and selected_cast.isdisjoint(cast):
                continue
            events += program_event_ics(event, programs[props["programId"]], stamp)
    for item in eventernote_items:
        try:
            day = date.fromisoformat(item["event_date"])
        except ValueError:
            continue
        if not item["title"] or not range_start <= day <= range_end:
            continue
        if selected_cast and selected_cast.isdisjoint(nijigasaki_cast(item["performers"])):
            continue
        events += eventernote_event_ics(item, day, stamp)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//nijidb-web//Program Calendar//ZH",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        ics_line("X-WR-CALNAME", ics_text(calendar_name)),
        "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
        "X-PUBLISHED-TTL:PT1H",
        *events,
        "END:VCALENDAR",
    ]
    return ("\r\n".join(lines) + "\r\n").encode()


@app.get("/api/programs/calendar.ics")
async def api_program_calendar_ics(request: Request, start: str = "", end: str = "") -> Response:
    filters = program_ics_filters(request)
    today = datetime.now(JAPAN_TZ).date()
    range_start = calendar_date(start, today - timedelta(days=PROGRAM_FORECAST_DAYS))
    range_end = calendar_date(end, range_start + timedelta(days=PROGRAM_ICS_MAX_DAYS))
    if end:
        range_end -= timedelta(days=1)
    if range_end < range_start:
        raise HTTPException(400, "日历结束日期不能早于开始日期")
    if range_end - range_start > timedelta(days=PROGRAM_ICS_MAX_DAYS):
        raise HTTPException(400, f"ICS 日期范围不能超过 {PROGRAM_ICS_MAX_DAYS} 天")
    headers = {"Content-Disposition": 'inline; filename="nijidb-programs.ics"'}
    # Eventernote is external and not covered by the database revision, so only program-only feeds are cached.
    if "event" not in filters["delivery"] or filters["program"]:
        return await cached_program_api_response(
            request,
            "ics:" + json.dumps([range_start.isoformat(), range_end.isoformat(), filters], ensure_ascii=False),
            lambda: build_program_ics(range_start, range_end, filters, []),
            "text/calendar",
            headers,
            program_ics_cache,
        )
    payload = await fetch_eventernote_events(range_start, range_end)
    items = [eventernote_event_payload(item) for item in payload["items"] if isinstance(item, dict)]
    body = await asyncio.to_thread(build_program_ics, range_start, range_end, filters, items)
    return Response(body, media_type="text/calendar", headers={**headers, "Cache-Control": "no-store"})


@app.get("/api/eventernote/events")
async def api_eventernote_events(from_date: str = "", to_date: str = "") -> dict[str, Any]:
    today = datetime.now(JAPAN_TZ).date()
    range_start = calendar_date(from_date, today)
    range_end = calendar_date(to_date, range_start + timedelta(days=42))
    if range_end < range_start:
        raise HTTPException(400, "Eventernote 日期范围无效")
    if range_end - range_start > timedelta(days=366):
        raise HTTPException(400, "Eventernote 日期范围过大")
    payload = await fetch_eventernote_events(range_start, range_end)
    return {
        "items": [eventernote_event_payload(item) for item in payload["items"] if isinstance(item, dict)],
        "cached_at": payload.get("cached_at"),
        "from_date": range_start.isoformat(),
        "to_date": range_end.isoformat(),
    }


async def fetch_eventernote_events(range_start: date, range_end: date) -> dict[str, Any]:
    """Read the upstream in windows: it rejects a range longer than 50 days."""
    items: list[Any] = []
    seen: set[str] = set()
    cached_at = None
    window_days = EVENTERNOTE_MAX_RANGE_DAYS - 1
    try:
        async with httpx.AsyncClient(
            timeout=20,
            follow_redirects=False,
            headers={"Accept": "application/json", "User-Agent": "nijidb-web/1.0"},
            trust_env=False,
        ) as client:
            cursor = range_start
            while cursor <= range_end:
                window_end = min(cursor + timedelta(days=window_days), range_end)
                response = await client.get(
                    EVENTERNOTE_EVENTS_URL,
                    params={"from_date": cursor.isoformat(), "to_date": window_end.isoformat()},
                )
                if http_response_is_redirect(response):
                    raise ValueError("Eventernote 不应重定向到未验证的地址")
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                    raise ValueError("Eventernote 数据格式无效")
                for item in payload["items"]:
                    key = str(item.get("id") or item.get("eventernote_event_id") or "") if isinstance(item, dict) else ""
                    if key and key in seen:
                        continue
                    if key:
                        seen.add(key)
                    items.append(item)
                cached_at = cached_at or payload.get("cached_at")
                cursor = window_end + timedelta(days=1)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Eventernote 数据暂时无法读取") from exc
    return {"items": items, "cached_at": cached_at}


@app.get("/api/programs/{program_id}/occurrences")
async def api_public_program_occurrences(program_id: str, start: str = "", end: str = "") -> dict[str, Any]:
    return await asyncio.to_thread(public_program_occurrence_payload, program_id, start, end)


def public_program_occurrence_payload(program_id: str, start: str, end: str) -> dict[str, Any]:
    program = next((item for item in program_rows(program_ids={program_id}) if item["id"] == program_id), None)
    if not program:
        raise HTTPException(404, "节目不存在")
    return program_occurrence_list(program, start, end)


@app.get("/api/programs/{program_id}")
async def api_program_detail(program_id: str) -> dict[str, Any]:
    return await asyncio.to_thread(public_program_detail_payload, program_id)


def public_program_detail_payload(program_id: str) -> dict[str, Any]:
    program = next((item for item in program_rows(program_ids={program_id}, include_occurrences=False) if item["id"] == program_id), None)
    if not program:
        raise HTTPException(404, "节目不存在")
    subprograms: list[dict[str, Any]] = []
    if not program["parent_id"]:
        with db() as conn:
            subprogram_ids = {row["id"] for row in conn.execute("SELECT id FROM programs WHERE parent_id = ?", (program_id,)).fetchall()}
        if subprogram_ids:
            subprograms = program_rows(include_occurrences=False, program_ids=subprogram_ids)
    return {"program": program, "subprograms": subprograms}


@app.get("/api/auth/session")
async def api_session(request: Request) -> dict[str, Any]:
    role = authenticated_role(request)
    return {
        "authenticated": role is not None,
        "role": role,
        "username": (
            configured_admin_username() if role == ADMIN_ROLE else EDITOR_USERNAME if role == EDITOR_ROLE else None
        ),
    }


@app.post("/api/auth/login")
async def api_login(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    username = str(payload.get("username", ""))
    password = str(payload.get("password", ""))
    values = settings()
    role = None
    if hmac.compare_digest(username, configured_admin_username()) and verify_password(
        password, values.get("admin_password_hash", "")
    ):
        role = ADMIN_ROLE
    elif hmac.compare_digest(username, EDITOR_USERNAME) and verify_password(
        password, values.get("editor_password_hash", "")
    ):
        role = EDITOR_ROLE
    if role:
        response = JSONResponse(
            {
                "authenticated": True,
                "role": role,
                "username": configured_admin_username() if role == ADMIN_ROLE else EDITOR_USERNAME,
            }
        )
        set_auth_cookie(response, role)
        return response
    raise HTTPException(401, "账号或密码错误")


@app.post("/api/auth/logout")
async def api_logout() -> JSONResponse:
    response = JSONResponse({"authenticated": False})
    response.delete_cookie("nijidb_admin")
    return response


def _read_music_poll_status() -> dict[str, Any]:
    configured = bool(external_api_key_status("music_worker")["configured"])
    state_raw = os.getenv("MUSIC_POLL_STATE_FILE", "").strip()
    news_state = os.getenv("NEWS_POLL_STATE_FILE", "").strip()
    path = Path(state_raw).expanduser() if state_raw else Path(news_state).expanduser().with_name("music-poller.json") if news_state else None
    if path is None or path.is_symlink() or not path.is_file():
        return {"configured": configured, "last_pass_at": None, "stats": None}
    try:
        raw = path.read_bytes()
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("音乐状态文件过大")
        state = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        return {"configured": configured, "last_pass_at": None, "stats": None}
    stats = state.get("stats") if isinstance(state, dict) else None
    if not isinstance(stats, dict):
        stats = {}
    visible = ("passes", "submitted", "seeded", "skipped", "errors", "last_inspected", "last_changed")
    return {"configured": configured, "last_pass_at": state.get("last_pass_at") if isinstance(state, dict) else None,
            "stats": {key: stats[key] for key in visible if key in stats}}


@app.get("/api/admin/settings")
async def api_get_settings(request: Request) -> dict[str, Any]:
    role = require_api_admin(request)
    if role == EDITOR_ROLE:
        return {
            "role": role,
            "settings": {},
            "activity_logs": recent_database_logs(200),
            "news_last_sync": None,
            "news_syncing": False,
            "news_slow_refresh": None,
            "source_urls": {"music": SOURCE_URL, "news": NEWS_TOPICS_URL},
        }
    with db() as conn:
        news_last = news_sync_status(conn)
        slow_refresh = news_slow_refresh_status(conn)
        config = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM settings")}
    slow_refresh["enabled"] = boolean_value(config.get("news_slow_refresh_enabled"), False)
    slow_refresh["delay_seconds"] = int(
        normalized_settings(config)["news_slow_refresh_delay_seconds"]
    )
    result = {
        "role": role,
        "settings": normalized_settings(public_settings(), include_onebot_token=False),
        "activity_logs": recent_database_logs(200),
        "news_last_sync": news_last,
        "news_syncing": news_run_lock.locked(),
        "news_slow_refresh": slow_refresh,
        "source_urls": {"music": SOURCE_URL, "news": NEWS_TOPICS_URL},
    }
    try:
        result["music_poll"] = _read_music_poll_status()
    except Exception:
        result["music_poll"] = {"configured": False, "running": None, "last_pass_at": None, "stats": None}
    return result


@app.patch("/api/admin/settings")
async def api_save_settings(request: Request) -> dict[str, dict[str, str]]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    # The token is write-only. An empty PATCH value has the same meaning as an
    # omitted password field and must not erase the server-side credential.
    patch = dict(payload)
    if "onebot_token" in patch and not str(patch["onebot_token"] or "").strip():
        patch.pop("onebot_token")
    try:
        if "onebot_url" in patch and str(patch["onebot_url"] or "").strip():
            patch["onebot_url"] = validate_onebot_url(patch["onebot_url"])
        if "onebot_target" in patch and str(patch["onebot_target"] or "").strip():
            validate_onebot_target(patch["onebot_target"])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    previous_settings = normalized_settings(settings())
    values = normalized_settings({**settings(), **patch})
    save_settings(values)
    if (
        "poller_update_notifications_enabled" in payload
        and previous_settings["poller_update_notifications_enabled"] == "1"
        and values["poller_update_notifications_enabled"] == "0"
    ):
        with db() as conn:
            conn.execute("DELETE FROM music_worker_notifications WHERE suppressed_at = ''")
    if {"music_auto_sync", "interval_minutes", "detail_interval_minutes"} & payload.keys():
        music_settings_event.set()
    news_settings_event.set()
    return {"settings": normalized_settings(public_settings(), include_onebot_token=False)}


@app.get("/api/admin/external-api-docs", include_in_schema=False)
async def api_external_ingest_docs(request: Request) -> dict[str, Any]:
    require_admin_role(request)
    return external_ingest_api_docs()


@app.post("/api/admin/external-api-keys/{resource}", include_in_schema=False)
async def api_generate_external_api_key(resource: str, request: Request) -> JSONResponse:
    require_admin_role(request)
    config = external_api_key_config(resource)
    generated = generate_external_api_key(resource)
    response = JSONResponse(
        {
            "resource": resource,
            "label": config["label"],
            **generated,
            "message": "密钥只在本次响应中显示，请立即复制到外部更新器。",
        }
    )
    response.headers["Cache-Control"] = "no-store, no-cache"
    response.headers["Pragma"] = "no-cache"
    return response

def new_release_position(conn: sqlite3.Connection, release_date: str) -> int:
    """Return the sort position for a newly discovered release.

    Releases are listed by ``position`` from newest to oldest. New rows go above
    the existing list, but stay below rows that share the same release date so a
    batch delivered in source order keeps that order.
    """
    rows = conn.execute("SELECT position, release_date FROM releases ORDER BY position").fetchall()
    index = 0
    while index < len(rows) and rows[index]["release_date"] == release_date:
        index += 1
    if index < len(rows):
        position = rows[index]["position"]
    else:
        position = rows[-1]["position"] + 1 if rows else 0
    conn.execute("UPDATE releases SET position = position + 1 WHERE position >= ?", (position,))
    return position



@app.post("/api/ingest/music", include_in_schema=False)
async def api_remote_music_ingest(request: Request) -> dict[str, Any]:
    require_external_ingest_key(request, REMOTE_MUSIC_INGEST_API_KEY_ENV, "音乐")
    payload = await read_external_ingest_request(request, "音乐")
    try:
        record = remote_music_record(payload)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HTTPException(400, "音乐导入内容格式无效") from exc
    async with sync_lock:
        with db() as conn:
            old = conn.execute("SELECT position FROM releases WHERE id = ?", (record["id"],)).fetchone()
            if record["position"] == 999999:
                if old:
                    record["position"] = old["position"]
                else:
                    record["position"] = new_release_position(conn, record["release_date"])
        changed_records = await store_records([record])
    created = old is None
    changed = created or bool(changed_records)
    if changed:
        log_database_activity("music", f"远程导入音乐：{record['title'][:80]}")
    return {
        "id": record["id"],
        "created": created,
        "changed": changed,
        "position": record["position"],
    }


async def flush_music_worker_notifications() -> dict[str, int]:
    sent = 0
    async with music_notification_lock:
        config = settings()
        notifications_enabled = boolean_value(
            config.get("poller_update_notifications_enabled"), True
        )
        with db() as conn:
            if not notifications_enabled:
                conn.execute(
                    "UPDATE music_worker_notifications SET suppressed_at=? WHERE suppressed_at=''",
                    (datetime.now(timezone.utc).isoformat(),),
                )
                conn.execute(
                    "DELETE FROM music_worker_notifications WHERE suppressed_at != ''"
                )
                pending = conn.execute(
                    "SELECT COUNT(*) FROM music_worker_notifications"
                ).fetchone()[0]
                return {"sent": 0, "pending": int(pending)}
        if config.get("onebot_url") and config.get("onebot_target"):
            with db() as conn:
                rows = conn.execute("SELECT id,snapshot FROM music_worker_notifications WHERE suppressed_at='' ORDER BY created_at LIMIT 10").fetchall()
            for row in rows:
                try:
                    await notify([json.loads(row["snapshot"])], config, "音乐目录更新")
                except Exception as exc:
                    print(f"[music-ingest] notification pending: {type(exc).__name__}", flush=True)
                    break
                with db() as conn:
                    conn.execute("DELETE FROM music_worker_notifications WHERE id = ?", (row["id"],))
                sent += 1
        with db() as conn:
            pending = conn.execute("SELECT COUNT(*) FROM music_worker_notifications").fetchone()[0]
    return {"sent": sent, "pending": pending}


def music_worker_status() -> dict[str, Any]:
    with db() as conn:
        pending = conn.execute("SELECT COUNT(*) FROM music_worker_notifications").fetchone()[0]
        last = conn.execute("SELECT value FROM settings WHERE key = 'music_worker_last_ingest_at'").fetchone()
    return {
        "configured": bool(external_api_key_status("music_worker")["configured"]),
        "last_ingest_at": last[0] if last else None,
        "pending_notifications": pending,
    }


@app.get("/api/ingest/music-worker", include_in_schema=False)
async def api_music_worker_status(request: Request) -> dict[str, Any]:
    require_external_ingest_key(request, REMOTE_MUSIC_POLLER_API_KEY_ENV, "音乐监控")
    return {"version": 1, **music_worker_status()}


@app.post("/api/ingest/music-worker/notifications", include_in_schema=False)
async def api_music_worker_notifications(request: Request) -> dict[str, int]:
    require_external_ingest_key(request, REMOTE_MUSIC_POLLER_API_KEY_ENV, "音乐监控")
    return await flush_music_worker_notifications()


@app.post("/api/ingest/music-worker", include_in_schema=False)
async def api_remote_music_worker_ingest(request: Request) -> dict[str, Any]:
    require_external_ingest_key(request, REMOTE_MUSIC_POLLER_API_KEY_ENV, "音乐监控")
    payload = await read_external_ingest_request(request, "音乐")
    raw = payload.get("release", payload)
    if not isinstance(raw, dict):
        raise HTTPException(400, "音乐发行内容格式无效")
    if raw.get("cover_local_path"):
        raise HTTPException(400, "音乐 worker 不能提交本地文件路径")
    try:
        record = remote_music_record(payload)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HTTPException(400, "音乐导入内容格式无效") from exc
    if record["cover_url"] and not valid_r2_public_image_url(record["cover_url"]):
        raise HTTPException(400, "音乐封面必须归档到本实例 R2")
    source_cover = str(raw.get("cover_source_url") or "").strip()
    if source_cover and not is_allowed_official_image_url(source_cover):
        raise HTTPException(400, "音乐原始封面地址不在允许的官网域名内")
    baseline = payload.get("baseline") is True
    notification_owner = "bot" if request.headers.get("X-Nijidb-Poller") == "1" else "site"
    event_id, payload_hash = poller_event_request(request, payload)
    if event_id and notification_owner != "bot":
        raise HTTPException(400, "Poller 导入标记缺失")
    now = datetime.now(timezone.utc).isoformat()
    async with sync_lock:
        with db() as conn:
            receipt = poller_event_receipt(conn, event_id, payload_hash)
            if receipt is not None:
                return receipt
            row = conn.execute("SELECT * FROM releases WHERE id = ?", (record["id"],)).fetchone()
            previous = dict(row) if row else None
            changed = previous is None or any(previous.get(key) != record[key] for key in (
                "title", "subtitle", "artist", "release_date", "price", "cover_url",
                "detail_html", "source_url", "tracks_json", "spec_json", "extras_json"))
            record["position"] = (
                previous["position"] if previous else new_release_position(conn, record["release_date"])
            )
            if changed:
                conn.execute("""INSERT INTO releases
                    (id,title,subtitle,artist,release_date,price,cover_url,detail_html,source_url,fingerprint,
                     updated_at,position,tracks_json,spec_json,extras_json)
                    VALUES (:id,:title,:subtitle,:artist,:release_date,:price,:cover_url,:detail_html,:source_url,
                            :fingerprint,:updated_at,:position,:tracks_json,:spec_json,:extras_json)
                    ON CONFLICT(id) DO UPDATE SET title=excluded.title,subtitle=excluded.subtitle,
                      artist=excluded.artist,release_date=excluded.release_date,price=excluded.price,
                      cover_url=excluded.cover_url,detail_html=excluded.detail_html,source_url=excluded.source_url,
                      fingerprint=excluded.fingerprint,updated_at=excluded.updated_at,position=excluded.position,
                      tracks_json=excluded.tracks_json,spec_json=excluded.spec_json,extras_json=excluded.extras_json""",
                    {**record, "updated_at": now})
                notification_setting = conn.execute(
                    "SELECT value FROM settings WHERE key='poller_update_notifications_enabled'"
                ).fetchone()
                if (
                    not baseline
                    and not event_id
                    and notification_owner == "site"
                    and boolean_value(notification_setting[0] if notification_setting else None, True)
                ):
                    item = {**record, "_previous": previous,
                            "_cover_changed": (previous or {}).get("cover_url", "") != record["cover_url"]}
                    conn.execute("""INSERT INTO music_worker_notifications(id,release_id,snapshot,created_at,suppressed_at)
                        VALUES (?,?,?,?,'') ON CONFLICT(release_id) DO UPDATE SET
                        id=excluded.id,snapshot=excluded.snapshot,created_at=excluded.created_at,suppressed_at=''""",
                        (secrets.token_hex(16), record["id"], json.dumps(item, ensure_ascii=False), now))
            conn.execute("""INSERT INTO settings(key,value) VALUES ('music_worker_last_ingest_at',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (now,))
            result = {
                "id": record["id"],
                "created": previous is None,
                "changed": changed,
                "updated_at": now if changed else str((previous or {}).get("updated_at") or now),
                "position": record["position"],
                "notifications": {"sent": 0, "pending": 0},
            }
            save_poller_event_receipt(conn, event_id, payload_hash, result, now)
    if changed and not event_id:
        log_database_activity("music", f"自动导入音乐：{record['title'][:80]}")
    delivery = (
        await flush_music_worker_notifications()
        if notification_owner == "site"
        else {"sent": 0, "pending": music_worker_status()["pending_notifications"]}
    )
    result["notifications"] = delivery
    return result


@app.post("/api/ingest/program", include_in_schema=False)
async def api_remote_program_ingest(request: Request) -> dict[str, Any]:
    require_external_ingest_key(request, REMOTE_PROGRAM_INGEST_API_KEY_ENV, "节目")
    payload = await read_external_ingest_request(request, "节目")
    try:
        normalized_payload = remote_program_payload(payload)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HTTPException(400, "节目导入内容格式无效") from exc
    reject_external_program_local_images(normalized_payload)
    try:
        entries, warnings = normalize_import_bundle(normalized_payload)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HTTPException(400, str(exc) or "节目导入内容格式无效") from exc

    image_paths_to_cleanup: list[str] = []
    now = datetime.now(timezone.utc).isoformat()
    root_source_id = entries[0]["source_program_id"]
    existing_root = None
    prepared: list[dict[str, Any]] = []
    try:
        async with sync_lock:
            with db() as conn:
                if root_source_id:
                    existing_root = conn.execute(
                        "SELECT id, parent_id FROM programs WHERE id = ?", (root_source_id,)
                    ).fetchone()
                    if existing_root and existing_root["parent_id"]:
                        raise ValueError("主节目 ID 指向子节目，不能作为主节目组导入")
                options = import_payload_options(normalized_payload)
                options.update(
                    {
                        "target_mode": "overwrite" if existing_root else "new",
                        "target_program_id": root_source_id if existing_root else "",
                        "target_parent_program_id": "",
                    }
                )
                prepared = prepare_import_bundle(conn, entries, options)
                apply_external_program_ids(conn, entries, prepared)
                for entry in prepared:
                    validate_program_occurrence_slots({**entry["program"], "occurrences": entry["occurrences"]})
                for entry in prepared:
                    program_values = {
                        **entry["program"],
                        "created_at": entry["created_at"] or now,
                        "updated_at": now,
                    }
                    target_id = program_values["id"]
                    if entry["overwrite"]:
                        image_paths_to_cleanup.extend(
                            replace_imported_program_row(conn, program_values, target_id, program_values["created_at"], now)
                        )
                    else:
                        insert_program_row(conn, program_values)
                    for occurrence in entry["occurrences"]:
                        values = {
                            **occurrence,
                            "program_id": target_id,
                            "created_at": now,
                            "updated_at": now,
                        }
                        cursor = insert_occurrence_row(conn, values)
                        insert_occurrence_images(conn, cursor.lastrowid, occurrence.get("images"), now)
                    if not entry["overwrite"] and not entry["occurrences"]:
                        seed_new_program_occurrences(conn, target_id, program_values["periods"], now)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HTTPException(400, str(exc) or "节目导入内容格式无效") from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "导入的节目或单集与现有资料冲突") from exc

    await cleanup_program_image_storage(image_paths_to_cleanup)
    root_id = prepared[0]["program"]["id"]
    root_program = next(
        item for item in program_rows(program_ids={root_id}, include_occurrences=False) if item["id"] == root_id
    )
    imported_occurrences = sum(len(entry["occurrences"]) for entry in prepared)
    log_database_activity("program", f"远程导入节目：{root_program['title'][:80]}")
    return {
        "id": root_id,
        "program": root_program,
        "created": existing_root is None,
        "changed": True,
        "warnings": warnings,
        "imported_programs": len(prepared),
        "imported_subprograms": sum(1 for entry in prepared if entry["is_subprogram"]),
        "imported_occurrences": imported_occurrences,
    }


@app.post("/api/ingest/collaboration", include_in_schema=False)
@app.post("/api/ingest/collabo", include_in_schema=False)
async def api_remote_collabo_ingest(request: Request) -> dict[str, Any]:
    require_external_ingest_key(request, REMOTE_COLLABO_INGEST_API_KEY_ENV, "联动")
    payload = await read_external_ingest_request(request, "联动")
    try:
        record = remote_collabo_record(payload)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HTTPException(400, "联动导入内容格式无效") from exc
    async with sync_lock:
        with db() as conn:
            existing = None
            if record.get("id"):
                existing = conn.execute(
                    "SELECT * FROM collaboration_items WHERE id = ?", (record["id"],)
                ).fetchone()
            if not record.get("id"):
                slug = str(record.get("slug") or "").strip()
                if slug:
                    existing = conn.execute(
                        "SELECT * FROM collaboration_items WHERE slug = ?", (slug,)
                    ).fetchone()
                    if existing:
                        record["id"] = existing["id"]
            try:
                item_id = upsert_collaboration_item(conn, record)
                row = conn.execute("SELECT * FROM collaboration_items WHERE id = ?", (item_id,)).fetchone()
                image_count = conn.execute(
                    "SELECT COUNT(*) FROM collaboration_images WHERE item_id = ?", (item_id,)
                ).fetchone()[0]
                result = collaboration_item_payload(conn, row, detail=True, admin=True)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
    log_database_activity("collabo", f"远程导入联动：{result['title'][:80]}")
    return {
        "id": item_id,
        "created": existing is None,
        "changed": True,
        "image_count": image_count,
        "item": result,
    }


def previous_news_snapshot(conn: sqlite3.Connection, record: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
    record_id = str(record.get("id") or "").strip()
    row = conn.execute("SELECT * FROM news_articles WHERE id = ?", (record_id,)).fetchone() if record_id else None
    if row is None and record.get("page_name"):
        row = conn.execute(
            "SELECT * FROM news_articles WHERE source = ? AND page_name = ? ORDER BY updated_at DESC, id LIMIT 1",
            (str(record.get("source") or ""), str(record.get("page_name") or "")),
        ).fetchone()
    if row is None:
        return {}
    article = dict(row)
    article["_images"] = [
        dict(image)
        for image in conn.execute(
            "SELECT * FROM news_images WHERE news_id = ? ORDER BY position, id", (row["id"],)
        ).fetchall()
    ]
    return {str(row["id"]): article}


@app.post("/api/ingest/news", include_in_schema=False)
async def api_remote_news_ingest(request: Request) -> dict[str, Any]:
    """Accept validated news content after an external worker archives images to R2."""
    require_remote_news_ingest_key(request)
    payload = await read_remote_news_request(request)
    try:
        record = remote_news_record(payload)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise HTTPException(400, "新闻导入内容格式无效") from exc
    notify_requested = request.headers.get("x-nijidb-news-notify") == "1"
    event_id, payload_hash = poller_event_request(request, payload)
    is_poller_import = request.headers.get("x-nijidb-poller") == "1"
    if event_id and not is_poller_import:
        raise HTTPException(400, "Poller 导入标记缺失")
    if is_poller_import and event_id:
        with db() as conn:
            notification_setting = conn.execute(
                "SELECT value FROM settings WHERE key='poller_update_notifications_enabled'"
            ).fetchone()
        notify_requested = notify_requested and boolean_value(
            notification_setting[0] if notification_setting else None, True
        )
    if news_run_lock.locked():
        raise HTTPException(409, "新闻检查正在进行，请稍后再试")
    async with news_run_lock:
        timestamp = datetime.now(timezone.utc).isoformat()
        previous_news: dict[str, dict[str, Any] | None] = {}
        async with sync_lock:
            with db() as conn:
                receipt = poller_event_receipt(conn, event_id, payload_hash)
                if receipt is not None:
                    return receipt
                if notify_requested:
                    previous_news = previous_news_snapshot(conn, record)
                changed, created = upsert_news_record(conn, record, timestamp)
                article = conn.execute("SELECT * FROM news_articles WHERE id = ?", (record["id"],)).fetchone()
                image_count = conn.execute(
                    "SELECT COUNT(*) FROM news_images WHERE news_id = ?", (record["id"],)
                ).fetchone()[0]
                article_images = conn.execute(
                    "SELECT public_url FROM news_images WHERE news_id = ?", (record["id"],)
                ).fetchall()
                r2_image_count = sum(1 for image in article_images if valid_r2_public_image_url(image["public_url"]))
                result = {
                    "id": record["id"],
                    "source": record["source"],
                    "created": created,
                    "changed": changed,
                    "updated_at": str(article["updated_at"] or timestamp),
                    "image_count": image_count,
                    "r2_image_count": r2_image_count,
                }
                save_poller_event_receipt(conn, event_id, payload_hash, result, timestamp)
    if changed and not event_id:
        log_database_activity("news", f"远程导入新闻：{str(article['title'] or '')[:80]}")
        if notify_requested:
            try:
                await notify_news(news_notification_items([str(record["id"])], previous_news), settings())
            except Exception as exc:
                print(f"[news-ingest] notification failed: {type(exc).__name__}", flush=True)
    return result


@app.post("/api/admin/source-html")
async def api_admin_source_html(request: Request) -> dict[str, Any]:
    """Parse HTML obtained by an administrator's browser without proxying it."""
    require_api_admin(request)
    payload, html = await read_manual_source_request(request)
    source = str(payload.get("source") or "").strip().lower()

    if source == "music":
        if sync_lock.locked():
            raise HTTPException(409, "音乐检查正在进行，请稍后再试")
        async with sync_lock:
            try:
                records = parse_music_source_html(html)
                preserve_cached_music_covers(records)
            except ValueError as exc:
                raise HTTPException(400, f"音乐源代码解析失败：{exc}") from exc
            changed = await store_records(records, assign_positions=True)
        if changed:
            log_database_activity("music", f"浏览器源代码解析：{len(changed)} 项变化")
        return {
            "source": source,
            "parsed_count": len(records),
            "changed_count": len(changed),
            "activity_logs": recent_database_logs(),
        }

    if source != "news":
        raise HTTPException(400, "网页源代码类型无效")
    source_url = str(payload.get("source_url") or "").strip()
    try:
        source_url = validate_news_url(source_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if news_run_lock.locked():
        raise HTTPException(409, "新闻检查正在进行，请稍后再试")
    async with news_run_lock:
        try:
            record = parse_topic_detail(html, source_url)
        except ValueError as exc:
            raise HTTPException(400, f"新闻源代码解析失败：{exc}") from exc
        record["images"] = [
            image
            for image in (record.get("images") or [])
            if isinstance(image, dict) and valid_official_image_url(image.get("source_url"))
        ]
        if not str(record.get("page_name") or "").strip():
            raise HTTPException(400, "新闻源代码解析失败：请提供具体新闻详情页地址")
        timestamp = datetime.now(timezone.utc).isoformat()
        with db() as conn:
            existing_identity = conn.execute(
                "SELECT id FROM news_articles WHERE source = ? AND page_name = ? ORDER BY updated_at DESC, id LIMIT 1",
                (record["source"], record["page_name"]),
            ).fetchone()
            if existing_identity:
                record["id"] = str(existing_identity["id"])
            record_id = str(record["id"])
            changed, created = upsert_news_record(conn, record, timestamp)
            conn.execute(
                """INSERT INTO news_fetch_state (news_id, source_url, etag, last_modified, checked_at)
                   VALUES (?, ?, '', '', ?)
                   ON CONFLICT(news_id) DO UPDATE SET source_url=excluded.source_url,
                   etag='', last_modified='', checked_at=excluded.checked_at""",
                (record_id, record["source_url"], timestamp),
            )
            updated = conn.execute("SELECT * FROM news_articles WHERE id = ?", (record_id,)).fetchone()
            result = news_article_payload(conn, updated, detail=True)
    if changed:
        log_database_activity("news", f"浏览器源代码解析：{result['title'][:80]}")
    return {
        "source": source,
        "parsed_count": 1,
        "changed_count": int(changed),
        "created": created,
        "article": result,
        "activity_logs": recent_database_logs(),
    }


@app.post("/api/admin/news/slow-refresh/run")
async def api_admin_news_slow_refresh_run(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    if news_run_lock.locked():
        raise HTTPException(409, "新闻检查正在进行，请稍后再试")
    result = await news_slow_refresh_once()
    with db() as conn:
        result["news_slow_refresh"] = news_slow_refresh_status(conn)
    return result


@app.post("/api/admin/news/slow-refresh/retry")
async def api_admin_news_slow_refresh_retry(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        ensure_news_refresh_queue(conn)
        result = conn.execute(
            """UPDATE news_refresh_queue
               SET status = 'pending', attempts = 0, risk = 0, last_attempt_at = '',
                   next_attempt_at = '', last_error = '', updated_at = ?
             WHERE status IN ('failed', 'skipped')""",
            (now,),
        )
        status = news_slow_refresh_status(conn)
    return {"reset_count": result.rowcount, "news_slow_refresh": status}


@app.post("/api/admin/news/sync")
async def api_admin_news_sync(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    result = await news_sync_once()
    with db() as conn:
        result["last_sync"] = news_sync_status(conn)
    result["activity_logs"] = recent_database_logs()
    return result


@app.post("/api/admin/news/{news_id}/refresh")
async def api_admin_news_refresh(news_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    backoff_seconds = official_site_backoff_remaining()
    if backoff_seconds:
        raise HTTPException(429, f"官网刚返回 HTTP 403，暂缓刷新（剩余约 {backoff_seconds // 60} 分钟）")
    if news_run_lock.locked():
        raise HTTPException(409, "新闻检查正在进行，请稍后再试")
    async with news_run_lock:
        with db() as conn:
            article = conn.execute("SELECT * FROM news_articles WHERE id = ?", (news_id,)).fetchone()
        if not article:
            raise HTTPException(404, "新闻不存在")
        site_checked = False
        try:
            source_url = validate_news_url(article["source_url"])
            site_checked = True
            async with httpx.AsyncClient(timeout=30, headers=NEWS_HEADERS, trust_env=False) as client:
                changed = await refresh_news_record(client, news_id, source_url, force=True)
            await record_official_site_health(True, "新闻手动刷新")
        except Exception as exc:
            reason = describe_news_fetch_error(exc)
            note_official_site_403(exc)
            if site_checked:
                await record_official_site_health(False, "新闻手动刷新", reason)
            print(f"[news-refresh] failed {news_id}: {reason}", flush=True)
            raise HTTPException(502, f"官网刷新失败：{reason}；已有内容未被覆盖") from exc
        with db() as conn:
            updated = conn.execute("SELECT * FROM news_articles WHERE id = ?", (news_id,)).fetchone()
            result = news_article_payload(conn, updated, detail=True)
        if changed:
            log_database_activity("news", f"刷新官网新闻：{result['title'][:80]}")
        return {"article": result, "changed": changed, "activity_logs": recent_database_logs()}


async def store_news_image_bytes(
    news_id: str,
    content: bytes,
    filename: str = "news-image",
    alt_text: str = "",
) -> dict[str, Any]:
    max_bytes = 20 * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(413, "单张新闻图片不能超过 20 MB")
    with db() as conn:
        article = conn.execute("SELECT id FROM news_articles WHERE id = ?", (news_id,)).fetchone()
    if not article:
        raise HTTPException(404, "新闻不存在")
    extension = news_upload_extension("", content, filename)
    if not extension:
        raise HTTPException(415, "只支持 JPEG、PNG、GIF、WebP、BMP 或 AVIF 图片")
    dimensions = image_dimensions_from_bytes(content)
    if not dimensions:
        raise HTTPException(415, "图片内容无法解析")
    if not news_image_dimensions_allowed(*dimensions):
        raise HTTPException(400, "新闻图片尺寸必须在 240×120 至 10000×10000 之间")
    digest = hashlib.sha256(content).hexdigest()
    relative = Path("manual") / f"{digest}{extension}"
    try:
        target, target_created = write_new_local_file(NEWS_RUNTIME_DIR, relative, content)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "新闻图片保存目录不能包含符号链接") from exc
    r2_relative = (Path("news") / relative).as_posix()
    r2_url = ""
    if r2_upload_is_configured():
        try:
            await asyncio.to_thread(upload_image_to_r2, target, r2_relative)
        except Exception as exc:
            if target_created:
                unlink_local_file(NEWS_RUNTIME_DIR, relative)
            raise HTTPException(502, "新闻图片上传到 R2 失败，请稍后重试") from exc
        if r2_is_configured():
            r2_url = r2_public_image_url(r2_relative)
    alt_text = str(alt_text or "").strip()[:500]
    with db() as conn:
        existing = conn.execute(
            "SELECT id, public_url FROM news_images WHERE news_id = ? AND kind = 'manual' AND local_path = ? LIMIT 1",
            (news_id, f"runtime:{relative.as_posix()}"),
        ).fetchone()
        if existing:
            if r2_url and str(existing["public_url"] or "") != r2_url:
                conn.execute("UPDATE news_images SET public_url = ? WHERE id = ?", (r2_url, existing["id"]))
        else:
            position = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM news_images WHERE news_id = ?", (news_id,)
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO news_images
                (news_id, position, kind, local_path, public_url, source_url, alt_text, width, height, bytes, sha256, created_at)
                VALUES (?, ?, 'manual', ?, ?, '', ?, ?, ?, ?, ?, ?)""",
                (
                    news_id,
                    position,
                    f"runtime:{relative.as_posix()}",
                    r2_url,
                    alt_text,
                    dimensions[0],
                    dimensions[1],
                    len(content),
                    digest,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        updated = conn.execute("SELECT * FROM news_articles WHERE id = ?", (news_id,)).fetchone()
        result = news_article_payload(conn, updated, detail=True)
    log_database_activity("news", f"补充官网新闻图片：{result['title'][:80]}")
    return {"article": result}


@app.post("/api/admin/news/{news_id}/images")
async def api_admin_news_upload_image(news_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    max_bytes = 20 * 1024 * 1024
    content_length = request.headers.get("content-length", "")
    try:
        if content_length and int(content_length) > max_bytes:
            raise HTTPException(413, "单张新闻图片不能超过 20 MB")
    except ValueError:
        pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, "单张新闻图片不能超过 20 MB")
        chunks.append(chunk)
    content = b"".join(chunks)
    return await store_news_image_bytes(
        news_id,
        content,
        filename=unquote(str(request.headers.get("x-filename", "news-image"))),
        alt_text=unquote(str(request.headers.get("x-alt-text", ""))),
    )


@app.delete("/api/admin/news/images/{image_id}")
async def api_admin_news_delete_image(image_id: int, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    with db() as conn:
        image = conn.execute("SELECT * FROM news_images WHERE id = ?", (image_id,)).fetchone()
        if not image:
            raise HTTPException(404, "新闻图片不存在")
        timestamp = datetime.now(timezone.utc).isoformat()
        if image["kind"] != "manual":
            conn.execute(
                """INSERT OR IGNORE INTO news_image_suppressions
                (news_id, kind, local_path, source_url, created_at) VALUES (?, ?, ?, ?, ?)""",
                (image["news_id"], image["kind"], image["local_path"], image["source_url"], timestamp),
            )
        target = news_image_target(image) if image["kind"] == "manual" else None
        conn.execute("DELETE FROM news_images WHERE id = ?", (image_id,))
        still_used = conn.execute("SELECT 1 FROM news_images WHERE local_path = ? LIMIT 1", (image["local_path"],)).fetchone()
        conn.execute("UPDATE news_articles SET updated_at = ? WHERE id = ?", (timestamp, image["news_id"]))
        article = conn.execute("SELECT * FROM news_articles WHERE id = ?", (image["news_id"],)).fetchone()
        result = news_article_payload(conn, article, detail=True)
    if target and not still_used:
        local_path = str(image["local_path"] or "")
        relative = Path(local_path.removeprefix("runtime:").lstrip("/"))
        unlink_local_file(NEWS_RUNTIME_DIR, relative)
    log_database_activity("news", f"删除官网新闻图片：{result['title'][:80]}")
    return {"article": result}


def news_tag_labels_for_payload(payload: dict[str, Any], slug: str, existing=None) -> dict[str, str]:
    if "labels" in payload:
        return normalized_news_tag_labels(payload["labels"], slug)
    if existing is not None:
        return normalized_news_tag_labels(decode_json(existing["labels_json"], {}), slug)
    return normalized_news_tag_labels(None, slug)


def add_news_manual_field(raw: Any, field: str) -> str:
    decoded = decode_json(str(raw or "[]"), [])
    fields = set(decoded if isinstance(decoded, list) else [])
    fields.add(field)
    return json.dumps(sorted(fields), ensure_ascii=False)


@app.get("/api/admin/news/tags")
async def api_admin_news_tags(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    with db() as conn:
        return {"tags": news_tag_catalog(conn)}


@app.post("/api/admin/news/tags")
async def api_admin_news_create_tag(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    try:
        slug = normalized_news_tag_key(payload.get("key") or payload.get("name"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    now = datetime.now(timezone.utc).isoformat()
    labels = news_tag_labels_for_payload(payload, slug)
    with db() as conn:
        existing = conn.execute("SELECT * FROM news_tags WHERE slug = ?", (slug,)).fetchone()
        if existing is None:
            _, alias_ids, _ = resolve_news_tag_values(conn, [slug], include_inactive=True)
            if alias_ids:
                raise HTTPException(409, "这个标签 ID 是已有标签的历史别名")
        if existing and existing["active"]:
            raise HTTPException(409, "这个标签 ID 已存在")
        if existing:
            conn.execute(
                "UPDATE news_tags SET labels_json = ?, active = 1, updated_at = ? WHERE id = ?",
                (json.dumps(labels, ensure_ascii=False), now, existing["id"]),
            )
            tag_id = existing["id"]
        else:
            tag_id = news_tag_id_for_slug(slug)
            sort_order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM news_tags").fetchone()[0]
            conn.execute(
                """INSERT INTO news_tags
                (id, slug, labels_json, sort_order, active, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)""",
                (tag_id, slug, json.dumps(labels, ensure_ascii=False), sort_order, now, now),
            )
        tags = news_tag_catalog(conn)
        tag = next(item for item in tags if item["id"] == tag_id)
    log_database_activity("news", f"新增新闻标签：{slug}")
    return {"tag": tag, "tags": tags}


def update_news_tag_catalog(conn, items: list[Any], now: str) -> tuple[list[dict[str, Any]], int]:
    if len(items) > 100:
        raise HTTPException(400, "新闻标签不能超过 100 个")
    changes: list[tuple[Any, str, dict[str, str]]] = []
    seen_ids: set[str] = set()
    seen_slugs: set[str] = set()
    active_rows = conn.execute("SELECT * FROM news_tags WHERE active = 1").fetchall()
    active_by_id = {str(row["id"]): row for row in active_rows}
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(400, "标签项格式无效")
        tag_id = str(item.get("id") or "").strip()
        existing = active_by_id.get(tag_id)
        if existing is None:
            raise HTTPException(400, "标签不存在或已被删除")
        try:
            slug = normalized_news_tag_key(item.get("key") or item.get("name") or existing["slug"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if tag_id in seen_ids or slug in seen_slugs:
            raise HTTPException(400, "标签 ID 不能重复")
        _, other_ids, _ = resolve_news_tag_values(conn, [slug], include_inactive=True)
        if other_ids and str(other_ids[0]) != tag_id:
            raise HTTPException(409, f"标签 ID 已被占用：{slug}")
        seen_ids.add(tag_id)
        seen_slugs.add(slug)
        changes.append((existing, slug, news_tag_labels_for_payload(item, slug, existing)))

    changed_count = 0
    for existing, slug, labels in changes:
        old_slug = str(existing["slug"])
        old_labels = normalized_news_tag_labels(decode_json(existing["labels_json"], {}), old_slug)
        aliases = [alias for alias in clean_tag_values(decode_json(existing["aliases_json"], [])) if alias != slug]
        if old_slug != slug and old_slug not in aliases:
            aliases.append(old_slug)
        if old_slug != slug:
            article_rows = conn.execute(
                "SELECT n.id, n.tags_json, n.manual_fields_json FROM news_articles n "
                "JOIN news_article_tags a ON a.news_id = n.id WHERE a.tag_id = ?",
                (existing["id"],),
            ).fetchall()
            for article in article_rows:
                article_tags = [
                    slug if tag == old_slug else tag
                    for tag in clean_tag_values(decode_json(article["tags_json"], article["tags_json"]))
                ]
                conn.execute(
                    """UPDATE news_articles
                       SET tags_json = ?, manual_fields_json = ?, updated_at = ?
                       WHERE id = ?""",
                    (
                        json.dumps(article_tags, ensure_ascii=False),
                        add_news_manual_field(article["manual_fields_json"], "tags_json"),
                        now,
                        article["id"],
                    ),
                )
        if old_slug != slug or old_labels != labels:
            conn.execute(
                """UPDATE news_tags
                   SET slug = ?, aliases_json = ?, labels_json = ?, updated_at = ?
                   WHERE id = ?""",
                (slug, json.dumps(aliases, ensure_ascii=False), json.dumps(labels, ensure_ascii=False), now, existing["id"]),
            )
            changed_count += 1
    return news_tag_catalog(conn), changed_count


@app.patch("/api/admin/news/tags")
async def api_admin_news_update_tags(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("tags"), list):
        raise HTTPException(400, "标签列表格式无效")
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        tags, changed_count = update_news_tag_catalog(conn, payload["tags"], now)
    if changed_count:
        log_database_activity("news", f"更新新闻标签：{changed_count} 个")
    return {"tags": tags}


@app.patch("/api/admin/news/tags/{tag_id}")
async def api_admin_news_update_tag(tag_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    item = {**payload, "id": tag_id}
    with db() as conn:
        if not conn.execute("SELECT 1 FROM news_tags WHERE id = ? AND active = 1", (tag_id,)).fetchone():
            raise HTTPException(404, "标签不存在")
        tags, changed_count = update_news_tag_catalog(conn, [item], datetime.now(timezone.utc).isoformat())
    if changed_count:
        log_database_activity("news", f"更新新闻标签：{tag_id}")
    return {"tag": next(tag for tag in tags if tag["id"] == tag_id), "tags": tags}


@app.delete("/api/admin/news/tags/{tag_id}")
async def api_admin_news_delete_tag(tag_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        tag = conn.execute("SELECT * FROM news_tags WHERE id = ? AND active = 1", (tag_id,)).fetchone()
        if not tag:
            raise HTTPException(404, "标签不存在")
        article_rows = conn.execute(
            "SELECT n.id, n.tags_json, n.manual_fields_json FROM news_articles n "
            "JOIN news_article_tags a ON a.news_id = n.id WHERE a.tag_id = ?",
            (tag_id,),
        ).fetchall()
        for article in article_rows:
            article_tags = [
                value
                for value in clean_tag_values(decode_json(article["tags_json"], article["tags_json"]))
                if value != tag["slug"]
            ]
            conn.execute(
                """UPDATE news_articles
                   SET tags_json = ?, manual_fields_json = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    json.dumps(article_tags, ensure_ascii=False),
                    add_news_manual_field(article["manual_fields_json"], "tags_json"),
                    now,
                    article["id"],
                ),
            )
        conn.execute("DELETE FROM news_article_tags WHERE tag_id = ?", (tag_id,))
        conn.execute("UPDATE news_tags SET active = 0, updated_at = ? WHERE id = ?", (now, tag_id))
        tags = news_tag_catalog(conn)
    log_database_activity("news", f"删除新闻标签：{tag['slug']}")
    return {"tags": tags}


@app.patch("/api/admin/news/{news_id}")
async def api_admin_news_edit(news_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    changes: dict[str, str] = {}
    for field in NEWS_EDITABLE_FIELDS:
        if field in payload:
            value = payload[field]
        elif field == "tags_json" and "tags" in payload:
            value = payload["tags"]
        elif field == "tags_json" and "tag_ids" in payload:
            value = payload["tag_ids"]
        else:
            continue
        try:
            changes[field] = normalized_news_edit_value(field, value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if not changes:
        raise HTTPException(400, "没有可保存的新闻字段")
    if news_run_lock.locked():
        raise HTTPException(409, "新闻检查正在进行，请稍后再试")
    async with news_run_lock:
        async with sync_lock:
            with db() as conn:
                article = conn.execute("SELECT * FROM news_articles WHERE id = ?", (news_id,)).fetchone()
                if not article:
                    raise HTTPException(404, "新闻不存在")
                if payload.get("updated_at") and payload["updated_at"] != article["updated_at"]:
                    raise HTTPException(409, "新闻已被其他操作更新，请重新加载后编辑")
                if "tags_json" in changes:
                    tag_values = payload.get("tag_ids") if "tag_ids" in payload else decode_json(changes["tags_json"], [])
                    tag_keys, _, invalid_tags = resolve_news_tag_values(conn, tag_values)
                    if invalid_tags:
                        raise HTTPException(400, f"新闻标签不存在：{'、'.join(invalid_tags[:5])}")
                    changes["tags_json"] = json.dumps(tag_keys, ensure_ascii=False)
                changes = {field: value for field, value in changes.items() if value != article[field]}
                if not changes:
                    return {"article": news_article_payload(conn, article, detail=True)}
                manual_fields = set(decode_json(article["manual_fields_json"], []))
                manual_fields.update(changes)
                assignments = ", ".join(f"{field} = ?" for field in changes)
                values = list(changes.values())
                values.extend(
                    [json.dumps(sorted(manual_fields), ensure_ascii=False), datetime.now(timezone.utc).isoformat(), news_id]
                )
                conn.execute(
                    f"UPDATE news_articles SET {assignments}, manual_fields_json = ?, updated_at = ? WHERE id = ?",
                    values,
                )
                if "tags_json" in changes:
                    sync_news_article_tags(conn, news_id, decode_json(changes["tags_json"], []))
                updated = conn.execute("SELECT * FROM news_articles WHERE id = ?", (news_id,)).fetchone()
                result = news_article_payload(conn, updated, detail=True)
    log_database_activity("news", f"更新官网新闻：{result['title'][:80]}")
    return {"article": result}


@app.get("/api/admin/collabo")
async def api_admin_collabo(
    request: Request,
    q: str = "",
    year: str = "",
    tags: str = "",
    group: str = "",
    page: int = 1,
    page_size: int = 24,
) -> dict[str, Any]:
    require_api_admin(request)
    with db() as conn:
        return collaboration_list_payload(conn, q, year, page, page_size, admin=True, tags=tags, group=group)


@app.post("/api/admin/collabo/assets")
async def api_admin_collabo_upload(request: Request) -> dict[str, list[dict[str, Any]]]:
    require_api_admin(request)
    max_bytes = 20 * 1024 * 1024
    max_files = 16
    request_type = str(request.headers.get("content-type", "")).split(";", 1)[0].strip().lower()
    uploads: list[tuple[str, str, bytes]] = []
    source_urls_by_digest: dict[str, str] = {}
    if request_type == "multipart/form-data":
        try:
            form = await request.form(max_files=max_files, max_fields=max_files, max_part_size=max_bytes)
        except Exception as exc:
            raise HTTPException(400, "图片上传格式无效") from exc
        for _, value in form.multi_items():
            if not getattr(value, "filename", None) or not hasattr(value, "read"):
                continue
            content = await value.read()
            uploads.append((str(value.filename), str(value.content_type or ""), content))
    elif request_type == "application/json" or request_type.endswith("+json"):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 16 * 1024:
                raise HTTPException(413, "图片直链请求过大")
            body.extend(chunk)
        try:
            payload = json.loads(bytes(body).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "图片直链格式无效") from exc
        if not isinstance(payload, dict):
            raise HTTPException(400, "图片直链格式无效")
        source_url = str(payload.get("url") or "").strip()
        if not source_url:
            raise HTTPException(400, "图片直链不能为空")
        if not r2_is_configured():
            raise HTTPException(503, "R2 未配置，无法归档联动图片直链")
        try:
            content, fetched_content_type = await fetch_public_image_bytes(source_url, max_bytes)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "联动图片直链读取失败，请稍后重试") from exc
        digest = hashlib.sha256(content).hexdigest()
        source_urls_by_digest[digest] = source_url
        uploads.append(("collabo-image", fetched_content_type, content))
    else:
        content_length = request.headers.get("content-length", "")
        try:
            if content_length and int(content_length) > max_bytes:
                raise HTTPException(413, "单张联动图片不能超过 20 MB")
        except ValueError:
            pass
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(413, "单张联动图片不能超过 20 MB")
        uploads.append((
            unquote(str(request.headers.get("x-filename", "collabo-image"))),
            request.headers.get("content-type", ""),
            b"".join(chunks),
        ))
    if not uploads:
        raise HTTPException(400, "没有收到图片")
    if len(uploads) > max_files:
        raise HTTPException(413, "每批最多上传 16 张联动图片")

    prepared: list[tuple[str, bytes, str, str, str, int, int]] = []
    for filename, content_type, content in uploads:
        if len(content) > max_bytes:
            raise HTTPException(413, "单张联动图片不能超过 20 MB")
        content_type = content_type.split(";", 1)[0].strip().lower()
        extension = collaboration_upload_extension(content_type, content, filename)
        if not extension:
            raise HTTPException(415, "只支持 JPEG、PNG、GIF、WebP 或 BMP 图片")
        dimensions = image_dimensions_from_bytes(content)
        if not dimensions or any(value > 10000 for value in dimensions):
            raise HTTPException(415, "图片内容或尺寸无效")
        digest = hashlib.sha256(content).hexdigest()
        relative = Path("assets") / f"{digest}{extension}"
        prepared.append((filename, content, content_type, digest, relative.as_posix(), *dimensions))

    images: list[dict[str, Any]] = []
    for filename, content, _, digest, relative_text, width, height in prepared:
        relative = Path(relative_text)
        try:
            target, _ = write_new_local_file(ILLUSTRATION_RUNTIME_DIR, relative, content)
        except (OSError, ValueError) as exc:
            raise HTTPException(400, "联动图片保存目录不能包含符号链接") from exc
        local_url = f"/api/collabo/assets/{quote(relative_text, safe='/')}"
        r2_relative = (Path("illustrations") / relative).as_posix()
        r2_url = ""
        if r2_upload_is_configured():
            try:
                await asyncio.to_thread(upload_image_to_r2, target, r2_relative)
            except Exception as exc:
                raise HTTPException(502, "联动图片上传到 R2 失败，请稍后重试") from exc
            if r2_is_configured():
                r2_url = r2_public_image_url(r2_relative)
        url = r2_url or local_url
        images.append({
            "id": digest,
            "position": len(images),
            "path": local_url,
            "asset_path": relative_text,
            "public_url": r2_url,
            "thumbnail_path": "",
            "url": url,
            "thumbnail_url": "",
            "source_url": source_urls_by_digest.get(digest, ""),
            "source_page": "",
            "source_title": "",
            "caption": "",
            "alt": filename[:500],
            "width": width,
            "height": height,
            "bytes": len(content),
            "sha256": digest,
            "kind": "manual",
            "score": 0,
            "context": "",
            "available": True,
        })
    return {"images": images}


@app.get("/api/admin/collabo/{identifier}")
async def api_admin_collabo_detail(
    identifier: str, request: Request, q: str = "", year: str = "", tags: str = "", group: str = ""
) -> dict[str, Any]:
    require_api_admin(request)
    with db() as conn:
        return collaboration_detail_payload(conn, identifier, q, year, admin=True, tags=tags, group=group)


@app.post("/api/admin/collabo")
async def api_admin_collabo_create(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    try:
        with db() as conn:
            item_id = upsert_collaboration_item(conn, payload)
            row = conn.execute("SELECT * FROM collaboration_items WHERE id = ?", (item_id,)).fetchone()
            result = collaboration_item_payload(conn, row, detail=True, admin=True)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    log_database_activity("collabo", f"新增联动立绘：{result['title'][:80]}")
    return {"item": result, "mode": "database"}


@app.patch("/api/admin/collabo/{identifier}")
async def api_admin_collabo_edit(identifier: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    with db() as conn:
        existing = find_collaboration(conn, identifier, admin=True)
        if not existing:
            raise HTTPException(404, "联动记录不存在")
        payload = {**payload, "id": existing["id"]}
        try:
            item_id = upsert_collaboration_item(conn, payload)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        row = conn.execute("SELECT * FROM collaboration_items WHERE id = ?", (item_id,)).fetchone()
        result = collaboration_item_payload(conn, row, detail=True, admin=True)
    log_database_activity("collabo", f"更新联动立绘：{result['title'][:80]}")
    return {"item": result, "mode": "database"}


@app.delete("/api/admin/collabo/{identifier}")
async def api_admin_collabo_delete(identifier: str, request: Request) -> dict[str, str]:
    require_api_admin(request)
    with db() as conn:
        existing = find_collaboration(conn, identifier, admin=True)
        if not existing:
            raise HTTPException(404, "联动记录不存在")
        item_id = existing["id"]
        title = str(existing["title"] or "")
        conn.execute("DELETE FROM collaboration_images WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM collaboration_items WHERE id = ?", (item_id,))
    log_database_activity("collabo", f"删除联动立绘：{title[:80]}")
    return {"message": "联动已删除"}


@app.get("/api/admin/backups")
async def api_list_backups(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    return {"backups": list_database_backups()}


@app.get("/api/admin/backups/{filename}/download")
async def api_download_stored_backup(filename: str, request: Request) -> FileResponse:
    require_api_admin(request)
    try:
        backup_path = resolve_database_backup(filename)
    except FileNotFoundError as exc:
        raise HTTPException(404, "数据库备份不存在") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    response = secure_file_response(
        backup_path,
        BACKUP_DIR,
        media_type="application/vnd.sqlite3",
        filename=backup_path.name,
    )
    if not response:
        raise HTTPException(404, "数据库备份不存在")
    return response


@app.post("/api/admin/backups/{filename}/restore")
async def api_restore_stored_backup(filename: str, request: Request) -> dict[str, str]:
    require_api_admin(request)
    raise HTTPException(403, "数据库仅支持下载，不支持上传覆盖")


@app.get("/api/admin/backup")
async def api_download_backup(request: Request) -> FileResponse:
    require_api_admin(request)
    async with sync_lock:
        backup_path = create_persistent_database_backup("manual")
    response = secure_file_response(
        backup_path,
        BACKUP_DIR,
        media_type="application/vnd.sqlite3",
        filename=backup_path.name,
    )
    if not response:
        raise HTTPException(404, "数据库备份不存在")
    return response


@app.post("/api/admin/backup/restore")
async def api_restore_backup(request: Request) -> dict[str, str]:
    require_api_admin(request)
    raise HTTPException(403, "数据库仅支持下载，不支持上传覆盖")


@app.post("/api/admin/test-onebot")
async def api_test_onebot(request: Request) -> dict[str, str]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    config = settings()
    for key in ("onebot_url", "onebot_token", "onebot_target", "onebot_profile"):
        if key in payload:
            value = str(payload[key] or "").strip()
            # The browser deliberately does not receive the stored token. An
            # empty token in a test request therefore means "use the stored
            # token", while a non-empty value can test a replacement token.
            if key == "onebot_token" and not value:
                continue
            config[key] = value
    config["onebot_profile"] = config.get("onebot_profile") or "bot"
    try:
        await send_onebot("[虹咲音乐资料]\nOneBot 测试消息发送成功。", config)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        print(f"[onebot] test failed: {type(exc).__name__}", flush=True)
        raise HTTPException(502, "OneBot 请求失败，请检查接口地址、Token 和接收目标") from exc
    return {"message": "测试消息已发送"}


def validated_new_password(payload: dict[str, Any], current_password_hash: str) -> str:
    current_password = payload.get("current_password")
    new_password = payload.get("new_password")
    confirm_password = payload.get("confirm_password")
    if not all(isinstance(value, str) for value in (current_password, new_password, confirm_password)):
        raise HTTPException(400, "密码格式无效")
    if not verify_password(current_password, current_password_hash):
        raise HTTPException(400, "当前密码错误")
    if len(new_password) < 8:
        raise HTTPException(400, "新密码至少需要 8 位")
    if len(new_password) > 256:
        raise HTTPException(400, "新密码不能超过 256 位")
    if new_password != confirm_password:
        raise HTTPException(400, "两次输入的新密码不一致")
    return new_password


@app.patch("/api/admin/password")
async def api_change_password(request: Request) -> dict[str, str]:
    require_admin_role(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    new_password = validated_new_password(payload, settings().get("admin_password_hash", ""))
    save_settings({"admin_password_hash": hash_password(new_password)})
    return {"message": "管理员密码已更新"}


@app.patch("/api/admin/editor-password")
async def api_change_editor_password(request: Request) -> dict[str, str]:
    require_admin_role(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    new_password = validated_new_password(payload, settings().get("admin_password_hash", ""))
    save_settings({"editor_password_hash": hash_password(new_password)})
    return {"message": "编辑者密码已更新"}


@app.post("/api/admin/sync")
async def api_manual_sync(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    changed, error = await sync_once()
    return {"changed_count": changed, "error": error, "activity_logs": recent_database_logs()}


@app.get("/api/admin/program-json-template")
async def api_program_json_template(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    return program_json_template()


@app.get("/api/admin/programs/{program_id}/export")
async def api_export_program(program_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    summaries = program_rows(include_occurrences=False)
    summary = next((item for item in summaries if item["id"] == program_id), None)
    if not summary:
        raise HTTPException(404, "节目不存在")
    try:
        if summary.get("parent_id"):
            parent_program = next((item for item in summaries if item["id"] == summary["parent_id"]), None)
            if not parent_program:
                raise ValueError("子节目所属的主节目不存在")
            program = next(item for item in program_rows(program_ids={program_id}) if item["id"] == program_id)
            return program_json_export(program, [program], "subprogram", parent_program)
        program_ids = {
            item["id"]
            for item in summaries
            if item["id"] == summary["id"] or item.get("parent_id") == summary["id"]
        }
        program_group = program_rows(program_ids=program_ids)
        program = next(item for item in program_group if item["id"] == program_id)
        return program_json_export(program, program_group)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/admin/programs/import/preview")
async def api_preview_program_import(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    try:
        options = import_payload_options(payload)
        entries, warnings = normalize_import_bundle(payload)
        for entry in entries:
            validate_program_occurrence_slots({**entry["program"], "occurrences": entry["occurrences"]})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    root_entry = entries[0]
    scope = options["program_scope"]
    matches = [] if scope == "subprogram" else program_import_matches(options["source_program_id"], root_entry["program"]["title"])
    parent_program = payload.get("parent_program") if isinstance(payload.get("parent_program"), dict) else {}
    parent_choices = main_program_import_choices(
        str(parent_program.get("id") or "").strip(),
        str(parent_program.get("title") or root_entry["program"]["title"]).strip(),
    ) if scope == "subprogram" else []
    return import_preview_payload(
        root_entry["program"],
        root_entry["occurrences"],
        warnings,
        options,
        matches,
        entries[1:],
        scope,
        parent_program,
        parent_choices,
    )


@app.post("/api/admin/programs/import")
async def api_import_program(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    try:
        options = import_payload_options(payload)
        entries, warnings = normalize_import_bundle(payload)
        with db() as conn:
            prepared = prepare_import_bundle(conn, entries, options)
        for entry in prepared:
            validate_program_occurrence_slots({**entry["program"], "occurrences": entry["occurrences"]})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    now = datetime.now(timezone.utc).isoformat()
    automatic_backup_path: Path | None = None
    image_paths_to_cleanup: list[str] = []
    try:
        async with sync_lock:
            automatic_backup_path = create_persistent_database_backup("before-json-import")
            with db() as conn:
                for entry in prepared:
                    program_values = {
                        **entry["program"],
                        "created_at": entry["created_at"] or now,
                        "updated_at": now,
                    }
                    target_id = program_values["id"]
                    if entry["overwrite"]:
                        image_paths_to_cleanup.extend(
                            replace_imported_program_row(conn, program_values, target_id, program_values["created_at"], now)
                        )
                    else:
                        insert_program_row(conn, program_values)
                    for occurrence in entry["occurrences"]:
                        values = {
                            **occurrence,
                            "program_id": target_id,
                            "created_at": now,
                            "updated_at": now,
                        }
                        cursor = insert_occurrence_row(conn, values)
                        insert_occurrence_images(conn, cursor.lastrowid, occurrence.get("images"), now)
                    if not entry["overwrite"] and not entry["occurrences"]:
                        seed_new_program_occurrences(conn, target_id, program_values["periods"], now)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "导入的单集存在重复播出日期和时间") from exc

    await cleanup_program_image_storage(image_paths_to_cleanup)
    root_program_values = prepared[0]["program"]
    overwrite = options["target_mode"] == "overwrite"
    imported_occurrences = sum(len(entry["occurrences"]) for entry in prepared)
    action = "覆盖节目" if overwrite else "导入节目"
    log_database_activity("program", f"{action}：{root_program_values['title']}（{len(prepared)} 个节目，{imported_occurrences} 期）")
    program = next(item for item in program_rows(
        program_ids={root_program_values["id"]},
        include_occurrences=False,
    ) if item["id"] == root_program_values["id"])
    return {
        "program": program,
        "warnings": warnings,
        "imported_programs": len(prepared),
        "imported_subprograms": sum(1 for entry in prepared if entry["is_subprogram"]),
        "imported_occurrences": imported_occurrences,
        "overwritten": overwrite,
        "automatic_backup": {"filename": automatic_backup_path.name} if automatic_backup_path else None,
    }


@app.post("/api/admin/programs")
async def api_create_program(request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    try:
        values = normalized_program(payload)
        with db() as conn:
            values = validate_program_group(conn, values)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    now = datetime.now(timezone.utc).isoformat()
    values.update({"id": f"program-{secrets.token_hex(6)}", "created_at": now, "updated_at": now})
    with db() as conn:
        insert_program_row(conn, values)
        seed_new_program_occurrences(conn, values["id"], values["periods"], now)
    log_database_activity("program", f"新增节目：{values['title']}")
    program = next(item for item in program_rows(program_ids={values["id"]}, include_occurrences=False) if item["id"] == values["id"])
    return {"program": program}


@app.patch("/api/admin/programs/{program_id}")
async def api_update_program(program_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    with db() as conn:
        existing = conn.execute("SELECT * FROM programs WHERE id = ?", (program_id,)).fetchone()
    if not existing:
        raise HTTPException(404, "节目不存在")
    try:
        values = normalized_program({**dict(existing), **payload})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    values.update({"id": program_id, "updated_at": datetime.now(timezone.utc).isoformat()})
    with db() as conn:
        try:
            values = validate_program_group(conn, values, program_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        old_periods = [
            period_payload(row)
            for row in conn.execute("SELECT * FROM program_periods WHERE program_id = ? ORDER BY start_date, id", (program_id,)).fetchall()
        ]
        conn.execute("""UPDATE programs SET
            title=:title, status=:status, category=:category, format=:format, platform=:platform, delivery=:delivery, auto_generate=:auto_generate,
            people=:people, hashtags=:hashtags, official_url=:official_url, description=:description,
            frequency=:frequency, week_interval=:week_interval, monthly_mode=:monthly_mode,
            week_index=:week_index, day_index=:day_index, weekday=:weekday, schedule_time=:schedule_time,
            start_date=:start_date, end_date=:end_date, parent_id=:parent_id, subprogram_name=:subprogram_name, episode_start=:episode_start, updated_at=:updated_at
            WHERE id=:id""", values)
        if not values["parent_id"]:
            conn.execute(
                "UPDATE programs SET title = ?, updated_at = ? WHERE parent_id = ?",
                (values["title"], values["updated_at"], program_id),
            )
        backfill_individual_occurrence_anchors(conn, program_id, old_periods, values["periods"])
        replace_program_periods(conn, program_id, values["periods"], values["updated_at"])
        try:
            sync_final_occurrence_dates(conn, program_id, values["updated_at"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    log_database_activity("program", f"更新节目：{values['title']}")
    program = next(item for item in program_rows(program_ids={program_id}, include_occurrences=False) if item["id"] == program_id)
    return {"program": program}


@app.delete("/api/admin/programs/{program_id}")
async def api_delete_program(program_id: str, request: Request) -> dict[str, str]:
    require_api_admin(request)
    with db() as conn:
        program = conn.execute("SELECT id, title, parent_id FROM programs WHERE id = ?", (program_id,)).fetchone()
        if not program:
            raise HTTPException(404, "节目不存在")
        if not program["parent_id"] and conn.execute("SELECT 1 FROM programs WHERE parent_id = ? LIMIT 1", (program_id,)).fetchone():
            raise HTTPException(409, "请先删除该主节目下的子节目")
        image_rows = conn.execute(
            "SELECT local_path FROM program_occurrence_images WHERE occurrence_id IN (SELECT id FROM program_occurrences WHERE program_id = ?)",
            (program_id,),
        ).fetchall()
        image_paths = [str(row["local_path"] or "").strip() for row in image_rows if str(row["local_path"] or "").strip()]
        conn.execute("DELETE FROM program_occurrence_images WHERE occurrence_id IN (SELECT id FROM program_occurrences WHERE program_id = ?)", (program_id,))
        conn.execute("DELETE FROM program_periods WHERE program_id = ?", (program_id,))
        conn.execute("DELETE FROM program_occurrences WHERE program_id = ?", (program_id,))
        result = conn.execute("DELETE FROM programs WHERE id = ?", (program_id,))
        if image_paths:
            placeholders = ", ".join("?" for _ in image_paths)
            image_paths = [
                path for path in image_paths
                if not conn.execute(
                    f"SELECT 1 FROM program_occurrence_images WHERE local_path IN ({placeholders}) AND local_path = ? LIMIT 1",
                    [*image_paths, path],
                ).fetchone()
            ]
    if result.rowcount == 0:
        raise HTTPException(404, "节目不存在")
    await cleanup_program_image_storage(image_paths)
    log_database_activity("program", f"删除节目：{program['title']}")
    return {"message": "节目已删除"}


@app.patch("/api/admin/programs/{program_id}/auto-generation")
async def api_update_auto_generation(program_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict) or "auto_generate" not in payload:
        raise HTTPException(400, "自动生成设置无效")
    auto_generate = boolean_value(payload["auto_generate"], True)
    program = next((item for item in program_rows(program_ids={program_id}) if item["id"] == program_id), None)
    if not program:
        raise HTTPException(404, "节目不存在")
    with db() as conn:
        now = datetime.now(timezone.utc).isoformat()
        materialized_count = materialize_generated_occurrences(conn, program) if not auto_generate else 0
        conn.execute(
            "UPDATE programs SET auto_generate = ?, updated_at = ? WHERE id = ?",
            (int(auto_generate), now, program_id),
        )
        if len(program.get("periods") or []) == 1:
            period = (program.get("periods") or [])[0]
            if period.get("frequency") not in {"individual", "single"}:
                conn.execute(
                    "UPDATE program_periods SET auto_generate = ?, updated_at = ? WHERE program_id = ?",
                    (int(auto_generate), now, program_id),
                )
    state = "开启" if auto_generate else "关闭"
    suffix = f"，保存 {materialized_count} 期" if materialized_count else ""
    log_database_activity("program", f"{state}自动生成：{program['title']}{suffix}")
    return {"auto_generate": auto_generate, "materialized_count": materialized_count}


def program_occurrence_list(program: dict[str, Any], start: str = "", end: str = "") -> dict[str, Any]:
    today = datetime.now(JAPAN_TZ).date()
    program_start = calendar_date(program.get("start_date", ""), today)
    default_start = program_start
    default_end = calendar_date(program.get("end_date", ""), today + timedelta(days=PROGRAM_FORECAST_DAYS))
    if default_start > default_end:
        default_end = default_start + timedelta(days=PROGRAM_FORECAST_DAYS)
    range_start = calendar_date(start, default_start)
    range_end = calendar_date(end, default_end)
    if range_end < range_start:
        raise HTTPException(400, "排期结束日期不能早于开始日期")
    records = sorted(program_occurrence_records(program, program_start, range_end), key=lambda item: (item["original_date"], item["original_time"], item["id"] or 0))
    episode_numbers = occurrence_episode_numbers(records, program_episode_start(program))
    visible_records = [
        (episode_numbers[index], record)
        for index, record in enumerate(records)
        if range_start <= record["date"] <= range_end or record["id"]
    ]
    return {
        "occurrences": [
            {
                **record,
                "date": record["date"].isoformat(),
                "episode": episode_number,
            }
            for episode_number, record in sorted(visible_records, key=lambda item: (item[1]["date"], item[1]["time"], item[1]["original_date"]))
        ],
        "start": range_start.isoformat(),
        "end": range_end.isoformat(),
    }


def hydrated_program_occurrence(program_id: str, occurrence_id: int) -> dict[str, Any] | None:
    program = next((item for item in program_rows(program_ids={program_id}) if item["id"] == program_id), None)
    if not program:
        return None
    return next(
        (item for item in program_occurrence_list(program)["occurrences"] if str(item.get("id")) == str(occurrence_id)),
        None,
    )


@app.get("/api/admin/programs/{program_id}/occurrences")
async def api_program_occurrences(program_id: str, request: Request, start: str = "", end: str = "") -> dict[str, Any]:
    require_api_admin(request)
    program = next((item for item in program_rows(program_ids={program_id}) if item["id"] == program_id), None)
    if not program:
        raise HTTPException(404, "节目不存在")
    return program_occurrence_list(program, start, end)


@app.post("/api/admin/programs/{program_id}/occurrences/{occurrence_id}/images")
async def api_add_program_occurrence_image(
    program_id: str, occurrence_id: int, request: Request
) -> dict[str, Any]:
    require_api_admin(request)
    with db() as conn:
        occurrence = conn.execute(
            """SELECT o.id, o.program_id, p.title,
                       (SELECT COUNT(*) FROM program_occurrence_images WHERE occurrence_id = o.id) AS image_count
                 FROM program_occurrences o
                 JOIN programs p ON p.id = o.program_id
                WHERE o.id = ? AND o.program_id = ?""",
            (occurrence_id, program_id),
        ).fetchone()
    if not occurrence:
        raise HTTPException(404, "单集排期不存在")
    if occurrence["image_count"] >= PROGRAM_IMAGE_MAX_COUNT:
        raise HTTPException(409, f"每期最多保存 {PROGRAM_IMAGE_MAX_COUNT} 张返图")
    program_title = str(occurrence["title"] or "")

    content_type = str(request.headers.get("content-type", "")).split(";", 1)[0].strip().lower()
    kind = "upload"
    local_path = ""
    public_url = ""
    source_url = ""
    alt_text = ""
    digest = ""
    width = 0
    height = 0
    if content_type == "application/json" or content_type.endswith("+json"):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 16 * 1024:
                raise HTTPException(413, "图片直链请求过大")
            body.extend(chunk)
        try:
            payload = json.loads(bytes(body).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "图片直链格式无效") from exc
        if not isinstance(payload, dict):
            raise HTTPException(400, "图片直链格式无效")
        try:
            image_input = normalized_occurrence_images([payload])[0]
        except (ValueError, IndexError) as exc:
            raise HTTPException(400, str(exc)) from exc
        if not r2_is_configured():
            raise HTTPException(503, "R2 未配置，无法归档图片直链")
        source_url = image_input["url"]
        alt_text = image_input["alt_text"]
        try:
            content, fetched_content_type = await fetch_public_image_bytes(source_url, PROGRAM_IMAGE_MAX_BYTES)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "图片直链读取失败，请稍后重试") from exc
        content_type = fetched_content_type.split(";", 1)[0].strip().lower()
        filename = "program-image"
    else:
        content_length = request.headers.get("content-length", "")
        try:
            if content_length and int(content_length) > PROGRAM_IMAGE_MAX_BYTES:
                raise HTTPException(413, "单张节目返图不能超过 20 MB")
        except ValueError:
            pass
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > PROGRAM_IMAGE_MAX_BYTES:
                raise HTTPException(413, "单张节目返图不能超过 20 MB")
            chunks.append(chunk)
        content = b"".join(chunks)
        if not content:
            raise HTTPException(400, "没有收到图片")
        filename = unquote(str(request.headers.get("x-filename", "program-image")))
        alt_text = unquote(str(request.headers.get("x-alt-text", ""))).strip()[:500]

    if len(content) > PROGRAM_IMAGE_MAX_BYTES:
        raise HTTPException(413, "单张节目返图不能超过 20 MB")
    extension = news_upload_extension(content_type, content, filename)
    if not extension:
        raise HTTPException(415, "只支持 JPEG、PNG、GIF、WebP、BMP 或 AVIF 图片")
    dimensions = image_dimensions_from_bytes(content)
    if not dimensions or any(value > 10000 for value in dimensions):
        raise HTTPException(415, "图片内容或尺寸无效")
    width, height = dimensions
    total = len(content)
    digest = hashlib.sha256(content).hexdigest()
    relative = Path("programs") / f"{digest}{extension}"
    local_path = relative.as_posix()
    try:
        target, target_created = write_new_local_file(MEDIA_DIR, relative, content)
    except (OSError, ValueError) as exc:
        raise HTTPException(400, "节目返图保存目录不能包含符号链接") from exc
    if r2_upload_is_configured():
        try:
            await asyncio.to_thread(upload_image_to_r2, target, local_path)
        except Exception as exc:
            if target_created:
                await cleanup_program_image_storage([local_path])
            raise HTTPException(502, "节目返图上传到 R2 失败，请稍后重试") from exc
        if r2_is_configured():
            public_url = r2_public_image_url(local_path)

    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        image_count = conn.execute(
            "SELECT COUNT(*) FROM program_occurrence_images WHERE occurrence_id = ?", (occurrence_id,)
        ).fetchone()[0]
        if image_count >= PROGRAM_IMAGE_MAX_COUNT:
            raise HTTPException(409, f"每期最多保存 {PROGRAM_IMAGE_MAX_COUNT} 张返图")
        if local_path:
            existing = conn.execute(
                "SELECT id FROM program_occurrence_images WHERE occurrence_id = ? AND local_path = ? LIMIT 1",
                (occurrence_id, local_path),
            ).fetchone()
        else:
            existing = conn.execute(
                "SELECT id FROM program_occurrence_images WHERE occurrence_id = ? AND source_url = ? LIMIT 1",
                (occurrence_id, source_url),
            ).fetchone()
        if existing:
            image_id = existing["id"]
            if public_url:
                conn.execute("UPDATE program_occurrence_images SET public_url = ? WHERE id = ?", (public_url, image_id))
        else:
            position = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM program_occurrence_images WHERE occurrence_id = ?",
                (occurrence_id,),
            ).fetchone()[0]
            image_id = conn.execute(
                """INSERT INTO program_occurrence_images
                   (occurrence_id, position, kind, local_path, public_url, source_url, alt_text, width, height, bytes, sha256, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    occurrence_id,
                    position,
                    kind,
                    local_path,
                    public_url,
                    source_url,
                    alt_text,
                    width,
                    height,
                    total,
                    digest,
                    now,
                ),
            ).lastrowid
        conn.execute("UPDATE program_occurrences SET updated_at = ? WHERE id = ?", (now, occurrence_id))
        image_row = conn.execute(
            "SELECT * FROM program_occurrence_images WHERE id = ?", (image_id,)
        ).fetchone()
    occurrence = hydrated_program_occurrence(program_id, occurrence_id)
    log_database_activity("program", f"添加节目返图：{program_title[:80]}（单集 {occurrence_id}）")
    return {
        "image": program_occurrence_image_payload(image_row),
        "occurrence": occurrence,
    }


@app.delete("/api/admin/programs/{program_id}/occurrences/{occurrence_id}/images/{image_id}")
async def api_delete_program_occurrence_image(
    program_id: str, occurrence_id: int, image_id: int, request: Request
) -> dict[str, Any]:
    require_api_admin(request)
    with db() as conn:
        row = conn.execute(
            """SELECT i.*, p.title
                 FROM program_occurrence_images i
                 JOIN program_occurrences o ON o.id = i.occurrence_id
                 JOIN programs p ON p.id = o.program_id
                WHERE i.id = ? AND i.occurrence_id = ? AND o.program_id = ?""",
            (image_id, occurrence_id, program_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "节目返图不存在")
        local_path = str(row["local_path"] or "").strip()
        conn.execute("DELETE FROM program_occurrence_images WHERE id = ?", (image_id,))
        still_used = bool(
            local_path
            and conn.execute(
                "SELECT 1 FROM program_occurrence_images WHERE local_path = ? LIMIT 1", (local_path,)
            ).fetchone()
        )
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("UPDATE program_occurrences SET updated_at = ? WHERE id = ?", (now, occurrence_id))
        title = str(row["title"] or "")
    if local_path and not still_used:
        await cleanup_program_image_storage([local_path])
    occurrence = hydrated_program_occurrence(program_id, occurrence_id)
    log_database_activity("program", f"删除节目返图：{title[:80]}（单集 {occurrence_id}）")
    return {"image_id": image_id, "occurrence": occurrence}


@app.post("/api/admin/programs/{program_id}/occurrences")
async def api_create_occurrence(program_id: str, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    try:
        values = normalized_occurrence(payload)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    program_data = next((item for item in program_rows(program_ids={program_id}) if item["id"] == program_id), None)
    if not program_data:
        raise HTTPException(404, "节目不存在")
    try:
        validate_program_occurrence_slots(program_data, values)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    now = datetime.now(timezone.utc).isoformat()
    values.update({"program_id": program_id, "created_at": now, "updated_at": now})
    with db() as conn:
        program = conn.execute("SELECT title FROM programs WHERE id = ?", (program_id,)).fetchone()
        if not program:
            raise HTTPException(404, "节目不存在")
        try:
            cursor = insert_occurrence_row(conn, values)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "该播出日期和时间已经有单集调整") from exc
        occurrence_id = cursor.lastrowid
        insert_occurrence_images(conn, occurrence_id, values.get("images"), now)
        try:
            sync_final_occurrence_dates(conn, program_id, now)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        row = conn.execute("SELECT * FROM program_occurrences WHERE id = ?", (occurrence_id,)).fetchone()
    log_database_activity("program", f"新增单集：{program['title']}（{values['original_date']}）")
    occurrence = hydrated_program_occurrence(program_id, occurrence_id) or occurrence_payload(row)
    return {"occurrence": occurrence}


@app.post("/api/admin/programs/{program_id}/occurrences/restore-rescheduled")
async def api_restore_rescheduled_occurrences(program_id: str, request: Request) -> dict[str, int]:
    require_api_admin(request)
    with db() as conn:
        program = conn.execute("SELECT title FROM programs WHERE id = ?", (program_id,)).fetchone()
        if not program:
            raise HTTPException(404, "节目不存在")
        now = datetime.now(timezone.utc).isoformat()
        try:
            # Keep the old date as the generation key so monthly schedules do not duplicate the row.
            conn.execute(
                """UPDATE program_occurrences
                   SET generated_date = original_date, shift_following_days = 0
                   WHERE program_id = ? AND generated_date = ''
                     AND (status = 'rescheduled' OR adjusted_date != '' OR adjusted_time != '')""",
                (program_id,),
            )
            result = conn.execute(
                """UPDATE program_occurrences
                   SET original_date = CASE WHEN adjusted_date != '' THEN adjusted_date ELSE original_date END,
                       original_time = CASE WHEN adjusted_time != '' THEN adjusted_time ELSE original_time END,
                       status = 'scheduled', adjusted_date = '', adjusted_time = '', shift_following_days = 0, updated_at = ?
                   WHERE program_id = ?
                     AND (status = 'rescheduled' OR adjusted_date != '' OR adjusted_time != '')""",
                (now, program_id),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "改期时间覆盖后出现重复的播出日期和时间") from exc
        try:
            sync_final_occurrence_dates(conn, program_id, now)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if result.rowcount:
        log_database_activity("program", f"恢复改期单集：{program['title']}（{result.rowcount} 期）")
    return {"count": result.rowcount}


@app.delete("/api/admin/programs/{program_id}/occurrences")
async def api_clear_occurrences(program_id: str, request: Request) -> dict[str, int]:
    require_api_admin(request)
    with db() as conn:
        program = conn.execute("SELECT title FROM programs WHERE id = ?", (program_id,)).fetchone()
        if not program:
            raise HTTPException(404, "节目不存在")
        image_rows = conn.execute(
            "SELECT local_path FROM program_occurrence_images WHERE occurrence_id IN (SELECT id FROM program_occurrences WHERE program_id = ?)",
            (program_id,),
        ).fetchall()
        image_paths = [str(row["local_path"] or "").strip() for row in image_rows if str(row["local_path"] or "").strip()]
        conn.execute("DELETE FROM program_occurrence_images WHERE occurrence_id IN (SELECT id FROM program_occurrences WHERE program_id = ?)", (program_id,))
        result = conn.execute("DELETE FROM program_occurrences WHERE program_id = ?", (program_id,))
        if image_paths:
            placeholders = ", ".join("?" for _ in image_paths)
            image_paths = [
                path for path in image_paths
                if not conn.execute(
                    f"SELECT 1 FROM program_occurrence_images WHERE local_path IN ({placeholders}) AND local_path = ? LIMIT 1",
                    [*image_paths, path],
                ).fetchone()
            ]
    if image_paths:
        await cleanup_program_image_storage(image_paths)
    if result.rowcount:
        log_database_activity("program", f"清空单集覆盖：{program['title']}（{result.rowcount} 条）")
    return {"deleted_count": result.rowcount}


@app.patch("/api/admin/programs/{program_id}/occurrences/{occurrence_id}")
async def api_update_occurrence(program_id: str, occurrence_id: int, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "请求格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "请求格式无效")
    program_data = next((item for item in program_rows(program_ids={program_id}) if item["id"] == program_id), None)
    if not program_data:
        raise HTTPException(404, "节目不存在")
    with db() as conn:
        existing = conn.execute("SELECT * FROM program_occurrences WHERE id = ? AND program_id = ?", (occurrence_id, program_id)).fetchone()
        program = conn.execute("SELECT title FROM programs WHERE id = ?", (program_id,)).fetchone()
    if not existing:
        raise HTTPException(404, "单集排期不存在")
    if not program:
        raise HTTPException(404, "节目不存在")
    try:
        values = normalized_occurrence({**dict(existing), **payload})
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        validate_program_occurrence_slots(program_data, values, occurrence_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    values.update({"id": occurrence_id, "program_id": program_id, "updated_at": datetime.now(timezone.utc).isoformat()})
    with db() as conn:
        try:
            conn.execute("""UPDATE program_occurrences SET
                original_date=:original_date, title=:title, generated_date=:generated_date, original_time=:original_time, delivery=:delivery, shift_following_days=:shift_following_days, status=:status,
                source_url=:source_url, mirror_url=:mirror_url, subtitle_url=:subtitle_url,
                adjusted_date=:adjusted_date, adjusted_time=:adjusted_time, note=:note, guests=:guests, absent_members=:absent_members, special=:special, is_final=:is_final, updated_at=:updated_at
                WHERE id=:id AND program_id=:program_id""", values)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "该播出日期和时间已经有单集调整") from exc
        try:
            sync_final_occurrence_dates(conn, program_id, values["updated_at"])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        row = conn.execute("SELECT * FROM program_occurrences WHERE id = ?", (occurrence_id,)).fetchone()
    log_database_activity("program", f"修改单集：{program['title']}（{values['original_date']}）")
    occurrence = hydrated_program_occurrence(program_id, occurrence_id) or occurrence_payload(row)
    return {"occurrence": occurrence}


@app.delete("/api/admin/programs/{program_id}/occurrences/{occurrence_id}")
async def api_delete_occurrence(program_id: str, occurrence_id: int, request: Request) -> dict[str, Any]:
    require_api_admin(request)
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        program = conn.execute("SELECT title FROM programs WHERE id = ?", (program_id,)).fetchone()
        result = conn.execute(
            """UPDATE program_occurrences
               SET status = 'deleted', adjusted_date = '', adjusted_time = '', shift_following_days = 0, updated_at = ?
               WHERE id = ? AND program_id = ?""",
            (now, occurrence_id, program_id),
        )
        if result.rowcount == 0:
            raise HTTPException(404, "单集排期不存在")
        try:
            sync_final_occurrence_dates(conn, program_id, now)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        row = conn.execute("SELECT * FROM program_occurrences WHERE id = ? AND program_id = ?", (occurrence_id, program_id)).fetchone()
    if program:
        log_database_activity("program", f"删除单集：{program['title']}（编号 {occurrence_id}）")
    occurrence = hydrated_program_occurrence(program_id, occurrence_id) or occurrence_payload(row)
    return {"message": "单集已删除", "occurrence": occurrence}


@app.get("/rainbow.svg", include_in_schema=False)
async def rainbow_favicon():
    return FileResponse(FRONTEND_DIST / "rainbow.svg", media_type="image/svg+xml")


def is_frontend_route(path: str) -> bool:
    """Return whether *path* is a known Vue history-mode route.

    Static files are mounted separately above this fallback. A single trailing
    slash is accepted like Vue Router's default non-strict matching, but file
    names and arbitrary paths are never treated as SPA routes.
    """
    if path.endswith("/"):
        path = path[:-1]
    if any("." in segment for segment in path.split("/")):
        return False
    return any(pattern.fullmatch(path) for pattern in FRONTEND_ROUTE_PATTERNS)


@app.get("/{path:path}", include_in_schema=False)
async def frontend(path: str):
    if not is_frontend_route(path):
        raise HTTPException(404, "页面不存在")
    index = FRONTEND_DIST / "index.html"
    if not index.is_file():
        raise HTTPException(503, "Vue 前端尚未构建，请运行 npm install && npm run build")
    return FileResponse(index)
