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
  4. LiquidGlass 0.7.7 (feed only): glass background for FeedWidget::paintEvent
     (PaintGlassPanel, blurred slice + tint like the chat list), glass top bar
     plaque, tabs outer panel + active pill, plus composer pill and pinned bar.
     Context menu / popup stay original (no glass patches there).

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
CONST_OFF = 0xA00
# QColor stores alpha as 16-bit (0..65535).  The row fill amount xmm6 is
# 0.055 + 0.035 * over (over in 0..1).  Map rest -> ~24% alpha, hover -> ~36%.
ALPHA_SLOPE = 224691.0
ALPHA_OFFSET = 3370.0
ALPHA_MAX = 0xFFFF

# --- LiquidGlass 0.7.7 engine entry points ---
ENABLED_FN = 0x2E719F0
PAINT_GLASS_PANEL = 0x2E73E00
PAINT_GLASS_PILL = 0x2E747B0
QP_FILL_PATH = 0x6E93530
QP_CTOR = 0x6E878D0
QP_DTOR = 0x6E87F10
QP_DRAW_RR = 0x6E8F390
QBRUSH_CTOR = 0x6EABD90   # QBrush(const QColor&, Qt::BrushStyle)
QBRUSH_DTOR = 0x6EAD4F0

# hook sites / resumes
S_COMPOSER = (0x51B3644, 0x51B3649)
S_PINNED1 = (0x4AF3429, 0x4AF3431)
S_PINNED2 = (0x4AF34C9, 0x4AF34CE)
S_FEED_PE = (0x2E31D33, 0x2E31D39)
S_FEED_PE_END = 0x2E31E12
S_TOPBAR = (0x2E289D2, 0x2E289D7)
S_TABS_OUT = (0x2E275CB, 0x2E275D0)
S_TABS_ACT = (0x2E2785C, 0x2E27861)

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


# ---------------------------------------------------------------------------
# LiquidGlass 0.7.7 stubs
# ---------------------------------------------------------------------------
NEG_ONE = struct.pack("<Q", 0xBFF0000000000000)
ONE_F64 = struct.pack("<Q", 0x3FF0000000000000)


def sub_rsp(n: int) -> bytes:
    return (b"\x48\x83\xec" + bytes([n])) if n < 0x80 else (b"\x48\x81\xec" + struct.pack("<I", n))


def add_rsp(n: int) -> bytes:
    return (b"\x48\x83\xc4" + bytes([n])) if n < 0x80 else (b"\x48\x81\xc4" + struct.pack("<I", n))


def mov_rsp_store(reg: int, disp: int) -> bytes:
    # mov [rsp+disp], reg64 (reg: 0 rax,1 rcx,2 rdx,3 rbx,6 rsi,7 rdi,8 r8,9 r9)
    if disp < 0x80:
        if reg >= 8:
            return bytes([0x4C, 0x89, 0x44 | ((reg - 8) << 3), 0x24, disp])
        return bytes([0x48, 0x89, 0x44 | (reg << 3), 0x24, disp])
    if reg >= 8:
        return bytes([0x4C, 0x89, 0x84 | ((reg - 8) << 3), 0x24]) + struct.pack("<I", disp)
    return bytes([0x48, 0x89, 0x84 | (reg << 3), 0x24]) + struct.pack("<I", disp)


def mov_rsp_load(reg: int, disp: int) -> bytes:
    # mov reg64, [rsp+disp]
    if disp < 0x80:
        if reg >= 8:
            return bytes([0x4C, 0x8B, 0x44 | ((reg - 8) << 3), 0x24, disp])
        return bytes([0x48, 0x8B, 0x44 | (reg << 3), 0x24, disp])
    if reg >= 8:
        return bytes([0x4C, 0x8B, 0x84 | ((reg - 8) << 3), 0x24]) + struct.pack("<I", disp)
    return bytes([0x48, 0x8B, 0x84 | (reg << 3), 0x24]) + struct.pack("<I", disp)


def lea_rsp(reg: int, disp: int) -> bytes:
    # lea reg64, [rsp+disp] (reg: 1 rcx, 2 rdx, 8 r8, 9 r9)
    if disp < 0x80:
        if reg >= 8:
            return bytes([0x4C, 0x8D, 0x44 | ((reg - 8) << 3), 0x24, disp])
        return bytes([0x48, 0x8D, 0x44 | (reg << 3), 0x24, disp])
    if reg >= 8:
        return bytes([0x4C, 0x8D, 0x84 | ((reg - 8) << 3), 0x24]) + struct.pack("<I", disp)
    return bytes([0x48, 0x8D, 0x84 | (reg << 3), 0x24]) + struct.pack("<I", disp)


def movsd_store(xmm: int, disp: int) -> bytes:
    if disp < 0x80:
        return bytes([0xF2, 0x0F, 0x11, 0x44 | (xmm << 3), 0x24, disp])
    return bytes([0xF2, 0x0F, 0x11, 0x84 | (xmm << 3), 0x24]) + struct.pack("<I", disp)


def movsd_load(xmm: int, disp: int) -> bytes:
    if disp < 0x80:
        return bytes([0xF2, 0x0F, 0x10, 0x44 | (xmm << 3), 0x24, disp])
    return bytes([0xF2, 0x0F, 0x10, 0x84 | (xmm << 3), 0x24]) + struct.pack("<I", disp)


def mov_rsp_imm64(disp: int, imm: bytes) -> bytes:
    return b"\x48\xB8" + imm + mov_rsp_store(0, disp)


def mov_rsp_dword(disp: int, val: int) -> bytes:
    return b"\xC7\x44\x24" + bytes([disp]) + struct.pack("<I", val)


class Stub:
    def __init__(self, start: int, frame: int):
        self.start = start
        self.frame = frame
        self.b = bytearray(sub_rsp(frame))

    def here(self) -> int:
        return self.start + len(self.b)

    def raw(self, d: bytes) -> "Stub":
        self.b += d
        return self

    def call(self, target: int) -> "Stub":
        at = self.here()
        self.b += b"\xe8" + rel32(at, target)
        return self

    def jmp(self, target: int) -> "Stub":
        at = self.here()
        self.b += b"\xe9" + rel32(at, target)
        return self

    def jz_placeholder(self) -> int:
        self.b += b"\x84\xc0\x0f\x84\x00\x00\x00\x00"  # test al,al; jz rel32
        return len(self.b) - 4

    def patch_jcc(self, pos: int, target_rva: int) -> None:
        rel = target_rva - (self.start + pos + 4)
        struct.pack_into("<i", self.b, pos, rel)

    def finish(self, target: int, ret: bool = False) -> bytes:
        self.b += add_rsp(self.frame)
        if ret:
            self.b += b"\xc3"
        else:
            self.jmp(target)
        return bytes(self.b)


def _enabled(s: Stub) -> int:
    s.call(ENABLED_FN)
    return s.jz_placeholder()


def _panel_args(s: Stub, color_disp: int, border: int = 1, tint_opacity: bytes = NEG_ONE) -> None:
    s.raw(mov_rsp_imm64(0x20, tint_opacity))
    s.raw(lea_rsp(2, color_disp) + mov_rsp_store(2, 0x28))
    s.raw(mov_rsp_dword(0x30, border))


def _zero_color(s: Stub, disp: int) -> None:
    z = b"\x0F\x57\xC0"  # xorps xmm0,xmm0
    if disp < 0x80:
        s.raw(z + b"\xF3\x0F\x7F\x44\x24" + bytes([disp]))
    else:
        s.raw(z + b"\xF3\x0F\x7F\x84\x24" + struct.pack("<I", disp))


def build_composer_stub(start: int) -> bytes:
    s = Stub(start, 0x78)  # call hook: stub_rsp = C - 0x80
    s.raw(mov_rsp_store(1, 0x50) + mov_rsp_store(2, 0x58) + movsd_store(3, 0x60))
    s.raw(b"\x4C\x89\xE8" + mov_rsp_store(0, 0x68))  # save widget r13
    jz = _enabled(s)
    s.raw(mov_rsp_load(0, 0x68) + b"\x49\x89\xC5")  # restore r13
    _zero_color(s, 0x40)
    _panel_args(s, 0x40)
    s.raw(mov_rsp_load(1, 0x50))
    s.raw(b"\x4C\x89\xEA")  # mov rdx, r13 (widget)
    s.raw(mov_rsp_load(8, 0x58) + movsd_load(3, 0x60) + b"\x0F\x28\xD3")
    s.call(PAINT_GLASS_PANEL)
    s.raw(add_rsp(s.frame) + b"\xc3")
    replay = s.here()
    s.patch_jcc(jz, replay)
    s.raw(mov_rsp_load(1, 0x50) + mov_rsp_load(2, 0x58) + movsd_load(2, 0x60) + movsd_load(3, 0x60))
    s.raw(mov_rsp_dword(0x20, 0))
    s.call(QP_DRAW_RR)
    return s.finish(S_COMPOSER[1])


def build_pinned_save_stub(start: int) -> bytes:
    # hook is a jmp at 0x4af3429; [rsp+0x28] is a free stack-arg slot in the lambda frame
    return (b"\x48\x89\x74\x24\x28"          # mov [rsp+0x28], rsi (widget)
            b"\x48\x8D\xB4\x24\x90\x00\x00\x00"  # lea rsi, [rsp+0x90]
            + b"\xE9" + rel32(start + 5 + 8, S_PINNED1[1]))


def build_pinned_draw_stub(start: int) -> bytes:
    s = Stub(start, 0x78)  # call hook: stub_rsp = C - 0x80
    s.raw(mov_rsp_store(1, 0x40) + mov_rsp_store(2, 0x48) + mov_rsp_store(8, 0x50))
    jz = _enabled(s)
    _zero_color(s, 0x60)
    s.raw(mov_rsp_imm64(0x20, NEG_ONE) + lea_rsp(2, 0x60) + mov_rsp_store(2, 0x28) + mov_rsp_dword(0x30, 1))
    s.raw(mov_rsp_load(1, 0x40) + mov_rsp_load(2, 0xA8) + mov_rsp_load(8, 0x48))
    s.raw(b"\x0F\x28\xD6\x0F\x28\xDE")  # xmm2 = xmm6, xmm3 = xmm6
    s.call(PAINT_GLASS_PANEL)
    s.raw(add_rsp(s.frame) + b"\xc3")
    replay = s.here()
    s.patch_jcc(jz, replay)
    s.raw(mov_rsp_load(1, 0x40) + mov_rsp_load(2, 0x48))
    s.raw(b"\x0F\x28\xD6\x0F\x28\xDE")
    s.raw(mov_rsp_dword(0x20, 0))
    s.call(QP_DRAW_RR)
    return s.finish(S_PINNED2[1])


def build_feed_pe_stub(start: int) -> bytes:
    s = Stub(start, 0x90)  # jmp hook: stub_rsp = C - 0x90; caller rsp = stub+0x90
    jz = _enabled(s)
    # QPainter at caller [rsp+0x70] = stub+0x100 (same widget arg as original code)
    s.raw(b"\x48\x8D\x56\x10"            # lea rdx, [rsi+0x10]
          b"\x33\xC9"                     # xor ecx, ecx
          b"\x48\x85\xF6"                 # test rsi, rsi
          b"\x48\x0F\x44\xD1"             # cmove rdx, rcx
          + lea_rsp(1, 0x100))
    s.call(QP_CTOR)
    # QRectF at [rsp+0x40..0x5f] from QPaintEvent rect at [rbp+0x10] (x1,y1,x2,y2)
    s.raw(b"\xF2\x0F\x2A\x45\x10" + movsd_store(0, 0x40))  # x = x1
    s.raw(b"\xF2\x0F\x2A\x45\x14" + movsd_store(0, 0x48))  # y = y1
    s.raw(b"\x8B\x45\x18\x2B\x45\x10\xFF\xC0\xF2\x0F\x2A\xC0" + movsd_store(0, 0x50))  # w = x2-x1+1
    s.raw(b"\x8B\x45\x1C\x2B\x45\x14\xFF\xC0\xF2\x0F\x2A\xC0" + movsd_store(0, 0x58))  # h = y2-y1+1
    _zero_color(s, 0x60)
    # PaintGlassPanel(p, widget=rsi, rect=&[rsp+0x40], radius=0, tint=-1, invalid color, no border)
    s.raw(mov_rsp_imm64(0x20, NEG_ONE) + lea_rsp(2, 0x60) + mov_rsp_store(2, 0x28) + mov_rsp_dword(0x30, 0))
    s.raw(lea_rsp(1, 0x100) + b"\x48\x89\xF2" + lea_rsp(8, 0x40) + b"\x0F\x57\xDB")
    s.call(PAINT_GLASS_PANEL)
    s.raw(lea_rsp(1, 0x100))
    s.call(QP_DTOR)
    s.raw(add_rsp(s.frame))
    s.jmp(S_FEED_PE_END)
    replay = s.here()
    s.patch_jcc(jz, replay)
    s.raw(b"\x48\x8D\x56\x10\x33\xC9")
    return s.finish(S_FEED_PE[1])


def build_topbar_stub(start: int) -> bytes:
    s = Stub(start, 0x78)  # call hook: stub_rsp = C - 0x80
    s.raw(mov_rsp_store(1, 0x40) + mov_rsp_store(2, 0x48) + mov_rsp_store(8, 0x50))
    jz = _enabled(s)
    s.raw(mov_rsp_load(8, 0x50) + b"\x41\x0F\x10\x00" + b"\x0F\x11\x44\x24\x60")
    s.raw(b"\x66\xC7\x44\x24\x64" + struct.pack("<H", 180 * 0x101))
    # fillPath takes a QBrush: build one at [rsp+0x70] from the tinted color
    s.raw(b"\x41\xB8\x01\x00\x00\x00" + lea_rsp(2, 0x60) + lea_rsp(1, 0x70))
    s.call(QBRUSH_CTOR)
    s.raw(mov_rsp_load(1, 0x40) + mov_rsp_load(2, 0x48) + lea_rsp(8, 0x70))
    s.call(QP_FILL_PATH)
    s.raw(lea_rsp(1, 0x70))
    s.call(QBRUSH_DTOR)
    s.raw(add_rsp(s.frame) + b"\xc3")
    replay = s.here()
    s.patch_jcc(jz, replay)
    s.raw(mov_rsp_load(1, 0x40) + mov_rsp_load(2, 0x48) + mov_rsp_load(8, 0x50))
    s.call(QP_FILL_PATH)
    return s.finish(S_TOPBAR[1])


def build_tabs_outer_stub(start: int) -> bytes:
    s = Stub(start, 0x78)
    s.raw(mov_rsp_store(1, 0x50) + mov_rsp_store(2, 0x58) + movsd_store(2, 0x60) + movsd_store(3, 0x68))
    s.raw(b"\x4C\x89\xF8" + mov_rsp_store(0, 0x70))  # save capture ptr r15
    jz = _enabled(s)
    s.raw(mov_rsp_load(0, 0x70) + b"\x49\x89\xC7")  # restore r15
    _zero_color(s, 0x40)
    _panel_args(s, 0x40)
    s.raw(mov_rsp_load(1, 0x50))
    s.raw(b"\x4C\x89\xFA"                # mov rdx, r15 (capture)
          b"\x48\x8B\x12"                # mov rdx, [rdx] (FeedWidget*)
          b"\x48\x8B\x92\xF8\x00\x00\x00")  # mov rdx, [rdx+0xf8] (_tabs)
    s.raw(mov_rsp_load(8, 0x58) + movsd_load(3, 0x68) + b"\x0F\x28\xD3")
    s.call(PAINT_GLASS_PANEL)
    s.raw(mov_rsp_load(0, 0x70) + b"\x49\x89\xC7")  # restore r15
    s.raw(add_rsp(s.frame) + b"\xc3")
    replay = s.here()
    s.patch_jcc(jz, replay)
    s.raw(mov_rsp_load(1, 0x50) + mov_rsp_load(2, 0x58) + movsd_load(2, 0x60) + movsd_load(3, 0x68))
    s.raw(mov_rsp_dword(0x20, 0))
    s.call(QP_DRAW_RR)
    s.raw(mov_rsp_load(0, 0x70) + b"\x49\x89\xC7")
    return s.finish(S_TABS_OUT[1])


def build_tabs_active_stub(start: int) -> bytes:
    s = Stub(start, 0x78)
    s.raw(mov_rsp_store(1, 0x50) + mov_rsp_store(2, 0x58) + movsd_store(2, 0x60) + movsd_store(3, 0x68))
    jz = _enabled(s)
    _zero_color(s, 0x40)
    s.raw(mov_rsp_imm64(0x20, ONE_F64) + mov_rsp_dword(0x28, 1) + mov_rsp_dword(0x30, 1))
    s.raw(mov_rsp_load(1, 0x50) + mov_rsp_load(2, 0x58) + movsd_load(2, 0x60) + lea_rsp(9, 0x40))
    s.call(PAINT_GLASS_PILL)
    s.raw(add_rsp(s.frame) + b"\xc3")
    replay = s.here()
    s.patch_jcc(jz, replay)
    s.raw(mov_rsp_load(1, 0x50) + mov_rsp_load(2, 0x58) + movsd_load(2, 0x60) + movsd_load(3, 0x68))
    s.raw(mov_rsp_dword(0x20, 0))
    s.call(QP_DRAW_RR)
    return s.finish(S_TABS_ACT[1])


def build_code_blob() -> tuple[bytes, dict[str, int]]:
    blob = bytearray()
    offsets: dict[str, int] = {}
    builders = [
        ("grouped", build_grouped_stub),
        ("eff_color", build_eff_color_stub),
        ("eff_collectible", build_eff_collectible_stub),
        ("peer_pattern", build_peer_pattern_stub),
        ("composer", build_composer_stub),
        ("pinned_save", build_pinned_save_stub),
        ("pinned_draw", build_pinned_draw_stub),
        ("feed_pe", build_feed_pe_stub),
        ("topbar", build_topbar_stub),
        ("tabs_outer", build_tabs_outer_stub),
        ("tabs_active", build_tabs_active_stub),
    ]
    for name, builder in builders:
        while len(blob) % 16:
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

    # --- 4. LiquidGlass 0.7.7: composer, pinned bar, feed ---
    def jmp_patch(site: tuple[int, int], key: str, old: bytes, what: str) -> None:
        rva, resume = site
        n = len(old)
        assert n >= 5, what
        new = b"\xe9" + rel32(rva, stubs[key]) + b"\x90" * (n - 5)
        patch(rva, old, new, what)

    # composer pill background
    rva, resume = S_COMPOSER
    patch(rva, b"\xe8" + rel32(rva, QP_DRAW_RR), b"\xe8" + rel32(rva, stubs["composer"]), "composer paintBackground")
    # pinned bar plaque
    rva, resume = S_PINNED1
    patch(rva, b"\x48\x8d\xb4\x24\x90\x00\x00\x00", b"\xe9" + rel32(rva, stubs["pinned_save"]) + b"\x90" * 3, "pinned save widget")
    rva, resume = S_PINNED2
    patch(rva, b"\xe8" + rel32(rva, QP_DRAW_RR), b"\xe8" + rel32(rva, stubs["pinned_draw"]), "pinned plaque draw")
    # feed paintEvent background
    jmp_patch(S_FEED_PE, "feed_pe", b"\x48\x8d\x56\x10\x33\xc9", "feed paintEvent bg")
    # feed top bar plaque
    rva, resume = S_TOPBAR
    patch(rva, b"\xe8" + rel32(rva, QP_FILL_PATH), b"\xe8" + rel32(rva, stubs["topbar"]), "feed topbar plaque")
    # feed tabs segment + active pill
    rva, resume = S_TABS_OUT
    patch(rva, b"\xe8" + rel32(rva, QP_DRAW_RR), b"\xe8" + rel32(rva, stubs["tabs_outer"]), "feed tabs outer")
    rva, resume = S_TABS_ACT
    patch(rva, b"\xe8" + rel32(rva, QP_DRAW_RR), b"\xe8" + rel32(rva, stubs["tabs_active"]), "feed tabs active")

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
