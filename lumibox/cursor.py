"""Hide the X11 pointer across the desktop while the mouse is idle."""
import ctypes as C
import os
import time


class Pointer:
    def __init__(self):
        x11 = C.CDLL("libX11.so.6")
        xfixes = C.CDLL("libXfixes.so.3")
        display, window, integer = C.c_void_p, C.c_ulong, C.c_int
        x11.XOpenDisplay.argtypes = [C.c_char_p]
        x11.XOpenDisplay.restype = display
        x11.XCloseDisplay.argtypes = [display]
        x11.XDefaultRootWindow.argtypes = [display]
        x11.XDefaultRootWindow.restype = window
        x11.XFlush.argtypes = [display]
        x11.XQueryPointer.argtypes = [
            display, window, C.POINTER(window), C.POINTER(window),
            *[C.POINTER(integer)] * 4, C.POINTER(C.c_uint),
        ]
        xfixes.XFixesQueryVersion.argtypes = [display, C.POINTER(integer), C.POINTER(integer)]
        for action in (xfixes.XFixesHideCursor, xfixes.XFixesShowCursor):
            action.argtypes = [display, window]
            action.restype = None

        self.x11, self.xfixes = x11, xfixes
        self.display = x11.XOpenDisplay(None)
        if not self.display:
            raise OSError("X11 display unavailable")
        major, minor = integer(4), integer(0)
        if not xfixes.XFixesQueryVersion(self.display, C.byref(major), C.byref(minor)) or major.value < 4:
            self.close()
            raise OSError("XFixes 4 unavailable")
        self.root = x11.XDefaultRootWindow(self.display)

    def position(self):
        root, child = C.c_ulong(), C.c_ulong()
        x, y, window_x, window_y = (C.c_int() for _ in range(4))
        buttons = C.c_uint()
        if self.x11.XQueryPointer(self.display, self.root, C.byref(root), C.byref(child),
                                   C.byref(x), C.byref(y), C.byref(window_x), C.byref(window_y), C.byref(buttons)):
            return x.value, y.value, buttons.value & 0x1F00
        return None

    def visible(self, visible):
        change = self.xfixes.XFixesShowCursor if visible else self.xfixes.XFixesHideCursor
        change(self.display, self.root)
        self.x11.XFlush(self.display)

    def close(self):
        self.x11.XCloseDisplay(self.display)


class AutoHide:
    def __init__(self, pointer, delay=5):
        self.pointer = pointer
        self.delay = delay
        self.last = None
        self.changed_at = time.monotonic()
        self.hidden = False

    def poll(self):
        position = self.pointer.position()
        now = time.monotonic()
        if position is None or position != self.last:
            self.last, self.changed_at = position, now
            if self.hidden:
                self.pointer.visible(True)
                self.hidden = False
        elif not self.hidden and now - self.changed_at >= self.delay:
            self.pointer.visible(False)
            self.hidden = True
        return True

    def close(self):
        if self.hidden:
            self.pointer.visible(True)
        self.pointer.close()


def for_desktop():
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or not os.environ.get("DISPLAY"):
        return None
    try:
        return AutoHide(Pointer())
    except (OSError, AttributeError):
        return None
