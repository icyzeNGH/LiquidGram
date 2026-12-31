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
DEFAULTS_RAM_LIMITER_IMM = 0x4218300  # bool false immediate in Defaults() for maw_ram_limiter_enabled
DEFAULTS_MARGY_GRADIENTS_IMM = 0x421860F  # bool true immediate in Defaults() for margy_profile_gradients

# --- 0.8.1: close button always hides to tray ---
TRAY_CREATE_GUARD = 0x3D58C1D      # je 0x3d58c27 in Core::Tray::create (workMode == WindowOnly)
HIDE_NO_QUIT_GUARD = 0x3AA3616     # jne 0x3aa384a in Window::MainWindow::hideNoQuit
HIDE_NO_QUIT_SKIP = 0x3AA384A
# --- 0.8.3: window always stays on the taskbar (TrayOnly no longer hides it) ---
WORKMODE_TRAYONLY_GUARD = 0x2C7A570  # je 0x2c7a5c8 in MainWindow::workmodeUpdated (TrayOnly)
# --- 0.9.1: updater always uses portable zip flow (never Inno setup reinstall) ---
UPDATER_FORCE_PORTABLE_JMP = 0x2E54684  # je 0x2e546e4 (isInstalledSetup false) -> jmp always
# --- 0.9.2: append Telegram base version to fork version text ---
VERSION_TEXT_LEA = 0x2E594C1  # lea rbp, [rip+disp] in VersionText(): kExteraBase pointer
VERSION_TEXT_LEA_OLD = bytes.fromhex("488d2df0a70505")
TG_BASE_SUFFIX = " (TG 7.4.4)"

LABEL_GRADIENTS_RVA = 0x7ECB020
LABEL_LEN_SITES = (0x2F46F1E, 0x2F24B7B)  # Margy settings box, onboarding row

NEW_SECTION_NAME = b".lgcode\x00"
NEW_SECTION_RVA = 0x11856000
NEW_SECTION_CHARS = 0x60000020          # CODE | EXECUTE | READ
CONST_OFF = 0x2000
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


# --- 0.8.0: Support wallets -> placeholder text ---
WALLET_TEXT = "\u041d\u0435 \u0442\u0440\u0435\u0431\u0443\u0435\u0442\u0441\u044f"  # Не требуется
WALLET_TEXT_RVA_OFF = CONST_OFF + 16  # after <dd slope, offset>
# (r8d length immediate RVA, lea rdx [rip+disp32] RVA, old length, old literal RVA) for card / TON / USDT
WALLET_LITERAL_SITES = (
    (0x30A9C41, 0x30A9C47, 0x13, 0x7EEB2F8),
    (0x30A9CB7, 0x30A9CBD, 0x30, 0x7EEB320),
    (0x30A9D2D, 0x30A9D33, 0x22, 0x7EEB390),
)
WALLET_SHORTEN_JE = 0x309B9D2  # je 0x309ba0f in wallet row builder; nop -> always full label


# --- 0.8.0: "Фичи" (renamed from "Смешнявки"), cats UI removed ---
FUN_TITLE = "\u0424\u0438\u0447\u0438"  # Фичи
FUN_ABOUT = "\u0428\u0440\u0438\u0444\u0442\u044b, \u043e\u0447\u0438\u0441\u0442\u043a\u0430 \u0447\u0430\u0442\u0430 \u0438 \u0434\u0440\u0443\u0433\u043e\u0435"  # Шрифты, очистка чата и другое
FUN_TITLE_OFF = CONST_OFF + 16 + 26  # after wallet literal (12 chars + NUL = 26 bytes)
FUN_ABOUT_OFF = FUN_TITLE_OFF + (len(FUN_TITLE) + 1) * 2
# BuildFun: prologue ends at 0x309b19d (first instruction of the cats card).
# Bypass the whole cats card by jumping straight to the epilogue at 0x309b4dc.
FUN_CATS_START = 0x309B19D
FUN_CATS_END = 0x309B4DC
FUN_TITLE_VALUE_PTR = 0x92AC478   # language table entry -> UTF-16 "Смешнявки"
FUN_ABOUT_VALUE_PTR = 0x92AC488   # language table entry -> UTF-16 "Коты, риппл-эффект, шутки"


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


# ---------------------------------------------------------------------------
# 0.8.0: 12 theme cards (swatch grid 2x6)
# ---------------------------------------------------------------------------
THEME_PAINT_HOOK = 0x2E796DC       # call 0x2e6da00 in paint wrapper 0x2e796b0
THEME_PAINT_ORIG = 0x2E6DA00
THEME_CLICK_HOOK = 0x2E6E420       # jmp-patch whole click lambda
THEME_STRIP_HEIGHT = 0x2E70B01     # mov dword [rsp+0x3c], 0x2a
QP_AA_GET = 0x6E97110
QP_SET_RENDER_HINTS = 0x6E992E0
QP_SET_PEN = 0x6E99130
QP_SET_BRUSH = 0x6E97E00
QP_DRAW_ELLIPSE = 0x6E8B360
QP_DRAW_TEXT = 0x6E90650
QP_SET_FONT = 0x6E98F70
QSTRING_FROM_UTF16 = 0x7287BF0
QSTRING_DTOR = 0x60A2E0
WIDGET_WIDTH = 0x65B510
WIDGET_HEIGHT = 0x6561F0
EVENT_POS = 0xB0E2A0
CORE_APP = 0x421A8F0
SETTINGS_SET_STRING = 0x42209E0
SYNC_MD3_PALETTE = 0x2E76C50
INVALIDATE_CACHE = 0x2E72D70
WIDGET_UPDATE = 0x6B5D690
REPAINT_ALL_WINDOWS = 0x2E76530
IS_NIGHT_MODE = 0x3C4EB20
TOGGLE_NIGHT_MODE = 0x3C52CB0
FONT_SEMIBOLD_PTR = 0xC146A00
FONT_NORMAL_PTR = 0xC146A08

# --- 0.8.0: chat accent follows the selected theme + LIQUID GLASS on/off ---
COLORIZER_THEME_HOOK = 0x3CADE6B     # cmp byte [rax+0x858], 0 in ColorizerForTheme
COLORIZER_FROM = 0x3CAE260
COLORIZER_THEME_RESUME = 0x3CAE132
GLASS_ACCENT_COLOR_FN = 0x2E6EB90    # AccentColor(): QColor from maw_accent_color
KEEP_APPLIED = 0x3C4F240             # Window::Theme::KeepApplied()
RESET_TO_DEFAULT = 0x3C52850         # Window::Theme::ResetToSomeDefault()
STYLE_INDEX_SITE = 0x2E6CC01         # CurrentStyleIndex tail: BaseMd3/Md3 branches
STYLE_FACTOR_PATCH = 0x2E6CFBD       # mulsd xmm8, [0.25] -> [0.5]
STYLE_OFF_LEA = 0x2E6CFE6            # label "MD3E" lea -> "ВЫКЛ"
STYLE_LABEL2_LEN = 0x2E6CFFA         # label "baseMD3" length 7 -> 0
STYLE_LABEL3_LEN = 0x2E6D014         # label "Telegram" length 8 -> 0
STYLE_CLICK_HOOK = 0x2E6D637         # mov r14d, [rcx]; cmp r14d, 3
STYLE_CLICK_RESUME = 0x2E6D63E
STYLE_OFF_LABEL = "\u0412\u042b\u041a\u041b"  # ВЫКЛ

THEME_KEY = "maw_accent_color"
HEADING_TEXT = "\u0426\u0412\u0415\u0422\u041e\u0412\u042b\u0415 \u0422\u0415\u041c\u042b"  # ЦВЕТОВЫЕ ТЕМЫ
ACCENT_LABEL = "\u0410\u041a\u0426\u0415\u041d\u0422\u041d\u042b\u0419 \u0426\u0412\u0415\u0422"  # АКЦЕНТНЫЙ ЦВЕТ
ACCENT_HEX = ("#9B72F2", "#E89B82", "#D48C9E", "#7DAEA3", "#6BA3D6", "#A6979C")
ACCENT_HEX_DEFAULT = 5
ONB_GLASS_TEXT = "LiquidGlass"
ONB_MD3_TEXT = "MD3E (DEFAULT)"
# heading lambda (rpl::map in accent subtitle): hook to a constant "ЦВЕТОВЫЕ ТЕМЫ"
HEADING_LAMBDA = 0x2E6D860
HEADING_OLD = bytes.fromhex("48895c240848896c24104c894c24204c8944241856574156")
QCOLOR_DIALOG_GETCOLOR = 0x6C29330
QCOLOR_NAME = 0x6EA8500
QSTRING_TO_UPPER = 0x7285630  # QString toUpper: rcx=out QString*, rdx=this QString*
ACCENT_TITLE_RVA = 0x7ECE8D0  # existing UTF-16 literal "Акцентный цвет"
ACCENT_TITLE_LEN = 13
# onboarding style step: 2 cards (LiquidGlass / MD3E (DEFAULT))
ONB_NAME0_LEA = 0x2F1BC46
ONB_NAME1_LEA = 0x2F1BC62
ONB_CARD_MLS = 0x2F1BCE2
ONB_LOOP_CMP = 0x2F1CC61
DEFAULTS_MAW_GLASS_IMM = 0x4217103
# name, subtitle, hex, bg, inset, circle, pill, title, sub, dark
THEMES = (
    ("\u0413\u043e\u043b\u0443\u0431\u043e\u0439", "\u0421\u0432\u0435\u0442\u043b\u044b\u0439 \u043b\u0430\u0437\u0443\u0440\u043d\u044b\u0439", "#5ED1FD", "0C1E2C", "132434", "5ED1FD", "63CFFD", "FFFFFF", "A7BAC1", True),
    ("\u0421\u0438\u043d\u0438\u0439", "\u0413\u043b\u0443\u0431\u043e\u043a\u0438\u0439 \u0441\u0430\u043f\u0444\u0438\u0440", "#6D9BFB", "0C1228", "0F1E3D", "6D9BFB", "6B9CF8", "FFFFFF", "BBC6E2", True),
    ("\u0411\u0438\u0440\u044e\u0437\u043e\u0432\u044b\u0439", "\u041c\u043e\u0440\u0441\u043a\u0430\u044f \u0432\u043e\u043b\u043d\u0430", "#31D2C3", "071F21", "0D2C2E", "31D2C3", "2AD6C0", "FFFFFF", "C9DEE1", True),
    ("\u0417\u0435\u043b\u0451\u043d\u044b\u0439", "\u0418\u0437\u0443\u043c\u0440\u0443\u0434\u043d\u044b\u0439 \u043b\u0435\u0441", "#4BDC7F", "071D10", "0E2A1B", "4BDC7F", "45E078", "FFFFFF", "B6CCBF", True),
    ("\u0420\u043e\u0437\u043e\u0432\u044b\u0439", "\u0411\u0430\u0440\u0445\u0430\u0442\u043d\u044b\u0439 \u043d\u0435\u043e\u043d", "#F073B5", "2B1320", "321728", "F073B5", "F278B5", "FFFFFF", "D2BEC9", True),
    ("\u0424\u0438\u043e\u043b\u0435\u0442\u043e\u0432\u044b\u0439", "\u0410\u043c\u0435\u0442\u0438\u0441\u0442", "#AF97F9", "160D28", "23183A", "AF97F9", "B197FF", "FFFFFF", "C4BAD3", True),
    ("\u041c\u0430\u043b\u0438\u043d\u043e\u0432\u044b\u0439", "\u042f\u0440\u043a\u0438\u0439 \u0440\u0443\u0431\u0438\u043d", "#F7557E", "280D16", "2F1520", "F7557E", "FB5176", "FFFFFF", "D7BDC6", True),
    ("\u042f\u043d\u0442\u0430\u0440\u043d\u044b\u0439", "\u0422\u0451\u043f\u043b\u043e\u0435 \u0437\u043e\u043b\u043e\u0442\u043e", "#F7B954", "1D1508", "2C210D", "F7B954", "F7B954", "FFFFFF", "D9D4C1", True),
    ("\u041a\u043e\u0440\u0430\u043b\u043b\u043e\u0432\u044b\u0439", "\u0422\u0451\u043f\u043b\u044b\u0439 \u0437\u0430\u043a\u0430\u0442", "#FF8D6F", "2A1713", "311A14", "FF8D6F", "FE8966", "FFFFFF", "DAC7C1", True),
    ("\u0418\u043d\u0434\u0438\u0433\u043e", "\u041d\u043e\u0447\u043d\u043e\u0439 \u043a\u043e\u0441\u043c\u043e\u0441", "#8D9BFC", "121429", "161B38", "8D9BFC", "8B97F9", "FFFFFF", "CFD1E6", True),
    ("\u0410\u0432\u0440\u043e\u0440\u0430", "\u0421\u0435\u0432\u0435\u0440\u043d\u043e\u0435 \u0441\u0438\u044f\u043d\u0438\u0435", "#3FE7B4", "091B1B", "11262B", "3FE7B4", "3EE7AE", "FFFFFF", "BBCFCE", True),
    ("\u041a\u0440\u0435\u043c\u043e\u0432\u044b\u0439", "\u0421\u0432\u0435\u0442\u043b\u0430\u044f \u0431\u0443\u043c\u0430\u0433\u0430", "#9D4C0A", "F6EFE5", "FBF8EF", "9D4C0A", "923F09", "1A1612", "5F584E", False),
    ("\u0422\u0451\u043c\u043d\u043e-\u0444\u0438\u043e\u043b\u0435\u0442\u043e\u0432\u044b\u0439", "\u041d\u043e\u0447\u043d\u043e\u0439 \u0431\u0430\u0440\u0445\u0430\u0442", "#8B5CF6", "100823", "1A0F36", "8B5CF6", "7C3AED", "FFFFFF", "C4B5E0", True),
    ("\u0427\u0451\u0440\u043d\u043e-\u0431\u0435\u043b\u044b\u0439", "\u041c\u043e\u043d\u043e\u0445\u0440\u043e\u043c", "#E5E5E5", "0A0A0A", "161616", "E6E6E6", "D4D4D4", "FFFFFF", "A3A3A3", True),
)
THEME_DATA_OFF = align_up(FUN_ABOUT_OFF + (len(FUN_ABOUT) + 1) * 2, 16)
THEME_DBL_VALUES = (
    ("16", 16.0), ("32", 32.0), ("30", 30.0), ("24", 24.0), ("52", 52.0),
    ("60", 60.0), ("34", 34.0), ("28", 28.0), ("152", 152.0), ("14", 14.0),
    ("8", 8.0), ("70", 70.0), ("27", 27.0), ("44", 44.0), ("136", 136.0),
    ("96", 96.0), ("121", 121.0), ("18", 18.0), ("half", 0.5),
    ("2", 2.0), ("7", 7.0), ("20", 20.0), ("15", 15.0), ("12", 12.0),
    ("12_5", 12.5), ("1188", 1188.0), ("1240", 1240.0), ("4_5", 4.5),
    ("1", 1.0), ("9", 9.0),
)


def _layout_themes() -> tuple[bytes, dict]:
    buf = bytearray()
    base = THEME_DATA_OFF

    def add(data: bytes, align: int = 2) -> int:
        while len(buf) % align:
            buf.append(0)
        off = base + len(buf)
        buf.extend(data)
        return off

    def u16s(s: str) -> bytes:
        return s.encode("utf-16-le") + b"\x00\x00"

    key_off = add(u16s(THEME_KEY))
    hex_offs = [add(u16s(t[2])) for t in THEMES]
    name_offs = [add(u16s(t[0])) for t in THEMES]
    sub_offs = [add(u16s(t[1])) for t in THEMES]

    def col(h: str) -> bytes:
        return bytes(int(h[i:i + 2], 16) for i in (0, 2, 4)) + b"\xff"

    entries = bytearray()
    for i, t in enumerate(THEMES):
        e = struct.pack("<IIIIII", name_offs[i], len(t[0]), sub_offs[i], len(t[1]), hex_offs[i], 7)
        e += col(t[3]) + col(t[4]) + col(t[5]) + col(t[6]) + col(t[7]) + col(t[8])
        e += bytes([1 if t[9] else 0]) + b"\x00" * 15
        assert len(e) == 64
        entries += e
    table_off = add(bytes(entries), 8)
    # QColor16 slot written by AccentColor() when ColorizerForTheme runs
    qcolor_off = add(struct.pack("<IHHHHHH", 1, 0xFFFF, 0xA6A6, 0x9797, 0x9C9C, 0, 0), 16)
    off_label_off = add(u16s(STYLE_OFF_LABEL))
    heading_off = add(u16s(HEADING_TEXT))
    accent_label_off = add(u16s(ACCENT_LABEL))
    acc_hex_offs = [add(u16s(h)) for h in ACCENT_HEX]
    while len(buf) % 4:
        buf.append(0)
    acc_hex_table_off = base + len(buf)
    for o in acc_hex_offs:
        buf += struct.pack("<I", o)
    acc_col_table_off = base + len(buf)
    for h in ACCENT_HEX:
        buf += struct.pack("<I", int(h[1:], 16))
    while len(buf) % 4:
        buf.append(0)
    onb_glass_off = base + len(buf)
    buf += ONB_GLASS_TEXT.encode("utf-8") + b"\x00"
    onb_md3_off = base + len(buf)
    buf += ONB_MD3_TEXT.encode("utf-8") + b"\x00"
    dbl_offs = {}
    for k, v in THEME_DBL_VALUES:
        while len(buf) % 8:
            buf.append(0)
        dbl_offs[k] = base + len(buf)
        buf += struct.pack("<d", v)
    return bytes(buf), {
        "key": key_off,
        "table": table_off,
        "qcolor": qcolor_off,
        "off_label": off_label_off,
        "heading": heading_off,
        "accent_label": accent_label_off,
        "acc_hex_table": acc_hex_table_off,
        "acc_col_table": acc_col_table_off,
        "onb_glass": onb_glass_off,
        "onb_md3": onb_md3_off,
        "dbl": dbl_offs,
    }


THEME_DATA_BYTES, THEME_LAYOUT = _layout_themes()
THEME_KEY_OFF = THEME_LAYOUT["key"]
THEME_TABLE_OFF = THEME_LAYOUT["table"]
THEME_QCOLOR_OFF = THEME_LAYOUT["qcolor"]
STYLE_OFF_LABEL_OFF = THEME_LAYOUT["off_label"]
HEADING_OFF = THEME_LAYOUT["heading"]
ACCENT_LABEL_OFF = THEME_LAYOUT["accent_label"]
ACCENT_HEX_TABLE_OFF = THEME_LAYOUT["acc_hex_table"]
ACCENT_COL_TABLE_OFF = THEME_LAYOUT["acc_col_table"]
ONB_GLASS_OFF = THEME_LAYOUT["onb_glass"]
ONB_MD3_OFF = THEME_LAYOUT["onb_md3"]
THEME_DBL = THEME_LAYOUT["dbl"]
STYLE_FACTOR_OFF = THEME_DBL["half"]


def _st32(disp: int) -> bytes:
    return b"\x24" + struct.pack("<I", disp)


def rsp_load32(reg: int, disp: int) -> bytes:
    return bytes([0x8B, 0x84 | (reg << 3)]) + _st32(disp)


def rsp_store32(reg: int, disp: int) -> bytes:
    return bytes([0x89, 0x84 | (reg << 3)]) + _st32(disp)


def rsp_imm32(disp: int, val: int) -> bytes:
    return b"\xC7\x84\x24" + struct.pack("<I", disp) + struct.pack("<I", val & 0xFFFFFFFF)


def rsp_cmp_imm8(disp: int, val: int) -> bytes:
    return b"\x83\xBC\x24" + struct.pack("<I", disp) + bytes([val & 0xFF])


class _Flow:
    def __init__(self, start: int, frame: int):
        self.start = start
        self.b = bytearray(sub_rsp(frame))
        self.frame = frame
        self.labels: dict[str, int] = {}
        self.fixups: list[tuple[int, str, int]] = []

    def here(self) -> int:
        return self.start + len(self.b)

    def emit(self, d: bytes) -> None:
        self.b.extend(d)

    def label(self, name: str) -> None:
        self.labels[name] = self.here()

    def jmp_label(self, name: str) -> None:
        at = self.here()
        self.emit(b"\xE9\x00\x00\x00\x00")
        self.fixups.append((len(self.b) - 4, name, at + 5))

    def jcc_label(self, op: int, name: str) -> None:
        at = self.here()
        self.emit(bytes([0x0F, op]) + b"\x00\x00\x00\x00")
        self.fixups.append((len(self.b) - 4, name, at + 6))

    def rip_lea(self, reg: int, target: int) -> None:
        at = self.here()
        self.emit(b"\x48\x8D" + bytes([0x05 | (reg << 3)]) + struct.pack("<i", target - (at + 7)))

    def call(self, target: int) -> None:
        at = self.here()
        self.emit(b"\xE8" + rel32(at, target))

    def resolve(self) -> bytes:
        for pos, name, end in self.fixups:
            struct.pack_into("<i", self.b, pos, self.labels[name] - end)
        return bytes(self.b)


def build_theme_paint_stub(start: int) -> bytes:
    f = _Flow(start, 0x1A8)
    e = f.emit

    def dbl(name: str) -> int:
        return NEW_SECTION_RVA + THEME_DBL[name]

    def ld_dbl(xmm: int, name: str) -> None:
        at = f.here()
        e(b"\xF2\x0F\x10" + bytes([0x05 | (xmm << 3)]) + struct.pack("<i", dbl(name) - (at + 8)))

    def add_dbl(xmm: int, name: str) -> None:
        at = f.here()
        e(b"\xF2\x0F\x58" + bytes([0x05 | (xmm << 3)]) + struct.pack("<i", dbl(name) - (at + 8)))

    def sub_dbl(xmm: int, name: str) -> None:
        at = f.here()
        e(b"\xF2\x0F\x5C" + bytes([0x05 | (xmm << 3)]) + struct.pack("<i", dbl(name) - (at + 8)))

    def set_color(color_off: int) -> None:
        e(mov_rsp_load(0, 0xA8))
        e(b"\x8B\x40" + bytes([color_off]))
        e(b"\x89\xC2\xC1\xEA\x18\x69\xD2\x01\x01\x00\x00")
        e(b"\x89\xC1\x81\xE1\xFF\x00\x00\x00\x69\xC9\x01\x01\x00\x00\xC1\xE1\x10\x09\xCA")
        e(rsp_store32(2, 0x54))
        e(b"\x89\xC2\xC1\xEA\x08\x81\xE2\xFF\x00\x00\x00\x69\xD2\x01\x01\x00\x00")
        e(b"\x89\xC1\xC1\xE9\x10\x81\xE1\xFF\x00\x00\x00\x69\xC9\x01\x01\x00\x00\xC1\xE1\x10\x09\xCA")
        e(rsp_store32(2, 0x58))
        e(rsp_imm32(0x50, 1))
        e(rsp_imm32(0x5C, 0))

    def set_color_rgb(r: int, g: int, b: int) -> None:
        e(rsp_imm32(0x50, 1))
        e(rsp_imm32(0x54, 0xFFFF | ((r * 0x101) << 16)))
        e(rsp_imm32(0x58, (g * 0x101) | ((b * 0x101) << 16)))
        e(rsp_imm32(0x5C, 0))

    def div_dbl(xmm: int, name: str) -> None:
        at = f.here()
        e(b"\xF2\x0F\x5E" + bytes([0x05 | (xmm << 3)]) + struct.pack("<i", dbl(name) - (at + 8)))

    def pen_brush() -> None:
        e(lea_rsp(1, 0x78) + lea_rsp(2, 0x50))
        f.call(QP_SET_PEN)
        e(lea_rsp(1, 0x78) + lea_rsp(2, 0x50))
        f.call(QP_SET_BRUSH)

    def finish_rr(radius: str) -> None:
        ld_dbl(2, radius)
        e(b"\x0F\x28\xDA")
        e(mov_rsp_dword(0x20, 0))
        e(lea_rsp(1, 0x78) + lea_rsp(2, 0x30))
        f.call(QP_DRAW_RR)

    def draw_text(ptr_off: int, len_off: int, font_rva: int, color_off: int) -> None:
        e(mov_rsp_load(0, 0xA8))
        e(b"\x8B\x50" + bytes([ptr_off]))
        e(b"\x48\x03\x94\x24" + struct.pack("<I", 0xC0))
        e(b"\x44\x8B\x40" + bytes([len_off]))
        e(lea_rsp(1, 0x60))
        f.call(QSTRING_FROM_UTF16)
        set_color(color_off)
        e(lea_rsp(1, 0x78) + lea_rsp(2, 0x50))
        f.call(QP_SET_PEN)
        at = f.here()
        e(b"\x48\x8B\x05" + struct.pack("<i", font_rva - (at + 7)))
        e(b"\x48\x8B\x10\x48\x85\xD2\x74\x0A")
        e(lea_rsp(1, 0x78))
        f.call(QP_SET_FONT)
        e(b"\x48\xC7\x44\x24\x20\x00\x00\x00\x00")  # mov qword [rsp+0x20], 0
        e(b"\x41\xB8\x84\x00\x00\x00")
        e(lea_rsp(1, 0x78) + lea_rsp(2, 0x30) + lea_rsp(9, 0x60))
        f.call(QP_DRAW_TEXT)
        e(lea_rsp(1, 0x60))
        f.call(QSTRING_DTOR)

    # widget = [rcx]
    e(b"\x48\x8B\x01")
    e(b"\x48\x89\x84\x24" + struct.pack("<I", 0x88))
    e(b"\x48\x85\xC0")
    f.jcc_label(0x84, "ret1")
    # QPainter ctor on widget+0x10
    e(b"\x48\x8D\x50\x10" + lea_rsp(1, 0x78))
    f.call(QP_CTOR)
    # antialiasing hints
    e(lea_rsp(2, 0x80) + lea_rsp(1, 0x78))
    f.call(QP_AA_GET)
    e(rsp_load32(0, 0x80) + b"\x31\xD2")
    e(b"\xA9\x01\x00\x00\x00\x75\x03\x83\xCA\x01")
    e(b"\xA9\x04\x00\x00\x00\x75\x03\x83\xCA\x04")
    e(b"\xA9\x02\x00\x00\x00\x75\x03\x83\xCA\x02")
    e(b"\x85\xD2\x74\x0D\x41\xB0\x01" + lea_rsp(1, 0x78))
    f.call(QP_SET_RENDER_HINTS)
    # width / height
    e(mov_rsp_load(0, 0x88) + b"\x48\x8B\x48\x20\x48\x83\xC1\x14")
    f.call(WIDGET_WIDTH)
    e(rsp_store32(0, 0x90))
    e(mov_rsp_load(0, 0x88) + b"\x48\x8B\x48\x20\x48\x83\xC1\x14")
    f.call(WIDGET_HEIGHT)
    e(rsp_store32(0, 0x94))
    e(rsp_cmp_imm8(0x90, 64))
    f.jcc_label(0x8C, "cleanup")
    # cardW = (W - 48) >> 1
    e(rsp_load32(0, 0x90) + b"\x83\xE8\x30\xD1\xE8")
    e(rsp_store32(0, 0x9C))
    f.rip_lea(0, NEW_SECTION_RVA)
    e(mov_rsp_store(0, 0xC0))
    e(rsp_imm32(0xA0, 0))
    f.label("loop")
    # entry = table + i*64
    e(rsp_load32(0, 0xA0) + b"\xC1\xE0\x06")
    f.rip_lea(1, NEW_SECTION_RVA + THEME_TABLE_OFF)
    e(b"\x48\x01\xC1")
    e(mov_rsp_store(1, 0xA8))
    # x = 16 + col*(cardW+16), y = 8 + row*170
    e(rsp_load32(0, 0xA0) + b"\x89\xC1\x83\xE0\x01\xD1\xE9")
    e(b"\x69\xC9\xAA\x00\x00\x00\x83\xC1\x08")
    e(rsp_load32(2, 0x9C) + b"\x83\xC2\x10\x0F\xAF\xC2\x83\xC0\x10")
    e(b"\xF2\x0F\x2A\xC0" + movsd_store(0, 0xB0))
    e(b"\xF2\x0F\x2A\xC1" + movsd_store(0, 0xB8))
    # card background
    set_color(24)
    pen_brush()
    e(movsd_load(0, 0xB0) + movsd_store(0, 0x30))
    e(movsd_load(0, 0xB8) + movsd_store(0, 0x38))
    e(rsp_load32(0, 0x9C) + b"\xF2\x0F\x2A\xC0" + movsd_store(0, 0x40))
    ld_dbl(0, "152")
    e(movsd_store(0, 0x48))
    finish_rr("14")
    # inset preview
    set_color(28)
    pen_brush()
    e(movsd_load(0, 0xB0))
    add_dbl(0, "16")
    e(movsd_store(0, 0x30))
    e(movsd_load(0, 0xB8))
    add_dbl(0, "16")
    e(movsd_store(0, 0x38))
    e(rsp_load32(0, 0x9C) + b"\xF2\x0F\x2A\xC0")
    sub_dbl(0, "32")
    e(movsd_store(0, 0x40))
    ld_dbl(0, "52")
    e(movsd_store(0, 0x48))
    finish_rr("8")
    # circle
    set_color(32)
    pen_brush()
    e(movsd_load(0, 0xB0))
    add_dbl(0, "32")
    e(movsd_store(0, 0x30))
    e(movsd_load(0, 0xB8))
    add_dbl(0, "30")
    e(movsd_store(0, 0x38))
    ld_dbl(0, "24")
    e(movsd_store(0, 0x40) + movsd_store(0, 0x48))
    e(lea_rsp(1, 0x78) + lea_rsp(2, 0x30))
    f.call(QP_DRAW_ELLIPSE)
    # pill
    set_color(36)
    pen_brush()
    e(rsp_load32(0, 0x9C) + b"\xF2\x0F\x2A\xC0")
    sub_dbl(0, "60")
    e(movsd_load(1, 0xB0) + b"\xF2\x0F\x58\xC1")
    e(movsd_store(0, 0x30))
    e(movsd_load(0, 0xB8))
    add_dbl(0, "34")
    e(movsd_store(0, 0x38))
    ld_dbl(0, "28")
    e(movsd_store(0, 0x40))
    ld_dbl(0, "16")
    e(movsd_store(0, 0x48))
    finish_rr("8")
    # card title text
    e(movsd_load(0, 0xB0))
    add_dbl(0, "16")
    e(movsd_store(0, 0x30))
    e(movsd_load(0, 0xB8))
    add_dbl(0, "96")
    e(movsd_store(0, 0x38))
    e(rsp_load32(0, 0x9C) + b"\xF2\x0F\x2A\xC0")
    sub_dbl(0, "32")
    e(movsd_store(0, 0x40))
    ld_dbl(0, "24")
    e(movsd_store(0, 0x48))
    draw_text(0, 4, FONT_SEMIBOLD_PTR, 40)
    # card subtitle text
    e(movsd_load(0, 0xB0))
    add_dbl(0, "16")
    e(movsd_store(0, 0x30))
    e(movsd_load(0, 0xB8))
    add_dbl(0, "121")
    e(movsd_store(0, 0x38))
    e(rsp_load32(0, 0x9C) + b"\xF2\x0F\x2A\xC0")
    sub_dbl(0, "32")
    e(movsd_store(0, 0x40))
    ld_dbl(0, "18")
    e(movsd_store(0, 0x48))
    draw_text(8, 12, FONT_NORMAL_PTR, 44)
    # loop
    e(rsp_load32(0, 0xA0) + b"\xFF\xC0" + rsp_store32(0, 0xA0))
    e(b"\x83\xF8\x0E")
    f.jcc_label(0x8C, "loop")
    # ===== 1.0.0 accent row =====
    # current accent QColor -> [rsp+0x100], packed rgb -> [rsp+0xE0]
    e(lea_rsp(1, 0x100))
    f.call(GLASS_ACCENT_COLOR_FN)
    e(b"\x0F\xB7\x84\x24" + struct.pack("<I", 0x106))
    e(b"\xC1\xE8\x08\xC1\xE0\x10")
    e(b"\x0F\xB7\x8C\x24" + struct.pack("<I", 0x108))
    e(b"\xC1\xE9\x08\xC1\xE1\x08\x09\xC8")
    e(b"\x0F\xB7\x8C\x24" + struct.pack("<I", 0x10A))
    e(b"\xC1\xE9\x08\x09\xC8")
    e(rsp_store32(0, 0xE0))
    # small label
    ld_dbl(0, "16")
    e(movsd_store(0, 0x30))
    ld_dbl(0, "1188")
    e(movsd_store(0, 0x38))
    e(rsp_load32(0, 0x90) + b"\x83\xE8\x20" + b"\xF2\x0F\x2A\xC0" + movsd_store(0, 0x40))
    ld_dbl(0, "20")
    e(movsd_store(0, 0x48))
    f.rip_lea(2, NEW_SECTION_RVA + ACCENT_LABEL_OFF)
    e(b"\x41\xB8" + struct.pack("<I", len(ACCENT_LABEL)))
    e(lea_rsp(1, 0x160))
    f.call(QSTRING_FROM_UTF16)
    set_color_rgb(0x9A, 0x9A, 0xA6)
    e(lea_rsp(1, 0x78) + lea_rsp(2, 0x50))
    f.call(QP_SET_PEN)
    at = f.here()
    e(b"\x48\x8B\x05" + struct.pack("<i", FONT_SEMIBOLD_PTR - (at + 7)))
    e(b"\x48\x8B\x10\x48\x85\xD2\x74\x0A")
    e(lea_rsp(1, 0x78))
    f.call(QP_SET_FONT)
    e(b"\x48\xC7\x44\x24\x20\x00\x00\x00\x00")
    e(b"\x41\xB8\x81\x00\x00\x00")
    e(lea_rsp(1, 0x78) + lea_rsp(2, 0x30) + lea_rsp(9, 0x160))
    f.call(QP_DRAW_TEXT)
    e(lea_rsp(1, 0x160))
    f.call(QSTRING_DTOR)
    # cellW = (W-32)/7, cx = 16 + cellW/2
    e(rsp_load32(0, 0x90) + b"\x83\xE8\x20\xF2\x0F\x2A\xC0")
    div_dbl(0, "7")
    e(movsd_store(0, 0xE8))
    e(movsd_load(0, 0xE8))
    div_dbl(0, "2")
    add_dbl(0, "16")
    e(movsd_store(0, 0x180))
    e(rsp_imm32(0xE4, 0))
    f.label("acc_loop")
    e(rsp_load32(0, 0xE4) + b"\x83\xF8\x06")
    f.jcc_label(0x84, "acc_custom")
    # preset idx -> rgb + selected flag
    e(rsp_load32(0, 0xE4))
    f.rip_lea(1, NEW_SECTION_RVA + ACCENT_COL_TABLE_OFF)
    e(b"\x8B\x04\x81")
    e(rsp_store32(0, 0x18C))
    e(b"\x33\xD2")
    e(b"\x3B\x84\x24" + struct.pack("<I", 0xE0))
    e(b"\x0F\x94\xC2")
    e(rsp_store32(2, 0x188))
    f.jmp_label("acc_draw")
    f.label("acc_custom")
    e(rsp_load32(0, 0xE0))
    f.rip_lea(1, NEW_SECTION_RVA + ACCENT_COL_TABLE_OFF)
    e(b"\xBA\x01\x00\x00\x00")
    for k in range(6):
        if k == 0:
            e(b"\x3B\x01")
        else:
            e(b"\x3B\x41" + bytes([k * 4]))
        f.jcc_label(0x84, "acc_cnot")
    f.jmp_label("acc_cset")
    f.label("acc_cnot")
    e(b"\x31\xD2")
    f.label("acc_cset")
    e(rsp_store32(2, 0x188))
    e(b"\x85\xD2")
    f.jcc_label(0x84, "acc_cdef")
    e(rsp_load32(0, 0xE0))
    f.jmp_label("acc_cstore")
    f.label("acc_cdef")
    e(b"\xB8" + struct.pack("<I", 0x5B5B66))
    f.label("acc_cstore")
    e(rsp_store32(0, 0x18C))
    f.label("acc_draw")
    # selection ring
    e(rsp_load32(0, 0x188) + b"\x85\xC0")
    f.jcc_label(0x84, "acc_no_ring")
    set_color_rgb(255, 255, 255)
    pen_brush()
    e(movsd_load(0, 0x180))
    sub_dbl(0, "15")
    e(movsd_store(0, 0x30))
    ld_dbl(0, "1240")
    sub_dbl(0, "15")
    e(movsd_store(0, 0x38))
    ld_dbl(0, "30")
    e(movsd_store(0, 0x40) + movsd_store(0, 0x48))
    e(lea_rsp(1, 0x78) + lea_rsp(2, 0x30))
    f.call(QP_DRAW_ELLIPSE)
    f.label("acc_no_ring")
    # fill color from rgb at [rsp+0x18C]
    e(rsp_load32(0, 0x18C))
    e(b"\x8B\xC8\xC1\xE9\x10\x81\xE1\xFF\x00\x00\x00\x69\xC9\x01\x01\x00\x00\xC1\xE1\x10\x81\xC9\xFF\xFF\x00\x00")
    e(rsp_store32(1, 0x54))
    e(b"\x8B\xD0\xC1\xEA\x08\x81\xE2\xFF\x00\x00\x00\x69\xD2\x01\x01\x00\x00\x25\xFF\x00\x00\x00\x69\xC0\x01\x01\x00\x00\xC1\xE0\x10\x09\xC2")
    e(rsp_store32(2, 0x58))
    e(rsp_imm32(0x50, 1))
    e(rsp_imm32(0x5C, 0))
    pen_brush()
    ld_dbl(1, "12")
    e(rsp_load32(0, 0x188) + b"\x85\xC0")
    f.jcc_label(0x84, "acc_rad_ok")
    ld_dbl(1, "12_5")
    f.label("acc_rad_ok")
    e(movsd_load(0, 0x180) + b"\xF2\x0F\x5C\xC1" + movsd_store(0, 0x30))
    ld_dbl(0, "1240")
    e(b"\xF2\x0F\x5C\xC1" + movsd_store(0, 0x38))
    e(b"\x0F\x28\xC1\xF2\x0F\x58\xC0" + movsd_store(0, 0x40) + movsd_store(0, 0x48))
    e(lea_rsp(1, 0x78) + lea_rsp(2, 0x30))
    f.call(QP_DRAW_ELLIPSE)
    # plus on custom picker
    e(rsp_load32(0, 0xE4) + b"\x83\xF8\x06")
    f.jcc_label(0x85, "acc_skip_plus")
    set_color_rgb(255, 255, 255)
    pen_brush()
    e(movsd_load(0, 0x180))
    sub_dbl(0, "4_5")
    e(movsd_store(0, 0x30))
    ld_dbl(0, "1240")
    sub_dbl(0, "1")
    e(movsd_store(0, 0x38))
    ld_dbl(0, "9")
    e(movsd_store(0, 0x40))
    ld_dbl(0, "2")
    e(movsd_store(0, 0x48))
    finish_rr("1")
    e(movsd_load(0, 0x180))
    sub_dbl(0, "1")
    e(movsd_store(0, 0x30))
    ld_dbl(0, "1240")
    sub_dbl(0, "4_5")
    e(movsd_store(0, 0x38))
    ld_dbl(0, "2")
    e(movsd_store(0, 0x40))
    ld_dbl(0, "9")
    e(movsd_store(0, 0x48))
    finish_rr("1")
    f.label("acc_skip_plus")
    e(movsd_load(0, 0x180))
    e(b"\xF2\x0F\x58\x84\x24" + struct.pack("<I", 0xE8))
    e(movsd_store(0, 0x180))
    e(rsp_load32(0, 0xE4) + b"\xFF\xC0" + rsp_store32(0, 0xE4))
    e(rsp_load32(0, 0xE4) + b"\x83\xF8\x07")
    f.jcc_label(0x8C, "acc_loop")
    f.label("cleanup")
    e(lea_rsp(1, 0x78))
    f.call(QP_DTOR)
    f.label("ret1")
    e(b"\xB0\x01")
    f.emit(add_rsp(f.frame) + b"\xC3")
    return f.resolve()


def build_theme_click_stub(start: int) -> bytes:
    f = _Flow(start, 0x118)
    e = f.emit

    e(mov_rsp_store(1, 0x40) + mov_rsp_store(2, 0x48))
    e(b"\x66\x83\x7A\x08\x03")
    f.jcc_label(0x85, "ret0")
    e(b"\x48\x8B\x01\x48\x8B\x48\x20\x48\x83\xC1\x14")
    f.call(WIDGET_WIDTH)
    e(rsp_store32(0, 0x50))
    e(lea_rsp(2, 0x54) + mov_rsp_load(1, 0x48))
    f.call(EVENT_POS)
    e(rsp_load32(0, 0x54) + b"\x83\xE8\x10")
    f.jcc_label(0x88, "ret0")
    e(rsp_load32(2, 0x50) + b"\x83\xEA\x10\x39\xD0")
    f.jcc_label(0x8D, "ret0")
    e(rsp_load32(1, 0x58) + b"\x83\xE9\x08")
    f.jcc_label(0x88, "ret0")
    e(b"\x81\xF9\xF8\x04\x00\x00")  # y-8 > 0x4F8 (strip height 0x500)
    f.jcc_label(0x87, "ret0")
    # y >= 1186 -> accent row
    e(b"\x81\xBC\x24\x58\x00\x00\x00\xA2\x04\x00\x00")
    f.jcc_label(0x83, "accent")
    # ---- theme cards ----
    # col = (x-16 >= cardW+8)
    e(rsp_load32(2, 0x50) + b"\x83\xEA\x30\xD1\xEA")
    e(b"\x44\x8D\x42\x08\x45\x31\xC9\x44\x39\xC0\x41\x0F\x93\xC1")
    # row = (y-8) / 170
    e(b"\x89\xC8\x31\xD2\xB9\xAA\x00\x00\x00\xF7\xF1")
    e(b"\x8D\x04\x00\x44\x01\xC8")
    e(rsp_store32(0, 0x5C))
    # setString("maw_accent_color", hex)
    f.call(CORE_APP)
    e(mov_rsp_store(0, 0x60))
    at = f.here()
    e(b"\x48\x8D\x15" + struct.pack("<i", (NEW_SECTION_RVA + THEME_KEY_OFF) - (at + 7)))
    e(b"\x41\xB8\x10\x00\x00\x00")
    e(lea_rsp(1, 0x68))
    f.call(QSTRING_FROM_UTF16)
    e(rsp_load32(0, 0x5C) + b"\xC1\xE0\x06")
    f.rip_lea(1, NEW_SECTION_RVA + THEME_TABLE_OFF)
    e(b"\x48\x01\xC1\x8B\x51\x10\x44\x8B\x41\x14")
    at = f.here()
    e(b"\x48\x8D\x05" + struct.pack("<i", NEW_SECTION_RVA - (at + 7)))
    e(b"\x48\x01\xC2")
    e(lea_rsp(1, 0x80))
    f.call(QSTRING_FROM_UTF16)
    e(mov_rsp_load(1, 0x60) + lea_rsp(2, 0x68) + lea_rsp(8, 0x80))
    f.call(SETTINGS_SET_STRING)
    e(lea_rsp(1, 0x80))
    f.call(QSTRING_DTOR)
    e(lea_rsp(1, 0x68))
    f.call(QSTRING_DTOR)
    # night mode: dark for 0..12, light for 13
    f.call(IS_NIGHT_MODE)
    e(b"\x0F\xB6\xC0\x41\xBA\x01\x00\x00\x00")
    e(rsp_cmp_imm8(0x5C, 13))
    f.jcc_label(0x85, "dark")
    e(b"\x45\x31\xD2")
    f.label("dark")
    e(b"\x44\x39\xD0")
    f.jcc_label(0x84, "refresh")
    # reload the day/night palette through ColorizerForTheme (new accent)
    f.call(TOGGLE_NIGHT_MODE)
    f.call(KEEP_APPLIED)
    f.jmp_label("theme_done")
    # ---- accent swatches ----
    f.label("accent")
    # idx = ((x-16)*7)/(W-32), clamp [0,6]
    e(rsp_load32(0, 0x54) + b"\x83\xE8\x10\x6B\xC0\x07")
    e(rsp_load32(1, 0x50) + b"\x83\xE9\x20\x85\xC9")
    f.jcc_label(0x8E, "acc_zero_idx")
    e(b"\x31\xD2\xF7\xF1")
    e(b"\x83\xF8\x06")
    f.jcc_label(0x86, "acc_idx_ok")
    e(b"\xB8\x06\x00\x00\x00")
    f.jmp_label("acc_idx_store")
    f.label("acc_zero_idx")
    e(b"\x31\xC0")
    f.label("acc_idx_ok")
    f.label("acc_idx_store")
    e(rsp_store32(0, 0x5C))
    e(rsp_load32(0, 0x5C) + b"\x83\xF8\x06")
    f.jcc_label(0x84, "acc_custom")
    # preset: hex from table
    e(rsp_load32(0, 0x5C))
    f.rip_lea(1, NEW_SECTION_RVA + ACCENT_HEX_TABLE_OFF)
    e(b"\x8B\x14\x81")
    f.rip_lea(0, NEW_SECTION_RVA)
    e(b"\x48\x01\xC2")
    e(b"\x41\xB8\x07\x00\x00\x00")
    e(lea_rsp(1, 0x80))
    f.call(QSTRING_FROM_UTF16)
    f.call(CORE_APP)
    e(mov_rsp_store(0, 0x60))
    at = f.here()
    e(b"\x48\x8D\x15" + struct.pack("<i", (NEW_SECTION_RVA + THEME_KEY_OFF) - (at + 7)))
    e(b"\x41\xB8\x10\x00\x00\x00")
    e(lea_rsp(1, 0x68))
    f.call(QSTRING_FROM_UTF16)
    e(mov_rsp_load(1, 0x60) + lea_rsp(2, 0x68) + lea_rsp(8, 0x80))
    f.call(SETTINGS_SET_STRING)
    e(lea_rsp(1, 0x80))
    f.call(QSTRING_DTOR)
    e(lea_rsp(1, 0x68))
    f.call(QSTRING_DTOR)
    f.jmp_label("refresh")
    # custom color dialog
    f.label("acc_custom")
    e(lea_rsp(1, 0x98))
    f.call(GLASS_ACCENT_COLOR_FN)
    f.rip_lea(2, ACCENT_TITLE_RVA)
    e(b"\x41\xB8" + struct.pack("<I", ACCENT_TITLE_LEN))
    e(lea_rsp(1, 0xB8))
    f.call(QSTRING_FROM_UTF16)
    e(lea_rsp(1, 0xA8))
    e(lea_rsp(2, 0x98))
    e(b"\x4C\x8B\x44\x24\x40\x4D\x8B\x00")  # mov r8,[rsp+0x40]; mov r8,[r8]
    e(lea_rsp(9, 0xB8))
    e(b"\x48\xC7\x44\x24\x20\x00\x00\x00\x00")
    f.call(QCOLOR_DIALOG_GETCOLOR)
    e(lea_rsp(1, 0xB8))
    f.call(QSTRING_DTOR)
    e(b"\x83\xBC\x24" + struct.pack("<I", 0xA8) + b"\x00")  # cmp dword [rsp+0xA8],0
    f.jcc_label(0x84, "acc_cancel")
    f.call(CORE_APP)
    e(mov_rsp_store(0, 0x60))
    # QColor::name: rcx=this QColor*, rdx=out QString*, r8d=HexRgb
    e(lea_rsp(1, 0xA8) + lea_rsp(2, 0xD0) + b"\x45\x31\xC0")
    f.call(QCOLOR_NAME)
    e(lea_rsp(1, 0xE8) + lea_rsp(2, 0xD0))
    f.call(QSTRING_TO_UPPER)
    at = f.here()
    e(b"\x48\x8D\x15" + struct.pack("<i", (NEW_SECTION_RVA + THEME_KEY_OFF) - (at + 7)))
    e(b"\x41\xB8\x10\x00\x00\x00")
    e(lea_rsp(1, 0x68))
    f.call(QSTRING_FROM_UTF16)
    e(mov_rsp_load(1, 0x60) + lea_rsp(2, 0x68) + lea_rsp(8, 0xE8))
    f.call(SETTINGS_SET_STRING)
    e(lea_rsp(1, 0xE8))
    f.call(QSTRING_DTOR)
    e(lea_rsp(1, 0xD0))
    f.call(QSTRING_DTOR)
    e(lea_rsp(1, 0x68))
    f.call(QSTRING_DTOR)
    f.jmp_label("refresh")
    f.label("acc_cancel")
    e(b"\xB8\x01\x00\x00\x00")
    f.jmp_label("done")
    # ---- shared refresh ----
    f.label("refresh")
    f.call(RESET_TO_DEFAULT)
    f.call(KEEP_APPLIED)
    f.label("theme_done")
    f.call(SYNC_MD3_PALETTE)
    f.call(INVALIDATE_CACHE)
    e(mov_rsp_load(0, 0x40) + b"\x48\x8B\x08")
    f.call(WIDGET_UPDATE)
    e(mov_rsp_load(0, 0x40) + b"\x48\x8B\x48\x08")
    f.call(WIDGET_UPDATE)
    e(mov_rsp_load(0, 0x40) + b"\x48\x8B\x48\x10")
    f.call(WIDGET_UPDATE)
    f.call(REPAINT_ALL_WINDOWS)
    e(b"\xB8\x01\x00\x00\x00")
    f.jmp_label("done")
    f.label("ret0")
    e(b"\x31\xC0")
    f.label("done")
    f.emit(add_rsp(f.frame) + b"\xC3")
    return f.resolve()


def build_colorizer_stub(start: int) -> bytes:
    # ColorizerForTheme: accent comes from maw_accent_color (same as LiquidGlass)
    # QColor at [rsp+0x20] (above the 32-byte shadow space of the calls).
    b = bytearray()
    b += b"\x48\x83\xEC\x40"              # sub rsp, 0x40
    b += b"\x48\x8D\x4C\x24\x20"          # lea rcx, [rsp + 0x20]
    at = start + len(b)
    b += b"\xE8" + rel32(at, GLASS_ACCENT_COLOR_FN)  # AccentColor(QColor* out)
    b += b"\x4C\x8D\x44\x24\x20"          # lea r8, [rsp + 0x20]
    b += b"\x48\x89\xDA"                  # mov rdx, rbx (scheme)
    b += b"\x48\x89\xF9"                  # mov rcx, rdi (sret colorizer)
    at = start + len(b)
    b += b"\xE8" + rel32(at, COLORIZER_FROM)
    b += b"\x48\x83\xC4\x40"              # add rsp, 0x40
    at = start + len(b)
    b += b"\xE9" + rel32(at, COLORIZER_THEME_RESUME)
    return bytes(b)


def build_style_click_stub(start: int) -> bytes:
    # two-cell style strip: idx 0 -> 0 (LIQUID GLASS), any other -> 3 (off)
    b = bytearray()
    b += b"\x44\x8B\x31"              # mov r14d, [rcx]  (idx in 0..3 for 4 cells)
    b += b"\x41\xD1\xEE"              # shr r14d, 1      (2 cells: 0..1)
    b += b"\x74\x06"                  # jz +6
    b += b"\x41\xBE\x03\x00\x00\x00"  # mov r14d, 3
    b += b"\x41\x83\xFE\x03"          # cmp r14d, 3
    b += b"\xE9" + rel32(start + len(b), STYLE_CLICK_RESUME)
    return bytes(b)


def build_heading_stub(start: int) -> bytes:
    # accent heading map lambda -> constant "ЦВЕТОВЫЕ ТЕМЫ" (out=r dx, label=r8, hex=r9)
    f = _Flow(start, 0x28)
    e = f.emit
    e(b"\x48\x89\xD1")                      # mov rcx, rdx (out QString)
    e(mov_rsp_store(2, 0x20))
    f.rip_lea(2, NEW_SECTION_RVA + HEADING_OFF)
    e(b"\x41\xB8" + struct.pack("<I", len(HEADING_TEXT)))
    f.call(QSTRING_FROM_UTF16)
    e(b"\x48\x8B\x44\x24\x20")
    e(add_rsp(f.frame) + b"\xC3")
    return f.resolve()


def build_code_blob(version_text: str) -> tuple[bytes, dict[str, int]]:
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
        ("theme_paint", build_theme_paint_stub),
        ("theme_click", build_theme_click_stub),
        ("heading", build_heading_stub),
        ("colorizer", build_colorizer_stub),
        ("style_click", build_style_click_stub),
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
    while len(blob) < WALLET_TEXT_RVA_OFF:
        blob.append(0)
    while len(blob) < FUN_TITLE_OFF:
        blob.append(0)
    blob += FUN_TITLE.encode("utf-16-le") + b"\x00\x00"
    blob += FUN_ABOUT.encode("utf-16-le") + b"\x00\x00"
    while len(blob) < THEME_DATA_OFF:
        blob.append(0)
    blob += THEME_DATA_BYTES
    # 0.9.2: full displayed version string for VersionText() ("0.9.2 (TG 7.4.4)")
    while len(blob) % 8:
        blob.append(0)
    version_text_rva = NEW_SECTION_RVA + len(blob)
    blob += version_text.encode("ascii") + b"\x00"
    offsets["version_full_text"] = version_text_rva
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

    global NEW_SECTION_RVA
    last_vend = align_up(
        last.VirtualAddress + max(last.Misc_VirtualSize, last.SizeOfRawData),
        pe.OPTIONAL_HEADER.SectionAlignment,
    )
    if last_vend > NEW_SECTION_RVA:
        print(f"relocating .lgcode RVA {NEW_SECTION_RVA:#x} -> {last_vend:#x} (fits after .lgdata)")
        NEW_SECTION_RVA = last_vend

    # kExteraBase is already patched to our X.Y.Z by patch.py; keep it numeric
    # for update comparisons, and give VersionText() its own display literal.
    base_ver = bytes(data[off(0x7EB3CB8):off(0x7EB3CB8) + 5]).decode("ascii")
    if len(base_ver) != 5 or base_ver[1] != "." or base_ver[3] != ".":
        raise SystemExit(f"unexpected kExteraBase {base_ver!r}")
    version_text = base_ver + TG_BASE_SUFFIX
    blob, stubs = build_code_blob(version_text)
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

    # --- 8. RAM limiter on by default (0.9.0, light background memory trim) ---
    patch(DEFAULTS_RAM_LIMITER_IMM, b"\x00", b"\x01", "ram limiter default on")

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

    # --- 5. Support wallets: address literals -> "Не требуется" ---
    wallet_text_rva = NEW_SECTION_RVA + WALLET_TEXT_RVA_OFF
    wallet_len = len(WALLET_TEXT)
    for len_rva, lea_rva, old_len, old_tgt in WALLET_LITERAL_SITES:
        patch(
            len_rva,
            b"\x41\xb8" + struct.pack("<I", old_len),
            b"\x41\xb8" + struct.pack("<I", wallet_len),
            "wallet text length",
        )
        patch(
            lea_rva,
            b"\x48\x8d\x15" + struct.pack("<i", old_tgt - (lea_rva + 7)),
            b"\x48\x8d\x15" + struct.pack("<i", wallet_text_rva - (lea_rva + 7)),
            "wallet text literal",
        )
    patch(WALLET_SHORTEN_JE, b"\x74\x3b", b"\x90\x90", "wallet label no shorten")

    # --- 6. "Фичи": bypass cats card, rename category title/about ---
    fun_title_rva = NEW_SECTION_RVA + FUN_TITLE_OFF
    fun_about_rva = NEW_SECTION_RVA + FUN_ABOUT_OFF
    patch(
        FUN_CATS_START,
        b"\x41\xb8\x0f\x00\x00\x00\x48\x8d\x15\x7e\x0e\xe5\x04",
        b"\xe9" + rel32(FUN_CATS_START, FUN_CATS_END) + b"\x90" * 8,
        "BuildFun skip cats card",
    )
    patch(
        FUN_TITLE_VALUE_PTR,
        struct.pack("<Q", IMAGE_BASE + 0x92B97E0),
        struct.pack("<Q", IMAGE_BASE + fun_title_rva),
        "fun title ptr",
    )
    patch(
        FUN_ABOUT_VALUE_PTR,
        struct.pack("<Q", IMAGE_BASE + 0x92B9810),
        struct.pack("<Q", IMAGE_BASE + fun_about_rva),
        "fun about ptr",
    )

    # --- 7. Themes: 12-card swatch grid ---
    patch(
        THEME_PAINT_HOOK,
        b"\xe8" + rel32(THEME_PAINT_HOOK, THEME_PAINT_ORIG),
        b"\xe8" + rel32(THEME_PAINT_HOOK, stubs["theme_paint"]),
        "theme paint call",
    )
    patch(
        THEME_CLICK_HOOK,
        b"\x48\x89\x5c\x24\x10\x48\x89\x74\x24\x18",
        b"\xe9" + rel32(THEME_CLICK_HOOK, stubs["theme_click"]) + b"\x90" * 5,
        "theme click lambda",
    )
    patch(
        THEME_STRIP_HEIGHT,
        b"\xc7\x44\x24\x3c\x2a\x00\x00\x00",
        b"\xc7\x44\x24\x3c\x00\x05\x00\x00",
        "swatch strip height",
    )
    # 1.0.0: heading "ЦВЕТОВЫЕ ТЕМЫ" (drop " · #hex" suffix)
    patch(
        HEADING_LAMBDA,
        HEADING_OLD,
        b"\xe9" + rel32(HEADING_LAMBDA, stubs["heading"]) + b"\x90" * (len(HEADING_OLD) - 5),
        "theme heading lambda",
    )
    # 1.0.0: onboarding style step -> 2 cards (LiquidGlass / MD3E DEFAULT)
    onb0 = NEW_SECTION_RVA + ONB_GLASS_OFF
    onb1 = NEW_SECTION_RVA + ONB_MD3_OFF
    patch(
        ONB_NAME0_LEA,
        bytes.fromhex("488d05fbe3fa04"),
        b"\x48\x8d\x05" + struct.pack("<i", onb0 - (ONB_NAME0_LEA + 7)),
        "onboarding card 0 name",
    )
    patch(
        ONB_NAME1_LEA,
        bytes.fromhex("488d052fe4fa04"),
        b"\x48\x8d\x05" + struct.pack("<i", onb1 - (ONB_NAME1_LEA + 7)),
        "onboarding card 1 name",
    )
    patch(
        ONB_CARD_MLS,
        bytes.fromhex("f20f591d168cce04"),
        bytes.fromhex("0f1f840000000000"),
        "onboarding cards full height",
    )
    patch(
        ONB_LOOP_CMP,
        bytes.fromhex("4183fe04"),
        bytes.fromhex("4183fe02"),
        "onboarding 2 cards",
    )
    patch(
        DEFAULTS_MAW_GLASS_IMM - 4,
        bytes.fromhex("c644242001"),
        bytes.fromhex("c644242000"),
        "maw_glass default off (MD3E)",
    )

    # --- 7b. Chat/bubble accent follows maw_accent_color (selected theme) ---
    patch(
        COLORIZER_THEME_HOOK,
        b"\x80\xb8\x58\x08\x00\x00\x00",
        b"\xe9" + rel32(COLORIZER_THEME_HOOK, stubs["colorizer"]) + b"\x90\x90",
        "ColorizerForTheme accent",
    )

    # --- 7c. LIQUID GLASS on/off: 2-cell style strip ---
    patch(
        STYLE_INDEX_SITE,
        bytes.fromhex(
            "e8fa32000084c0740bb8020000004883c4405bc3"
            "e87633ffff0fb6c083f0018d0445010000004883c4405bc3"
        ),
        b"\xb8\x01\x00\x00\x00\x48\x83\xc4\x40\x5b\xc3" + b"\x90" * 33,
        "style index 0/1",
    )
    factor_rva = NEW_SECTION_RVA + STYLE_FACTOR_OFF
    patch(
        STYLE_FACTOR_PATCH,
        b"\xf2\x44\x0f\x59\x05\x6a\xec\xdb\x04",
        b"\xf2\x44\x0f\x59\x05" + struct.pack("<i", factor_rva - (STYLE_FACTOR_PATCH + 9)),
        "style strip cellW 0.5",
    )
    off_label_rva = NEW_SECTION_RVA + STYLE_OFF_LABEL_OFF
    patch(
        STYLE_OFF_LEA,
        b"\x48\x8d\x15\xab\xb1\x04\x05",
        b"\x48\x8d\x15" + struct.pack("<i", off_label_rva - (STYLE_OFF_LEA + 7)),
        "style label 2 text",
    )
    patch(STYLE_LABEL2_LEN, b"\x41\xb8\x07\x00\x00\x00", b"\x41\xb8\x00\x00\x00\x00", "style label 3 off")
    patch(STYLE_LABEL3_LEN, b"\x41\xb8\x08\x00\x00\x00", b"\x41\xb8\x00\x00\x00\x00", "style label 4 off")
    patch(
        STYLE_CLICK_HOOK,
        b"\x44\x8b\x31\x41\x83\xfe\x03",
        b"\xe9" + rel32(STYLE_CLICK_HOOK, stubs["style_click"]) + b"\x90\x90",
        "style click remap",
    )

    # --- 8. Rename "Glass + MD3E" / "Glass & MD3E" -> "LIQUID GLASS" (same length) ---
    for old_text in ("Glass + MD3E", "Glass & MD3E"):
        assert len(old_text) == len("LIQUID GLASS")
        for enc in ("utf-16-le", "ascii"):
            needle = old_text.encode(enc)
            repl = "LIQUID GLASS".encode(enc)
            pos = 0
            while True:
                idx = data.find(needle, pos)
                if idx < 0:
                    break
                pos = idx + 1
                try:
                    rva = pe.get_rva_from_offset(idx)
                except Exception:
                    continue
                patch(rva, needle, repl, "rename LIQUID GLASS")

    # --- 7d. Close button always hides to tray (0.8.1) ---
    # Tray::create: drop "workMode == WindowOnly" guard -> always create tray icon.
    patch(TRAY_CREATE_GUARD, b"\x74\x08", b"\x90\x90", "tray create always")
    # MainWindow::hideNoQuit: drop workMode check -> always try minimizeToTray.
    patch(
        HIDE_NO_QUIT_GUARD,
        b"\x0f\x85\x2e\x02\x00\x00",
        b"\x90" * 6,
        "close always to tray",
    )
    # MainWindow::workmodeUpdated: TrayOnly (1) falls through to WindowAndTray path
    # (clears GWLP_HWNDPARENT) -> window stays visible on the taskbar.
    patch(
        WORKMODE_TRAYONLY_GUARD,
        b"\x74\x56",
        b"\x90\x90",
        "taskbar always visible",
    )
    # Updater Apply(): skip the "unins000.exe exists => run setup installer" branch
    # so updates always use the portable zip flow (proper relaunch + rollback).
    patch(
        UPDATER_FORCE_PORTABLE_JMP,
        b"\x74\x5e",
        b"\xeb\x5e",
        "updater portable flow",
    )
    # 0.9.2: VersionText() reads/returns "X.Y.Z (TG 7.4.4)" from our own literal
    # (kExteraBase stays purely numeric for update comparisons).
    ver_rva = stubs["version_full_text"]
    patch(
        VERSION_TEXT_LEA,
        VERSION_TEXT_LEA_OLD,
        b"\x48\x8d\x2d" + rel32(VERSION_TEXT_LEA + 2, ver_rva),
        "version text tg suffix",
    )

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
