"""The Standa stage: the driver on a fake controller (FakeXimc), libximc's
wrapper on a stub pyximc of a fake SDK folder (no libximc is needed)."""

import ctypes
import textwrap
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from emulators import FakeXimc
from thzdaq_instruments import default_registry
from thzdaq_instruments.drivers.standa import StandaStage
from thzdaq_instruments.drivers.standa.stage import ximc_uri
from thzdaq_instruments.drivers.standa.ximc import (
    WRAPPER,
    Library,
    MoveSettings,
    XimcDevice,
    native_library,
    sdk_folder,
    wrapper_module,
)
from thzdaq_instruments.errors import (
    ConfigurationError,
    InstrumentConnectionError,
    InstrumentResponseError,
)
from thzdaq_instruments.transport.base import SERIAL, SOCKET, ConnectionSpec

STEP = 2.5e-6


def stage(mode: int = 9, port: str = "COM4", **options):
    opened = []

    def opener(uri):
        opened.append(FakeXimc(uri, mode=mode))
        return opened[-1]

    device = StandaStage(
        ConnectionSpec(SERIAL, serial_port=port), opener=opener, **options
    )
    return device, opened[0]


@pytest.mark.parametrize(
    "port, uri",
    [
        ("COM4", "xi-com:\\\\.\\COM4"),
        ("com12", "xi-com:\\\\.\\com12"),
        ("/dev/ttyACM0", "xi-com:/dev/ttyACM0"),
        ("/dev/tty.usbmodem00001", "xi-com:/dev/tty.usbmodem00001"),
        ("xi-net://192.168.0.5/00001234", "xi-net://192.168.0.5/00001234"),
        ("xi-emu:///tmp/stage.bin", "xi-emu:///tmp/stage.bin"),
    ],
)
def test_the_port_becomes_a_libximc_uri(port, uri):
    assert ximc_uri(port) == uri
    device, controller = stage(port=port)
    assert controller.uri == uri == device.uri
    device.close()


def test_positions_in_metres_with_microsteps_negative_too():
    device, controller = stage(mode=9)  # 1/256
    device.move_to(-1.25e-6)  # half a step back
    assert controller.target == -128
    device.is_moving()
    controller.position_u = -128 * 3 + 5
    assert controller.position() == (-2, 133)  # floor steps, microsteps 0..255
    assert device.get_position() == pytest.approx((-384 + 5) / 256 * STEP)
    device.move_to(1e-3)
    assert divmod(controller.target, 256) == (400, 0)
    device.close()


def test_full_steps_round_to_the_nearest():
    device, controller = stage(mode=1, step_size=1e-5)
    device.move_to(3.6e-5)
    assert controller.target == 4
    device.close()


def test_speed_and_acceleration_in_si_deceleration_follows():
    device, controller = stage(mode=9)
    device.set_speed(1e-6)  # 0.4 step/s: microsteps only
    assert controller.settings.speed == 0 and controller.settings.uspeed == 102
    assert device.get_speed() == pytest.approx(102 / 256 * STEP)
    device.set_speed(2.5e-3)
    assert (controller.settings.speed, controller.settings.uspeed) == (1000, 0)
    device.set_acceleration(1e-2)
    assert controller.settings == MoveSettings(1000, 0, 4000, 4000)
    assert device.get_acceleration() == pytest.approx(1e-2)
    for wrong in (0.0, -1e-3, 1.0):  # 1 m/s: 400000 steps/s
        with pytest.raises(ValueError):
            device.set_speed(wrong)
    with pytest.raises(ValueError):
        device.set_acceleration(1.0)  # 400000 steps/s²
    device.close()


def test_jog_stop_zero_and_identity():
    device, controller = stage()
    device.jog(1)
    assert controller.calls[-1] == "right"
    device.jog(-1)
    assert controller.calls[-1] == "left"
    device.jog(0)
    assert controller.calls[-1] == "soft_stop"
    device.zero()
    assert controller.calls[-1] == "zero"
    assert device.identify() == "Standa XIMC 12345 at xi-com:\\\\.\\COM4"
    device.close()


def test_every_call_is_made_from_its_one_thread():
    device, controller = stage()
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda i: device.move_to(i * 1e-5), range(30)))
        list(pool.map(lambda _: device.get_position(), range(30)))
        list(pool.map(lambda _: device.is_moving(), range(30)))
    device.close()
    assert controller.threads == {device.thread.thread.ident}
    assert threading.get_ident() not in controller.threads


def test_close_closes_the_controller_in_its_thread_then_ends_it():
    device, controller = stage()
    device.close()
    assert controller.closed and controller.calls[-1] == "close"
    assert not device.thread.thread.is_alive()
    with pytest.raises(InstrumentConnectionError):
        device.get_position()
    device.close()  # once is enough


def test_an_unknown_microstep_mode_closes_what_it_opened():
    opened = []

    def opener(uri):
        opened.append(FakeXimc(uri, mode=12))
        return opened[-1]

    with pytest.raises(InstrumentResponseError, match="microstep mode 12"):
        StandaStage(ConnectionSpec(SERIAL, serial_port="COM4"), opener=opener)
    assert opened[0].closed


def test_without_the_library_folder_it_says_where_to_give_it():
    with pytest.raises(ConfigurationError, match="Setup"):
        StandaStage(ConnectionSpec(SERIAL, serial_port="COM4"))
    with pytest.raises(ConfigurationError, match="serial"):
        StandaStage(ConnectionSpec(SOCKET, host="h", port=1), opener=FakeXimc)


def test_the_driver_describes_its_options_and_is_registered():
    info = default_registry().get("standa.ximc")
    assert info.cls is StandaStage and info.sim.__name__ == "SimStage"
    assert [o.key for o in StandaStage.option_fields] == ["ximc", "step_size"]
    assert StandaStage.recommended_connection()["kind"] == SERIAL
    assert not StandaStage.keeps_settings


# The library: a fake SDK folder whose pyximc could not open libximc itself
STUB = textwrap.dedent(
    """
    from ctypes import *

    def ximc_shared_lib():
        raise OSError("libximc.framework/libximc: not in the current folder")

    lib = ximc_shared_lib()
    lib.enumerate_devices_restype = "set by the wrapper"

    class Result:
        Ok = 0
        Error = -1
        NotImplemented = -2
        ValueError = -3
        NoDevice = -4

    class MoveState:
        MOVE_STATE_MOVING = 0x01

    class get_position_t(Structure):
        _fields_ = [("Position", c_int), ("uPosition", c_int), ("EncPosition", c_longlong)]

    class status_t(Structure):
        _fields_ = [("MoveSts", c_uint), ("MvCmdSts", c_uint), ("Flags", c_uint)]

    class move_settings_t(Structure):
        _fields_ = [
            ("Speed", c_uint), ("uSpeed", c_uint), ("Accel", c_uint),
            ("Decel", c_uint), ("AntiplaySpeed", c_uint), ("uAntiplaySpeed", c_uint),
        ]

    class engine_settings_t(Structure):
        _fields_ = [("NomVoltage", c_uint), ("MicrostepMode", c_uint)]
    """
)


class FakeLibximc:
    """libximc's functions as pyximc calls them: a handle, structures by reference."""

    def __init__(self):
        self.result = 0
        self.calls = []
        self.antiplay = 77

    def open_device(self, uri):
        self.calls.append(("open_device", uri))
        return -1 if uri == b"xi-com:nowhere" else 3

    def get_position(self, handle, ref):
        ref._obj.Position, ref._obj.uPosition = -2, 133
        return self.result

    def get_status(self, handle, ref):
        ref._obj.MoveSts = 0x01
        return self.result

    def get_move_settings(self, handle, ref):
        value = ref._obj
        value.Speed, value.Accel, value.Decel = 1000, 500, 500
        value.AntiplaySpeed = self.antiplay
        return self.result

    def set_move_settings(self, handle, ref):
        value = ref._obj
        self.calls.append(("set", value.Speed, value.uSpeed, value.Accel, value.Decel))
        self.antiplay = value.AntiplaySpeed
        return self.result

    def get_engine_settings(self, handle, ref):
        ref._obj.MicrostepMode = 9
        return self.result

    def get_serial_number(self, handle, ref):
        ref._obj.value = 4242
        return self.result

    def command_move(self, handle, steps, usteps):
        self.calls.append(("command_move", handle, steps, usteps))
        return self.result

    def command_sstp(self, handle):
        self.calls.append(("command_sstp", handle))
        return self.result

    def close_device(self, ref):
        self.calls.append(("close_device", ref._obj.value))
        return self.result


@pytest.fixture
def sdk(tmp_path):
    root = tmp_path / "libximc-2.12.1" / "ximc"
    (root / WRAPPER).parent.mkdir(parents=True)
    (root / WRAPPER).write_text(STUB)
    return root


def test_the_sdk_folder_is_its_ximc_folder_or_the_one_holding_it(sdk):
    assert sdk_folder(str(sdk)) == sdk.resolve()
    assert sdk_folder(str(sdk.parent)) == sdk.resolve()
    with pytest.raises(ConfigurationError, match="standa.lt"):
        sdk_folder(str(sdk.parent.parent))


def test_the_native_library_of_each_system(sdk):
    dll = sdk / "win64" / "libximc.dll"
    dll.parent.mkdir()
    dll.write_bytes(b"")
    assert native_library(sdk, "Windows") == dll
    with pytest.raises(ConfigurationError, match="win32"):
        native_library(sdk, "Windows", wide=False)
    framework = sdk / "macosx" / "libximc.framework" / "Versions" / "7"
    framework.mkdir(parents=True)
    (framework / "libximc").write_bytes(b"")
    assert native_library(sdk, "Darwin") == framework / "libximc"
    assert native_library(sdk, "Linux") is None  # the deb package's


def test_pyximc_gets_the_library_given_in_place_of_its_own(sdk):
    given = FakeLibximc()
    module = wrapper_module(sdk / WRAPPER, given)
    assert module.lib is given
    assert given.enumerate_devices_restype == "set by the wrapper"
    import sys

    assert module.__name__ not in sys.modules


def test_a_pyximc_that_opens_libximc_otherwise_is_refused(sdk):
    (sdk / WRAPPER).write_text("lib = CDLL('libximc.so')\n")
    with pytest.raises(ConfigurationError, match="does not know"):
        wrapper_module(sdk / WRAPPER, FakeLibximc())


def device_on(sdk):
    lib = FakeLibximc()
    library = Library(sdk, wrapper_module(sdk / WRAPPER, lib))
    return XimcDevice(library, "xi-com:\\\\.\\COM4"), lib


def test_the_device_gives_plain_values(sdk):
    device, lib = device_on(sdk)
    assert lib.calls[0] == ("open_device", b"xi-com:\\\\.\\COM4")
    assert device.position() == (-2, 133)
    assert device.is_moving() is True
    assert device.microstep_mode() == 9
    assert device.serial_number() == 4242
    assert device.move_settings() == MoveSettings(1000, 0, 500, 500)
    device.set_move_settings(MoveSettings(800, 12, 4000, 4000))
    assert lib.calls[-1] == ("set", 800, 12, 4000, 4000)
    assert lib.antiplay == 77  # the rest as it was
    device.move(-3, 128)
    assert lib.calls[-1] == ("command_move", 3, -3, 128)
    device.close()
    assert lib.calls[-1] == ("close_device", 3)


def test_a_refused_call_is_named_with_its_result(sdk):
    device, lib = device_on(sdk)
    lib.result = -4
    with pytest.raises(InstrumentResponseError, match="command_sstp .*NoDevice"):
        device.soft_stop()
    lib.result = -9
    with pytest.raises(InstrumentResponseError, match="code -9"):
        device.position()


def test_no_controller_at_the_uri(sdk):
    lib = FakeLibximc()
    library = Library(sdk, wrapper_module(sdk / WRAPPER, lib))
    with pytest.raises(InstrumentConnectionError, match="nowhere"):
        XimcDevice(library, "xi-com:nowhere")


def test_structures_are_those_of_ctypes(sdk):
    module = wrapper_module(sdk / WRAPPER, FakeLibximc())
    assert issubclass(module.get_position_t, ctypes.Structure)
