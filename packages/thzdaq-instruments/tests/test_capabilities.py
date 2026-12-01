"""What each class of the registry can do: drivers, their channels and
sub-device parts, simulators. The table was written down from the classes as
they were before capabilities were declared by inheritance; a change in it is
a change of what a device offers to measurements, docks and the guard."""

import pytest
from thzdaq_instruments import default_registry
from thzdaq_instruments.capabilities import (
    Compressor,
    CurrentSource,
    FrequencySource,
    LinearStage,
    LoadSwitch,
    LockInAmplifier,
    NetworkAnalyzer,
    PowerDetector,
    PowerLevel,
    PreciseVoltageSource,
    Rotator,
    SpectrumAnalyzer,
    Switchable,
    Thermometer,
    TunableFilter,
    VacuumGauge,
    VoltageCurrentMeter,
    VoltageSource,
    capabilities_of,
)
from thzdaq_instruments.instrument import GENERIC, Instrument

CAPABILITIES = {
    "RigolDP832A": {"Identifiable", "RawCommands"},
    "RigolChannel": {
        "CurrentSource", "OutputProtection", "Switchable", "VoltageCurrentMeter",
        "VoltageSource",
    },
    "RohdeSchwarzHMP2030": {"Identifiable", "RawCommands"},
    "SupplyChannel": {
        "CurrentSource", "Switchable", "VoltageCurrentMeter", "VoltageSource",
    },
    "Keithley2200": {"Identifiable", "RawCommands"},
    "AgilentE8247C": {
        "FrequencySource", "Identifiable", "PowerLevel", "RawCommands", "Switchable",
    },
    "RohdeSchwarzNRX": {"Identifiable", "PowerDetector", "RawCommands"},
    "KeysightU2002H": {"Identifiable", "PowerDetector", "RawCommands"},
    "ScontelSisBlock": {"Identifiable", "RawCommands"},
    "SisBiasChannel": {
        "PreciseVoltageSource", "VoltageCurrentMeter", "VoltageSource", "VoltageSweep",
    },
    "SisCtrlChannel": {"CurrentSource"},
    "NiYigFilter": {"Identifiable"},
    "YigChannel": {"TunableFilter"},
    "ModbusChopper": {"Identifiable", "LoadSwitch"},
    "RohdeSchwarzZVA67": {
        "Identifiable", "NetworkAnalyzer", "PowerLevel", "RawCommands",
    },
    "RohdeSchwarzFSEK30": {"Identifiable", "RawCommands", "SpectrumAnalyzer"},
    "LakeShore336": {"Identifiable", "RawCommands"},
    "TemperatureInput": {"Thermometer"},
    # Its heater outputs: quantities of their own, no capability
    "HeaterOutput": set(),
    "StanfordSR830": {"Identifiable", "LockInAmplifier", "RawCommands"},
    "SumitomoF70": {"Compressor", "Identifiable", "RawCommands"},
    "SumitomoF70Rest": {"Compressor", "Identifiable"},
    "ArduinoGrid": {"Identifiable", "Rotator"},
    "StandaStage": {"Identifiable", "LinearStage"},
    "GenericScpi": {"Identifiable", "RawCommands"},
    "SimPowerSupply": {"Identifiable", "RawCommands"},
    # The supply simulator of drivers whose outputs have no protection (0.3)
    "SimPlainPowerSupply": {"Identifiable", "RawCommands"},
    "SimSingleSupply": {"Identifiable", "RawCommands"},
    "SimPlainSupplyChannel": {
        "CurrentSource", "Switchable", "VoltageCurrentMeter", "VoltageSource",
    },
    "SimSupplyChannel": {
        "CurrentSource", "OutputProtection", "Switchable", "VoltageCurrentMeter",
        "VoltageSource",
    },
    "SimSignalGenerator": {
        "FrequencySource", "Identifiable", "PowerLevel", "RawCommands", "Switchable",
    },
    "SimPowerMeter": {"Identifiable", "PowerDetector", "RawCommands"},
    "SimU2000": {"Identifiable", "PowerDetector", "RawCommands"},
    "SimSisBlock": {"Identifiable", "RawCommands"},
    "SimSisBiasChannel": {
        "PreciseVoltageSource", "VoltageCurrentMeter", "VoltageSource", "VoltageSweep",
    },
    "SimSisCtrlChannel": {"CurrentSource"},
    "SimYigFilter": {"Identifiable", "RawCommands"},
    "SimYigChannel": {"TunableFilter"},
    "SimChopper": {"Identifiable", "LoadSwitch", "RawCommands"},
    "SimTemperatureController": {"Identifiable", "RawCommands"},
    "SimTemperatureInput": {"Thermometer"},
    "SimHeaterOutput": set(),
    "SimSpectrumAnalyzer": {"Identifiable", "RawCommands", "SpectrumAnalyzer"},
    "SimNetworkAnalyzer": {
        "Identifiable", "NetworkAnalyzer", "PowerLevel", "RawCommands",
    },
    "SimVacuumGauge": {"Identifiable", "RawCommands", "VacuumGauge"},
    "SimCompressor": {"Compressor", "Identifiable", "RawCommands"},
    "SimRotator": {"Identifiable", "RawCommands", "Rotator"},
    "SimStage": {"Identifiable", "LinearStage", "RawCommands"},
    "SimLockIn": {"Identifiable", "LockInAmplifier", "RawCommands"},
    "SimGenericScpi": {"Identifiable", "RawCommands"},
}  # fmt: skip


def registry_classes():
    """Every class the default registry reaches, once."""
    found = {}
    for info in default_registry().all():
        for instrument in filter(None, (info.cls, info.sim)):
            parts = (instrument, *instrument.channel_classes()) + tuple(
                sub.part_class for sub in instrument.subdevices.values()
            )
            for cls in parts:
                if cls is not None:
                    found.setdefault(cls.__name__, cls)
    return found


def test_the_table_names_every_class_of_the_registry():
    assert set(registry_classes()) == set(CAPABILITIES)


@pytest.mark.parametrize("name", sorted(CAPABILITIES))
def test_capabilities_of_each_class(name):
    cls = registry_classes()[name]
    assert {c.__name__ for c in capabilities_of(cls)} == CAPABILITIES[name]


class Sensor(Instrument):
    """A power sensor with a frequency of its own (the one its correction is for)."""

    def set_frequency(self, frequency: float) -> None:
        self.frequency = frequency

    def get_frequency(self) -> float:
        return self.frequency


def test_a_matching_method_name_is_no_capability():
    assert capabilities_of(Sensor) == ()


def test_a_declared_capability_without_its_method_fails_as_it_is_made():
    class HalfDetector(Instrument, PowerDetector):
        pass

    with pytest.raises(TypeError, match="read_power"):
        HalfDetector()


# What a device of each type always does: the type is a label (instrument ids,
# icons, groups) and implies these, of the instrument and of each of its channels
SUPPLY = (Switchable, VoltageSource, CurrentSource, VoltageCurrentMeter)
TYPES = {
    "power_meter": ((PowerDetector,), ()),
    "signal_generator": ((FrequencySource, PowerLevel), ()),
    "power_supply": ((), SUPPLY),
    "sis_block": ((), (PreciseVoltageSource, VoltageCurrentMeter)),
    "yig_filter": ((), (TunableFilter,)),
    "temperature_controller": ((), (Thermometer,)),
    "spectrum_analyzer": ((SpectrumAnalyzer,), ()),
    "vna": ((NetworkAnalyzer, PowerLevel), ()),
    "chopper": ((LoadSwitch,), ()),
    "grid": ((Rotator,), ()),
    "stage": ((LinearStage,), ()),
    "compressor": ((Compressor,), ()),
    "vacuum_gauge": ((VacuumGauge,), ()),
    "lock_in": ((LockInAmplifier,), ()),
    GENERIC: ((), ()),
}


def typed_classes():
    """(driver key, class) of every driver and simulator of the registry."""
    return [
        (info.key, cls)
        for info in default_registry().all()
        for cls in filter(None, (info.cls, info.sim))
    ]


def test_every_device_type_says_what_it_implies():
    assert {cls.device_type for _, cls in typed_classes()} == set(TYPES)


@pytest.mark.parametrize(
    "cls", [cls for _, cls in typed_classes()], ids=[k for k, _ in typed_classes()]
)
def test_a_device_type_implies_its_capabilities(cls):
    instrument, channel = TYPES[cls.device_type]
    assert set(instrument) <= set(capabilities_of(cls))
    if channel:
        assert set(channel) <= set(capabilities_of(cls.channel_class))
