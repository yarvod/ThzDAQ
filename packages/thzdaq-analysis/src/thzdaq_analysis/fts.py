"""Fourier transform spectroscopy: the spectrum of an interferogram measured at
evenly spaced mirror positions.

The path difference changes by path_factor times the mirror's travel (2 when
the beam goes to the mirror and back: a Michelson, a Martin–Puplett with a
roof mirror), so a step of the mirror samples the path difference at
path_factor × step, and frequency = c / wavelength.
"""

from dataclasses import dataclass
from typing import Sequence

import numpy as np

C = 299_792_458.0  # m/s

# Apodization: how the interferogram is weighted towards its ends before the
# transform (no weighting: the sharpest lines, with side lobes)
NONE = "none"
WINDOWS = ("hann", "hamming", "blackman", NONE)
_WINDOW_FUNCTIONS = {"hann": np.hanning, "hamming": np.hamming, "blackman": np.blackman}

MIN_POINTS = 4  # fewer give no spectrum worth the name
STEP_TOLERANCE = 0.05  # how far a step may differ from the mean one, of it


@dataclass(frozen=True)
class Spectrum:
    """Amplitude (the interferogram's units) at each frequency (Hz), from 0 to
    the Nyquist frequency."""

    frequency: np.ndarray
    amplitude: np.ndarray

    def peak(self) -> float:
        """Hz, the frequency of the strongest component above zero."""
        if self.frequency.size < 2:
            raise ValueError("no frequency above zero")
        return float(self.frequency[1 + int(np.argmax(self.amplitude[1:]))])


def mirror_step(position: Sequence[float]) -> float:
    """m, the step of evenly spaced mirror positions (negative when they go
    back); ValueError when they are too few or not evenly spaced."""
    values = np.asarray(position, dtype=float)
    if values.size < MIN_POINTS:
        raise ValueError(f"{values.size} points: a spectrum needs {MIN_POINTS} or more")
    steps = np.diff(values)
    step = float(steps.mean())
    if step == 0 or np.any(np.abs(steps - step) > STEP_TOLERANCE * abs(step)):
        raise ValueError("the mirror positions are not evenly spaced")
    return step


def spectrum(
    position: Sequence[float],
    signal: Sequence[float],
    path_factor: float = 2.0,
    window: str = "hann",
) -> Spectrum:
    """The spectrum of an interferogram: signal at mirror positions (m, evenly
    spaced). The mean is taken away and the window applied; a cosine of the
    path difference comes out as its amplitude."""
    if window not in WINDOWS:
        raise ValueError(f"no window {window!r}: one of {WINDOWS}")
    values = np.asarray(signal, dtype=float)
    if values.size != len(position):
        raise ValueError("as many signal values as positions are needed")
    step = abs(mirror_step(position))
    weights = (
        np.ones(values.size)
        if window == NONE
        else _WINDOW_FUNCTIONS[window](values.size)
    )
    transform = np.fft.rfft((values - values.mean()) * weights)
    amplitude = 2 * np.abs(transform) / weights.sum()
    frequency = np.fft.rfftfreq(values.size, d=step * path_factor) * C
    return Spectrum(frequency, amplitude)


def resolution(span: float, path_factor: float = 2.0) -> float:
    """Hz, the finest detail of a spectrum from a mirror travel of span, m."""
    return C / (path_factor * abs(span))


def nyquist(step: float, path_factor: float = 2.0) -> float:
    """Hz, the highest frequency a mirror step (m) samples without aliasing."""
    return C / (2 * path_factor * abs(step))


def mean_interferogram(passes: Sequence[Sequence[float]]) -> np.ndarray:
    """The interferograms of several passes over the same positions, averaged
    point by point."""
    sizes = {len(signal) for signal in passes}
    if not passes or len(sizes) != 1:
        raise ValueError("passes of the same number of points are needed")
    return np.mean(np.asarray(passes, dtype=float), axis=0)
