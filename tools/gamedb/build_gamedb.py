#!/usr/bin/env python3
"""Build the offline PS4/PS5 game database for PS5 SaveGuard.

Input:
  * andshrew/PlayStation-Titles `Json/All_Titles.json` (MIT licence), either from
    the checked-in compressed snapshot `gamedb/sources/All_Titles.json.xz`, a local
    JSON file, or downloaded from GitHub with `--download`.
  * optional 256x256 JPEG covers in `gamedb/seed_covers/<TITLE_ID>.jpg`.

Output:
  * `gamedb/saveguard_gamedb.sqlite`  read-only SQLite database for the console
  * `gamedb/gamedb_manifest.json`     version/hash/counts/coverage manifest
  * `gamedb/COVERAGE.md`              human-readable coverage report
  * `gamedb/schema_compat.sql`        schema for the separate user compatibility DB

Only the Python standard library is used. No personal data is written or read.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import lzma
import pathlib
import re
import sqlite3
import struct
import sys
import unicodedata
import urllib.request
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DEFAULT_INPUT = ROOT / "gamedb" / "sources" / "All_Titles.json.xz"
DEFAULT_COVERS = ROOT / "gamedb" / "seed_covers"
DEFAULT_OUT = ROOT / "gamedb" / "saveguard_gamedb.sqlite"
DEFAULT_MANIFEST = ROOT / "gamedb" / "gamedb_manifest.json"
DEFAULT_REPORT = ROOT / "gamedb" / "COVERAGE.md"
DEFAULT_COMPAT_SCHEMA = ROOT / "gamedb" / "schema_compat.sql"
SOURCE_URL = "https://raw.githubusercontent.com/andshrew/PlayStation-Titles/main/Json/All_Titles.json"
SOURCE_PROJECT = "https://github.com/andshrew/PlayStation-Titles"
SOURCE_LICENSE = "MIT"
SOURCE_LICENSE_URL = "https://github.com/andshrew/PlayStation-Titles/blob/main/LICENSE"
SCHEMA_VERSION = 1
GENERATOR = "tools/gamedb/build_gamedb.py"

REGION_NAMES = {
    "US": "Americas / United States",
    "EU": "Europe",
    "JP": "Japan",
    "AS": "Asia",
    "KR": "Korea",
    "INT": "International",
    "UNK": "Unknown",
}
REGION_GROUP_BY_FIRST = {
    "U": "US",
    "E": "EU",
    "J": "JP",
    "H": "AS",
    "K": "KR",
    "I": "INT",
}
PLATFORMS = {"CUSA": ("PS4", "PlayStation 4"), "PPSA": ("PS5", "PlayStation 5"), "NPIA": ("OTHER", "Other / service")}

EDITIONS = [
    ("game of the year", "Game of the Year Edition"),
    ("goty", "Game of the Year Edition"),
    ("digital deluxe", "Digital Deluxe Edition"),
    ("deluxe", "Deluxe Edition"),
    ("ultimate", "Ultimate Edition"),
    ("collector", "Collector's Edition"),
    ("definitive", "Definitive Edition"),
    ("complete", "Complete Edition"),
    ("premium", "Premium Edition"),
    ("special", "Special Edition"),
    ("gold", "Gold Edition"),
    ("standard", "Standard Edition"),
]

NON_GAME_PATTERNS = [
    r"\bentitlement\b", r"\badd[ -]?on\b", r"\bdlc\b", r"\bseason pass\b", r"\bexpansion pass\b",
    r"\bsoundtrack\b", r"\bdynamic theme\b", r"\bavatar\b", r"\bdemo\b", r"\bbeta\b",
    r"\btrial\b", r"\bnetwork test\b", r"\bcurrency\b", r"\bvoucher\b", r"\bupgrade\b",
    r"\bunlock\b", r"\bplaystation\s*(plus|now)\b", r"\bapplication\b",
]
NON_GAME_RE = re.compile("|".join(NON_GAME_PATTERNS), re.IGNORECASE)
APP_NAMES_RE = re.compile(r"^(youtube|netflix|spotify|twitch|hulu|disney\+|prime video|playmemories online|vudu|epix)$", re.IGNORECASE)

COMPAT_SCHEMA = """-- Separate user compatibility database (compat.sqlite), never overwritten by gamedb updates.
CREATE TABLE IF NOT EXISTS save_compatibility (
    id INTEGER PRIMARY KEY,
    source_title_id TEXT NOT NULL,
    target_title_id TEXT NOT NULL,
    source_platform TEXT NOT NULL,
    target_platform TEXT NOT NULL,
    source_region TEXT,
    target_region TEXT,
    tested_game_version TEXT NOT NULL DEFAULT '',
    edition TEXT NOT NULL DEFAULT '',
    required_dlc TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('identical_version','confirmed','partial','unknown','incompatible','unsupported')),
    limitations TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    tested_at TEXT NOT NULL DEFAULT '',
    user_confirmed INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (source_title_id, target_title_id, source_platform, target_platform, tested_game_version)
);
CREATE INDEX IF NOT EXISTS idx_compat_source ON save_compatibility(source_title_id);
CREATE INDEX IF NOT EXISTS idx_compat_target ON save_compatibility(target_title_id);
"""

MAIN_SCHEMA = """
PRAGMA user_version = 1;
CREATE TABLE database_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE data_sources (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    license TEXT NOT NULL,
    license_url TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE game_platforms (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE game_regions (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    group_code TEXT NOT NULL
);
CREATE TABLE games (
    id INTEGER PRIMARY KEY,
    game_key TEXT NOT NULL UNIQUE,
    concept_id TEXT NOT NULL DEFAULT '',
    canonical_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'game',
    release_count INTEGER NOT NULL DEFAULT 0,
    has_cover INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE game_editions (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    normalized_name TEXT NOT NULL
);
CREATE TABLE game_releases (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id),
    title_id TEXT NOT NULL,
    title_id_full TEXT NOT NULL UNIQUE,
    platform TEXT NOT NULL REFERENCES game_platforms(code),
    region_raw TEXT NOT NULL DEFAULT '',
    region TEXT NOT NULL REFERENCES game_regions(code),
    content_id TEXT NOT NULL DEFAULT '',
    publisher_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    edition_id INTEGER REFERENCES game_editions(id),
    kind TEXT NOT NULL DEFAULT 'game',
    source_id INTEGER NOT NULL REFERENCES data_sources(id),
    source_priority INTEGER NOT NULL DEFAULT 100,
    release_date TEXT NOT NULL DEFAULT '',
    is_primary INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE game_titles (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id),
    release_id INTEGER REFERENCES game_releases(id),
    title TEXT NOT NULL,
    normalized_title TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'und',
    title_type TEXT NOT NULL DEFAULT 'official',
    source_id INTEGER NOT NULL REFERENCES data_sources(id)
);
CREATE TABLE game_aliases (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id),
    alias TEXT NOT NULL,
    normalized_alias TEXT NOT NULL,
    alias_type TEXT NOT NULL DEFAULT 'normalized',
    source_id INTEGER NOT NULL REFERENCES data_sources(id),
    UNIQUE (game_id, normalized_alias, alias_type)
);
CREATE TABLE game_covers (
    id INTEGER PRIMARY KEY,
    game_id INTEGER REFERENCES games(id),
    release_id INTEGER REFERENCES game_releases(id),
    title_id TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    mime TEXT NOT NULL DEFAULT 'image/jpeg',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    data BLOB,
    cache_path TEXT NOT NULL DEFAULT '',
    source_id INTEGER REFERENCES data_sources(id),
    license_note TEXT NOT NULL DEFAULT '',
    is_placeholder INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE save_compatibility (
    id INTEGER PRIMARY KEY,
    source_title_id TEXT NOT NULL,
    target_title_id TEXT NOT NULL,
    source_platform TEXT NOT NULL,
    target_platform TEXT NOT NULL,
    source_region TEXT,
    target_region TEXT,
    tested_game_version TEXT NOT NULL DEFAULT '',
    edition TEXT NOT NULL DEFAULT '',
    required_dlc TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('identical_version','confirmed','partial','unknown','incompatible','unsupported')),
    limitations TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    tested_at TEXT NOT NULL DEFAULT '',
    user_confirmed INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (source_title_id, target_title_id, source_platform, target_platform, tested_game_version)
);
CREATE INDEX idx_releases_title ON game_releases(title_id);
CREATE INDEX idx_releases_title_full ON game_releases(title_id_full);
CREATE INDEX idx_releases_game ON game_releases(game_id);
CREATE INDEX idx_releases_content ON game_releases(content_id);
CREATE INDEX idx_releases_region_platform ON game_releases(region, platform);
CREATE INDEX idx_releases_name ON game_releases(normalized_name);
CREATE INDEX idx_games_norm ON games(normalized_name);
CREATE INDEX idx_games_concept ON games(concept_id);
CREATE INDEX idx_titles_game ON game_titles(game_id);
CREATE INDEX idx_titles_norm ON game_titles(normalized_title);
CREATE INDEX idx_aliases_game ON game_aliases(game_id);
CREATE INDEX idx_aliases_norm ON game_aliases(normalized_alias);
CREATE INDEX idx_covers_title ON game_covers(title_id);
CREATE INDEX idx_covers_game ON game_covers(game_id);
CREATE INDEX idx_compat_source ON save_compatibility(source_title_id);
CREATE INDEX idx_compat_target ON save_compatibility(target_title_id);
"""


def norm_text(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.casefold()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def clean_name(value: str) -> str:
    value = (value or "").replace("\u2122", "").replace("\u00ae", "").replace("\u00a9", "")
    value = unicodedata.normalize("NFKC", value)
    return re.sub(r"\s+", " ", value).strip()


def region_code(region: str | None, content_id: str | None) -> tuple[str, str]:
    raw = (region or "").strip().upper()
    if not raw and content_id and "-" in content_id:
        raw = content_id.split("-", 1)[0][:2].upper()
    group = REGION_GROUP_BY_FIRST.get(raw[:1], "UNK") if raw else "UNK"
    return raw, group


def edition_of(name: str) -> str:
    low = name.casefold()
    for needle, label in EDITIONS:
        if re.search(r"\b" + re.escape(needle) + r"\b", low):
            return label
    return ""


def classify(name: str, title_id: str) -> str:
    if title_id.startswith("NPIA") or APP_NAMES_RE.match(name):
        return "app_or_media"
    if NON_GAME_RE.search(name):
        return "dlc_or_addon"
    return "game"


def jpeg_size(data: bytes) -> tuple[int, int]:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        ln = struct.unpack(">H", data[i + 2:i + 4])[0]
        i += 2 + max(ln, 2)
    return 0, 0


def placeholder_png(size: int = 256) -> bytes:
    """Dark navy 256x256 placeholder with a teal shield outline (no external libraries)."""
    rows = []
    cx = (size - 1) / 2.0
    for y in range(size):
        row = bytearray([0])  # filter type 0
        for x in range(size):
            # shield polygon: top corners inset, tapered bottom
            nx, ny = (x - cx) / (size * 0.32), (y - size * 0.16) / (size * 0.66)
            inside = False
            if -1.0 <= ny <= 1.0:
                half = 1.0 if ny < 0.35 else max(0.0, 1.0 - (ny - 0.35) / 0.65)
                inside = abs(nx) <= half
            border = inside and not (abs(nx) <= (1.0 if ny < 0.35 else max(0.0, 1.0 - (ny - 0.35) / 0.65)) - 0.10 and -0.86 <= ny <= 0.86)
            if border:
                row += bytes((116, 236, 220))
            elif inside:
                row += bytes((23, 29, 48))
            else:
                row += bytes((14, 19, 34))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def read_input(path: pathlib.Path, download: bool) -> bytes:
    if path.is_file():
        data = path.read_bytes()
        if path.suffix.lower() == ".xz":
            return lzma.decompress(data)
        return data
    if not download:
        raise SystemExit(f"input not found: {path} (use --download or --input)")
    print(f"downloading {SOURCE_URL}", flush=True)
    return urllib.request.urlopen(SOURCE_URL, timeout=60).read()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=pathlib.Path, default=DEFAULT_INPUT)
    ap.add_argument("--download", action="store_true", help="download the source JSON when --input is missing")
    ap.add_argument("--covers-dir", type=pathlib.Path, default=DEFAULT_COVERS)
    ap.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    ap.add_argument("--manifest", type=pathlib.Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--report", type=pathlib.Path, default=DEFAULT_REPORT)
    ap.add_argument("--compat-schema", type=pathlib.Path, default=DEFAULT_COMPAT_SCHEMA)
    ap.add_argument("--generated-at", default="", help="ISO-8601 UTC timestamp (default: now)")
    args = ap.parse_args()

    raw = read_input(args.input, args.download)
    entries = json.loads(raw.decode("utf-8"))
    if not isinstance(entries, list):
        raise SystemExit("source JSON is not a list")
    generated_at = args.generated_at or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    db_version = generated_at[:10].replace("-", ".") + ".1"

    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        args.out.unlink()
    con = sqlite3.connect(str(args.out))
    con.executescript(MAIN_SCHEMA)

    con.execute("INSERT INTO data_sources(id,name,url,license,license_url,retrieved_at,notes) VALUES(1,?,?,?,?,?,?)",
                ("andshrew/PlayStation-Titles", SOURCE_PROJECT, SOURCE_LICENSE, SOURCE_LICENSE_URL, generated_at,
                 "All_Titles.json (PS4/PS5 PSN title metadata); regional Title IDs and concept grouping"))
    for code, name in {"PS4": "PlayStation 4", "PS5": "PlayStation 5", "OTHER": "Other / service"}.items():
        con.execute("INSERT INTO game_platforms(code,name) VALUES(?,?)", (code, name))
    for code, name in REGION_NAMES.items():
        con.execute("INSERT INTO game_regions(code,name,group_code) VALUES(?,?,?)", (code, name, code))

    # Normalise and group source rows.
    rows = []
    for e in entries:
        full = str(e.get("titleId") or "").strip().upper()
        if not full:
            continue
        base = full.split("_", 1)[0]
        prefix = base[:4]
        platform = PLATFORMS.get(prefix, ("OTHER", "Other"))[0]
        name = clean_name(str(e.get("name") or base))
        content_id = str(e.get("contentId") or "").strip()
        raw_region, region = region_code(e.get("region"), content_id)
        concept = str(e.get("conceptId") or "").strip()
        kind = classify(name, base)
        rows.append({
            "title_id": base, "title_id_full": full, "platform": platform, "name": name,
            "normalized_name": norm_text(name), "content_id": content_id, "region_raw": raw_region,
            "region": region, "concept_id": concept, "publisher_id": str(e.get("publisherId") or "").strip(),
            "kind": kind, "edition": edition_of(name),
        })
    rows.sort(key=lambda r: r["title_id_full"])

    # Canonical game per conceptId; entries without concept stay separate (never merge by name alone).
    groups: dict[str, list[dict]] = {}
    for r in rows:
        key = ("psn:" + r["concept_id"]) if r["concept_id"] else ("title:" + r["title_id_full"])
        groups.setdefault(key, []).append(r)
    game_ids: dict[str, int] = {}
    game_meta: dict[int, dict] = {}
    for gid, (key, members) in enumerate(groups.items(), 1):
        # canonical: most frequent cleaned name, then shortest, then lexical
        counts: dict[str, int] = {}
        for r in members:
            counts[r["name"]] = counts.get(r["name"], 0) + 1
        canonical = sorted(counts, key=lambda n: (-counts[n], len(n), n))[0]
        kind = "game" if any(r["kind"] == "game" for r in members) else (members[0]["kind"] if members else "game")
        game_ids[key] = gid
        game_meta[gid] = {"key": key, "concept": members[0]["concept_id"], "name": canonical,
                          "norm": norm_text(canonical), "kind": kind, "count": len(members)}
        con.execute("INSERT INTO games(id,game_key,concept_id,canonical_name,normalized_name,kind,release_count,has_cover,created_at,updated_at) VALUES(?,?,?,?,?,?,?,0,?,?)",
                    (gid, key, members[0]["concept_id"], canonical, norm_text(canonical), kind, len(members), generated_at, generated_at))

    edition_ids: dict[str, int] = {}
    def edition_id(label: str) -> int | None:
        if not label:
            return None
        if label not in edition_ids:
            cur = con.execute("INSERT INTO game_editions(name,normalized_name) VALUES(?,?)", (label, norm_text(label)))
            edition_ids[label] = cur.lastrowid
        return edition_ids[label]

    release_ids: dict[str, int] = {}
    release_by_title: dict[str, list[tuple[int, dict]]] = {}
    title_count = 0
    for r in rows:
        key = ("psn:" + r["concept_id"]) if r["concept_id"] else ("title:" + r["title_id_full"])
        gid = game_ids[key]
        # primary per base title / platform: prefer game entry with a PSN content id / known region
        cur = con.execute(
            "INSERT INTO game_releases(game_id,title_id,title_id_full,platform,region_raw,region,content_id,publisher_id,name,normalized_name,edition_id,kind,source_id,source_priority,is_primary) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,100,?)",
            (gid, r["title_id"], r["title_id_full"], r["platform"], r["region_raw"], r["region"], r["content_id"],
             r["publisher_id"], r["name"], r["normalized_name"], edition_id(r["edition"]), r["kind"], 0))
        rid = cur.lastrowid
        release_ids[r["title_id_full"]] = rid
        release_by_title.setdefault(r["title_id"], []).append((rid, r))
        cur = con.execute("INSERT INTO game_titles(game_id,release_id,title,normalized_title,language,title_type,source_id) VALUES(?,?,?,?,?,?,1)",
                          (gid, rid, r["name"], r["normalized_name"], "und", "official"))
        title_count += 1
    # choose primary release where base ids repeat
    for tid, items in release_by_title.items():
        best = sorted(items, key=lambda x: (x[1]["kind"] != "game", not x[1]["content_id"], x[1]["region"] == "UNK", x[1]["title_id_full"]))[0][0]
        con.execute("UPDATE game_releases SET is_primary=CASE WHEN id=? THEN 1 ELSE 0 END WHERE title_id=?", (best, tid))

    # canonical titles + aliases (only punctuation/format variants, never regional guesses)
    alias_count = 0
    for gid, meta in game_meta.items():
        con.execute("INSERT INTO game_titles(game_id,release_id,title,normalized_title,language,title_type,source_id) VALUES(?,NULL,?,?,?,?,1)",
                    (gid, meta["name"], meta["norm"], "und", "canonical"))
        aliases = {meta["name"]}
        base_wo_edition = re.sub(r"\s*[-–:]\s*(digital deluxe|deluxe|ultimate|gold|complete|definitive|collector'?s?|premium|special|game of the year|goty)( edition)?\s*$", "", meta["name"], flags=re.I).strip()
        if base_wo_edition:
            aliases.add(base_wo_edition)
        for alias in aliases:
            na = norm_text(alias)
            if na and na != meta["norm"]:
                con.execute("INSERT OR IGNORE INTO game_aliases(game_id,alias,normalized_alias,alias_type,source_id) VALUES(?,?,?,?,1)",
                            (gid, alias, na, "normalized"))
                alias_count += 1

    # Covers: existing project icons (55) + placeholder.
    cover_count = 0
    if args.covers_dir and args.covers_dir.is_dir():
        for jpg in sorted(args.covers_dir.glob("*.jpg")):
            tid = jpg.stem.upper()
            matches = release_by_title.get(tid) or []
            if not matches:
                continue
            rid, rel = matches[0]
            data = jpg.read_bytes()
            w, h = jpeg_size(data)
            sha = hashlib.sha256(data).hexdigest()
            con.execute("INSERT INTO game_covers(game_id,release_id,title_id,platform,mime,width,height,size,sha256,data,source_id,license_note,is_placeholder,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
                        (con.execute("SELECT game_id FROM game_releases WHERE id=?", (rid,)).fetchone()[0], rid, tid,
                         rel["platform"], "image/jpeg", w or 256, h or 256, len(data), sha, sqlite3.Binary(data), 1,
                         "Existing SaveGuard embedded cover seed (public store/icon metadata; cover art remains publisher property)", generated_at))
            con.execute("UPDATE games SET has_cover=1 WHERE id=(SELECT game_id FROM game_releases WHERE id=?)", (rid,))
            cover_count += 1
    ph = placeholder_png(256)
    con.execute("INSERT INTO game_covers(game_id,release_id,title_id,platform,mime,width,height,size,sha256,data,source_id,license_note,is_placeholder,created_at) VALUES(NULL,NULL,'','','image/png',256,256,?,?,?,NULL,?,1,?)",
                (len(ph), hashlib.sha256(ph).hexdigest(), sqlite3.Binary(ph), "SaveGuard placeholder (generated, CC0/MIT)", generated_at))

    # Metadata
    counts = {
        "source_entries": len(entries), "releases": con.execute("SELECT COUNT(*) FROM game_releases").fetchone()[0],
        "games": con.execute("SELECT COUNT(*) FROM games").fetchone()[0],
        "game_titles": con.execute("SELECT COUNT(*) FROM game_titles").fetchone()[0],
        "game_aliases": con.execute("SELECT COUNT(*) FROM game_aliases").fetchone()[0],
        "covers": cover_count, "editions": con.execute("SELECT COUNT(*) FROM game_editions").fetchone()[0],
    }
    meta = {
        "schema_version": str(SCHEMA_VERSION), "db_version": db_version, "generated_at": generated_at,
        "generator": GENERATOR, "source_name": "andshrew/PlayStation-Titles", "source_url": SOURCE_URL,
        "source_license": SOURCE_LICENSE, "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_entries": str(len(entries)), "counts": json.dumps(counts, sort_keys=True),
    }
    con.executemany("INSERT INTO database_metadata(key,value) VALUES(?,?)", sorted(meta.items()))
    con.commit()
    con.execute("VACUUM")
    con.commit()
    con.close()

    db_bytes = args.out.read_bytes()
    manifest = {
        "schema_version": SCHEMA_VERSION, "db_version": db_version, "generated_at": generated_at,
        "generator": GENERATOR, "database": {"file": args.out.name, "size": len(db_bytes), "sha256": hashlib.sha256(db_bytes).hexdigest()},
        "source": {"name": "andshrew/PlayStation-Titles", "url": SOURCE_PROJECT, "data_url": SOURCE_URL,
                   "license": SOURCE_LICENSE, "license_url": SOURCE_LICENSE_URL, "entries": len(entries),
                   "sha256": hashlib.sha256(raw).hexdigest()},
        "counts": counts,
        "platforms": con_platform_counts(args.out),
        "regions": con_region_counts(args.out),
        "compat_schema": "schema_compat.sql",
    }
    args.manifest.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    args.compat_schema.write_text(COMPAT_SCHEMA, encoding="utf-8", newline="\n")
    write_report(args.report, manifest)
    print(json.dumps(manifest, indent=1))
    return 0


def con_platform_counts(path: pathlib.Path) -> dict:
    con = sqlite3.connect(str(path))
    out = {r[0]: r[1] for r in con.execute("SELECT platform,COUNT(*) FROM game_releases GROUP BY platform ORDER BY platform")}
    con.close()
    return out


def con_region_counts(path: pathlib.Path) -> dict:
    con = sqlite3.connect(str(path))
    out = {r[0]: r[1] for r in con.execute("SELECT region,COUNT(*) FROM game_releases GROUP BY region ORDER BY region")}
    con.close()
    return out


def write_report(path: pathlib.Path, m: dict) -> None:
    c = m["counts"]
    lines = [
        "# SaveGuard game database coverage",
        "",
        f"Generated: {m['generated_at']}  ",
        f"Database version: {m['db_version']} (schema {m['schema_version']})  ",
        f"Database: `{m['database']['file']}` - {m['database']['size']:,} bytes, SHA-256 `{m['database']['sha256']}`",
        "",
        "## Source",
        "",
        f"- **andshrew/PlayStation-Titles** ({m['source']['license']}) - <{m['source']['url']}>",
        f"- Source snapshot `All_Titles.json`: {m['source']['entries']:,} entries, SHA-256 `{m['source']['sha256']}`",
        "- No data from online save services or personal data was used.",
        "",
        "## Counts",
        "",
        f"- Canonical games: {c['games']:,}",
        f"- Release records (regional title entries): {c['releases']:,}",
        f"- Titles / aliases: {c['game_titles']:,} / {c['game_aliases']:,}",
        f"- Editions derived from title names: {c['editions']:,}",
        f"- Seed covers embedded: {c['covers']} + generated placeholder",
        "",
        "### By platform (releases)",
        "",
    ]
    for k, v in m["platforms"].items():
        lines.append(f"- {k}: {v:,}")
    lines += ["", "### By region (releases)", ""]
    for k, v in m["regions"].items():
        lines.append(f"- {k}: {v:,}")
    lines += ["", "## Notes",
              "",
              "- A canonical game is grouped by PSN `conceptId`; entries without `conceptId` remain separate games and are never merged by name alone.",
              "- `dlc_or_addon` / `app_or_media` are heuristic flags derived from title names/IDs; they are hints, not authoritative metadata.",
              "- Edition labels are derived from title-name keywords (Standard/Deluxe/Ultimate/...); an empty edition means unspecified.",
              "- Region groups are derived from the first letter of the PSN region/publisher prefix (U=Americas, E=Europe, J=Japan, H=Asia, K=Korea, I=International).",
              "- Cover art embedded in the database are the existing SaveGuard seed icons; cover art remains the property of its publishers.",
              ""]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    raise SystemExit(main())
