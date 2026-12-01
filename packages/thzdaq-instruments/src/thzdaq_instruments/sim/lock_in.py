"""A lock-in amplifier behind the detector of a Fourier transform spectrometer.

On a simulated bench with a simulated stage it sees the interferogram of a
source as the stage moves the mirror (stage_position, given by the station):
a band of frequencies around source_frequency, the beam going to the mirror
and back (the path difference is twice the mirror's travel). Without a stage
it reads a steady signal.
"""

import math
import random
from typing import Callable, Optional

from thzdaq_instruments.capabilities import LockInAmplifier
from thzdaq_instruments.lock_in import (
    LOCK_IN_QUANTITIES,
    SENSITIVITIES,
    TIME_CONSTANTS,
    sensitivity_index,
    time_constant_index,
)
from thzdaq_instruments.readings import LockInReading
from thzdaq_instruments.sim.base import SimInstrument
from thzdaq_instruments.sim.lively import Wobble, still

C = 299_792_458.0  # m/s
PATH_FACTOR = 2.0  # path difference per mirror travel: to the mirror and back
DEPTH = 0.5  # the interferogram at zero path difference, of the steady level
QUADRATURE = 0.02  # Y of X: the phase is set close to the signal's


def interferogram(path_difference: float, frequency: float, width: float) -> float:
    """A Gaussian band (frequency, width: its σ, Hz) at a path difference, m:
    1 at zero."""
    phase = 2 * math.pi * frequency * path_difference / C
    envelope = math.exp(-2 * (math.pi * width * path_difference / C) ** 2)
    return math.cos(phase) * envelope


class SimLockIn(SimInstrument, LockInAmplifier):
    """An SR830 as the FTS bench has it: LockInAmplifier, its time constant,
    full scale and reference frequency."""

    driver_key = "sim.lock_in"
    device_type = "lock_in"
    quantities = LOCK_IN_QUANTITIES

    def __init__(
        self,
        *,
        name: Optional[str] = None,
        level: float = 1e-3,  # V, the steady signal
        source_frequency: float = 350e9,  # Hz
        source_width: float = 40e9,  # Hz
        noise: float = 0.0,  # V, standard deviation
        seed: Optional[int] = None,
    ):
        super().__init__(name=name)
        self.level = level
        self.source_frequency = source_frequency
        self.source_width = source_width
        self.noise = noise
        self.time_constant = TIME_CONSTANTS[time_constant_index(0.1)]
        self.sensitivity = SENSITIVITIES[sensitivity_index(5 * level)]
        self.reference_frequency = 23.0  # Hz, the chopper of the bench
        self._random = random.Random(seed)
        self.wobble = still
        # Where the mirror of the bench is, m: the station gives the simulated stage's
        self.stage_position: Optional[Callable[[], Optional[float]]] = None

    def liven(self) -> None:
        self.wobble = Wobble(drift=0.02 * self.level, noise=0.005 * self.level)

    def identify(self) -> str:
        return "THZDAQ,SimLockIn,0,1.0"

    def set_time_constant(self, seconds: float) -> float:
        self.time_constant = TIME_CONSTANTS[time_constant_index(seconds)]
        return self.time_constant

    def get_time_constant(self) -> float:
        return self.time_constant

    def set_sensitivity(self, volts: float) -> float:
        self.sensitivity = SENSITIVITIES[sensitivity_index(volts)]
        return self.sensitivity

    def get_sensitivity(self) -> float:
        return self.sensitivity

    def get_reference_frequency(self) -> float:
        return self.reference_frequency

    def signal(self) -> float:
        """V, X as the detector sees the source now."""
        position = self.stage_position() if self.stage_position is not None else None
        fringe = 0.0
        if position is not None:
            fringe = interferogram(
                PATH_FACTOR * position, self.source_frequency, self.source_width
            )
        return self.level * (1 + DEPTH * fringe)

    def read_lock_in(self) -> LockInReading:
        x = self.signal() + self.wobble()
        if self.noise:
            x += self._random.gauss(0.0, self.noise)
        return LockInReading(x, QUADRATURE * x)
