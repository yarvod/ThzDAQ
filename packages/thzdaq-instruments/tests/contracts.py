"""Behaviour every implementation of a capability must have (LSP).

Factories create a fresh instrument or channel. Real drivers join these lists
with a FakeLink-backed transport, so drivers and simulators pass the same checks.
"""

import json
import math

import pytest

from emulators import (
    AgilentEmulator,
    F70Emulator,
    FakeJsonClient,
    FakeXimc,
    GaugeEmulator,
    FsekEmulator,
    HmpEmulator,
    KeithleyEmulator,
    LakeShoreEmulator,
    MotorRegisters,
    NrxEmulator,
    RigolEmulator,
    SisEmulator,
    Sr830Emulator,
    U2000Emulator,
    ZvaEmulator,
)
from thzdaq_instruments.capabilities import (
    COLD,
    HOT,
    Compressor,
    CurrentSource,
    FrequencySource,
    Identifiable,
    LinearStage,
    LoadSwitch,
    LockInAmplifier,
    NetworkAnalyzer,
    OutputProtection,
    PowerDetector,
    PowerLevel,
    PreciseVoltageSource,
    RawCommands,
    Rotator,
    SpectrumAnalyzer,
    Switchable,
    Thermometer,
    TunableFilter,
    VacuumGauge,
    VoltageCurrentMeter,
    VoltageSource,
    VoltageSweep,
)
from thzdaq_instruments.drivers import (
    AgilentE8247C,
    ArduinoGrid,
    GenericScpi,
    Keithley2200,
    KeysightU2002H,
    LakeShore336,
    ModbusChopper,
    NiYigFilter,
    RigolDP832A,
    RohdeSchwarzFSEK30,
    RohdeSchwarzHMP2030,
    RohdeSchwarzNRX,
    RohdeSchwarzZVA67,
    ScontelSisBlock,
    StanfordSR830,
    StandaStage,
    SumitomoF70,
    SumitomoF70Rest,
)
from thzdaq_instruments.readings import (
    ChannelReading,
    ComplexTrace,
    LockInReading,
    Trace,
)
from thzdaq_instruments.state import KeptState
from thzdaq_instruments.transport.base import SERIAL, ConnectionSpec
from thzdaq_instruments.sim import (
    SimChopper,
    SimCompressor,
    SimGenericScpi,
    SimLockIn,
    SimNetworkAnalyzer,
    SimPowerMeter,
    SimPowerSupply,
    SimRotator,
    SimSignalGenerator,
    SimSisBlock,
    SimSpectrumAnalyzer,
    SimStage,
    SimTemperatureController,
    SimU2000,
    SimVacuumGauge,
    SimYigFilter,
)


def driver(cls, emulator):
    transport, _ = emulator.transport()
    return cls(transport)


def rigol():
    return driver(RigolDP832A, RigolEmulator())


def hmp():
    return driver(RohdeSchwarzHMP2030, HmpEmulator())


def keithley():
    return driver(Keithley2200, KeithleyEmulator())


def agilent():
    return driver(AgilentE8247C, AgilentEmulator())


def nrx():
    return driver(RohdeSchwarzNRX, NrxEmulator())


def u2002h():
    return driver(KeysightU2002H, U2000Emulator())


def sis():
    return driver(ScontelSisBlock, SisEmulator())


def zva():
    return driver(RohdeSchwarzZVA67, ZvaEmulator())


def fsek():
    return driver(RohdeSchwarzFSEK30, FsekEmulator())


def lakeshore():
    return driver(LakeShore336, LakeShoreEmulator())


def sr830():
    return driver(StanfordSR830, Sr830Emulator())


def ticking(step: float = 0.05):
    """A clock that goes on by step at every reading: a simulator moves as
    it is asked."""
    now = [0.0]

    def clock() -> float:
        now[0] += step
        return now[0]

    return clock


def sim_stage():
    return SimStage(clock=ticking())


def standa():
    return StandaStage(
        ConnectionSpec(SERIAL, serial_port="COM4"), opener=lambda uri: FakeXimc(uri)
    )


def f70():
    return driver(SumitomoF70, F70Emulator())


def generic():
    return driver(GenericScpi, GaugeEmulator())


class FakeF70Service(FakeJsonClient):
    def get(self, path):
        if "temperatures" in path:
            return {"temperatures": [22.0, 21.5, 20.0]}
        return {"pressures": [230.0]}


def f70_rest():
    return SumitomoF70Rest(client=FakeF70Service())


def grid():
    return ArduinoGrid(client=FakeJsonClient())


def yig():
    return NiYigFilter(client=FakeJsonClient())


def chopper():
    return ModbusChopper(
        registers=MotorRegisters(), move_wait=0, align_wait=0, step_wait=0
    )


SUPPLY_CHANNELS = {
    "sim supply channel": lambda: SimPowerSupply().channel(1),
    "rigol channel": lambda: rigol().channel(2),
    "hmp channel": lambda: hmp().channel(3),
    "keithley channel": lambda: keithley().channel(1),
}


def check_identifiable(device):
    identity = device.identify()
    assert isinstance(identity, str) and identity


def check_raw_commands(device, query="*IDN?", write="*CLS"):
    answer = device.send_raw(query, True)
    assert isinstance(answer, str) and answer
    assert device.send_raw(write, False) is None


def check_switchable(device):
    device.set_output(True)
    assert device.get_output() is True
    device.set_output(False)
    assert device.get_output() is False


def check_voltage_source(device, voltage=1.5):
    device.set_voltage(voltage)
    assert math.isclose(device.get_voltage(), voltage, rel_tol=1e-6)


def check_precise_voltage_source(device, voltage=1.5e-3):
    device.set_voltage(voltage)  # reached already: no correction, no settling
    measured = device.set_voltage_precise(voltage, max_iterations=3)
    assert math.isclose(measured, voltage, rel_tol=1e-3)
    assert math.isclose(device.get_voltage(), voltage, rel_tol=1e-6)


def check_voltage_sweep(device):
    readings = list(device.sweep_voltage(0.0, 2e-3, 0.5e-3, 0.001))
    voltages = [reading.voltage for reading in readings]
    assert voltages == pytest.approx([0.0, 0.5e-3, 1e-3, 1.5e-3, 2e-3], abs=1e-6)
    assert math.isclose(device.get_voltage(), 2e-3, rel_tol=1e-6)  # left at stop
    stopped = device.sweep_voltage(0.0, 2e-3, 0.5e-3, 0.001)
    next(stopped)
    stopped.close()  # stopped early: the link takes commands again
    device.set_voltage(1e-3)
    assert math.isclose(device.get_voltage(), 1e-3, rel_tol=1e-6)


def check_current_source(device):
    device.set_current(0.5)
    assert math.isclose(device.get_current(), 0.5, rel_tol=1e-6)


def check_output_protection(device):
    device.set_protection(12.0, 0.5)
    device.set_protection(None, None)  # leaves both as they are
    device.set_voltage(5.0)  # below the protection: the output stays as it is
    assert device.get_voltage() == 5.0


def check_voltage_current_meter(device):
    reading = device.measure()
    assert isinstance(reading, ChannelReading)
    assert isinstance(reading.voltage, float) and isinstance(reading.current, float)


def check_frequency_source(device):
    device.set_frequency(5e9)
    assert math.isclose(device.get_frequency(), 5e9, rel_tol=1e-9)


def check_power_level(device):
    device.set_power(-10.0)
    assert math.isclose(device.get_power(), -10.0, abs_tol=1e-9)


def check_power_detector(device):
    assert isinstance(device.read_power(), float)


def check_tunable_filter(device):
    actual = device.tune(6e9)
    assert isinstance(actual, float)
    assert abs(actual - 6e9) < 5e6
    assert device.get_frequency() == actual


def check_load_switch(device):
    device.to_hot()
    device.to_cold()
    device.to(HOT)
    device.to(COLD)
    with pytest.raises(ValueError, match="between"):
        device.to("between")


def check_thermometer(device):
    temperature = device.read_temperature()
    assert isinstance(temperature, float) and temperature > 0


def check_spectrum_analyzer(device):
    device.set_center_frequency(5e9)
    device.set_span(1e6)
    device.set_resolution_bandwidth(1e3)
    device.set_video_bandwidth(1e3)
    device.set_continuous_sweep(False)
    device.trigger()
    frequency, power = device.read_peak()
    assert isinstance(frequency, float) and isinstance(power, float)
    trace = device.read_trace()
    assert isinstance(trace, Trace) and len(trace.values) > 0


def check_network_analyzer(device):
    device.set_frequency_range(2e9, 12e9)
    device.set_points(11)
    device.select_parameter("S21")
    device.set_averaging(4)
    trace = device.read_trace()
    assert isinstance(trace, ComplexTrace) and len(trace.values) == 11
    assert trace.parameter == "S21"
    assert trace.frequency[0] == 2e9 and trace.frequency[-1] == 12e9


def check_vacuum_gauge(device):
    pressure = device.read_pressure()
    assert isinstance(pressure, float) and pressure > 0


def check_rotator(device):
    assert device.rotate_to(30.0) == 30.0
    assert device.get_angle() == 30.0


def settled(device, reads: int = 10000) -> None:
    """Asked until it says it has stopped."""
    for _ in range(reads):
        if not device.is_moving():
            return
    raise AssertionError(f"{device!r} is still moving")


def check_linear_stage(device, travel=1e-3):
    device.set_speed(2e-3)
    assert device.get_speed() == pytest.approx(2e-3)
    device.set_acceleration(1e-2)
    assert device.get_acceleration() == pytest.approx(1e-2)
    start = device.get_position()
    device.move_to(start + travel)  # starts and returns
    assert device.is_moving()
    settled(device)
    assert device.get_position() == pytest.approx(start + travel, abs=1e-9)
    device.zero()
    assert device.get_position() == pytest.approx(0.0, abs=1e-9)
    device.jog(-1)
    assert device.is_moving()
    device.stop()
    settled(device)
    device.jog(1)
    device.jog(0)
    settled(device)
    with pytest.raises(ValueError):
        device.set_speed(0.0)


def check_lock_in_amplifier(device):
    reading = device.read_lock_in()
    assert isinstance(reading, LockInReading)
    assert all(isinstance(v, float) for v in (reading.x, reading.y))
    assert reading.r == pytest.approx(math.hypot(reading.x, reading.y))


def check_kept_state(device):
    """Every change is told, as JSON; what was told comes back as it was."""
    told = []
    device.watch_state(told.append)
    device.rotate_to(15.0)
    assert told and told[-1] == device.kept_state()
    assert json.loads(json.dumps(told[-1])) == told[-1]
    kept = device.kept_state()
    device.rotate_to(40.0)
    device.restore_state(kept)
    assert device.kept_state() == kept


def check_compressor(device):
    device.turn_on()
    temperatures = device.read_temperatures()
    pressures = device.read_pressures()
    assert temperatures and all(isinstance(t, float) and t > 200 for t in temperatures)
    assert pressures and all(isinstance(p, float) for p in pressures)
    device.turn_off()


CONTRACTS = {
    Identifiable: (
        check_identifiable,
        {
            "sim power supply": SimPowerSupply,
            "sim signal generator": SimSignalGenerator,
            "sim power meter": SimPowerMeter,
            "sim sis block": SimSisBlock,
            "sim yig filter": SimYigFilter,
            "sim chopper": SimChopper,
            "rigol": rigol,
            "hmp": hmp,
            "keithley": keithley,
            "agilent": agilent,
            "nrx": nrx,
            "u2002h": u2002h,
            "sis": sis,
            "yig": yig,
            "chopper": chopper,
            "zva": zva,
            "fsek": fsek,
            "lakeshore": lakeshore,
            "sr830": sr830,
            "f70": f70,
            "f70 rest": f70_rest,
            "grid": grid,
            "generic": generic,
            "sim generic": SimGenericScpi,
            "sim stage": SimStage,
            "standa": standa,
            "sim lock-in": SimLockIn,
        },
    ),
    RawCommands: (
        check_raw_commands,
        {
            "sim power supply": SimPowerSupply,
            "sim signal generator": SimSignalGenerator,
            "sim power meter": SimPowerMeter,
            "sim sis block": SimSisBlock,
            "sim yig filter": SimYigFilter,
            "sim chopper": SimChopper,
            "sim temperature": SimTemperatureController,
            "sim spectrum analyzer": SimSpectrumAnalyzer,
            "sim network analyzer": SimNetworkAnalyzer,
            "sim vacuum gauge": SimVacuumGauge,
            "sim compressor": SimCompressor,
            "sim rotator": SimRotator,
            "sim stage": SimStage,
            "sim lock-in": SimLockIn,
            "rigol": rigol,
            "agilent": agilent,
            "u2002h": u2002h,
            "lakeshore": lakeshore,
            "sr830": sr830,
            "zva": zva,
            "generic": generic,
            "sim generic": SimGenericScpi,
        },
    ),
    Switchable: (
        check_switchable,
        {
            **SUPPLY_CHANNELS,
            "sim signal generator": SimSignalGenerator,
            "agilent": agilent,
        },
    ),
    VoltageSource: (
        check_voltage_source,
        {
            **SUPPLY_CHANNELS,
            "sim sis bias": (
                lambda: SimSisBlock().channel("DEV4"),
                {"voltage": 1.5e-3},
            ),
            "sis bias": (lambda: sis().channel("DEV4"), {"voltage": 1.5e-3}),
        },
    ),
    PreciseVoltageSource: (
        check_precise_voltage_source,
        {
            "sim sis bias": lambda: SimSisBlock().channel("DEV4"),
            "sis bias": lambda: sis().channel("DEV4"),
        },
    ),
    VoltageSweep: (
        check_voltage_sweep,
        {
            "sim sis bias": lambda: SimSisBlock().channel("DEV4"),
            "sis bias": lambda: sis().channel("DEV4"),
        },
    ),
    CurrentSource: (
        check_current_source,
        {
            **SUPPLY_CHANNELS,
            "sim sis ctrl": lambda: SimSisBlock().ctrl("DEV3"),
            "sis ctrl": lambda: sis().ctrl("DEV3"),
        },
    ),
    OutputProtection: (
        check_output_protection,
        {
            "sim supply channel": lambda: SimPowerSupply().channel(1),
            "rigol channel": lambda: rigol().channel(2),
        },
    ),
    VoltageCurrentMeter: (
        check_voltage_current_meter,
        {
            **SUPPLY_CHANNELS,
            "sim sis bias": lambda: SimSisBlock().channel("DEV2"),
            "sis bias": lambda: sis().channel("DEV2"),
        },
    ),
    FrequencySource: (
        check_frequency_source,
        {"sim signal generator": SimSignalGenerator, "agilent": agilent},
    ),
    PowerLevel: (
        check_power_level,
        {
            "sim signal generator": SimSignalGenerator,
            "agilent": agilent,
            "sim network analyzer": SimNetworkAnalyzer,
            "zva": zva,
        },
    ),
    PowerDetector: (
        check_power_detector,
        {
            "sim power meter": SimPowerMeter,
            "nrx": nrx,
            "sim u2000": SimU2000,
            "u2002h": u2002h,
        },
    ),
    TunableFilter: (
        check_tunable_filter,
        {
            "sim yig filter": lambda: SimYigFilter().channel("yig_1"),
            "yig": lambda: yig().channel("yig_2"),
        },
    ),
    LoadSwitch: (check_load_switch, {"sim chopper": SimChopper, "chopper": chopper}),
    Thermometer: (
        check_thermometer,
        {
            "sim input": lambda: SimTemperatureController().channel("A"),
            "lakeshore input": lambda: lakeshore().channel("B"),
        },
    ),
    SpectrumAnalyzer: (
        check_spectrum_analyzer,
        {"sim spectrum analyzer": SimSpectrumAnalyzer, "fsek": fsek},
    ),
    NetworkAnalyzer: (
        check_network_analyzer,
        {"sim network analyzer": SimNetworkAnalyzer, "zva": zva},
    ),
    VacuumGauge: (
        check_vacuum_gauge,
        {"sim gauge": SimVacuumGauge},
    ),
    Rotator: (check_rotator, {"sim rotator": SimRotator, "grid": grid}),
    KeptState: (check_kept_state, {"sim rotator": SimRotator, "grid": grid}),
    LinearStage: (check_linear_stage, {"sim stage": sim_stage, "standa": standa}),
    LockInAmplifier: (
        check_lock_in_amplifier,
        {"sim lock-in": SimLockIn, "sr830": sr830},
    ),
    Compressor: (
        check_compressor,
        {"sim compressor": SimCompressor, "f70": f70, "f70 rest": f70_rest},
    ),
}


def contract_cases():
    """(id, capability, check, factory, check kwargs); a factory may come with kwargs."""
    for capability, (check, factories) in CONTRACTS.items():
        for label, factory in factories.items():
            factory, kwargs = factory if isinstance(factory, tuple) else (factory, {})
            yield f"{capability.__name__}-{label}", capability, check, factory, kwargs
