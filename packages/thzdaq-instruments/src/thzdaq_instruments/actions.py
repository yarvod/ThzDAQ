"""Actions: what a device does on request, beyond setting a quantity.

Like quantities, actions come from capabilities (a load switch turns to the
hot or the cold load, an analyzer reads a trace: ``capability_actions``) and
drivers add their own (the chopper's continuous rotation) with the ``actions``
class attribute (thzdaq_instruments.parts). An
action takes arguments with units and may return a result (a trace). One that
can harm the bench carries a warning, shown before it runs.

A rotator's angle is a settable quantity; one that counts its angle (no
readback) also sets its zero where it stands.
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from thzdaq_instruments.quantities import Kind, parse_as


@dataclass(frozen=True)
class Argument:
    key: str
    title: str
    unit: str = ""  # SI symbol, as quantities
    kind: Kind = "float"
    default: Any = None  # None: the argument is required
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    choices: Tuple[Any, ...] = ()

    def parse(self, value: Any) -> Any:
        return parse_as(self, value)


@dataclass(frozen=True)
class Action:
    key: str
    title: str
    call: Callable[..., Any]  # call(target, **arguments)
    arguments: Tuple[Argument, ...] = ()
    danger: str = ""  # what may go wrong, shown before it runs; empty when safe
    # A read changes nothing on the device: a measurement sweeping it is not disturbed
    changes: bool = True
    help: str = ""

    def bind(self, given: Mapping[str, Any]) -> Dict[str, Any]:
        """The arguments as given (a text may carry its unit), parsed, with the
        defaults filled in; ValueError names what is wrong."""
        known = {argument.key for argument in self.arguments}
        unknown = sorted(set(given) - known)
        if unknown:
            raise ValueError(f"{self.key}: unknown arguments {unknown}")
        values = {}
        for argument in self.arguments:
            if argument.key in given:
                values[argument.key] = argument.parse(given[argument.key])
            elif argument.default is not None:
                values[argument.key] = argument.default
            else:
                raise ValueError(f"{self.key}: {argument.key} is required")
        return values

    def run(self, target: Any, arguments: Mapping[str, Any]) -> Any:
        return self.call(target, **self.bind(arguments))


def _configure_spectrum(target, center: float, span: float) -> None:
    target.set_center_frequency(center)
    target.set_span(span)


def _configure_network(
    target, start: float, stop: float, points: int, parameter: str
) -> None:
    target.set_frequency_range(start, stop)
    target.set_points(points)
    target.select_parameter(parameter)


TO_HOT = Action("to_hot", "Hot", lambda t: t.to_hot(), help="Turn to the hot load")
TO_COLD = Action("to_cold", "Cold", lambda t: t.to_cold(), help="Turn to the cold load")

TURN_ON = Action(
    "turn_on", "Turn on", lambda t: t.turn_on(),
    danger="Starts the compressor: the cold head runs",
)  # fmt: skip
TURN_OFF = Action(
    "turn_off", "Turn off", lambda t: t.turn_off(),
    danger="Stops the compressor: the cryostat warms up",
)  # fmt: skip

READ_TRACE = Action("read_trace", "Read trace", lambda t: t.read_trace(), changes=False)

CONFIGURE_SPECTRUM = Action(
    "configure", "Apply", _configure_spectrum,
    arguments=(
        Argument("center", "Center", "Hz", minimum=0),
        Argument("span", "Span", "Hz", minimum=0),
    ),
    help="Center frequency and span of the sweep",
)  # fmt: skip

CONFIGURE_NETWORK = Action(
    "configure", "Apply", _configure_network,
    arguments=(
        Argument("start", "Start", "Hz", minimum=0),
        Argument("stop", "Stop", "Hz", minimum=0),
        Argument("points", "Points", kind="int", minimum=2, maximum=100001),
        Argument("parameter", "S-parameter", kind="text", default="S11"),
    ),
    help="Frequency range, points and the S-parameter of the sweep",
)  # fmt: skip

# Chopper (driver and simulator): continuous rotation, the load stays undefined
START_ROTATION = Action(
    "start_rotation", "Continuous rotation",
    lambda t, frequency: t.start_rotation(frequency),
    arguments=(
        Argument("frequency", "Frequency", "Hz", default=10.0, minimum=0.1, maximum=20.0),
    ),
)  # fmt: skip
STOP_ROTATION = Action("stop", "Stop", lambda t: t.stop(), help="Stop the rotation")
CHOPPER_ACTIONS = (START_ROTATION, STOP_ROTATION)

# A power sensor's zero (Keysight U2000): inside the sensor, or of what the
# input sees, which must then carry no signal
ZERO_SENSOR = Action(
    "zero", "Zero", lambda t: t.zero(),
    help="Internal zeroing: the signal at the input may stay on",
)  # fmt: skip
ZERO_EXTERNAL = Action(
    "zero_external", "Zero (external)", lambda t: t.zero_external(),
    danger="Turn the RF off at the sensor input first: what reaches it is taken as zero",
    help="More accurate than the internal zero below −30 dBm",
)  # fmt: skip
POWER_SENSOR_ACTIONS = (ZERO_SENSOR, ZERO_EXTERNAL)

# A rotator that counts its angle (thzdaq_instruments.angle): a program zero
ZERO_ANGLE = Action(
    "zero", "Set zero", lambda t: t.zero(),
    help="Where it stands becomes 0°; nothing moves",
)  # fmt: skip

# A translation stage (LinearStage): stop, zero, and a move on until stopped
STOP_MOTION = Action(
    "stop", "Stop", lambda t: t.stop(), help="Decelerate and stop where it is"
)  # fmt: skip
ZERO_POSITION = Action(
    "zero", "Set zero", lambda t: t.zero(),
    help="Where it stands becomes 0; nothing moves",
)  # fmt: skip
JOG = Action(
    "jog", "Jog", lambda t, direction: t.jog(direction),
    arguments=(
        Argument("direction", "Direction", kind="int", minimum=-1, maximum=1),
    ),
    danger="Moves on until Stop: without one the stage runs to its end switch",
    help="Move on until Stop: +1 forward, -1 back, 0 stops",
)  # fmt: skip
STAGE_ACTIONS = (STOP_MOTION, ZERO_POSITION, JOG)
