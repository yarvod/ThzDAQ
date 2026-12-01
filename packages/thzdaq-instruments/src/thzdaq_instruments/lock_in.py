"""What a lock-in amplifier (SR830) is, for its driver and its simulator: the
time constants and full scales it supports, set as the nearest one, and the
quantities its dock shows beside X, Y, R and θ (LockInAmplifier).
"""

from thzdaq_instruments.errors import ConfigurationError
from thzdaq_instruments.quantities import Quantity

# OFLT index -> time constant, s
TIME_CONSTANTS = tuple(
    base * 10**exponent for exponent in range(-5, 5) for base in (1, 3)
)
# SENS index -> full scale, V
SENSITIVITIES = tuple(
    base * 10**exponent for exponent in range(-9, 1) for base in (2, 5, 10)
)[:27]


def time_constant_index(seconds: float) -> int:
    """The supported time constant nearest to seconds, by its index."""
    return min(
        range(len(TIME_CONSTANTS)), key=lambda i: abs(TIME_CONSTANTS[i] - seconds)
    )


def sensitivity_index(volts: float) -> int:
    """The smallest full scale that holds volts, by its index."""
    for index, value in enumerate(SENSITIVITIES):
        if value >= volts:
            return index
    raise ConfigurationError(f"Sensitivity above {SENSITIVITIES[-1]} V")


LOCK_IN_QUANTITIES = (
    Quantity(
        "time_constant", "Time constant", "s",
        get=lambda t: t.get_time_constant(),
        set=lambda t, v: t.set_time_constant(float(v)), minimum=0,
    ),
    Quantity(
        "sensitivity", "Sensitivity", "V",
        get=lambda t: t.get_sensitivity(),
        set=lambda t, v: t.set_sensitivity(float(v)), minimum=0,
    ),
    Quantity(
        "reference_frequency", "Reference frequency", "Hz",
        get=lambda t: t.get_reference_frequency(),
    ),
)  # fmt: skip
