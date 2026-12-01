"""A translation stage as a stepper moves it: in time, with its speed and
acceleration, so a dock sees it move and a measurement waits for it.

A motion is a list of phases of constant acceleration planned when a command
comes (a move, a jog, a stop) from where the stage is and how fast it goes; it
is read off the clock. A new command replans from that state, as a controller
takes a new move under way. The stage stops at the ends of its travel, as at
end switches.
"""

import math
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from thzdaq_instruments.capabilities import LinearStage
from thzdaq_instruments.sim.base import SimInstrument

Clock = Callable[[], float]


@dataclass(frozen=True)
class Phase:
    """Constant acceleration from a moment on, for a time (inf: a jog's run)."""

    start: float  # s, of the clock
    duration: float  # s
    position: float  # m, at its start
    velocity: float  # m/s, at its start
    acceleration: float  # m/s²

    @property
    def end(self) -> float:
        return self.start + self.duration

    def at(self, t: float) -> Tuple[float, float]:
        """(position, velocity) at a moment within it."""
        dt = t - self.start
        return (
            self.position + self.velocity * dt + self.acceleration * dt * dt / 2,
            self.velocity + self.acceleration * dt,
        )


def change_speed(
    t: float, position: float, velocity: float, wanted: float, acceleration: float
) -> Phase:
    """From velocity to wanted, at the acceleration."""
    dv = wanted - velocity
    return Phase(
        t, abs(dv) / acceleration, position, velocity, math.copysign(acceleration, dv)
    )


def stopping(
    t: float, position: float, velocity: float, acceleration: float
) -> List[Phase]:
    return [change_speed(t, position, velocity, 0.0, acceleration)] if velocity else []


def journey(
    t: float,
    position: float,
    velocity: float,
    target: float,
    speed: float,
    acceleration: float,
) -> List[Phase]:
    """Phases that bring the stage to a stop at target: a stop first when it
    goes the other way or too fast to stop in time, then accelerate, run at
    speed (when there is room) and decelerate."""
    phases: List[Phase] = []
    distance = target - position
    direction = math.copysign(1.0, distance) if distance else 0.0
    braking = velocity * velocity / (2 * acceleration)
    if velocity and (velocity * direction <= 0 or braking > abs(distance)):
        phases = stopping(t, position, velocity, acceleration)
        t, (position, velocity) = phases[-1].end, (
            phases[-1].at(phases[-1].end)[0],
            0.0,
        )
        distance = target - position
        direction = math.copysign(1.0, distance) if distance else 0.0
    if not distance:
        return phases
    start = abs(velocity)
    # The speed it runs at: the set one (down to it when it goes faster), or
    # the peak of a triangle when the distance is too short to reach it
    if start > speed:
        peak = speed
    else:
        peak = min(speed, math.sqrt(acceleration * abs(distance) + start * start / 2))
    up = change_speed(t, position, velocity, direction * peak, acceleration)
    end, after = up.end, up.at(up.end)[0]
    down_distance = peak * peak / (2 * acceleration)
    run = abs(target - after) - down_distance
    phases.append(up)
    if run > 0:
        cruise = Phase(end, run / peak, after, direction * peak, 0.0)
        phases.append(cruise)
        end, after = cruise.end, cruise.at(cruise.end)[0]
    phases.append(change_speed(end, after, direction * peak, 0.0, acceleration))
    return phases


class SimStage(SimInstrument, LinearStage):
    """A stepper translation stage: LinearStage, moving in time.

    travel: where its end switches are, m of its own (zero() moves where 0
    is, not them). clock: seconds, monotonic (a test passes its own).
    """

    driver_key = "sim.stage"
    device_type = "stage"

    def __init__(
        self,
        *,
        name: Optional[str] = None,
        speed: float = 2e-3,
        acceleration: float = 1e-2,
        travel: Tuple[float, float] = (-0.025, 0.025),
        clock: Clock = time.monotonic,
    ):
        super().__init__(name=name)
        self.speed = float(speed)
        self.acceleration = float(acceleration)
        self.travel = (float(travel[0]), float(travel[1]))
        self.clock = clock
        self.origin = 0.0  # where its 0 is, m of its own
        self.phases: List[Phase] = []
        self.rest = 0.0  # where it stands once the phases end, m of its own

    def identify(self) -> str:
        return "THZDAQ,SimStage,0,1.0"

    # Where it is, m of its own
    def _state(self) -> Tuple[float, float]:
        """(position, velocity) now; at an end switch the motion ends there."""
        now = self.clock()
        position, velocity = self.rest, 0.0
        for phase in self.phases:
            if now < phase.end:
                position, velocity = phase.at(max(now, phase.start))
                break
        else:
            self.phases = []
        low, high = self.travel
        if not low <= position <= high:
            self.phases = []
            self.rest = min(max(position, low), high)
            return self.rest, 0.0
        return position, velocity

    def _plan(self, phases: List[Phase], rest: float) -> None:
        self.phases = phases
        self.rest = rest

    def _now(self) -> Tuple[float, float, float]:
        position, velocity = self._state()
        return self.clock(), position, velocity

    # LinearStage
    def move_to(self, position: float) -> None:
        t, here, velocity = self._now()
        target = float(position) + self.origin
        self._plan(
            journey(t, here, velocity, target, self.speed, self.acceleration), target
        )

    def get_position(self) -> float:
        return self._state()[0] - self.origin

    def is_moving(self) -> bool:
        self._state()
        return bool(self.phases)

    def stop(self) -> None:
        t, here, velocity = self._now()
        phases = stopping(t, here, velocity, self.acceleration)
        rest = phases[-1].at(phases[-1].end)[0] if phases else here
        self._plan(phases, rest)

    def zero(self) -> None:
        self.origin = self._state()[0]

    def jog(self, direction: int) -> None:
        if not direction:
            self.stop()
            return
        t, here, velocity = self._now()
        wanted = math.copysign(self.speed, direction)
        up = change_speed(t, here, velocity, wanted, self.acceleration)
        end = up.at(up.end)[0]
        self._plan([up, Phase(up.end, math.inf, end, wanted, 0.0)], end)

    def get_speed(self) -> float:
        return self.speed

    def set_speed(self, speed: float) -> None:
        if speed <= 0:
            raise ValueError(f"{self.name}: speed must be above 0, not {speed}")
        self.speed = float(speed)

    def get_acceleration(self) -> float:
        return self.acceleration

    def set_acceleration(self, acceleration: float) -> None:
        if acceleration <= 0:
            raise ValueError(
                f"{self.name}: acceleration must be above 0, not {acceleration}"
            )
        self.acceleration = float(acceleration)
