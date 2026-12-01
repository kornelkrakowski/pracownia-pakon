"""Use the operator's installed VC++ runtime for NumPy's wheel-specific DLL alias."""
import ctypes
import os
import shutil
import sys


def _use_system_runtime():
    # GetSystemDirectoryW always targets the x64 system directory in this x64 application.
    directory = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory)):
        raise ctypes.WinError()
    runtime = os.path.join(directory.value, "msvcp140.dll")
    numpy_dlls = os.path.join(sys._MEIPASS, "numpy.libs")
    alias = os.path.join(numpy_dlls, "msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll")
    if os.path.isfile(alias):
        return
    try:
        # A child started by this same onefile process may use the same extraction dir.
        with open(runtime, "rb") as source, open(alias + "." + str(os.getpid()), "xb") as target:
            shutil.copyfileobj(source, target)
        try:
            os.rename(alias + "." + str(os.getpid()), alias)
        except FileExistsError:
            os.remove(alias + "." + str(os.getpid()))
    except FileNotFoundError as e:
        raise RuntimeError("Install the Microsoft Visual C++ x64 Redistributable from "
                           "https://aka.ms/vc14/vc_redist.x64.exe before starting the application.") from e


_use_system_runtime()
