#!/usr/bin/env python3
"""Generate payload/src/sg_title_db.c/.h from public title catalogues.

Inputs (JSON):
  titles_map.json  : { title_id: [concept_id, name, content_id, region, source] }
                     (andshrew PS5/PS4 title lists)
  title_meta.json  : { title_id: { name, icon, ... } }  extra title names / icon URLs
  icons_jpg/       : { title_id }.jpg  256x256 JPEG covers converted from public
                     icon0.webp (prosperopatches) or PS Store artwork / appmeta icon0.png

Only titles listed in title_meta.json are embedded (the save-only titles seen on the
target console plus their cover icons), keeping the agent ELF small.

Usage: python tools/gen_title_db.py <titles_map.json> <title_meta.json> <icons_jpg_dir>
"""
import json
import pathlib
import sys

# Titles that are not main games (override catalogue default 0 = main game).
KINDS = {
    "PPSA03142": 1,  # Ratchet & Clank: Rift Apart Digital Deluxe Bonus Content (add-on)
    "PPSA01651": 2,  # YouTube (media app)
}

HEADER = """/* Embedded title metadata/icons for save-only games (generated). MIT. */
#ifndef SG_TITLE_DB_H
#define SG_TITLE_DB_H

typedef struct {
    const char *title_id;
    const char *name;
    const char *concept_id;
    const char *content_id;
    int kind; /* 0 = main game, 1 = add-on / extra content, 2 = app / media */
    const unsigned char *icon_jpeg;
    unsigned int icon_len;
} sg_title_db_entry;

const sg_title_db_entry *sg_title_db_find(const char *title_id);

#endif
"""


def cesc(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    tmap = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
    tmeta = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
    jdir = pathlib.Path(sys.argv[3])
    proj = pathlib.Path(__file__).resolve().parent.parent
    src = proj / "payload" / "src"
    (src / "sg_title_db.h").write_text(HEADER, encoding="utf-8", newline="\n")

    entries = []
    for tid in sorted(tmeta.keys()):
        info = tmap.get(tid)
        if not info:
            print("WARN: missing in titles_map:", tid)
            continue
        concept, name, content, region, fn = info
        nm = name or (tmeta.get(tid) or {}).get("name") or tid
        jp = jdir / (tid + ".jpg")
        data = jp.read_bytes() if jp.exists() else b""
        entries.append((tid, nm, concept or "", content or "", KINDS.get(tid, 0), data))

    lines = [
        "/* Embedded title metadata/icons for save-only games (generated from public title catalogues; MIT). */",
        '#include "sg_title_db.h"',
        "#include <string.h>",
        "",
    ]
    for i, (_tid, _nm, _concept, _content, _kind, data) in enumerate(entries):
        if data:
            hexs = ",".join("0x%02x" % b for b in data)
            lines.append("static const unsigned char sg_tdb_icon_%d[] = {%s};" % (i, hexs))
    lines.append("")
    lines.append("static const sg_title_db_entry sg_title_db[] = {")
    for i, (tid, nm, concept, content, kind, data) in enumerate(entries):
        icon = "sg_tdb_icon_%d" % i if data else "0"
        lines.append('    {"%s", "%s", "%s", "%s", %d, %s, %du},' % (
            cesc(tid), cesc(nm), cesc(concept), cesc(content), kind, icon, len(data)))
    lines.append("};")
    lines.append("""
const sg_title_db_entry *sg_title_db_find(const char *title_id) {
    if (!title_id) return 0;
    size_t n = sizeof(sg_title_db) / sizeof(sg_title_db[0]);
    for (size_t i = 0; i < n; i++)
        if (strcmp(sg_title_db[i].title_id, title_id) == 0) return &sg_title_db[i];
    return 0;
}
""")
    out = src / "sg_title_db.c"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    icons = sum(1 for e in entries if e[5])
    print("entries %d, with icon %d, %s size %d bytes" % (len(entries), icons, out.name, out.stat().st_size))


if __name__ == "__main__":
    main()
