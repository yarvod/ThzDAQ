"""The title of one of the bench's own measurements is the first line of its
script's docstring: another one is written there, the rest of the script as
it was; a script without a docstring gets one."""

import pytest
from thzdaq_api.custom import title_of, titled

PV = '''"""P-V hot/cold

IF power against bias on both loads.
"""
from thzdaq import value

voltage = value("Bias voltage", "0:7:351", unit="mV")
'''


def test_the_first_line_of_its_docstring_is_replaced_the_rest_stays():
    text = titled(PV, "  P-V of  both\\n loads ")
    assert text == PV.replace("P-V hot/cold", "P-V of both\\\\n loads", 1)
    assert title_of(text, "pv") == (
        "P-V of both\\n loads",
        "IF power against bias on both loads.",
    )


@pytest.mark.parametrize(
    "script, title, written",
    [
        # After the blank lines that open it, in its indentation
        ('"""\n    Old\n\n    About.\n"""\nx = 1\n', "New", "    New\n"),
        # Quotes of the literal escaped, backslashes kept as typed
        ("'Old'\nx = 1\n", "It's a\\b", "'It\\'s a\\\\b'"),
        ('"""Old"""\n', 'Say "hi"', '"""Say \\"hi\\""""'),
        ('"""µ old\n\nrest"""\n', "Ω new", '"""Ω new\n'),
    ],
)
def test_the_title_is_written_as_the_literal_holds_it(script, title, written):
    text = titled(script, title)
    assert written in text
    assert title_of(text, "x") == (title, title_of(script, "x")[1])


def test_a_script_without_a_docstring_gets_one_before_its_first_statement():
    script = "#!/usr/bin/env python\n# bias sweep\n@decorated\ndef f():\n    pass\n"
    assert titled(script, "Sweep") == (
        '#!/usr/bin/env python\n# bias sweep\n"""Sweep"""\n\n'
        "@decorated\ndef f():\n    pass\n"
    )
    assert titled("# nothing yet", "Sweep") == '# nothing yet\n"""Sweep"""\n'
    assert titled("", "Sweep") == '"""Sweep"""\n'


@pytest.mark.parametrize(
    "script, title, why",
    [
        (PV, " \n ", "a line of text"),
        ("x = (\n", "Sweep", "no Python (line 1"),
        # A raw string holds no backslash or quote of its own as typed
        ('r"""Old"""\n', "a\\b", "cannot take this title"),
        # A first line written with an escaped newline: the rest would go
        ('"Old\\nAbout"\n', "New", "cannot take this title"),
    ],
)
def test_a_title_the_script_cannot_take_is_refused(script, title, why):
    with pytest.raises(ValueError) as refused:
        titled(script, title)
    assert why in str(refused.value)
