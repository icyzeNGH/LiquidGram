"""Apply LiquidGram feature patches to a LiquidGram.exe build (no recompilation).

Patches applied:
  1. Translucent grouped rows (main menu / settings):
       hijack the non-expressive Ui::PaintGroupedRow fill colour call so the
       resulting QColor gets an alpha derived from the hover amount.
  2. "Profile backgrounds" toggle (reuses margy_profile_gradients):
       when off, TopBar::effectiveColorProfile/effectiveCollectible and the
       peer pattern-emoji fallback are neutralised, so the profile header falls
       back to the clean glass panel. Label "Градиенты профилей" is renamed to
       "Фоны профилей".
  3. Composer cats default off: compiled default for cats_enabled -> false.

Usage:
    python features_patch.py --in LiquidGram.exe --out LiquidGram.patched.exe
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys

import pefile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

IMAGE_BASE = 0x140000000

# Existing code / data addresses in the current build (RVAs).
GROUPED_CALL_SITE = 0x51AFC1D          # call GroupedMix in non-expressive PaintGroupedRow
GROUPED_MIX = 0x2E60110
EFF_COLLECTIBLE = 0x25C55D0            # std::shared_ptr<...> TopBar::effectiveCollectible() const
EFF_COLLECTIBLE_RESUME = 0x25C55D5
EFF_COLOR_PROFILE = 0x25C57F0          # std::optional<...> TopBar::effectiveColorProfile() const
EFF_COLOR_PROFILE_RESUME = 0x25C57F5
PEER_PATTERN_CALL_SITE = 0x25D50FF     # call PeerData::profileBackgroundEmojiId() in updateCollectibleStatus
PEER_PATTERN_ORIG = 0x17A4DA0
PROFILE_GRADIENTS_ENABLED = 0x2F504B0  # Maw::Margy::ProfileGradientsEnabled()
DEFAULTS_CATS_ENABLED_IMM = 0x421664C  # bool true immediate in Defaults() for cats_enabled
DEFAULTS_MARGY_GRADIENTS_IMM = 0x421860F  # bool true immediate in Defaults() for margy_profile_gradients

LABEL_GRADIENTS_RVA = 0x7ECB020
LABEL_LEN_SITES = (0x2F46F1E, 0x2F24B7B)  # Margy settings box, onboarding row

NEW_SECTION_NAME = b".lgcode\x00"
NEW_SECTION_RVA = 0x11856000
NEW_SECTION_CHARS = 0x60000020          # CODE | EXECUTE | READ
CONST_OFF = 0x180
# QColor stores alpha as 16-bit (0..65535).  The row fill amount xmm6 is
# 0.055 + 0.035 * over (over in 0..1).  Map rest -> ~24% alpha, hover -> ~36%.
ALPHA_SLOPE = 224691.0
ALPHA_OFFSET = 3370.0
ALPHA_MAX = 0xFFFF

LABEL_OLD = "\u0413\u0440\u0430\u0434\u0438\u0435\u043d\u0442\u044b \u043f\u0440\u043e\u0444\u0438\u043b\u0435\u0439"  # Градиенты профилей
LABEL_NEW = "\u0424\u043e\u043d\u044b \u043f\u0440\u043e\u0444\u0438\u043b\u0435\u0439"  # Фоны профилей


def align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def rel32(at_rva: int, target_rva: int) -> bytes:
    return struct.pack("<i", target_rva - (at_rva + 5))


def build_grouped_stub(start: int) -> bytes:
    b = bytearray()

    def here() -> int:
        return start + len(b)

    b += b"\x48\x83\xec\x28"  # sub rsp, 0x28
    at = here()
    b += b"\xe8" + rel32(at, GROUPED_MIX)
    b += b"\x48\x89\x44\x24\x20"  # mov [rsp+0x20], rax
    at = here()
    b += b"\xf2\x0f\x10\x05" + struct.pack("<i", (start + CONST_OFF) - (at + 8))  # movsd xmm0, [slope]
    b += b"\xf2\x0f\x59\xc6"  # mulsd xmm0, xmm6
    at = here()
    b += b"\xf2\x0f\x58\x05" + struct.pack("<i", (start + CONST_OFF + 8) - (at + 8))  # addsd xmm0, [offset]
    b += b"\xf2\x0f\x2c\xc0"  # cvttsd2si eax, xmm0
    b += b"\x31\xd2"  # xor edx, edx
    b += b"\x85\xc0"  # test eax, eax
    b += b"\x0f\x48\xc2"  # cmovs eax, edx
    b += b"\xb9" + struct.pack("<I", ALPHA_MAX)  # mov ecx, ALPHA_MAX
    b += b"\x3b\xc1"  # cmp eax, ecx
    b += b"\x0f\x4f\xc1"  # cmovg eax, ecx
    b += b"\x48\x8b\x4c\x24\x20"  # mov rcx, [rsp+0x20]
    b += b"\x66\x89\x41\x04"  # mov [rcx+4], ax
    b += b"\x48\x8b\xc1"  # mov rax, rcx (return sret QColor pointer)
    b += b"\x48\x83\xc4\x28"  # add rsp, 0x28
    b += b"\xc3"  # ret
    return bytes(b)


def build_eff_color_stub(start: int) -> bytes:
    b = bytearray()

    def here() -> int:
        return start + len(b)

    # rcx = this, rdx = sret (std::optional<Data::ColorProfileSet>, engaged byte at +0x48)
    b += b"\x48\x83\xec\x38"  # sub rsp, 0x38
    b += b"\x48\x89\x4c\x24\x20"  # mov [rsp+0x20], rcx
    b += b"\x48\x89\x54\x24\x28"  # mov [rsp+0x28], rdx
    at = here()
    b += b"\xe8" + rel32(at, PROFILE_GRADIENTS_ENABLED)
    b += b"\x41\x89\xc0"  # mov r8d, eax
    b += b"\x48\x8b\x4c\x24\x20"  # mov rcx, [rsp+0x20]
    b += b"\x48\x8b\x54\x24\x28"  # mov rdx, [rsp+0x28]
    b += b"\x48\x83\xc4\x38"  # add rsp, 0x38
    b += b"\x45\x85\xc0"  # test r8d, r8d
    jz_at = len(b)
    b += b"\x74\x00"  # jz disabled
    b += b"\x48\x89\x5c\x24\x08"  # mov [rsp+8], rbx (replay overwritten prologue)
    at = here()
    b += b"\xe9" + rel32(at, EFF_COLOR_PROFILE_RESUME)
    target = here()
    rel8 = target - (start + jz_at + 2)
    assert 0 <= rel8 < 0x80, rel8
    b[jz_at + 1] = rel8
    b += b"\xc6\x42\x48\x00"  # mov byte ptr [rdx+0x48], 0 (optional disengaged)
    b += b"\x48\x8b\xc2"  # mov rax, rdx
    b += b"\xc3"  # ret
    return bytes(b)


def build_eff_collectible_stub(start: int) -> bytes:
    b = bytearray()

    def here() -> int:
        return start + len(b)

    # rcx = this, rdx = sret (std::shared_ptr, 16 bytes)
    b += b"\x48\x83\xec\x38"  # sub rsp, 0x38
    b += b"\x48\x89\x4c\x24\x20"  # mov [rsp+0x20], rcx
    b += b"\x48\x89\x54\x24\x28"  # mov [rsp+0x28], rdx
    at = here()
    b += b"\xe8" + rel32(at, PROFILE_GRADIENTS_ENABLED)
    b += b"\x41\x89\xc0"  # mov r8d, eax
    b += b"\x48\x8b\x4c\x24\x20"  # mov rcx, [rsp+0x20]
    b += b"\x48\x8b\x54\x24\x28"  # mov rdx, [rsp+0x28]
    b += b"\x48\x83\xc4\x38"  # add rsp, 0x38
    b += b"\x45\x85\xc0"  # test r8d, r8d
    jz_at = len(b)
    b += b"\x74\x00"
    b += b"\x48\x89\x5c\x24\x08"  # mov [rsp+8], rbx (replay overwritten prologue)
    at = here()
    b += b"\xe9" + rel32(at, EFF_COLLECTIBLE_RESUME)
    target = here()
    rel8 = target - (start + jz_at + 2)
    assert 0 <= rel8 < 0x80, rel8
    b[jz_at + 1] = rel8
    b += b"\x48\xc7\x02\x00\x00\x00\x00"  # mov qword ptr [rdx], 0
    b += b"\x48\xc7\x42\x08\x00\x00\x00\x00"  # mov qword ptr [rdx+8], 0
    b += b"\x48\x8b\xc2"  # mov rax, rdx
    b += b"\xc3"  # ret
    return bytes(b)


def build_peer_pattern_stub(start: int) -> bytes:
    b = bytearray()

    def here() -> int:
        return start + len(b)

    # rcx = peer; returns profile background emoji id or 0 when disabled
    b += b"\x48\x83\xec\x28"  # sub rsp, 0x28
    b += b"\x48\x89\x4c\x24\x20"  # mov [rsp+0x20], rcx
    at = here()
    b += b"\xe8" + rel32(at, PROFILE_GRADIENTS_ENABLED)
    b += b"\x41\x89\xc0"  # mov r8d, eax
    b += b"\x48\x8b\x4c\x24\x20"  # mov rcx, [rsp+0x20]
    b += b"\x48\x83\xc4\x28"  # add rsp, 0x28
    b += b"\x45\x85\xc0"  # test r8d, r8d
    jz_at = len(b)
    b += b"\x74\x00"
    at = here()
    b += b"\xe9" + rel32(at, PEER_PATTERN_ORIG)
    target = here()
    rel8 = target - (start + jz_at + 2)
    assert 0 <= rel8 < 0x80, rel8
    b[jz_at + 1] = rel8
    b += b"\x31\xc0"  # xor eax, eax
    b += b"\xc3"  # ret
    return bytes(b)


def build_code_blob() -> tuple[bytes, dict[str, int]]:
    blob = bytearray()
    offsets: dict[str, int] = {}
    for name, builder in (
        ("grouped", build_grouped_stub),
        ("eff_color", build_eff_color_stub),
        ("eff_collectible", build_eff_collectible_stub),
        ("peer_pattern", build_peer_pattern_stub),
    ):
        while len(blob) % 8:
            blob.append(0xCC)
        start = NEW_SECTION_RVA + len(blob)
        chunk = builder(start)
        offsets[name] = start
        blob += chunk
    assert len(blob) <= CONST_OFF, f"code blob too big: {len(blob)} > {CONST_OFF}"
    blob += b"\xcc" * (CONST_OFF - len(blob))
    blob += struct.pack("<dd", ALPHA_SLOPE, ALPHA_OFFSET)
    return bytes(blob), offsets


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst", required=True)
    args = ap.parse_args()

    data = bytearray(open(args.src, "rb").read())
    pe = pefile.PE(data=bytes(data), fast_load=True)
    if pe.FILE_HEADER.NumberOfSections != 10:
        raise SystemExit(f"unexpected NumberOfSections={pe.FILE_HEADER.NumberOfSections}")
    last = pe.sections[-1]
    last_name = last.Name.rstrip(b"\x00")
    if last_name != b".lgdata":
        raise SystemExit(f"unexpected last section {last_name!r}")

    def off(rva: int) -> int:
        return pe.get_offset_from_rva(rva)

    def patch(rva: int, old: bytes, new: bytes, what: str) -> None:
        assert len(old) == len(new), what
        o = off(rva)
        cur = bytes(data[o:o + len(old)])
        if cur != old:
            raise SystemExit(f"{what}: bytes at RVA {rva:#x} are {cur.hex()}, expected {old.hex()}")
        data[o:o + len(new)] = new
        print(f"patched {what:<28} RVA {rva:#010x}  {old.hex()} -> {new.hex()}")

    blob, stubs = build_code_blob()
    print("stubs:", {k: hex(v) for k, v in stubs.items()})

    # --- 1. Translucent grouped rows: call stub instead of GroupedMix ---
    site = GROUPED_CALL_SITE
    patch(
        site,
        b"\xe8" + rel32(site, GROUPED_MIX),
        b"\xe8" + rel32(site, stubs["grouped"]),
        "PaintGroupedRow -> alpha stub",
    )

    # --- 2. Profile backgrounds toggle (margy_profile_gradients) ---
    patch(
        EFF_COLOR_PROFILE,
        b"\x48\x89\x5c\x24\x08",
        b"\xe9" + rel32(EFF_COLOR_PROFILE, stubs["eff_color"]),
        "effectiveColorProfile hook",
    )
    patch(
        EFF_COLLECTIBLE,
        b"\x48\x89\x5c\x24\x08",
        b"\xe9" + rel32(EFF_COLLECTIBLE, stubs["eff_collectible"]),
        "effectiveCollectible hook",
    )
    patch(
        PEER_PATTERN_CALL_SITE,
        b"\xe8" + rel32(PEER_PATTERN_CALL_SITE, PEER_PATTERN_ORIG),
        b"\xe8" + rel32(PEER_PATTERN_CALL_SITE, stubs["peer_pattern"]),
        "peer pattern emoji call",
    )

    # Rename label "Градиенты профилей" -> "Фоны профилей" and fix lengths.
    old_lit = (LABEL_OLD.encode("utf-16-le") + b"\x00\x00")
    new_lit = (LABEL_NEW.encode("utf-16-le") + b"\x00\x00").ljust(len(old_lit), b"\x00")
    assert len(LABEL_NEW) == 13 and len(LABEL_OLD) == 18
    patch(LABEL_GRADIENTS_RVA, old_lit, new_lit, "label text")
    for rva in LABEL_LEN_SITES:
        patch(rva, b"\x41\xb8\x12\x00\x00\x00", b"\x41\xb8\x0d\x00\x00\x00", "label length")

    # --- 3. Cats default off (compiled default true -> false) ---
    patch(DEFAULTS_CATS_ENABLED_IMM, b"\x01", b"\x00", "cats_enabled default")

    # --- 2b. Profile backgrounds default off (margy_profile_gradients true -> false) ---
    patch(DEFAULTS_MARGY_GRADIENTS_IMM, b"\x01", b"\x00", "margy_profile_gradients default")

    # --- Append new executable section ---
    raw_off = align_up(len(data), pe.OPTIONAL_HEADER.FileAlignment)
    if raw_off != len(data):
        data += b"\x00" * (raw_off - len(data))
    raw_size = align_up(len(blob), pe.OPTIONAL_HEADER.FileAlignment)
    data += blob + b"\x00" * (raw_size - len(blob))

    e_lfanew = pe.DOS_HEADER.e_lfanew
    opt = e_lfanew + 24
    sec_table = opt + pe.FILE_HEADER.SizeOfOptionalHeader
    new_index = 10
    sec_entry = sec_table + new_index * 40
    assert data[sec_entry:sec_entry + 40] == b"\x00" * 40, "section header slot not empty"

    new_vsize = len(blob)
    new_size_of_image = align_up(NEW_SECTION_RVA + new_vsize, pe.OPTIONAL_HEADER.SectionAlignment)
    header = struct.pack(
        "<8sIIIIIIHHI",
        NEW_SECTION_NAME,
        new_vsize,
        NEW_SECTION_RVA,
        raw_size,
        raw_off,
        0,
        0,
        0,
        0,
        NEW_SECTION_CHARS,
    )
    data[sec_entry:sec_entry + 40] = header
    struct.pack_into("<H", data, e_lfanew + 6, 11)
    size_of_code = struct.unpack_from("<I", data, opt + 4)[0]
    struct.pack_into("<I", data, opt + 4, size_of_code + raw_size)
    struct.pack_into("<I", data, opt + 56, new_size_of_image)

    out = bytes(data)
    pe2 = pefile.PE(data=out, fast_load=True)
    assert pe2.FILE_HEADER.NumberOfSections == 11
    assert pe2.OPTIONAL_HEADER.SizeOfImage == new_size_of_image
    sec = pe2.sections[-1]
    assert sec.Name.rstrip(b"\x00") == b".lgcode"
    assert sec.VirtualAddress == NEW_SECTION_RVA
    assert sec.PointerToRawData == raw_off

    with open(args.dst, "wb") as f:
        f.write(out)
    print(f"source sha256 {sha256(open(args.src, 'rb').read())}")
    print(f"output sha256 {sha256(out)}  size={len(out)}  raw_off={raw_off:#x}  "
          f"new_vsize={new_vsize:#x}  size_of_image={new_size_of_image:#x}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
