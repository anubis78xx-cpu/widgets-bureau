"""Icons of programs and Store apps, for the floating bar (any path the shell knows:
an .exe, a shortcut, a folder, or shell:AppsFolder\\<app id> for a Store app).

Uses the shell's IShellItemImageFactory, the same source as the Windows taskbar, so Store
apps get their real logo. Returns PIL RGBA images.
"""
import ctypes
from ctypes import wintypes

import comtypes
from comtypes import GUID, COMMETHOD, HRESULT, IUnknown
from PIL import Image


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class IShellItemImageFactory(IUnknown):
    _iid_ = GUID("{bcc18b79-ba16-442f-80c4-8a59c30c463b}")
    _methods_ = [COMMETHOD([], HRESULT, "GetImage", (["in"], SIZE, "size"), (["in"], ctypes.c_int, "flags"),
                           (["out"], ctypes.POINTER(wintypes.HBITMAP), "phbm"))]


_shell32 = ctypes.windll.shell32
_shell32.SHCreateItemFromParsingName.argtypes = (wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                 ctypes.POINTER(ctypes.POINTER(IShellItemImageFactory)))
_gdi32 = ctypes.windll.gdi32
_gdi32.DeleteObject.argtypes = (ctypes.c_void_p,)
_gdi32.GetObjectW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
_gdi32.GetDIBits.argtypes = (ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.UINT)
_user32 = ctypes.windll.user32
_user32.GetDC.restype = ctypes.c_void_p
_user32.ReleaseDC.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
SIIGBF_BIGGERSIZEOK, SIIGBF_ICONONLY = 0x1, 0x4
_inited = set()


class _BITMAP(ctypes.Structure):
    _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                ("bmBits", ctypes.c_void_p)]


class _BIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _bitmap_rgba(hbm):
    bm = _BITMAP()
    _gdi32.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm))
    w, h = bm.bmWidth, abs(bm.bmHeight)
    bi = _BIH(biSize=ctypes.sizeof(_BIH), biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32)
    buf = ctypes.create_string_buffer(w * h * 4)
    dc = _user32.GetDC(None)
    try:
        _gdi32.GetDIBits(dc, hbm, 0, h, buf, ctypes.byref(bi), 0)
    finally:
        _user32.ReleaseDC(None, dc)
    img = Image.frombuffer("RGBA", (w, h), buf.raw, "raw", "BGRA", 0, 1)
    if img.getextrema()[3][1] == 0:  # no alpha at all: opaque bitmap
        img.putalpha(255)
    return img


def shell_icon(path, size):
    """The icon of path at size x size pixels, or None."""
    import threading
    if threading.get_ident() not in _inited:
        comtypes.CoInitialize()
        _inited.add(threading.get_ident())
    factory = ctypes.POINTER(IShellItemImageFactory)()
    if _shell32.SHCreateItemFromParsingName(path, None, ctypes.byref(IShellItemImageFactory._iid_),
                                            ctypes.byref(factory)) != 0 or not factory:
        return None
    try:
        hbm = factory.GetImage(SIZE(size, size), SIIGBF_ICONONLY | SIIGBF_BIGGERSIZEOK)
    except Exception:
        return None
    try:
        img = _bitmap_rgba(hbm)
    finally:
        _gdi32.DeleteObject(hbm)
    return img if img.size == (size, size) else img.resize((size, size), Image.LANCZOS)
