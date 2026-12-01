import numpy as np
import pytest
from thzdaq_analysis.fts import (
    C,
    WINDOWS,
    mean_interferogram,
    mirror_step,
    nyquist,
    resolution,
    spectrum,
)

STEP = 25e-6  # m


def positions(points: int, start: float = -1e-3) -> np.ndarray:
    return start + STEP * np.arange(points)


def fringes(x: np.ndarray, frequency: float, path_factor: float = 2.0) -> np.ndarray:
    return 1.0 + 0.5 * np.cos(2 * np.pi * frequency * path_factor * x / C)


@pytest.mark.parametrize("window", WINDOWS)
def test_a_cosine_peaks_at_its_frequency(window):
    x = positions(241)
    found = spectrum(x, fringes(x, 350e9), window=window)
    bin_width = resolution(x[-1] - x[0] + STEP)
    assert found.peak() == pytest.approx(350e9, abs=bin_width)
    assert found.frequency[-1] == pytest.approx(nyquist(STEP), rel=0.01)


def test_the_amplitude_of_a_cosine():
    x = positions(400)
    # A whole number of fringes: the line falls on one bin
    frequency = 40 / (400 * STEP * 2) * C
    found = spectrum(x, fringes(x, frequency), window="none")
    assert found.amplitude.max() == pytest.approx(0.5, rel=1e-6)
    assert found.peak() == pytest.approx(frequency)


def test_the_path_factor_scales_the_frequency():
    x = positions(241)
    signal = fringes(x, 300e9, path_factor=1.0)
    assert spectrum(x, signal, path_factor=1.0).peak() == pytest.approx(
        300e9, abs=resolution(x[-1] - x[0], 1.0)
    )


def test_a_scan_backwards_gives_the_same_spectrum():
    x = positions(101)
    forward = spectrum(x, fringes(x, 350e9))
    backward = spectrum(x[::-1], fringes(x, 350e9)[::-1])
    assert np.allclose(forward.amplitude, backward.amplitude)


def test_uneven_or_too_few_positions_are_refused():
    x = positions(20)
    x[5] += STEP / 2
    with pytest.raises(ValueError, match="evenly"):
        spectrum(x, np.ones(20))
    with pytest.raises(ValueError, match="needs"):
        mirror_step([0.0, 1e-6, 2e-6])
    with pytest.raises(ValueError, match="as many"):
        spectrum(positions(10), np.ones(9))
    with pytest.raises(ValueError, match="window"):
        spectrum(positions(10), np.ones(10), window="kaiser")


def test_resolution_and_nyquist():
    assert resolution(6e-3) == pytest.approx(C / 12e-3)
    assert nyquist(STEP) == pytest.approx(C / (4 * STEP))


def test_mean_of_passes():
    assert list(mean_interferogram([[1, 2, 3], [3, 4, 5]])) == [2, 3, 4]
    with pytest.raises(ValueError):
        mean_interferogram([[1, 2], [1, 2, 3]])
