"""libximc, Standa's library of its stage controllers (8SMC4/8SMC5), and its
Python wrapper pyximc: the one module that touches them.

Neither is part of the program or of its build: they come with the libximc
SDK a person downloads from Standa (standa.lt, Software → libximc) and names
in the profile, the folder `ximc` of the SDK (or the SDK folder holding it).
It is loaded once per process and folder (load): the native library of this
system from that folder (win64 or win32 libximc.dll, the macosx framework; on
Linux the libximc the SDK's deb package installed), then pyximc from its file
there.

XimcDevice is one controller opened by its URI: its calls with plain values,
each result checked. It is not safe across threads: the driver (stage.py)
makes all its calls from one thread of their own.
"""

import ast
import ctypes
import ctypes.util
import os
import platform
import threading
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from thzdaq_instruments.errors import (
    ConfigurationError,
    InstrumentConnectionError,
    InstrumentResponseError,
)

WHERE = "the libximc SDK from Standa (standa.lt, Software → libximc)"
WRAPPER = Path("crossplatform", "wrappers", "python", "pyximc.py")
WINDOWS, MACOS = "Windows", "Darwin"
DEVICE_UNDEFINED = -1  # what open_device returns when it opens nothing

# pyximc opens libximc as it is imported, by a name relative to the current
# folder (lib = ximc_shared_lib()): the program gives it the library opened by
# its full path in place of that call, under this name
OPENER = "ximc_shared_lib"
GIVEN = "_thzdaq_libximc"
MODULE = "thzdaq_pyximc"


def sdk_folder(folder: str) -> Path:
    """The SDK's folder `ximc` given, or the SDK folder holding it."""
    given = Path(folder).expanduser()
    for root in (given, given / "ximc"):
        if (root / WRAPPER).is_file():
            return root.resolve()
    raise ConfigurationError(
        f"No libximc in {given}: {WRAPPER.as_posix()} is neither there nor in "
        f"its ximc folder. Give the folder ximc of {WHERE}"
    )


def native_library(root: Path, system: str, wide: bool = True) -> Optional[Path]:
    """The native libximc of this system in the SDK folder; None on Linux,
    where the SDK's deb package installs it. wide: a 64-bit Python."""
    if system == WINDOWS:
        path = root / ("win64" if wide else "win32") / "libximc.dll"
    elif system == MACOS:
        framework = root / "macosx" / "libximc.framework"
        candidates = [
            framework / "libximc",
            *sorted(framework.glob("Versions/*/libximc"), reverse=True),
        ]
        path = next((c for c in candidates if c.is_file()), candidates[0])
    else:
        return None
    if not path.is_file():
        raise ConfigurationError(f"No libximc for {system} in {root}: {path}")
    return path


def open_native(path: Optional[Path], system: str) -> Any:
    """The native library opened by its full path (stdcall on Windows)."""
    if path is None:
        name = ctypes.util.find_library("ximc")
        if name is None:
            raise ConfigurationError(
                f"libximc is not installed: install the libximc7 package of {WHERE}"
            )
        path = Path(name)
    try:
        if system == WINDOWS:
            # Its own libraries (bindy, xiwrapper) are found beside it, as the
            # vendor documents
            os.add_dll_directory(str(path.parent))
            return ctypes.WinDLL(str(path))
        return ctypes.CDLL(str(path))
    except OSError as e:
        raise ConfigurationError(f"libximc at {path} does not load: {e}") from e


def wrapper_module(path: Path, library: Any) -> types.ModuleType:
    """pyximc from its file, with the library given in place of the one it
    would open itself; not put among the imported modules."""
    tree = ast.parse(path.read_bytes(), filename=str(path))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and [getattr(t, "id", None) for t in node.targets] == ["lib"]
            and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", None) == OPENER
        ):
            node.value = ast.copy_location(ast.Name(GIVEN, ast.Load()), node.value)
            break
    else:
        raise ConfigurationError(
            f"{path}: a pyximc this program does not know (no lib = {OPENER}()): "
            f"use {WHERE}"
        )
    module = types.ModuleType(MODULE)
    module.__file__ = str(path)
    module.__dict__[GIVEN] = library
    # The vendor's code, from the folder the person installed it in
    exec(compile(tree, str(path), "exec"), module.__dict__)
    return module


@dataclass(frozen=True)
class Library:
    """libximc and pyximc as loaded from one SDK folder."""

    root: Path
    wrapper: types.ModuleType

    @property
    def lib(self) -> Any:
        return self.wrapper.lib


_loaded: Dict[Path, Library] = {}
_loading = threading.Lock()


def load(folder: str) -> Library:
    """libximc of the SDK folder, loaded once per process."""
    root = sdk_folder(folder)
    with _loading:
        if root not in _loaded:
            system = platform.system()
            wide = ctypes.sizeof(ctypes.c_void_p) == 8
            native = open_native(native_library(root, system, wide), system)
            _loaded[root] = Library(root, wrapper_module(root / WRAPPER, native))
        return _loaded[root]


@dataclass(frozen=True)
class MoveSettings:
    """How the controller moves: steps/s and microsteps/s, steps/s²."""

    speed: int
    uspeed: int
    accel: int
    decel: int


class XimcDevice:
    """One controller opened by its URI (xi-com:\\\\.\\COM4, xi-com:/dev/ttyACM0,
    xi-net://host/serial, xi-emu:///file.bin). Positions in steps and
    microsteps of the controller's microstep mode."""

    def __init__(self, library: Library, uri: str):
        self.x = library.wrapper
        self.lib = library.lib
        self.uri = uri
        self.results = {
            value: name
            for name, value in vars(self.x.Result).items()
            if not name.startswith("_")
        }
        handle = self.lib.open_device(uri.encode())
        if handle == DEVICE_UNDEFINED:
            raise InstrumentConnectionError(f"libximc opens no controller at {uri}")
        self.handle = handle

    def _check(self, call: str, result: int) -> None:
        if result != self.x.Result.Ok:
            name = self.results.get(result, f"code {result}")
            raise InstrumentResponseError(f"{call} of {self.uri}: {name}")

    def _command(self, call: str, *args: int) -> None:
        self._check(call, getattr(self.lib, call)(self.handle, *args))

    def _read(self, call: str, struct: type) -> Any:
        value = struct()
        self._check(call, getattr(self.lib, call)(self.handle, ctypes.byref(value)))
        return value

    def position(self) -> Tuple[int, int]:
        """(steps, microsteps)"""
        value = self._read("get_position", self.x.get_position_t)
        return value.Position, value.uPosition

    def is_moving(self) -> bool:
        status = self._read("get_status", self.x.status_t)
        return bool(status.MoveSts & self.x.MoveState.MOVE_STATE_MOVING)

    def move(self, steps: int, usteps: int) -> None:
        self._command("command_move", int(steps), int(usteps))

    def soft_stop(self) -> None:
        self._command("command_sstp")

    def left(self) -> None:
        self._command("command_left")

    def right(self) -> None:
        self._command("command_right")

    def zero(self) -> None:
        self._command("command_zero")

    def move_settings(self) -> MoveSettings:
        value = self._read("get_move_settings", self.x.move_settings_t)
        return MoveSettings(value.Speed, value.uSpeed, value.Accel, value.Decel)

    def set_move_settings(self, settings: MoveSettings) -> None:
        """These four; the rest of the controller's move settings as they are."""
        value = self._read("get_move_settings", self.x.move_settings_t)
        value.Speed, value.uSpeed = settings.speed, settings.uspeed
        value.Accel, value.Decel = settings.accel, settings.decel
        self._check(
            "set_move_settings",
            self.lib.set_move_settings(self.handle, ctypes.byref(value)),
        )

    def microstep_mode(self) -> int:
        """MicrostepMode of the engine settings: 1 full steps ... 9 1/256."""
        return self._read("get_engine_settings", self.x.engine_settings_t).MicrostepMode

    def serial_number(self) -> int:
        value = ctypes.c_uint()
        self._check(
            "get_serial_number",
            self.lib.get_serial_number(self.handle, ctypes.byref(value)),
        )
        return value.value

    def close(self) -> None:
        handle = ctypes.c_int(self.handle)
        self._check("close_device", self.lib.close_device(ctypes.byref(handle)))
