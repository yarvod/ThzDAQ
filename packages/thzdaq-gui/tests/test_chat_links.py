"""Links in what the assistant writes (offscreen): a click keeps the message
as it was and opens what the link names where it belongs: a script in
Editor at its line, a measurement in Data and on its graphs, another file
as the system opens it (an image in the viewer), a page in the browser."""

from pathlib import Path

import pytest
from model_server import png, says
from shots import shot
from thzdaq_api.measurement_file import Measurement
from thzdaq_gui.assistant.provider import Provider
from thzdaq_gui.links import File, MeasurementFile, Page, Script, escaped, target
from thzdaq_gui.models.assistant import (
    AssistantModel,
    CodexSettingsModel,
    InstructionsModel,
    ProvidersModel,
    built_in_chat,
)
from PySide6.QtCore import QPoint, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

BUILT_IN = r"C:\Users\Snak\ThzDAQ\_internal\thzdaq_core\two_sb.py:200"
ANSWER = (
    "Я поправил обработку в `two_sb_lo_cycle.py`.\n\n"
    "[Исправленный скрипт]({script}) · [Замер #116]({measurement}) · "
    f"[Встроенный расчёт]({BUILT_IN})"
)


def anchor_point(view, label: str) -> QPoint:
    """Where the link labelled so is, in the view's viewport."""
    found = view.document().find(label)
    assert not found.isNull(), label
    cursor = QTextCursor(view.document())
    cursor.setPosition(found.selectionStart() + 1)
    return view.cursorRect(cursor).center()


def click(view, label: str) -> None:
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=anchor_point(view, label))


def test_a_click_on_a_link_keeps_the_message(app, tmp_path):
    """Qt's browser showed the file a path names in the message's place, or
    nothing (the bug); and read a Windows path's \\_ as an escape."""
    from thzdaq_gui.chat_widgets import MessageView

    script = tmp_path / "My scripts" / "two_sb_lo_cycle.py"
    text = ANSWER.format(
        script=f"<{script}:12>", measurement="/data/000116_two_sb.json"
    )
    streamed = MessageView(markdown=True)  # told piece by piece, as a turn tells it
    streamed.resize(400, 200)
    streamed.show()
    for end in range(1, len(text) + 1, 7):
        streamed.show_text(text[:end])
    streamed.show_text(text)
    shown = streamed.text()
    clicked = []
    streamed.link_activated.connect(clicked.append)
    for label in ("Исправленный скрипт", "Встроенный расчёт", "Замер #116"):
        click(streamed, label)
    app.processEvents()
    assert streamed.text() == shown
    assert clicked == [f"{script}:12", BUILT_IN, "/data/000116_two_sb.json"]
    streamed.close()


def test_code_keeps_its_backslashes_and_links_their_windows_paths():
    written = (
        r"[x](C:\a\_b\.venv\c.py:3) and `[y](C:\a\_b)` and "
        r"[z](<C:\My Data\_x.json>)" + "\n\n```\n[w](C:\\q\\_r)\n```\n"
    )
    assert escaped(written) == (
        r"[x](C:\\a\\_b\\.venv\\c.py:3) and `[y](C:\a\_b)` and "
        r"[z](<C:\\My Data\\_x.json>)" + "\n\n```\n[w](C:\\q\\_r)\n```\n"
    )
    still = "```\n[w](C:\\q\\_r)\n"  # a fence still written: code to its end
    assert escaped(still) == still


BASE = Path("/work")


@pytest.mark.parametrize(
    "href, named",
    [
        ("/abs/path/app.py:12", Script(Path("/abs/path/app.py"), 12)),
        ("/abs/My Project/run.py", Script(Path("/abs/My Project/run.py"))),
        (r"C:\Users\Snak\scripts\cycle.py:42", Script(Path("C:/Users/Snak/scripts/cycle.py"), 42)),
        ("/C:/Users/Snak/scripts/cycle.py:42:5", Script(Path("C:/Users/Snak/scripts/cycle.py"), 42)),
        ("file:///C:/Users/Snak/My%20Data/run.py#L7", Script(Path("C:/Users/Snak/My Data/run.py"), 7)),
        ("scripts/run.py#L3C2", Script(BASE / "scripts/run.py", 3)),
        ("/data/2026-12-02/000116_two_sb.json", MeasurementFile(Path("/data/2026-12-02/000116_two_sb.json"))),
        (r"C:\data\000116_two_sb.jsonl", MeasurementFile(Path("C:/data/000116_two_sb.json"))),
        ("/data/plot.png", File(Path("/data/plot.png"))),
        ("data", File(BASE / "data")),
        ("notes.json", File(BASE / "notes.json")),
        ("https://arxiv.org/abs/1234", Page("https://arxiv.org/abs/1234")),
        ("#memo-357", None),
        ("  ", None),
    ],
)  # fmt: skip
def test_a_link_names_its_target(href, named):
    assert target(href, BASE) == named


@pytest.fixture(autouse=True)
def no_servers(app):
    yield
    providers = ProvidersModel()
    for provider in providers.all():
        providers.remove(provider.name)


@pytest.fixture
def assistant(session, model):
    providers = ProvidersModel()
    providers.save(Provider("local", model.url, "qwen"), "k")
    instructions = InstructionsModel()
    chat = built_in_chat(session, providers, instructions)
    assistant = AssistantModel(
        session, providers, instructions, CodexSettingsModel(), [chat]
    )
    yield assistant
    assistant.close()


@pytest.fixture
def opened(monkeypatch):
    """The URLs the system was asked to open."""
    found = []
    monkeypatch.setattr(
        QDesktopServices, "openUrl", staticmethod(lambda url: found.append(url) or True)
    )
    return found


def test_the_dock_opens_each_link_where_it_belongs(
    assistant, model, opened, monkeypatch, wait
):
    from thzdaq_gui.chat_widgets import MessageView
    from thzdaq_gui.docks.assistant import AssistantWidget, Bubble
    from thzdaq_gui.image_viewer import ImageViewer

    folder = assistant.session.workspace.folder  # where relative paths start
    script = folder / "scripts" / "two_sb_lo_cycle.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("print('cycle')\n")
    measured = folder / "data" / "2026-12-02" / "000116_two_sb.json"
    measured.parent.mkdir(parents=True, exist_ok=True)
    measured.write_text("{}")
    picture = folder / "spectrum.png"
    picture.write_bytes(png(40, 30))
    (folder / "notes.md").write_text("Memo 357")
    model.replies = [
        says(
            f"Поправил [скрипт](<{script}:12>), смотри [замер #116]"
            f"(data/2026-12-02/000116_two_sb.json), [спектр]({picture}), "
            "[заметки](notes.md), [Memo 357](https://alma.example/memo357) "
            "и [старый](gone.py)."
        )
    ]
    widget = AssistantWidget(assistant)
    widget.resize(360, 400)
    widget.show()
    places, measurements, warned = [], [], []
    widget.place_requested.connect(lambda path, line: places.append((path, line)))
    widget.measurement_requested.connect(measurements.append)
    monkeypatch.setattr(QMessageBox, "warning", lambda *told: warned.append(told[2]))
    assistant.send("что поправил?")
    wait(lambda: not assistant.busy())
    bubbles = widget.findChildren(Bubble)
    (answer,) = [b for b in bubbles if isinstance(b.label, MessageView)]
    view = answer.label
    shown = view.text()

    click(view, "скрипт")
    assert places == [(script, 12)]
    click(view, "замер #116")
    assert measurements == [measured]
    click(view, "спектр")
    (viewer,) = widget.findChildren(ImageViewer)
    wait(lambda: viewer.image() is not None)
    assert viewer.image().width() == 40
    viewer.close()
    click(view, "заметки")
    assert Path(opened[-1].toLocalFile()) == folder / "notes.md"
    click(view, "Memo 357")
    assert opened[-1] == QUrl("https://alma.example/memo357")
    click(view, "старый")
    assert warned == [f"{folder / 'gone.py'} is not there any more."]
    assert places == [(script, 12)] and len(opened) == 2
    assert view.text() == shown
    shot(widget, "assistant_links")
    widget.close()


def test_the_window_opens_a_script_in_editor_and_a_measurement_in_data(
    window, session, tmp_path
):
    """What the dock asks of the window: a script's tab at the line, a
    measurement's file listed once, chosen and on its graphs."""
    from thzdaq_core.adapters.json_store import MeasurementStore

    script = tmp_path / "scan.py"
    script.write_text("a = 1\nb = 2\nc = 3\n")
    window.assistantWidget.place_requested.emit(script, 3)
    tab = window.code.widgets[str(script.resolve())]
    assert tab.editor.textCursor().blockNumber() == 2
    shot(window, "window_link_script")
    measurement = Measurement(
        "sis.current_vs_voltage", "SIS I-V curve", started="2026-12-02T12:00:00.000"
    )
    for v in (1e-3, 2e-3, 3e-3):
        measurement.append("iv", {"voltage": v, "current": v / 20})
    path = MeasurementStore(tmp_path / "other").save(measurement)
    assert isinstance(target(str(path), tmp_path), MeasurementFile)
    window.assistantWidget.measurement_requested.emit(path)
    (chosen,) = window.dataWidget.selected()
    assert chosen.metadata["path"] == str(path)
    assert len(window.hub.graph("I-V").items) == 1
    window.assistantWidget.measurement_requested.emit(path)  # listed once
    assert session.measurements.rowCount() == 1
    shot(window, "window_link_measurement")
