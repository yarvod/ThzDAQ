"""A driver's options as the contract describes them: Setup asks for them."""

from thzdaq_api import station as api
from thzdaq_instruments import instrument
from thzdaq_instruments.instrument import FOLDER, NUMBER, Instrument, Option
from thzdaq_instruments.registry import DriverInfo

from thzdaq_core.application.describe import driver_info


class WithOptions(Instrument):
    driver_key = "test.options"
    device_type = "stage"
    option_fields = (
        Option("library", "Library", FOLDER, help="the vendor's folder"),
        Option("step_size", "Step", NUMBER, unit="m", default=2.5e-6),
    )


def test_options_are_described_with_their_kind_unit_and_prefixes():
    described = driver_info(DriverInfo("test.options", WithOptions, "With options"))
    library, step = described.options
    assert (library.key, library.kind, library.help) == (
        "library", api.OPTION_FOLDER, "the vendor's folder",
    )  # fmt: skip
    assert (step.kind, step.unit, step.default) == (api.OPTION_NUMBER, "m", 2.5e-6)
    assert "µ" in {prefix.name for prefix in step.prefixes}
    assert not library.prefixes


def test_the_contract_names_every_kind_of_option():
    kinds = (instrument.TEXT, instrument.FOLDER, instrument.NUMBER)
    assert kinds == (api.OPTION_TEXT, api.OPTION_FOLDER, api.OPTION_NUMBER)
