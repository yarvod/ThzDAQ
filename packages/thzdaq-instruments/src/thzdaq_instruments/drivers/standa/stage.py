"""A Standa translation stage on its XIMC controller (8SMC4/8SMC5): LinearStage.

The controller is a virtual COM port; the driver reaches it through libximc,
which is not part of the program: the profile names the folder of the libximc
SDK (option ximc, ximc.py). Every call of the library is made from one thread
of the instrument's own (Confined): the daemon calls the stage from its lane
and from a running measurement, the library takes calls from one thread only.
The device is opened in that thread and closed in it, then the thread ends.

Positions are m from the controller's zero: steps and microsteps (of its
microstep mode, read as it opens) times step_size, the travel of one full step
of the stage. A move starts and returns; the stage is read while it moves.
Speed and acceleration are written as it opens from the profile: what is set
on the controller is lost at a power cycle.
"""

import re
from dataclasses import replace
from typing import Callable, Optional, Tuple

from thzdaq_instruments.capabilities import Identifiable, LinearStage
from thzdaq_instruments.drivers.standa.ximc import MoveSettings, XimcDevice, load
from thzdaq_instruments.errors import ConfigurationError, InstrumentResponseError
from thzdaq_instruments.instrument import FOLDER, NUMBER, Instrument, Option
from thzdaq_instruments.transport.base import SERIAL, ConnectionSpec
from thzdaq_instruments.transport.confined import Confined
from thzdaq_instruments.units import METRE

STEP_SIZE = 2.5e-6  # m per full step of the bench's FTS stage
OPEN_TIMEOUT = 30.0  # s, libximc probes the port as it opens it
MICROSTEP_MODES = range(1, 10)  # full steps ... 1/256
# What the controller takes (move_settings_t)
MAX_SPEED = 100_000  # steps/s
MAX_ACCELERATION = 65_535  # steps/s²

Opener = Callable[[str], XimcDevice]


def ximc_uri(port: str) -> str:
    """The libximc URI of a port: COM4 -> xi-com:\\\\.\\COM4, /dev/ttyACM0 ->
    xi-com:/dev/ttyACM0; a URI (xi-net://, xi-tcp://, xi-emu://) as it is."""
    if port.startswith("xi-"):
        return port
    if re.fullmatch(r"COM\d+", port, re.IGNORECASE):
        return f"xi-com:\\\\.\\{port}"
    return f"xi-com:{port}"


class StandaStage(Instrument, LinearStage, Identifiable):
    driver_key = "standa.ximc"
    device_type = "stage"
    keeps_settings = False
    option_fields = (
        Option(
            "ximc", "libximc SDK", FOLDER,
            help="The folder ximc of the libximc SDK from Standa (standa.lt, "
            "Software → libximc); it is not part of the program",
        ),
        Option(
            "step_size", "Full step", NUMBER, unit=METRE, default=STEP_SIZE,
            help="The travel of one full step of the stage",
        ),
    )  # fmt: skip

    def __init__(
        self,
        connection: Optional[ConnectionSpec] = None,
        *,
        name: Optional[str] = None,
        ximc: Optional[str] = None,
        step_size: float = STEP_SIZE,
        opener: Optional[Opener] = None,
    ):
        """opener: opens the controller of a URI (a test's fake); by default
        libximc of the folder ximc."""
        super().__init__(name=name)
        connection = connection or self.connection()
        if connection.kind != SERIAL:
            raise ConfigurationError(
                f"{self.name}: a serial (COM) connection, not {connection.kind}"
            )
        if step_size <= 0:
            raise ConfigurationError(f"{self.name}: step_size must be above 0")
        if opener is None:
            opener = self._libximc(ximc)
        self.uri = ximc_uri(connection.serial_port)
        self.step_size = float(step_size)
        self.thread = Confined(f"{self.name} libximc")
        device = None
        try:
            device = self.thread.call(opener, self.uri, timeout=OPEN_TIMEOUT)
            mode = self.thread.call(device.microstep_mode)
            if mode not in MICROSTEP_MODES:
                raise InstrumentResponseError(
                    f"{self.name}: unknown microstep mode {mode}"
                )
        except BaseException:
            try:
                if device is not None:
                    self.thread.call(device.close)
            finally:
                self.thread.close()
            raise
        self.device: XimcDevice = device
        self.microsteps = 2 ** (mode - 1)  # per full step
        self._open = True

    def _libximc(self, folder: Optional[str]) -> Opener:
        if not folder:
            raise ConfigurationError(
                f"{self.name}: where is libximc? Give the folder of the libximc "
                "SDK in Setup (Edit instrument → libximc SDK) or as ximc in the "
                "instrument's options in the profile"
            )

        def opener(uri: str) -> XimcDevice:
            return XimcDevice(load(str(folder)), uri)

        return opener

    @staticmethod
    def connection(serial_port: str = "COM4") -> ConnectionSpec:
        return ConnectionSpec(SERIAL, serial_port=serial_port, baudrate=115200)

    def _call(self, fn: Callable, *args):
        return self.thread.call(fn, *args)

    # Units
    def _to_steps(self, value: float) -> Tuple[int, int]:
        """(steps, microsteps) of a travel, m (or m/s); microsteps 0..n-1."""
        return divmod(round(value / self.step_size * self.microsteps), self.microsteps)

    def _from_steps(self, steps: int, usteps: int) -> float:
        return (steps + usteps / self.microsteps) * self.step_size

    def identify(self) -> str:
        return f"Standa XIMC {self._call(self.device.serial_number)} at {self.uri}"

    # LinearStage
    def move_to(self, position: float) -> None:
        self._call(self.device.move, *self._to_steps(position))

    def get_position(self) -> float:
        return self._from_steps(*self._call(self.device.position))

    def is_moving(self) -> bool:
        return self._call(self.device.is_moving)

    def stop(self) -> None:
        self._call(self.device.soft_stop)

    def zero(self) -> None:
        self._call(self.device.zero)

    def jog(self, direction: int) -> None:
        if direction > 0:
            self._call(self.device.right)
        elif direction < 0:
            self._call(self.device.left)
        else:
            self.stop()

    def get_speed(self) -> float:
        settings = self._call(self.device.move_settings)
        return self._from_steps(settings.speed, settings.uspeed)

    def set_speed(self, speed: float) -> None:
        steps, usteps = self._to_steps(speed)
        if not 0 < steps * self.microsteps + usteps <= MAX_SPEED * self.microsteps:
            raise ValueError(
                f"{self.name}: speed {speed} m/s, the controller takes above 0 "
                f"up to {MAX_SPEED * self.step_size:g} m/s"
            )
        self._change(lambda s: replace(s, speed=steps, uspeed=usteps))

    def get_acceleration(self) -> float:
        return self._call(self.device.move_settings).accel * self.step_size

    def set_acceleration(self, acceleration: float) -> None:
        steps = round(acceleration / self.step_size)
        if not 1 <= steps <= MAX_ACCELERATION:
            raise ValueError(
                f"{self.name}: acceleration {acceleration} m/s², the controller "
                f"takes {self.step_size:g} to {MAX_ACCELERATION * self.step_size:g} m/s²"
            )
        self._change(lambda s: replace(s, accel=steps, decel=steps))

    def _change(self, change: Callable[[MoveSettings], MoveSettings]) -> None:
        """Move settings read, changed and written in one call of the thread."""
        self._call(
            lambda: self.device.set_move_settings(change(self.device.move_settings()))
        )

    def close(self) -> None:
        if not self._open:
            return
        self._open = False
        try:
            self._call(self.device.close)
        finally:
            self.thread.close()
