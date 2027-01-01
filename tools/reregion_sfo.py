#!/usr/bin/env python3
"""Re-region a *decrypted* PS4/PS5 save export by patching Title IDs.

Supported inputs (all already decrypted):
  * a single decrypted save folder containing ``sce_sys/param.sfo``;
  * a Garlic Save Manager / GarlicSaves decrypted export folder (``PPSA#####/sdimg_*/...``);
  * a ZIP of such an export (the common ``PPSA#####_saves_dec.zip`` download).

For every save slot the length-preserving PS5 layout is patched:
  * ``sce_sys/param.sfo``: all complete occurrences of the 9-byte source Title ID.
    On PS5 this is ``TITLE_ID`` plus two copies inside the binary ``PARAMS`` field
    (verified against a working PPSA01717 -> PPSA01716 sample: 3 occurrences per SFO).
  * ``chives.json`` (present in Garlic decrypted exports): its single ``title_id`` value,
    preserving the rest of the file byte-for-byte. Garlic's importer requires it to match
    the SFO title ID; it is host-side export/rebuild metadata, not a game save file.
  * the top-level ``PPSA#####`` folder/prefix is renamed when it matches the source ID.

Game data, keystone, account ID, save revisions and all other bytes are copied unchanged.
This tool does NOT decrypt, mount, re-encrypt, resign or install anything; SaveGuard backups
store sealed images without ``sce_sys/param.sfo`` and are rejected. Restoring the result needs
a separate re-encrypt/import workflow (for example Garlic Save Manager), and whether the game
accepts the converted save must be tested in-game.

The local game database is used to require that source and target belong to the same canonical
game and platform. Source files are never modified.

Usage:
  python tools/reregion_sfo.py --input PPSA01717_saves_dec.zip --target PPSA01716 --out PPSA01716_saves_dec.zip
  python tools/reregion_sfo.py --input PPSA01717 --target PPSA01716 --out PPSA01716
  python tools/reregion_sfo.py --save-folder DECRYPTED_SINGLE_SLOT --target CUSA##### --out NEW_FOLDER
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "gamedb" / "saveguard_gamedb.sqlite"
TITLE_RE = re.compile(r"^(CUSA|PPSA)\d{5}$")
SFO_MAGIC = b"\x00PSF"
SFO_HEADER_SIZE = 20
SFO_ENTRY_SIZE = 16
CHIVES_TITLE_RE = re.compile(r'("title_id"\s*:\s*")([^"\\]*)(")')


def parse_sfo(data: bytes) -> dict:
    """Parse a real PSF/SFO file (entry table at offset 0x14, key table, data table)."""
    if len(data) < SFO_HEADER_SIZE or data[:4] != SFO_MAGIC:
        raise ValueError("not a PSF/SFO file")
    version, key_off, data_off, count = struct.unpack_from("<IIII", data, 4)
    table_end = SFO_HEADER_SIZE + count * SFO_ENTRY_SIZE
    if count > 4096 or table_end > len(data):
        raise ValueError("invalid SFO entry table")
    if key_off < table_end or data_off < key_off or data_off > len(data):
        raise ValueError("invalid SFO table offsets")
    entries = []
    for i in range(count):
        off = SFO_HEADER_SIZE + i * SFO_ENTRY_SIZE
        if off + SFO_ENTRY_SIZE > len(data):
            raise ValueError("truncated SFO entry table")
        key_rel, fmt, length, max_len, data_rel = struct.unpack_from("<HHIII", data, off)
        kstart = key_off + key_rel
        if kstart < key_off or kstart >= data_off:
            raise ValueError("invalid SFO key offset")
        kend = data.find(b"\x00", kstart, data_off)
        if kend < 0:
            raise ValueError("unterminated SFO key")
        key = data[kstart:kend].decode("ascii", "replace")
        value_off = data_off + data_rel
        if length > max_len or value_off + length > len(data):
            raise ValueError("invalid SFO value range")
        raw = data[value_off:value_off + length]
        if fmt == 0x0204:
            value = raw.rstrip(b"\x00").decode("utf-8", "replace")
        elif fmt == 0x0404 and len(raw) >= 4:
            value = struct.unpack_from("<I", raw, 0)[0]
        else:
            value = raw
        entries.append({
            "key": key, "format": fmt, "length": length, "max_length": max_len,
            "offset": value_off, "value": value,
        })
    return {"version": version, "key_table": key_off, "data_table": data_off, "entries": entries}


def sfo_field(parsed: dict, key: str):
    for entry in parsed["entries"]:
        if entry["key"] == key:
            return entry["value"]
    return None


def canonical_platform_ok(source_title: str, target_title: str) -> bool:
    return TITLE_RE.match(source_title) is not None and TITLE_RE.match(target_title) is not None \
        and source_title[:4] == target_title[:4]


def lookup_release(db_path: pathlib.Path | None, title_id: str) -> dict | None:
    if not db_path or not pathlib.Path(db_path).is_file():
        return None
    con = sqlite3.connect(f"file:{pathlib.Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        row = con.execute(
            "SELECT r.game_id, r.title_id, r.title_id_full, r.platform, r.region, r.name, "
            "g.canonical_name, r.content_id, r.edition_id "
            "FROM game_releases r JOIN games g ON g.id=r.game_id WHERE r.title_id=? "
            "ORDER BY r.is_primary DESC, r.id LIMIT 1",
            (title_id,)).fetchone()
        if not row:
            return None
        return {"game_id": row[0], "title_id": row[1], "title_id_full": row[2],
                "platform": row[3], "region": row[4], "name": row[5],
                "canonical_name": row[6], "content_id": row[7]}
    finally:
        con.close()


def check_pair(source_title: str, target_title: str, db_path: pathlib.Path | None) -> dict:
    if not TITLE_RE.match(source_title) or not TITLE_RE.match(target_title):
        raise ValueError("title IDs must look like CUSA12345 or PPSA12345")
    if source_title == target_title:
        raise ValueError("source and target title ID are identical")
    if source_title[:4] != target_title[:4]:
        raise ValueError("cross-platform re-region (PS4 <-> PS5) is not supported")
    src = lookup_release(db_path, source_title)
    dst = lookup_release(db_path, target_title)
    if db_path and pathlib.Path(db_path).is_file():
        if not src or not dst:
            raise ValueError("source or target title ID not found in the game database")
        if src["game_id"] != dst["game_id"]:
            raise ValueError("source and target do not belong to the same canonical game")
        if src["platform"] != dst["platform"]:
            raise ValueError("source and target platforms differ")
    return {"source": src, "target": dst}


def patch_param_sfo(data: bytes, target_title: str,
                    db_path: pathlib.Path | None = DEFAULT_DB) -> tuple[bytes, dict]:
    """Replace every complete source Title ID occurrence in a decrypted param.sfo."""
    target_title = target_title.upper()
    parsed = parse_sfo(data)
    source_title = sfo_field(parsed, "TITLE_ID")
    if not isinstance(source_title, str) or not TITLE_RE.match(source_title):
        raise ValueError("TITLE_ID missing or invalid in param.sfo")
    info = check_pair(source_title, target_title, db_path)
    source_b = source_title.encode("ascii")
    target_b = target_title.encode("ascii")
    if len(source_b) != len(target_b):
        raise ValueError("title IDs differ in length")
    count = data.count(source_b)
    if count == 0:
        raise ValueError("source title ID not found in param.sfo bytes")
    patched = data.replace(source_b, target_b)
    if len(patched) != len(data):
        raise ValueError("patch is not length preserving")
    new_parsed = parse_sfo(patched)
    if sfo_field(new_parsed, "TITLE_ID") != target_title:
        raise ValueError("TITLE_ID field not patched")
    if [e["key"] for e in parsed["entries"]] != [e["key"] for e in new_parsed["entries"]]:
        raise ValueError("SFO entry table changed unexpectedly")
    if source_b in patched:
        raise ValueError("source title ID still present after patch")
    info.update({
        "source_title_id": source_title,
        "target_title_id": target_title,
        "occurrences_patched": count,
        "original_sha256": hashlib.sha256(data).hexdigest(),
        "patched_sha256": hashlib.sha256(patched).hexdigest(),
    })
    return patched, info


def patch_chives_json(data: bytes, target_title: str,
                      source_title: str | None = None) -> tuple[bytes, dict]:
    """Patch only the single ``title_id`` string in a Garlic decrypted-export chives.json."""
    target_title = target_title.upper()
    try:
        text = data.decode("utf-8")
        obj = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"chives.json is not valid UTF-8 JSON: {exc}")
    if not isinstance(obj, dict):
        raise ValueError("chives.json root is not an object")
    old = obj.get("title_id")
    if not isinstance(old, str) or not TITLE_RE.match(old):
        raise ValueError("chives.json title_id missing or invalid")
    if source_title and old != source_title:
        raise ValueError("chives.json title_id does not match param.sfo")
    if old[:4] != target_title[:4]:
        raise ValueError("chives.json platform would change (cross-platform not supported)")
    if old == target_title:
        raise ValueError("chives.json already has the target title ID")
    matches = list(CHIVES_TITLE_RE.finditer(text))
    if len(matches) != 1 or matches[0].group(2) != old:
        raise ValueError("chives.json must contain exactly one plain title_id value")
    m = matches[0]
    patched_text = text[:m.start(2)] + target_title + text[m.end(2):]
    patched = patched_text.encode("utf-8")
    if len(patched) != len(data):
        raise ValueError("chives.json patch is not length preserving")
    try:
        new_obj = json.loads(patched_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"patched chives.json is invalid: {exc}")
    expected = dict(obj)
    expected["title_id"] = target_title
    if new_obj != expected:
        raise ValueError("chives.json changed beyond title_id")
    return patched, {
        "source_title_id": old,
        "target_title_id": target_title,
        "occurrences_patched": 1,
        "original_sha256": hashlib.sha256(data).hexdigest(),
        "patched_sha256": hashlib.sha256(patched).hexdigest(),
    }


def _validate_target(target_title: str) -> str:
    target = target_title.upper()
    if not TITLE_RE.match(target):
        raise ValueError("title IDs must look like CUSA12345 or PPSA12345")
    return target


def _ensure_output_outside(out: pathlib.Path, src: pathlib.Path) -> None:
    out_r = out.resolve()
    src_r = src.resolve()
    if out_r == src_r or src_r in out_r.parents:
        raise ValueError("output must not be inside the source folder")
    if out_r in src_r.parents:
        raise ValueError("output must not be a parent of the source folder")


def patch_save_folder(src: pathlib.Path, out: pathlib.Path, target_title: str,
                      db_path: pathlib.Path | None = DEFAULT_DB) -> dict:
    """Patch one decrypted save slot folder (containing sce_sys/param.sfo)."""
    src = pathlib.Path(src)
    out = pathlib.Path(out)
    target_title = _validate_target(target_title)
    sfo_path = src / "sce_sys" / "param.sfo"
    if not sfo_path.is_file():
        raise ValueError("save folder has no sce_sys/param.sfo (decrypted save required)")
    if out.exists():
        raise ValueError(f"output already exists: {out}")
    _ensure_output_outside(out, src)
    sfo_data = sfo_path.read_bytes()
    patched_sfo, info = patch_param_sfo(sfo_data, target_title, db_path)
    chives_patch = None
    chives_path = src / "chives.json"
    patched_chives = None
    if chives_path.is_file():
        patched_chives, chives_patch = patch_chives_json(
            chives_path.read_bytes(), target_title, info["source_title_id"])
    shutil.copytree(src, out)
    (out / "sce_sys" / "param.sfo").write_bytes(patched_sfo)
    changed = ["sce_sys/param.sfo"]
    if patched_chives is not None:
        (out / "chives.json").write_bytes(patched_chives)
        changed.append("chives.json")
    info = dict(info)
    info.update({
        "ok": True,
        "save_name": src.name,
        "chives": chives_patch,
        "files_changed": changed,
    })
    return info


def _export_save_dirs(root: pathlib.Path) -> list[pathlib.Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir()
                  if p.is_dir() and (p / "sce_sys" / "param.sfo").is_file())


def _find_export_root(base: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path | None]:
    """Return (export_root, wrapper_dir_or_None).

    ``export_root`` directly contains sdimg_* save slot directories. A decrypted ZIP from
    Garlic usually wraps it in one ``PPSA#####`` directory.
    """
    if _export_save_dirs(base):
        return base, None
    children = [p for p in sorted(base.iterdir()) if p.is_dir()] if base.is_dir() else []
    wrapped = [p for p in children if _export_save_dirs(p)]
    if len(wrapped) == 1:
        return wrapped[0], wrapped[0]
    raise ValueError("input contains no decrypted save folders with sce_sys/param.sfo")


def patch_decrypted_export(src_root: pathlib.Path, out_dir: pathlib.Path, target_title: str,
                           db_path: pathlib.Path | None = DEFAULT_DB) -> dict:
    """Patch a Garlic-style decrypted export directory (directly containing sdimg_* slots)."""
    src_root = pathlib.Path(src_root)
    out_dir = pathlib.Path(out_dir)
    target_title = _validate_target(target_title)
    save_dirs = _export_save_dirs(src_root)
    if not save_dirs:
        raise ValueError("export folder contains no save slots with sce_sys/param.sfo")
    if out_dir.exists():
        raise ValueError(f"output already exists: {out_dir}")
    _ensure_output_outside(out_dir, src_root)
    # Validate every slot before writing anything.
    plans = []
    source_ids = set()
    for save_dir in save_dirs:
        rel = save_dir.relative_to(src_root)
        sfo_data = (save_dir / "sce_sys" / "param.sfo").read_bytes()
        patched_sfo, info = patch_param_sfo(sfo_data, target_title, db_path)
        source_ids.add(info["source_title_id"])
        chives_path = save_dir / "chives.json"
        patched_chives = chives_info = None
        if chives_path.is_file():
            patched_chives, chives_info = patch_chives_json(
                chives_path.read_bytes(), target_title, info["source_title_id"])
        plans.append((save_dir, rel, patched_sfo, info, patched_chives, chives_info))
    if len(source_ids) != 1:
        raise ValueError(f"export mixes source title IDs: {sorted(source_ids)}")
    source_title = next(iter(source_ids))
    # Each slot already checked source==target pair; now perform the copy into staging.
    out_dir.mkdir(parents=True)
    slot_names = {save_dir.name for save_dir in save_dirs}
    for child in sorted(src_root.iterdir()):
        if child.name in slot_names:
            continue
        if child.is_dir():
            shutil.copytree(child, out_dir / child.name)
        elif child.is_file():
            shutil.copy2(child, out_dir / child.name)
    saves = []
    for save_dir, rel, patched_sfo, info, patched_chives, chives_info in plans:
        dest = out_dir / rel
        shutil.copytree(save_dir, dest)
        (dest / "sce_sys" / "param.sfo").write_bytes(patched_sfo)
        changed = ["sce_sys/param.sfo"]
        if patched_chives is not None:
            (dest / "chives.json").write_bytes(patched_chives)
            changed.append("chives.json")
        saves.append({
            "save_name": rel.as_posix(),
            "files_changed": changed,
            "occurrences_patched": info["occurrences_patched"],
            "chives": chives_info,
            "source": info["source"],
            "target": info["target"],
        })
    return {
        "ok": True,
        "mode": "decrypted_export",
        "source_title_id": source_title,
        "target_title_id": target_title,
        "saves": saves,
        "saves_patched": len(saves),
        "source": plans[0][3]["source"],
        "target": plans[0][3]["target"],
    }


def _copy_export_to_zip(export_root: pathlib.Path, zip_out: pathlib.Path, prefix: str) -> None:
    tmp = zip_out.with_name(zip_out.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if prefix:
                zf.writestr(prefix.rstrip("/") + "/", b"")
            for path in sorted(export_root.rglob("*")):
                if not path.is_file():
                    continue
                arc = path.relative_to(export_root).as_posix()
                if prefix:
                    arc = prefix.rstrip("/") + "/" + arc
                zf.write(path, arc)
        tmp.replace(zip_out)
    finally:
        if tmp.exists():
            tmp.unlink()


def patch_decrypted_export_zip(src_zip: pathlib.Path, out_zip: pathlib.Path, target_title: str,
                               db_path: pathlib.Path | None = DEFAULT_DB) -> dict:
    """Patch a Garlic-style decrypted export ZIP without touching the source archive."""
    src_zip = pathlib.Path(src_zip)
    out_zip = pathlib.Path(out_zip)
    target_title = _validate_target(target_title)
    if not src_zip.is_file():
        raise ValueError(f"input ZIP not found: {src_zip}")
    if out_zip.exists():
        raise ValueError(f"output already exists: {out_zip}")
    if out_zip.suffix.lower() != ".zip":
        raise ValueError("output for a ZIP input must be a .zip file")
    with tempfile.TemporaryDirectory(prefix="sg_reregion_") as td:
        temp = pathlib.Path(td)
        extract_root = temp / "in"
        extract_root.mkdir()
        entries = 0
        with zipfile.ZipFile(src_zip) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = info.filename.replace("\\", "/")
                pp = pathlib.PurePosixPath(name)
                if pp.is_absolute() or ".." in pp.parts or re.match(r"^[A-Za-z]:", name):
                    raise ValueError(f"unsafe ZIP member path: {info.filename!r}")
                dest = extract_root.joinpath(*pp.parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as fsrc, open(dest, "wb") as fdst:
                    shutil.copyfileobj(fsrc, fdst)
                entries += 1
        if entries == 0:
            raise ValueError("input ZIP is empty")
        export_root, wrapper = _find_export_root(extract_root)
        patched_root = temp / "out"
        summary = patch_decrypted_export(export_root, patched_root, target_title, db_path)
        source_title = summary["source_title_id"]
        # Rename the top-level wrapper when it carries the source title ID (or is absent).
        if wrapper is not None:
            if wrapper.name == source_title:
                prefix = target_title
            elif wrapper.name == target_title:
                prefix = wrapper.name
            else:
                # A non-title wrapper is preserved; never silently drop the structure.
                prefix = wrapper.name
        else:
            prefix = ""
        _copy_export_to_zip(patched_root, out_zip, prefix)
        summary = dict(summary)
        summary.update({
            "input": str(src_zip),
            "out": str(out_zip),
            "zip_prefix": prefix,
            "input_files": entries,
        })
        return summary


def _run_cli(args: argparse.Namespace) -> tuple[int, dict]:
    inp = pathlib.Path(args.input)
    out = pathlib.Path(args.out)
    target = _validate_target(args.target)
    db_path = pathlib.Path(args.db) if args.db else None
    if not inp.exists():
        raise ValueError(f"input not found: {inp}")
    if out.exists():
        raise ValueError(f"output already exists: {out}")
    if inp.is_file():
        if inp.suffix.lower() != ".zip":
            raise ValueError("file input must be a decrypted export .zip")
        summary = patch_decrypted_export_zip(inp, out, target, db_path)
        return 0, summary
    # Directory input: single slot or decrypted export tree.
    if (inp / "sce_sys" / "param.sfo").is_file():
        if out.suffix.lower() == ".zip":
            raise ValueError("use a directory output for a single save folder input")
        info = patch_save_folder(inp, out, target, db_path)
        info.update({"input": str(inp), "out": str(out)})
        return 0, info
    export_root, wrapper = _find_export_root(inp)
    if out.suffix.lower() == ".zip":
        raise ValueError("use a directory output for a directory input")
    if out.name != target:
        raise ValueError(f"output folder for a decrypted export must be named {target}")
    summary = patch_decrypted_export(export_root, out, target, db_path)
    wrapper_name = wrapper.name if wrapper is not None else None
    summary.update({
        "input": str(inp),
        "out": str(out),
        "wrapper_renamed": bool(wrapper_name == summary["source_title_id"]),
        "top_level_output": out.name if wrapper is not None or inp.name in (
            summary["source_title_id"], target) else None,
    })
    return 0, summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", "--save-folder", dest="input", required=True,
                    help="decrypted save folder, decrypted export folder, or export ZIP")
    ap.add_argument("--target", required=True, help="target Title ID (CUSA... or PPSA...)")
    ap.add_argument("--out", required=True, help="new output folder or .zip (must not exist)")
    ap.add_argument("--db", type=pathlib.Path, default=DEFAULT_DB, help="game database path")
    args = ap.parse_args()
    try:
        code, summary = _run_cli(args)
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        # Keep the JSON error convention; never leak file contents.
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
