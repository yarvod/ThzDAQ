from typing import Literal, Tuple

from thzdaq_instruments.capabilities import LockInAmplifier
from thzdaq_instruments.errors import InstrumentResponseError
from thzdaq_instruments.instrument import ScpiInstrument
from thzdaq_instruments.lock_in import (
    LOCK_IN_QUANTITIES,
    SENSITIVITIES,
    TIME_CONSTANTS,
    sensitivity_index,
    time_constant_index,
)
from thzdaq_instruments.readings import LockInReading
from thzdaq_instruments.transport.base import PROLOGIX, PROLOGIX_HOST, ConnectionSpec

Output = Literal["X", "Y", "R", "THETA"]
OUTPUTS = {"X": 1, "Y": 2, "R": 3, "THETA": 4}


class StanfordSR830(ScpiInstrument, LockInAmplifier):
    """SRS SR830 lock-in amplifier, usually GPIB behind Prologix."""

    driver_key = "srs.sr830"
    device_type = "lock_in"
    quantities = LOCK_IN_QUANTITIES

    @staticmethod
    def connection(host: str = PROLOGIX_HOST, gpib: int = 8) -> ConnectionSpec:
        return ConnectionSpec(PROLOGIX, host=host, gpib=gpib)

    def test(self) -> bool:
        return "SR830" in self.identify()

    def read(self, output: Output = "R") -> float:
        """V for X, Y, R; degrees for THETA."""
        return self.query_float(f"OUTP? {OUTPUTS[output]}")

    def read_xy(self) -> Tuple[float, float]:
        """X and Y sampled at the same instant."""
        response = self.query("SNAP? 1,2")
        try:
            x, y = (float(v) for v in response.split(","))
        except ValueError as e:
            raise InstrumentResponseError(f"SNAP? answered {response!r}") from e
        return x, y

    def read_lock_in(self) -> LockInReading:
        return LockInReading(*self.read_xy())

    def set_reference_frequency(self, frequency: float) -> None:
        self.write(f"FREQ {frequency}")

    def get_reference_frequency(self) -> float:
        return self.query_float("FREQ?")

    def set_phase(self, degrees: float) -> None:
        self.write(f"PHAS {degrees}")

    def get_phase(self) -> float:
        return self.query_float("PHAS?")

    def set_amplitude(self, volts: float) -> None:
        """Sine output amplitude, V rms"""
        self.write(f"SLVL {volts}")

    def get_amplitude(self) -> float:
        return self.query_float("SLVL?")

    def set_time_constant(self, seconds: float) -> float:
        """Nearest supported time constant; returns it."""
        index = time_constant_index(seconds)
        self.write(f"OFLT {index}")
        return TIME_CONSTANTS[index]

    def get_time_constant(self) -> float:
        return TIME_CONSTANTS[self.query_int("OFLT?")]

    def set_sensitivity(self, volts: float) -> float:
        """Smallest full scale range that fits `volts`; returns it."""
        index = sensitivity_index(volts)
        self.write(f"SENS {index}")
        return SENSITIVITIES[index]

    def get_sensitivity(self) -> float:
        return SENSITIVITIES[self.query_int("SENS?")]

    def auto_gain(self) -> None:
        self.write("AGAN")

    def auto_phase(self) -> None:
        self.write("APHS")
