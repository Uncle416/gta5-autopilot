"""Pictures of the game window, made with what Windows brings along: GDI+ scales them and writes the JPEG.

Only the capture itself needs a component, windows_capture.pyd. Its Python wrapper would ask for numpy and OpenCV, more
than 100 MB, so it is not used here.
"""
import ctypes
import importlib.util
import statistics
import threading
from contextlib import contextmanager
from ctypes import byref, c_float, c_int, c_uint, c_ulong, c_ulonglong, c_void_p, wintypes
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / ".vision-deps" / "windows_capture" / "windows_capture.pyd"
GAME = "gta5_enhanced.exe"
RGB32, RGB24 = 0x22009, 0x21808     # GDI+ pixel formats; the fourth byte of a captured pixel is not used
BILINEAR, HALF_PIXEL = 3, 4         # half the time of the smoother mode, and as close to the original as OpenCV was

_ready = threading.Lock()
_libraries = None


class _Guid(ctypes.Structure):
    _fields_ = [("a", c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]


class _Startup(ctypes.Structure):
    _fields_ = [("version", c_uint), ("debug", c_void_p), ("no_thread", c_int), ("no_codecs", c_int)]


class _Parameter(ctypes.Structure):
    _fields_ = [("count", c_uint), ("guid", _Guid), ("number", c_ulong), ("type", c_ulong), ("value", c_void_p)]


def _guid(text):
    found = _Guid()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p("{" + text + "}"), byref(found))
    return found


def _load():
    """GDI+ and the stream functions, started once."""
    global _libraries
    with _ready:
        if _libraries is None:
            gdi, shell = ctypes.WinDLL("gdiplus"), ctypes.WinDLL("shlwapi")
            shell.SHCreateMemStream.restype = c_void_p
            shell.SHCreateMemStream.argtypes = [ctypes.c_char_p, c_uint]
            _check(gdi.GdiplusStartup(byref(c_void_p()), byref(_Startup(1, None, 0, 0)), None))
            _libraries = gdi, shell, _guid("557CF401-1A04-11D3-9A73-0000F81EF32E"), _guid("1D5BE4B5-FA4A-452D-9CDD-5DB35105E7EB")
        return _libraries


def _check(status):
    if status:
        raise OSError(f"GDI+ error {status}")


def _release(stream):
    """IUnknown::Release, the third function of every COM object."""
    table = ctypes.cast(stream, ctypes.POINTER(ctypes.POINTER(c_void_p)))[0]
    ctypes.WINFUNCTYPE(c_ulong, c_void_p)(table[2])(stream)


def _write(image, width, height, quality, top=0, black=0):
    """The image scaled to this size, as a JPEG: without its first `top` rows, and with its last `black` rows covered."""
    gdi, shell, jpeg, quality_id = _load()
    small, pen, brush, stream = c_void_p(), c_void_p(), c_void_p(), None
    try:
        _check(gdi.GdipCreateBitmapFromScan0(width, height - top, 0, RGB24, None, byref(small)))
        _check(gdi.GdipGetImageGraphicsContext(small, byref(pen)))
        gdi.GdipSetCompositingMode(pen, 1)         # copy, nothing to blend with
        gdi.GdipSetInterpolationMode(pen, BILINEAR)
        gdi.GdipSetPixelOffsetMode(pen, HALF_PIXEL)
        _check(gdi.GdipDrawImageRectI(pen, image, 0, -top, width, height))
        if black:
            _check(gdi.GdipCreateSolidFill(c_uint(0xFF000000), byref(brush)))
            _check(gdi.GdipFillRectangleI(pen, brush, 0, height - top - black, width, black))
        value = c_ulong(quality)
        options = _Parameter(1, quality_id, 1, 4, ctypes.addressof(value))
        stream = c_void_p(shell.SHCreateMemStream(None, 0))
        _check(gdi.GdipSaveImageToStream(small, stream, byref(jpeg), byref(options)))
        size = c_ulonglong()
        shell.IStream_Size(stream, byref(size))
        shell.IStream_Reset(stream)
        data = ctypes.create_string_buffer(size.value)
        if shell.IStream_Read(stream, data, c_ulong(size.value)):
            raise OSError("the picture could not be read back")
        return data.raw
    finally:
        if brush:
            gdi.GdipDeleteBrush(brush)
        if pen:
            gdi.GdipDeleteGraphics(pen)
        if small:
            gdi.GdipDisposeImage(small)
        if stream:
            _release(stream)


def encode(pixels, width, height, pitch, most=(1280, 720), quality=82):
    """A captured frame (4 bytes per pixel, blue first) as a JPEG of at most this size. None for an empty picture."""
    across, down = max(1, width // 64) * 4, max(1, height // 48)
    if statistics.pstdev(b"".join(bytes(pixels[y * pitch + c:y * pitch + width * 4:across])
                                  for y in range(0, height, down) for c in range(3))) < 2:
        return None
    gdi, image = _load()[0], c_void_p()
    start = (ctypes.c_ubyte * len(pixels)).from_buffer(pixels) if not pixels.readonly else bytes(pixels)
    _check(gdi.GdipCreateBitmapFromScan0(width, height, pitch, RGB32, start, byref(image)))
    try:
        scale = min(1, most[0] / width, most[1] / height)
        return _write(image, round(width * scale), round(height * scale), quality)
    finally:
        gdi.GdipDisposeImage(image)


@contextmanager
def _opened(jpg):
    """(image, width, height)"""
    gdi, shell = _load()[:2]
    stream, image, width, height = c_void_p(shell.SHCreateMemStream(jpg, len(jpg))), c_void_p(), c_float(), c_float()
    try:
        _check(gdi.GdipCreateBitmapFromStream(stream, byref(image)))
        _check(gdi.GdipGetImageDimension(image, byref(width), byref(height)))
        yield image, round(width.value), round(height.value)
    finally:
        if image:
            gdi.GdipDisposeImage(image)
        _release(stream)


def halve(jpg, quality=78):
    """The JPEG at half its width and height."""
    with _opened(jpg) as (image, width, height):
        return _write(image, round(width / 2), round(height / 2), quality)


def game_only(jpg, aspect, covered, quality=90):
    """The JPEG without the title bar of the window. The lowest part is covered: subtitles give speed and destination away."""
    with _opened(jpg) as (image, width, height):
        top = max(0, round(height - width / aspect))
        rows = height - top
        return _write(image, width, height, quality, top, rows - int(rows * (1 - covered)))


def game_window(program=GAME):
    """The largest visible window of the game, or None."""
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    found = []

    def owner(window):
        pid, size, name = wintypes.DWORD(), wintypes.DWORD(1024), ctypes.create_unicode_buffer(1024)
        user.GetWindowThreadProcessId(window, byref(pid))
        process = wintypes.HANDLE(kernel.OpenProcess(0x1000, False, pid))       # may ask for its name, nothing else
        if not process:
            return ""
        kernel.QueryFullProcessImageNameW(process, 0, name, byref(size))
        kernel.CloseHandle(process)
        return name.value.rpartition("\\")[2].lower()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(handle, _):
        window, area = wintypes.HWND(handle), wintypes.RECT()
        if user.IsWindowVisible(window) and not user.IsIconic(window):
            user.GetClientRect(window, byref(area))
            if area.right >= 640 and area.bottom >= 360 and owner(window) == program:
                found.append((area.right * area.bottom, handle))
        return True
    user.EnumWindows(look, 0)
    return max(found)[1] if found else None


def component():
    """The capture component, or an ImportError or OSError if it is missing."""
    spec = importlib.util.spec_from_file_location("windows_capture", COMPONENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def capture(module, window, every_ms, on_frame, on_closed):
    """Starts taking pictures of a window on a thread of its own. Returns an object with stop()."""
    def frame(native, length, width, height, stop, timespan):
        on_frame(memoryview(native.buffer_view()).cast("B"), width, height, int(native.bytes_per_row))
    return module.NativeWindowsCapture(frame, on_closed, False, None, None, every_ms, None, None, None, window).start_free_threaded()
