"""
Standard streams for a process that was started without them.

A PyInstaller build with console=False starts on Windows with sys.stdin,
sys.stdout and sys.stderr set to None. print() quietly drops its output then,
so --help answers nothing, and a plugin author running Podlibre from a
terminal to see why a plugin will not load is told nothing either.

The operating system is usually more generous than that: a shell that redirects
hands its descriptors over, and a parent that started the process may have given
it real pipes. So each missing stream is rebuilt from, in order:

1. its descriptor, when the parent gave it one;
2. on Windows, the console of whoever started the .exe, so running it from cmd
   answers in that window;
3. os.devnull. Opened from the desktop nobody is reading, and writing nowhere is
   correct; crashing because nobody is reading is not.

A stream that exists is never touched, which on Linux and macOS is all of them.
"""
from __future__ import annotations

import io
import os
import sys

_STREAMS = (("stdin", 0, "r"), ("stdout", 1, "w"), ("stderr", 2, "w"))

#: AttachConsole's "the parent's console", which is (DWORD)-1.
_ATTACH_PARENT_PROCESS = -1


def ensure() -> None:
    """Give every missing standard stream somewhere real to read or write."""
    attached = False
    for name, descriptor, mode in _STREAMS:
        if getattr(sys, name) is not None:
            continue
        stream = _from_descriptor(descriptor, mode, name)
        if stream is None and sys.platform == "win32":
            attached = attached or _attach_parent_console()
            stream = _from_console(mode, name) if attached else None
        if stream is None:
            stream = open(os.devnull, mode, encoding="utf-8")
        setattr(sys, name, stream)


def _errors(name: str) -> str:
    # What Python itself uses for stderr, so a traceback with an unencodable
    # character in it still comes out rather than raising a second time.
    return "backslashreplace" if name == "stderr" else "strict"


def _from_descriptor(descriptor: int, mode: str, name: str):
    try:
        os.fstat(descriptor)
    except OSError:
        return None
    # closefd=False: the descriptor is the process's, not this object's.
    return io.open(descriptor, mode, closefd=False, errors=_errors(name))


def _attach_parent_console() -> bool:
    import ctypes
    kernel32 = ctypes.windll.kernel32
    if kernel32.AttachConsole(_ATTACH_PARENT_PROCESS):
        return True
    # A one-file build is two processes: the bootloader that was started, which
    # has no console of its own, and this one, its child. The console belongs to
    # whoever started the bootloader.
    grandparent = _parent_of(os.getppid())
    return bool(grandparent and kernel32.AttachConsole(grandparent))


def _parent_of(pid: int) -> int | None:
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)    # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return None
    try:
        entry = ProcessEntry(dwSize=ctypes.sizeof(ProcessEntry))
        found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            if entry.th32ProcessID == pid:
                return entry.th32ParentProcessID
            found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return None
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(snapshot))


def _from_console(mode: str, name: str):
    # Python opens these names as console I/O, which takes UTF-8 and shows any
    # character the console font can draw, whatever the code page.
    try:
        return open("CONIN$" if mode == "r" else "CONOUT$", mode,
                    encoding="utf-8", errors=_errors(name))
    except OSError:
        return None
