# -*- coding: utf-8 -*-
"""Rebrand the portable MawGram exe into LiquidGram.exe (no compilation).

The patch is tied to the upstream MawGram build (currently 0.7.0).  The
LiquidGram version (default 0.9.1) and the GitHub repository used by the
built-in updater (default icyzeNGH/LiquidGram) are configurable so future
LiquidGram releases can be cut without recompiling.
"""
import argparse
import bisect
import json
import os
import re
import struct
import sys

from pefile import PE

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ap = argparse.ArgumentParser(description="Rebrand MawGram.exe into LiquidGram.exe (no compilation).")
ap.add_argument("--src", required=True, help="path to original MawGram.exe")
ap.add_argument("--dst", required=True, help="output LiquidGram.exe path")
ap.add_argument("--tools-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__))),
                help="directory with inventory.json / direct_refs.json / ascii_inv.json")
ap.add_argument("--icon-dir", default=os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "assets", "icon")),
    help="directory with liquidgram.ico and liquidgram_256_post7.png")
ap.add_argument("--version", default="0.9.1",
                help="LiquidGram version written to the updater and version resource (default 0.9.1)")
ap.add_argument("--repo", default="icyzeNGH/LiquidGram",
                help="GitHub owner/repo used by the built-in updater (default icyzeNGH/LiquidGram)")
args = ap.parse_args()

SRC = args.src
DST = args.dst
TOOLS = args.tools_dir
ICON = args.icon_dir
VERSION = args.version
REPO = args.repo

if not re.fullmatch(r"\d+\.\d+\.\d+(?:\.\d+)?", VERSION):
    raise SystemExit(f"bad --version: {VERSION!r} (expected X.Y.Z or X.Y.Z.W)")
if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", REPO):
    raise SystemExit(f"bad --repo: {REPO!r} (expected owner/name)")

BASE = 0x140000000
OLD = "MawGram"
NEW = "LiquidGram"
UPSTREAM_REPOS = ("metawka/MawGram", "mawwki/MawGram")


def rebrand_text(text):
    """MawGram -> LiquidGram plus repo/version redirects for updater strings."""
    for old_repo in UPSTREAM_REPOS:
        text = text.replace(old_repo, REPO)
    # strings already rebranded from a previous LiquidGram release still carry
    # the upstream GitHub owner (mawwki/LiquidGram, metawka/LiquidGram)
    for old_owner in ("mawwki", "metawka"):
        text = text.replace(old_owner + "/" + NEW, REPO)
    text = text.replace(OLD, NEW)
    text = text.replace("LiquidGram/0.7.0", f"LiquidGram/{VERSION}")
    return text

orig = open(SRC, "rb").read()
data = bytearray(orig)
pe = PE(data=orig, fast_load=True)

SEC_RVA = 0x117AF000
sec = bytearray()


def off(rva):
    return pe.get_offset_from_rva(rva)


def alloc(blob, align=8):
    while len(sec) % align:
        sec.append(0)
    rva = SEC_RVA + len(sec)
    sec.extend(blob)
    return rva


def patch_disp32(site, new_target, expect_target=None):
    o = off(site)
    b0, b1, b2 = orig[o], orig[o + 1], orig[o + 2]
    assert b0 in (0x48, 0x4C) and b1 == 0x8D and (b2 & 0xC7) == 0x05, (
        "not a RIP lea", hex(site), orig[o:o + 7].hex()
    )
    old_disp = struct.unpack_from("<i", orig, o + 3)[0]
    old_target = site + 7 + old_disp
    if expect_target is not None:
        assert old_target == expect_target, (hex(site), hex(old_target), hex(expect_target))
    new_disp = new_target - (site + 7)
    assert -(1 << 31) <= new_disp < (1 << 31)
    struct.pack_into("<i", data, o + 3, new_disp)


# ---------------------------------------------------------------------------
# 1. DefaultData blob + Offsets table
# ---------------------------------------------------------------------------
inv = json.load(open(os.path.join(TOOLS, "inventory.json"), encoding="utf-8"))
lits = inv["lits"]
dr = json.load(open(os.path.join(TOOLS, "direct_refs.json"), encoding="utf-8"))
drset = {(d["lit_rva"], d["site"]): d for d in dr}

dd = inv["dd"]
assert dd["rva"] == 0x9211C40 and dd["chars"] == 284647
dd_off = off(dd["rva"])
dd_bytes = orig[dd_off:dd_off + dd["chars"] * 2]
dd_old_units = dd["chars"]
assert dd_bytes.decode("utf-16-le").encode("utf-16-le") == dd_bytes
assert len(dd_bytes) == dd_old_units * 2
old_occ = [m.start() // 2 for m in re.finditer(re.escape(OLD.encode("utf-16-le")), dd_bytes)]
assert len(old_occ) == 69, len(old_occ)
new_dd_bytes = dd_bytes.decode("utf-16-le").replace(OLD, NEW).encode("utf-16-le")
new_dd_units = len(new_dd_bytes) // 2
assert new_dd_units == dd_old_units + 3 * len(old_occ)
assert b"\x00\x00" not in new_dd_bytes[:0]

offs_rva, n_off = 0xC0099F0, 12294
offs_off = off(offs_rva)
offs = list(struct.unpack_from("<%di" % n_off, orig, offs_off))
assert offs[0] == 0 and offs[-1] == dd_old_units
assert all(offs[i] <= offs[i + 1] for i in range(n_off - 1))
for p in old_occ:
    j = bisect.bisect_right(offs, p)
    if j < n_off:
        assert offs[j] >= p + 7, ("offset inside occurrence", offs[j], p)
new_offs = [o + 3 * bisect.bisect_left(old_occ, o) for o in offs]
assert new_offs[-1] == new_dd_units
assert all(new_offs[i] <= new_offs[i + 1] for i in range(n_off - 1))
dd_new_rva = alloc(new_dd_bytes, 2)
gv = off(0x41FD53B)
assert struct.unpack_from("<I", orig, gv)[0] == dd["rva"]
struct.pack_into("<I", data, gv, dd_new_rva)
struct.pack_into("<%di" % n_off, data, offs_off, *new_offs)
print("DefaultData: old units %d new units %d new rva %#x" % (dd_old_units, new_dd_units, dd_new_rva))

# ---------------------------------------------------------------------------
# 2. UTF-16 literals
# ---------------------------------------------------------------------------
def full_lit_text(l):
    o = off(l["rva"])
    return orig[o:o + l["chars"] * 2].decode("utf-16-le")


# The setup-asset check in the updater looks for a literal name prefix.  Our
# release assets are versioned (LiquidGram-0.9.1-setup-x64.exe), so accept any
# "LiquidGram-" prefixed .exe instead of the upstream "MawGram-setup-x64".
SETUP_PREFIX_OLD = "MawGram-setup-x64"
SETUP_PREFIX_NEW = "LiquidGram-"


def lit_new_text(txt):
    if txt == SETUP_PREFIX_OLD:
        return SETUP_PREFIX_NEW
    return rebrand_text(txt)


repl = [l for l in lits if l["rva"] < 0x11600000]
for i, l in enumerate(lits):
    if l["rva"] < 0x11600000:
        assert OLD in full_lit_text(l), (i, hex(l["rva"]))
print("lits to replace:", len(repl), "rsrc lits:", sum(1 for l in lits if l["rva"] >= 0x11600000))

lit_map = {}
for l in repl:
    old_text = full_lit_text(l)
    nt = lit_new_text(old_text)
    assert nt != old_text, (hex(l["rva"]), old_text)
    nb = nt.encode("utf-16-le") + b"\x00\x00"
    nrva = alloc(nb, 2)
    lit_map[l["rva"]] = (nrva, len(nt), nt)

SPECIAL_OK = {(0x7E3DD80, 0x28C344F), (0x7EA1E40, 0x2D8A5F3), (0x7EEBD08, 0x30BF600)}
BOGUS = {(0x7EA5330, 0x650D095), (0x92B7B10, 0x3107F7), (0x92B8740, 0x31148E)}

n_std = n_special = n_bogus = 0
for l in repl:
    nrva, nchars, nt = lit_map[l["rva"]]
    for r in l["refs_direct"]:
        site = r["site"]
        delta = r["delta"]
        old_target = r["target"]
        key = (l["rva"], site)
        assert old_target == l["rva"] + delta, (hex(l["rva"]), hex(site), delta)
        if key in BOGUS:
            n_bogus += 1
            continue
        d = drset[key]
        if d["std"]:
            assert delta % 2 == 0
            patch_disp32(site, nrva + delta, expect_target=old_target)
            lm = d["len_mov"][0]
            lo = off(lm)
            assert orig[lo:lo + 2] == b"\x41\xb8", (hex(lm), orig[lo:lo + 6].hex())
            oldlen = struct.unpack_from("<i", orig, lo + 2)[0]
            char_delta = delta // 2
            assert oldlen == l["chars"] - char_delta, (
                hex(l["rva"]), hex(site), oldlen, l["chars"], delta
            )
            struct.pack_into("<i", data, lo + 2, nchars - char_delta)
            n_std += 1
        else:
            assert key in SPECIAL_OK, ("unexpected nonstd", hex(l["rva"]), hex(site))
            patch_disp32(site, nrva, expect_target=old_target)
            if key == (0x7EEBD08, 0x30BF600):
                lm = 0x30BF5CF
                lo = off(lm)
                assert orig[lo:lo + 2] == b"\x41\xb8"
                struct.pack_into("<i", data, lo + 2, nchars)
            n_special += 1

for l in repl:
    nrva, nchars, nt = lit_map[l["rva"]]
    for p in l["refs_ptr"]:
        slot, delta = p["slot"], p["delta"]
        so = off(slot)
        oldq = struct.unpack_from("<Q", orig, so)[0]
        assert oldq == BASE + l["rva"] + delta, (hex(slot), hex(oldq), hex(l["rva"]), delta)
        struct.pack_into("<Q", data, so, BASE + nrva + delta)

# the shared r8d length for the two OpenCode CLI strings
assert struct.unpack_from("<i", data, off(0x30BF5CF) + 2)[0] == len(lit_map[0x7EEBCC8][2]) == len(lit_map[0x7EEBD08][2]) == 31
print("utf16 refs: std=%d special=%d bogus_skipped=%d" % (n_std, n_special, n_bogus))

# ---------------------------------------------------------------------------
# 3. ASCII/UTF-8 strings
# ---------------------------------------------------------------------------
ascii_inv = json.load(open(os.path.join(TOOLS, "ascii_inv.json"), encoding="utf-8"))
ainv = {e["rva"]: e for e in ascii_inv}

APP_OLD = 0x7C3C6B8
app_new = alloc(NEW.encode("ascii") + b"\x00", 8)
slots = ainv[APP_OLD]["ptr"]
assert len(slots) == 14
for p in slots:
    slot, delta = p["slot"], p["delta"]
    assert delta == 0
    so = off(slot)
    assert struct.unpack_from("<Q", orig, so)[0] == BASE + APP_OLD, hex(slot)
    assert struct.unpack_from("<Q", orig, so + 8)[0] == 7, hex(slot)
    struct.pack_into("<Q", data, so, BASE + app_new)
    struct.pack_into("<Q", data, so + 8, len(NEW))

STACK_SITES = [0xB4C4A9, 0x149E2DC, 0x153342D, 0x15335F5, 0x27D9A42, 0x2B0584C, 0x2C8A28C,
               0x2C99D43, 0x306C189, 0x30A0594, 0x32F5FE7, 0x33095E0, 0x3AB19CF, 0x3AC8AC2,
               0x3D576E3, 0x3D5780F]
UTF8_SITES = [0x2DFA39A, 0x2DFBC20, 0x2E002B4, 0x2E0179A, 0x2E01A8F, 0x2E01DA8,
              0x2E551EE, 0x2E5663F, 0x2F9036E]
for s in STACK_SITES:
    patch_disp32(s, app_new, expect_target=APP_OLD)
    o = off(s)
    assert orig[o - 4:o] == b"\x07\x00\x00\x00", (hex(s), orig[o - 12:o].hex())
    struct.pack_into("<I", data, o - 4, len(NEW))
for s in UTF8_SITES:
    patch_disp32(s, app_new, expect_target=APP_OLD)
assert len(STACK_SITES) == 16 and len(UTF8_SITES) == 9

ASCII_SITES = [
    (0x7C3C728, [0xB4DF77]),
    (0x7C3C758, [0xB4E03D]),
    (0x7C3C798, [0xB4E1FB]),
    (0x7C3C7B8, [0xB4E245]),
    (0x7C3C7C8, [0xB4E2CA]),
    (0x7C3C7E0, [0xB4E314]),
    (0x7C3C7F0, [0xB4E391]),
    (0x7C3C818, [0xB4E3E5]),
    (0x7E878A0, [0x2C8B044, 0x2C8B116]),
    (0x7EAB270, [0x2DF0E21]),
    (0x7EC22B0, [0x2EEDAE1]),
    (0x7ED0CE8, [0x2F2D9D9]),
    (0x7ED17F8, [0x2F4BAB5, 0x2F4C1E2, 0x2F509D1, 0x2F50D62]),
    (0x7ED3780, [0x2F6481C]),
    (0x7ED8AB0, [0x2FA3D8D]),
    (0x7ED8AF8, [0x2FBDD78]),
]
for old_rva, sites in ASCII_SITES:
    o = off(old_rva)
    e = orig.index(b"\x00", o)
    old_text = orig[o:e].decode("utf-8")
    assert OLD in old_text, (hex(old_rva), old_text)
    nt = rebrand_text(old_text)
    assert nt != old_text, (hex(old_rva), old_text)
    nrva = alloc(nt.encode("utf-8") + b"\x00", 8)
    for s in sites:
        patch_disp32(s, nrva, expect_target=old_rva)
    print("  ascii %#x -> %#x (%d->%d) sites=%s" % (old_rva, nrva, len(old_text.encode()), len(nt.encode()), [hex(x) for x in sites]))

# Presets catalog URL (ASCII, not part of the generic table because it also
# carries a raw length immediate and a pointer to the end of the string).
CAT_OLD = 0x7ECC250
CAT_SITE = 0x565BAA
CAT_END_SITE = 0x565BC4
CAT_LEN_MOV = 0x565BB6
co = off(CAT_OLD)
ce = orig.index(b"\x00", co)
cat_old_text = orig[co:ce].decode("utf-8")
assert cat_old_text == "https://raw.githubusercontent.com/mawwki/MawGram/main/presets/catalog.json", cat_old_text
cat_new_text = rebrand_text(cat_old_text)
assert cat_new_text != cat_old_text
cat_rva = alloc(cat_new_text.encode("utf-8") + b"\x00", 8)
clo = off(CAT_LEN_MOV)
assert orig[clo:clo + 2] == b"\x41\xb8", (hex(CAT_LEN_MOV), orig[clo:clo + 6].hex())
cat_old_span = struct.unpack_from("<i", orig, clo + 2)[0]  # strlen + 1
assert cat_old_span == len(cat_old_text) + 1, (cat_old_span, len(cat_old_text))
cat_new_span = len(cat_new_text) + 1
patch_disp32(CAT_SITE, cat_rva, expect_target=CAT_OLD)
patch_disp32(CAT_END_SITE, cat_rva + cat_old_span, expect_target=CAT_OLD + cat_old_span)
struct.pack_into("<i", data, clo + 2, cat_new_span)
print("  ascii presets catalog %#x -> %#x (%r -> %r)" % (CAT_OLD, cat_rva, cat_old_text, cat_new_text))

UTF8_STRINGS = [(0x7EC9070, 0x7EC8EF0), (0x7EC9368, 0x7EC8F88)]
for old_rva, slot in UTF8_STRINGS:
    o = off(old_rva)
    e = orig.index(b"\x00", o)
    old_text = orig[o:e].decode("utf-8")
    assert OLD in old_text, (hex(old_rva), old_text)
    nt = rebrand_text(old_text)
    nrva = alloc(nt.encode("utf-8") + b"\x00", 8)
    so = off(slot)
    assert struct.unpack_from("<Q", orig, so)[0] == BASE + old_rva, hex(slot)
    # uniqueness of the pointer
    pat = struct.pack("<Q", BASE + old_rva)
    cnt = 0
    pos = 0
    while True:
        k = orig.find(pat, pos)
        if k < 0:
            break
        cnt += 1
        pos = k + 1
    assert cnt == 1, (hex(old_rva), cnt)
    struct.pack_into("<Q", data, so, BASE + nrva)
    print("  utf8 %#x -> %#x (%r -> %r)" % (old_rva, nrva, old_text, nt))

# ---------------------------------------------------------------------------
# 4. Version resource
# ---------------------------------------------------------------------------
VER_RVA = 0x11607EA8
VER_SIZE = 572
ver_off = off(VER_RVA)
ver_orig = orig[ver_off:ver_off + VER_SIZE]


def align4(n):
    return (n + 3) & ~3


def parse_node(buf, pos, end):
    start = pos
    wLength, wValueLength, wType = struct.unpack_from("<HHH", buf, pos)
    pos += 6
    ks = pos
    while pos + 1 < end and (buf[pos] != 0 or buf[pos + 1] != 0):
        pos += 2
    key = buf[ks:pos].decode("utf-16-le")
    pos += 2
    pos = align4(pos)
    vlen = wValueLength * 2 if wType == 1 else wValueLength
    value = buf[pos:pos + vlen]
    pos += vlen
    pos = align4(pos)
    node = {"key": key, "wType": wType, "wValueLength": wValueLength,
            "value": value, "children": [], "start": start, "wLength": wLength}
    nend = start + wLength
    while pos + 6 <= nend:
        nl, nv, nt = struct.unpack_from("<HHH", buf, pos)
        if nl < 6:
            break
        child = parse_node(buf, pos, nend)
        node["children"].append(child)
        pos = child["start"] + align4(child["wLength"])
    return node


def serialize_node(n):
    key = (n["key"] + "\x00").encode("utf-16-le")
    body = bytearray(struct.pack("<HHH", 0, n["wValueLength"], n["wType"]) + key)
    while len(body) % 4:
        body.append(0)
    body += n["value"]
    while len(body) % 4:
        body.append(0)
    for c in n["children"]:
        body += serialize_node(c)
    while len(body) % 4:
        body.append(0)
    struct.pack_into("<H", body, 0, len(body))
    return bytes(body)


root = parse_node(ver_orig, 0, len(ver_orig))
assert serialize_node(root) == ver_orig


def modify_ver(n):
    if n["key"] in ("FileDescription", "ProductName"):
        s = n["value"].decode("utf-16-le").rstrip("\x00")
        assert OLD in s, (n["key"], s)
        nv = (s.replace(OLD, NEW) + "\x00").encode("utf-16-le")
        n["value"] = nv
        n["wValueLength"] = len(nv) // 2
        print("  version %s: %r -> %r" % (n["key"], s, s.replace(OLD, NEW)))
    elif n["key"] in ("FileVersion", "ProductVersion"):
        s = n["value"].decode("utf-16-le").rstrip("\x00")
        nv = (VER4 + "\x00").encode("utf-16-le")
        n["value"] = nv
        n["wValueLength"] = len(nv) // 2
        print("  version %s: %r -> %r" % (n["key"], s, VER4))
    for c in n["children"]:
        modify_ver(c)


parts = [int(x) for x in VERSION.split(".")]
while len(parts) < 4:
    parts.append(0)
VER4 = ".".join(str(x) for x in parts)
ver_ms = (parts[0] << 16) | parts[1]
ver_ls = (parts[2] << 16) | parts[3]
fv = bytearray(root["value"])
assert len(fv) >= 52 and struct.unpack_from("<I", fv, 0)[0] == 0xFEEF04BD, fv[:8].hex()
struct.pack_into("<IIII", fv, 8, ver_ms, ver_ls, ver_ms, ver_ls)
root["value"] = bytes(fv)
print("  fixed version info -> %s (%08x %08x)" % (VER4, ver_ms, ver_ls))
modify_ver(root)
ver_new = serialize_node(root)
root2 = parse_node(ver_new, 0, len(ver_new))
assert root2["wLength"] == len(ver_new) and serialize_node(root2) == ver_new
ver_new_rva = alloc(ver_new, 4)
de_ver = 0x1108AA30
assert struct.unpack_from("<I", orig, de_ver)[0] == VER_RVA
assert struct.unpack_from("<I", orig, de_ver + 4)[0] == VER_SIZE
struct.pack_into("<II", data, de_ver, ver_new_rva, len(ver_new))
print("version info: %d -> %d bytes at rva %#x" % (VER_SIZE, len(ver_new), ver_new_rva))

# ---------------------------------------------------------------------------
# 4b. Updater version string + portable update PowerShell script
# ---------------------------------------------------------------------------
# kExteraBase ("0.7.0" at 0x7eb3cb8) is what the updater compares against and
# what VersionText() reports.  It sits in an ASCII literal block, so overwrite
# it in place (only same-length X.Y.Z versions are supported).
if len(VERSION) != 5:
    raise SystemExit("in-place updater version patch requires a 5-char X.Y.Z version, got %r" % VERSION)
ko = off(0x7EB3CB8)
assert orig[ko:ko + 6] == b"0.7.0\x00", orig[ko:ko + 6]
data[ko:ko + 5] = VERSION.encode("ascii")
print("  updater version (kExteraBase) 0.7.0 -> %s" % VERSION)

# The portable-update PowerShell script is a single ASCII literal.  Instead of
# relocating it (the block has no room to grow) rebrand it in place, keeping
# the result no longer than the original, and fix the length immediate.
PS_RVA = 0x7EB3F30
PS_LEN = 0x2261
PS_LEN_MOV = 0x2E5765C
PS_SITE = 0x2E57662
po = off(PS_RVA)
ps_old = orig[po:po + PS_LEN]
assert ps_old[-1] == 0 and ps_old.count(b"MawGram") == 2, ps_old.count(b"MawGram")
ps_text = ps_old[:-1]
ps_new = ps_text.replace(
    b"MawGram did not close in time, files were not touched.",
    b"LiquidGram did not close, files were not touched.",
)
ps_new = ps_new.replace(b"'MawGram.exe'", b"'LiquidGram.exe'")
assert b"MawGram" not in ps_new and len(ps_new) <= len(ps_text), len(ps_new)
assert ps_new != ps_text
data[po:po + len(ps_new)] = ps_new
data[po + len(ps_new):po + PS_LEN] = b"\x00" * (PS_LEN - len(ps_new))
plo = off(PS_LEN_MOV)
assert orig[plo:plo + 2] == b"\x41\xb8" and struct.unpack_from("<i", orig, plo + 2)[0] == PS_LEN
struct.pack_into("<i", data, plo + 2, len(ps_new) + 1)
patch_disp32(PS_SITE, PS_RVA, expect_target=PS_RVA)
print("  updater PowerShell script rebranded in place: %d -> %d bytes" % (PS_LEN, len(ps_new) + 1))

# ---------------------------------------------------------------------------
# 5. RT_ICON images + group icon sizes
# ---------------------------------------------------------------------------
ico = open(os.path.join(ICON, "liquidgram.ico"), "rb").read()
rsv, typ, cnt = struct.unpack_from("<HHH", ico, 0)
assert (rsv, typ) == (0, 1)
frames = []
for i in range(cnt):
    w, h, cc, r, pl, bc, sz, of = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
    frames.append(ico[of:of + sz])
assert len(frames) == 7
expect_dims = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (0, 0)]
for i, (w, h, *_) in enumerate([struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i) for i in range(cnt)]):
    assert (w, h) == expect_dims[i], (i, w, h)
old_icon_rvas = [0x115F6270, 0x115F6510, 0x115F69D0, 0x115F70E8, 0x115F7E38, 0x115F9380, 0x115FD5D8]
old_icon_sizes = [666, 1216, 1810, 3406, 5442, 16980, 43108]
for i, fr in enumerate(frames):
    de = 0x1108A9B0 + 16 * i
    assert struct.unpack_from("<I", orig, de)[0] == old_icon_rvas[i], i
    assert struct.unpack_from("<I", orig, de + 4)[0] == old_icon_sizes[i], i
    nrva = alloc(fr, 8)
    struct.pack_into("<II", data, de, nrva, len(fr))
grp_off = off(0x11607E40)
assert struct.unpack_from("<HHH", orig, grp_off) == (0, 1, 7)
for i, fr in enumerate(frames):
    eo = grp_off + 6 + 14 * i
    w, h, cc, r, pl, bc, sz, idv = struct.unpack_from("<BBBBHHIH", orig, eo)
    assert idv == i + 1 and sz == old_icon_sizes[i], (i, idv, sz)
    assert (w, h) == expect_dims[i], (i, w, h)
    struct.pack_into("<I", data, eo + 8, len(fr))
print("icons:", [(len(f)) for f in frames])

# ---------------------------------------------------------------------------
# 6. Embedded Qt resource PNGs (replace in place, shrink + zero pad)
# ---------------------------------------------------------------------------
qrc_new = open(os.path.join(ICON, "liquidgram_256_post7.png"), "rb").read()
assert qrc_new[:8] == b"\x89PNG\r\n\x1a\n"
assert len(qrc_new) <= 42879
QRC_BLOBS = [
    (0x8A9FD9A, 43108), (0x8B3C55D, 43108), (0x8BA0A36, 43108),
    (0x8AC5322, 42879),
    (0x8EDB47F, 77900), (0x8EEE4CF, 106038), (0x8F08309, 82101),
    (0x8F1C3C2, 176335), (0x8F47495, 155155), (0x8F6D2AC, 124544),
]
for bo, cap in QRC_BLOBS:
    assert int.from_bytes(orig[bo - 4:bo], "big") == cap, (hex(bo), orig[bo - 4:bo].hex())
    assert orig[bo:bo + 8] == b"\x89PNG\r\n\x1a\n", hex(bo)
    assert orig[bo + cap - 8:bo + cap] == b"IEND\xaeB`\x82", hex(bo)
    struct.pack_into(">I", data, bo - 4, len(qrc_new))
    data[bo:bo + len(qrc_new)] = qrc_new
    data[bo + len(qrc_new):bo + cap] = b"\x00" * (cap - len(qrc_new))
print("qrc blobs replaced:", len(QRC_BLOBS), "with", len(qrc_new), "byte png")

# ---------------------------------------------------------------------------
# 6b. Default purple accent (#9B72F2 / 9978c8)
# ---------------------------------------------------------------------------
ACCENT_REPLACEMENTS = [
    ("A6979C".encode("utf-16-le"), "9B72F2".encode("utf-16-le")),
    ("#9B72CF".encode("utf-16-le"), "#9B72F2".encode("utf-16-le")),
    (b"a6979c", b"9978c8"),
]
for old_b, new_b in ACCENT_REPLACEMENTS:
    assert len(old_b) == len(new_b)
    hits = []
    pos = 0
    while True:
        k = orig.find(old_b, pos)
        if k < 0:
            break
        hits.append(k)
        pos = k + 1
    assert len(hits) == 1, (old_b, [hex(h) for h in hits])
    data[hits[0]:hits[0] + len(old_b)] = new_b
    print("accent %r -> %r at file offset %#x" % (old_b[:16], new_b[:16], hits[0]))

# ---------------------------------------------------------------------------
# 7. Append section + patch headers
# ---------------------------------------------------------------------------
while len(sec) % 0x200:
    sec.append(0)
raw_size = len(sec)
SEC_RAW = len(orig)
assert SEC_RAW % 0x200 == 0
new_size_of_image = SEC_RVA + raw_size
# SizeOfImage must be section aligned (multiple of SectionAlignment 0x1000)
size_of_image = (new_size_of_image + 0xFFF) & ~0xFFF

fh = pe.FILE_HEADER.get_field_absolute_offset("NumberOfSections")
assert struct.unpack_from("<H", orig, fh)[0] == 9
struct.pack_into("<H", data, fh, 10)
oh_init = pe.OPTIONAL_HEADER.get_field_absolute_offset("SizeOfInitializedData")
oh_img = pe.OPTIONAL_HEADER.get_field_absolute_offset("SizeOfImage")
oh_chk = pe.OPTIONAL_HEADER.get_field_absolute_offset("CheckSum")
assert struct.unpack_from("<I", orig, oh_img)[0] == 0x117AF000
struct.pack_into("<I", data, oh_init, struct.unpack_from("<I", orig, oh_init)[0] + raw_size)
struct.pack_into("<I", data, oh_img, size_of_image)
struct.pack_into("<I", data, oh_chk, 0)

sec_hdr_off = pe.OPTIONAL_HEADER.get_file_offset() + pe.FILE_HEADER.SizeOfOptionalHeader + 9 * 40
assert sec_hdr_off == 0x398 and orig[sec_hdr_off:sec_hdr_off + 40] == b"\x00" * 40
sh = struct.pack("<8sIIIIIIHHI", b".lgdata\x00", raw_size, SEC_RVA, raw_size, SEC_RAW,
                 0, 0, 0, 0, 0x40000040)
data[sec_hdr_off:sec_hdr_off + 40] = sh

data.extend(sec)
open(DST, "wb").write(data)
print("written", DST, "old size", hex(len(orig)), "new size", hex(len(data)),
      "section rva", hex(SEC_RVA), "raw", hex(SEC_RAW), "raw_size", hex(raw_size))
