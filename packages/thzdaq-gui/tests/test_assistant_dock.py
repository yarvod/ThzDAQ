"""The assistant in the window (offscreen): its model servers, the chat's view
model on the simulated bench with a model's server on localhost, the dock
and the dialog of the servers."""

import threading
import time
from pathlib import Path
from typing import List, Optional

import pytest
from lab_helpers import Window
from model_server import USAGE, calls, says, thinks
from shots import shot
from thzdaq_gui.assistant.builtin import NO_PROVIDER
from thzdaq_gui.assistant.chat import Call, Chat, Choice, Kept, Outcome, Said, Used
from thzdaq_gui.assistant.keys import SERVICE
from thzdaq_gui.assistant.prompt import BENCH, INSTRUCTIONS, INSTRUCTIONS_RANK
from thzdaq_gui.assistant.provider import Provider
from thzdaq_gui.models.assistant import (
    AssistantModel,
    CodexSettingsModel,
    InstructionsModel,
    Kind,
    ProvidersModel,
    State,
    built_in_chat,
)

BIAS = {"ref": "sis_bias_1", "key": "voltage_set", "value": "1 mV"}


@pytest.fixture(autouse=True)
def no_servers(app):
    """The settings outlive a test: the servers and the instructions a test
    added go with it."""
    yield
    providers = ProvidersModel()
    for provider in providers.all():
        providers.remove(provider.name)
    InstructionsModel().set_instructions("")


@pytest.fixture
def providers(model):
    providers = ProvidersModel()
    providers.save(Provider("local", model.url, "qwen"), "secret")
    return providers


@pytest.fixture
def instructions(app):
    return InstructionsModel()


def built_in(session, providers, instructions):
    """The chat of the window with its built-in mode."""
    chat = built_in_chat(session, providers, instructions)
    return AssistantModel(
        session, providers, instructions, CodexSettingsModel(), [chat]
    )


@pytest.fixture
def assistant(session, providers, instructions):
    assistant = built_in(session, providers, instructions)
    yield assistant
    assistant.close()


@pytest.fixture
def person(connect):
    """A person answering in another window of the same daemon."""
    window = Window(connect(True))
    yield window
    window.stop()


def conversation(assistant):
    """The built-in chat's conversation with the model."""
    return assistant.mode.chat.conversation


def kinds(assistant):
    """The chat's items, but the lines of how long each turn took."""
    return [item.kind for item in assistant.items if item.kind is not Kind.STATS]


def said(assistant):
    """The last thing in the chat, but the line of how long the turn took."""
    return next(i for i in reversed(assistant.items) if i.kind is not Kind.STATS)


def test_servers_are_kept_with_their_keys_in_the_keyring(providers, keys, model):
    again = ProvidersModel()
    assert again.all() == (Provider("local", model.url, "qwen"),)
    assert again.chosen().name == "local" and again.key("local") == "secret"
    again.save(Provider("vllm", model.url, "qwen", 0.2), "other", was="local")
    assert keys.kept == {(SERVICE, "vllm"): "other"}
    assert ProvidersModel().chosen() == Provider("vllm", model.url, "qwen", 0.2)
    again.remove("vllm")
    assert ProvidersModel().all() == () and not keys.kept


def test_test_is_told_from_its_thread(providers, model, wait):
    heard = []
    providers.tested.connect(lambda *told: heard.append(told))
    model.replies = [calls(("ping", {}))]
    providers.test(providers.chosen(), "secret")
    wait(lambda: heard)
    assert heard == [("local", True, "qwen answers and calls tools")]


def test_a_message_is_answered_with_the_benchs_tools(assistant, model, wait):
    model.replies = [
        calls(("read_device", {"ref": "sis_bias_1"})),
        says("The bias is **0 V**."),
    ]
    busy = []
    assistant.busy_changed.connect(busy.append)
    assistant.send("what is the bias?")
    wait(lambda: busy == [True, False])
    assert kinds(assistant) == [Kind.PERSON, Kind.CALL, Kind.ANSWER]
    card = assistant.items[1]
    assert card.state == State.DONE and card.text.startswith("sis_bias_1: ")
    assert card.summary() == "read_device sis_bias_1 → done"
    assert assistant.items[2].text == "The bias is **0 V**."


def test_the_model_reads_a_measurements_records_itself(assistant, model, connect, wait):
    from thzdaq_api.measurements import StartMeasurement, WaitMeasurement
    from thzdaq_api.procedures import CURRENT_VS_VOLTAGE

    lab = connect(True)
    typed = {"voltage": "0:2:11", "settle_time": "0", "first_point_delay": "0"}
    run = lab.call(
        StartMeasurement(
            procedure=CURRENT_VS_VOLTAGE, devices={"bias": "sis_bias_1"}, typed=typed
        )
    )
    assert lab.call(WaitMeasurement(id=run.id, timeout=10)).status == "completed"
    model.replies = [
        calls(("read_measurement", {"id": run.id, "columns": ["current"], "limit": 4})),
        says("The current rises with the bias."),
    ]
    assistant.send("how does the current go?")
    wait(lambda: len(model.asked) == 2 and not assistant.busy())
    card = assistant.items[1]
    assert card.state == State.DONE and card.summary().endswith("→ done")
    head, header, *rows = card.text.splitlines()
    assert head.endswith("table iv: 4 of 11 records, every 4th and the last")
    assert header == "current [µA]" and len(rows) == 4
    told = model.asked[1]["messages"][-1]
    assert told["role"] == "tool" and told["content"] == card.text


def test_a_refusal_shows_on_its_card(assistant, model, person, wait):
    model.replies = [calls(("set_quantity", BIAS)), says("As you say.")]
    assistant.send("set 1 mV")
    person.asked()
    person.answer(allowed=False, text="not yet")
    wait(lambda: not assistant.busy())
    card = assistant.items[1]
    assert card.state == State.REFUSED and "not yet" in card.text
    assert card.summary() == "set_quantity sis_bias_1 voltage_set 1 mV → refused"


def test_stop_ends_the_turn_while_a_call_waits(assistant, model, person, wait):
    model.replies = [calls(("set_quantity", BIAS))]
    assistant.send("set 1 mV")
    person.asked()  # the call waits for the person
    wait(lambda: Kind.CALL in kinds(assistant))
    assistant.stop()
    assert not assistant.busy()
    assert assistant.items[1].state == State.STOPPED
    assert said(assistant).text == "Stopped."
    person.answer(allowed=False)  # the stopped call ends; nothing more is told
    model.replies = [says("Ready.")]
    assistant.send("and now?")
    wait(lambda: not assistant.busy())
    assert said(assistant).text == "Ready."
    messages = conversation(assistant).messages
    assert [m["role"] for m in messages] == [
        "user", "assistant", "tool", "user", "assistant",
    ]  # fmt: skip


def test_without_a_server_it_says_to_add_one(session, instructions):
    assistant = built_in(session, ProvidersModel(), instructions)
    assistant.send("hello")
    assert assistant.items[-1].text == NO_PROVIDER and not assistant.busy()


def test_a_new_chat_forgets_the_conversation(assistant, model, wait):
    assistant.send("hello")
    wait(lambda: not assistant.busy())
    cleared = []
    assistant.cleared.connect(lambda: cleared.append(True))
    assistant.new_chat()
    assert cleared and not assistant.items
    assert not conversation(assistant).messages


def test_another_profile_is_told_to_the_model_at_the_next_turn(
    assistant, session, model, wait
):
    assistant.send("hello")
    wait(lambda: not assistant.busy())
    session.config_changed.emit()
    assistant.send("again")
    wait(lambda: not assistant.busy())
    first, again = (asked["messages"][0]["content"] for asked in model.asked)
    assert first == again  # made anew: the same bench, the same prompt
    assert conversation(assistant).system == first


def test_the_persons_instructions_are_kept_and_go_from_the_next_turn(
    assistant, instructions, model, wait
):
    changed = []
    instructions.changed.connect(lambda: changed.append(True))
    model.replies = [calls(("list_devices", {})), says("Two."), says("Привет.")]
    model.held.clear()  # the turn waits for the model's first answer
    assistant.send("which?")
    wait(lambda: model.asked)
    instructions.set_instructions("Answer in Russian.")
    instructions.set_instructions("Answer in Russian.")  # the same: no change
    assert changed == [True]
    assert InstructionsModel().instructions() == "Answer in Russian."
    model.held.set()
    wait(lambda: not assistant.busy())
    assistant.send("hello")
    wait(lambda: not assistant.busy())
    first, step, turn = (asked["messages"][0]["content"] for asked in model.asked)
    assert first == step and INSTRUCTIONS not in first  # the turn kept its own
    assert f"{INSTRUCTIONS_RANK}\n\nAnswer in Russian.\n\n{BENCH}" in turn


def test_the_dock_shows_messages_and_folded_cards(assistant, model, person, wait):
    from thzdaq_gui.docks.assistant import AssistantWidget, CallCard

    model.replies = [
        calls(
            ("list_devices", {}),
            ("set_quantity", {**BIAS, "value": "20 mV"}),
        ),
        says(
            "There are two SIS biases. You refused **20 mV** on `sis_bias_1`: "
            "nothing was set. Shall I take an I-V curve first?"
        ),
    ]
    widget = AssistantWidget(assistant)
    widget.resize(440, 520)
    widget.show()
    widget.input.setPlainText("set sis_bias_1 to 20 mV")
    widget.sendButton.click()
    person.asked()
    person.answer(allowed=False, text="too high for this junction")
    wait(lambda: not assistant.busy())
    cards = widget.findChildren(CallCard)
    assert [card.title() for card in cards] == [
        "list_devices → done",
        "set_quantity sis_bias_1 voltage_set 20 mV → refused",
    ]
    assert not any(card.expanded() for card in cards)
    cards[1].set_expanded(True)
    assert "too high for this junction" in cards[1].answer.text()
    assert widget.input.toPlainText() == ""
    assert widget.modelPicker.whole() == "local"
    assert widget.policyPicker.isHidden()  # the built-in assistant never acts alone
    shot(widget, "assistant_dock")
    widget.close()


def test_what_streams_while_the_window_is_busy_comes_as_one_change(
    assistant, model, wait
):
    """Pieces that came while the window was busy change each item once: a
    long answer never piles up work for the window."""
    model.replies = [thinks("hmm " * 50, "word " * 200)]  # 40 + 200 pieces
    changed = []
    assistant.item_changed.connect(changed.append)
    assistant.send("talk")
    deadline = time.monotonic() + 5
    while len(conversation(assistant).messages) < 2:  # the reply is whole
        assert time.monotonic() < deadline
        time.sleep(0.005)  # the window's thread does not turn meanwhile
    wait(lambda: not assistant.busy())
    thought, answer = 1, 2
    assert kinds(assistant) == [Kind.PERSON, Kind.THOUGHT, Kind.ANSWER]
    assert assistant.items[answer].text == "word " * 200
    assert changed.count(answer) <= 1 and changed.count(thought) <= 1


def test_the_window_does_not_wait_while_a_turn_reaches_the_bench(
    assistant, session, model, wait, monkeypatch
):
    """The turn reaches the daemon in its own thread; another lab chosen in
    the window meanwhile is only marked, never waited for."""
    reached = session.assistant_lab
    asked, let_go = threading.Event(), threading.Event()

    def slow():
        asked.set()
        let_go.wait(5)
        return reached()

    monkeypatch.setattr(session, "assistant_lab", slow)
    threading.Timer(2.0, let_go.set).start()  # ends the test if it waits
    assistant.send("hello")
    assert asked.wait(5)
    began = time.monotonic()
    session.station_changed.emit()
    took = time.monotonic() - began
    let_go.set()
    wait(lambda: not assistant.busy())
    assert took < 1.0


def test_a_folded_cards_body_is_made_when_it_is_unfolded(app):
    from thzdaq_gui.docks.assistant import ThoughtCard
    from thzdaq_gui.models.assistant import Item

    item = Item(Kind.THOUGHT, text="first", state=State.RUNNING, started=1.0)
    card = ThoughtCard(item)
    item.text += " second"
    card.show_item(item)
    assert card.thought is None  # nothing laid out while folded
    card.set_expanded(True)
    assert card.thought.text() == "first second"
    item.text += " third"
    card.show_item(item)
    assert card.thought.text() == "first second third"


def test_a_card_of_a_command_of_many_lines_folds_to_one_line(app):
    """A command of many lines (a script in a here-string) as a card's line:
    as tall as one, running and when done, never as tall as all of them."""
    from thzdaq_gui.docks.assistant import CallCard
    from thzdaq_gui.models.assistant import Item

    command = "@'\nimport glob, json\n" + "x = 1\n" * 40 + "'@ | python -"
    short = CallCard(Item(Kind.CALL, name="rg --files", state=State.RUNNING))
    item = Item(Kind.CALL, name=command, state=State.RUNNING)
    card = CallCard(item)
    assert card.sizeHint().height() == short.sizeHint().height()
    item.state = State.DONE
    card.show_item(item)
    assert card.sizeHint().height() == short.sizeHint().height()
    assert card.title().startswith(command)  # whole, in its tooltip


def test_the_dialog_saves_a_server_and_tests_it(providers, instructions, model, wait):
    from thzdaq_gui.docks.assistant_settings import AssistantSettings

    settings = AssistantSettings(providers, instructions, CodexSettingsModel())
    settings.show()
    dialog = settings.servers
    assert dialog.list.count() == 1 and dialog.key.text() == "secret"
    dialog.add()
    dialog.url.setText(model.url)
    dialog.model.setText("qwen")
    dialog.save()
    assert "a name" not in dialog.result.text()  # "New server" is a name
    assert [p.name for p in providers.all()] == ["local", "New server"]
    dialog.name.setText("local")
    dialog.save()
    assert "taken" in dialog.result.text()
    dialog.name.setText("vllm")
    dialog.key.setText("")
    model.takes_tools = False
    dialog.test()
    wait(lambda: dialog.testButton.isEnabled())
    assert "requires --enable-auto-tool-choice" in dialog.result.text()
    model.takes_tools = True
    model.replies = [calls(("ping", {}))]
    dialog.test()
    wait(lambda: dialog.testButton.isEnabled())
    assert dialog.result.text() == "qwen answers and calls tools"
    shot(settings, "assistant_providers")
    settings.close()


def test_the_dialog_edits_the_instructions_over_the_built_in_prompt(instructions):
    from thzdaq_api import guides
    from thzdaq_gui.assistant.prompt import MADE_HERE
    from thzdaq_gui.docks.assistant_settings import (
        INSTRUCTIONS as TAB,
        TITLE,
        AssistantSettings,
    )

    settings = AssistantSettings(ProvidersModel(), instructions, CodexSettingsModel())
    settings.show()
    assert settings.windowTitle() == TITLE
    settings.tabs.setCurrentWidget(settings.instructions)
    assert settings.tabs.tabText(settings.tabs.currentIndex()) == TAB
    page = settings.instructions
    assert page.editor.toPlainText() == "" and not page.saveButton.isEnabled()
    page.editor.setPlainText("Answer in Russian.")
    assert page.saveButton.isEnabled() and page.revertButton.isEnabled()
    page.saveButton.click()
    assert instructions.instructions() == "Answer in Russian."
    assert not page.saveButton.isEnabled() and not page.revertButton.isEnabled()
    page.editor.setPlainText("Answer in French.")
    page.revertButton.click()
    assert page.editor.toPlainText() == "Answer in Russian."
    assert instructions.instructions() == "Answer in Russian."
    assert not page.builtIn.expanded()  # folded: secondary to the editor
    view = page.builtInView
    heading = next(
        line
        for line in guides.guide(guides.ASSISTANT).splitlines()
        if line.startswith("# ")
    )
    assert view.isReadOnly() and view.toPlainText().startswith(heading)
    assert MADE_HERE in view.toPlainText()
    page.builtIn.set_expanded(True)
    shot(settings, "assistant_instructions")
    settings.close()


def test_a_cards_line_cuts_a_long_argument():
    from thzdaq_gui.models.assistant import Item

    script = '"""P-V"""\nfrom thzdaq import connect\n' + "x = 1\n" * 50
    card = Item(
        Kind.CALL, name="write_custom", arguments={"script": "pv", "text": script}
    )
    line = card.summary()
    assert line.startswith('write_custom pv """P-V""" from thzdaq import connect')
    assert line.endswith("… → done") and len(line) < 90


def test_a_thought_is_a_card_apart_from_the_answer(assistant, model, wait):
    model.replies = [thinks("the bias is read by read_device", "Ask me."),
                     says("<think>short</think>Done.")]  # fmt: skip
    assistant.send("how?")
    wait(lambda: not assistant.busy())
    assert kinds(assistant) == [Kind.PERSON, Kind.THOUGHT, Kind.ANSWER]
    thought = assistant.items[1]
    assert thought.text == "the bias is read by read_device"
    assert thought.state == State.DONE and thought.seconds is not None
    assert thought.thought_title().startswith("Thought for ")
    assert assistant.items[2].text == "Ask me."
    assistant.send("and?")
    wait(lambda: not assistant.busy())
    assert [i.text for i in assistant.items if i.kind is Kind.THOUGHT][1] == "short"
    assert said(assistant).text == "Done."


def test_each_turn_tells_its_time_and_the_chat_its_tokens(
    assistant, providers, model, wait
):
    model.replies = [calls(("list_devices", {})), says("Two.")]
    assistant.send("which?")
    wait(lambda: not assistant.busy())
    stats = assistant.items[-1]
    assert stats.kind is Kind.STATS
    assert " s · 2 steps · 2.4k in · 60 out" in stats.text
    used = assistant.usage
    assert (used.read, used.written) == (2 * USAGE["prompt_tokens"], 60)
    assert used.context == USAGE["total_tokens"]
    assert assistant.context_limit() is None  # not told yet
    found = []
    providers.context_found.connect(lambda *told: found.append(told))
    model.replies = [calls(("ping", {}))]
    providers.test(providers.chosen(), "secret")
    wait(lambda: found)
    assert found == [("local", 32768)]
    provider = providers.chosen()
    providers.save(
        type(provider)(provider.name, provider.url, provider.model, None, 32768),
        "secret",
        was="local",
    )
    wait(lambda: assistant.context_limit() == 32768)  # as its chat tells it


def test_what_is_sent_while_it_works_joins_at_the_next_step(assistant, model, wait):
    model.replies = [calls(("list_devices", {})), says("Both done.")]
    model.held.clear()  # the model's first answer waits
    assistant.send("list the devices")
    wait(lambda: model.asked)
    assistant.send("and say how many")
    queued = assistant.items[-1]
    assert queued.kind is Kind.PERSON and queued.queued and assistant.busy()
    model.held.set()
    wait(lambda: not assistant.busy())
    assert not queued.queued and not queued.unsent
    roles = [m["role"] for m in conversation(assistant).messages]
    assert roles == ["user", "assistant", "tool", "user", "assistant"]
    assert model.asked[1]["messages"][-1]["content"] == "and say how many"
    assert [i.kind for i in assistant.items].count(Kind.STATS) == 1  # one turn


def test_what_is_sent_as_it_answers_is_answered_too(assistant, model, wait):
    model.replies = [says("One."), says("Two.")]
    model.held.clear()
    assistant.send("one")
    wait(lambda: model.asked)
    assistant.send("two")
    model.held.set()
    wait(lambda: not assistant.busy())
    assert [i.text for i in assistant.items if i.kind is Kind.ANSWER] == [
        "One.", "Two.",
    ]  # fmt: skip
    assert not any(i.queued or i.unsent for i in assistant.items)


def test_stop_does_not_send_what_waits(assistant, model, wait):
    model.held.clear()
    assistant.send("one")
    wait(lambda: model.asked)
    assistant.send("two")
    assistant.stop()
    model.held.set()
    waited = [i for i in assistant.items if i.kind is Kind.PERSON][1]
    assert waited.unsent and not waited.queued and not assistant.busy()
    assert conversation(assistant).waiting() == 0


def test_files_and_images_go_with_a_message(assistant, model, wait, tmp_path):
    from thzdaq_gui.assistant.attachments import Attachment, Kind as Given

    notes = tmp_path / "notes.txt"
    notes.write_text("T_rx = 50 K at 220 GHz")
    data = tmp_path / "data.bin"
    data.write_bytes(b"\0\1\2")
    given = [Attachment.of_file(notes), Attachment.of_file(data),
             Attachment.image(b"\x89PNG fake")]  # fmt: skip
    assert [a.kind for a in given] == [Given.TEXT, Given.FILE, Given.IMAGE]
    assistant.send("look", given)
    wait(lambda: not assistant.busy())
    words, image = model.asked[0]["messages"][-1]["content"]
    assert words["type"] == "text" and words["text"].startswith("look")
    assert "T_rx = 50 K at 220 GHz" in words["text"]
    assert str(data) in words["text"]
    assert image["image_url"]["url"].startswith("data:image/png;base64,")
    assert assistant.items[0].attachments == tuple(given)


def test_the_dock_wraps_long_words_and_attaches_what_is_pasted(assistant, model, wait):
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QColor, QImage
    from thzdaq_gui.chat_widgets import MessageView
    from thzdaq_gui.docks.assistant import AssistantWidget, Bubble, CallCard

    path = "/data/" + "very_long_folder_name/" * 20 + "file.json"
    model.replies = [
        calls(("read_device", {"ref": "sis_bias_1", "note": path})),
        says(f"It is in `{path}`:\n\n```\n{'x = 1; ' * 60}\n```"),
    ]
    widget = AssistantWidget(assistant)
    widget.resize(320, 600)
    widget.show()
    image = QImage(8, 8, QImage.Format_RGB32)
    image.fill(QColor("red"))
    pasted = QMimeData()
    pasted.setImageData(image)
    widget.input.insertFromMimeData(pasted)
    assert len(widget.attached) == 1 and widget.attachments.isVisible()
    widget.input.setPlainText("where is it?")
    widget.send_typed()
    assert not widget.attached and not widget.attachments.isVisible()
    wait(lambda: not assistant.busy())
    widget.tick()
    content = model.asked[0]["messages"][-1]["content"]
    assert content[1]["type"] == "image_url"
    assert all(w.minimumSizeHint().width() <= 320 for w in widget.messages.widgets())
    assert not widget.messages.horizontalScrollBar().isVisible()
    (card,) = widget.findChildren(CallCard)
    card.set_expanded(True)
    assert card.minimumSizeHint().width() <= 320
    answer = [
        b for b in widget.findChildren(Bubble) if isinstance(b.label, MessageView)
    ][0]
    assert answer.label.height() > 3 * answer.label.fontMetrics().lineSpacing()
    ring = widget.ring  # its limit not known: a bare ring
    assert (
        ring.share() is None
        and ring.accessibleName() == "Context 1 230 · limit not known"
    )
    shot(widget, "assistant_narrow")
    widget.close()


class FakeChat(Chat):
    """A chat whose turns the test tells: the view model knows a backend only
    through chat.Chat and chat.Listener."""

    def __init__(self, title: str = "Fake"):
        self.title = title
        self.started: List[Optional[Said]] = []
        self.queued: List[Said] = []
        self.stopped = 0
        self.turn = None  # the listener of the last turn started
        self.chosen = "small"
        self.levels = {}  # model -> its efforts
        self.level: Optional[str] = None
        self.limit: Optional[int] = None
        self.changed = None
        self.kept: List[Kept] = []  # what chats() finds, for any workspace
        self.listed: List[Path] = []  # the workspaces asked for
        self.holds = False  # chats() answers once the test calls held
        self.held = None  # the found of the listing held
        self.shown: Optional[Kept] = None  # current()
        self.replay = None  # the replay of the chat opened last
        self.renamed: List[tuple] = []

    def start(self, said, listener):
        self.started.append(said)
        self.turn = listener

    def queue(self, said):
        self.queued.append(said)

    def stop(self):
        self.stopped += 1

    def new_chat(self):
        self.queued.clear()
        self.shown = None

    def current(self):
        return self.shown

    def chats(self, workspace, found):
        self.listed.append(workspace)
        if self.holds:  # answered later by the test
            self.held = found
        else:
            found(list(self.kept), True)

    def open(self, chat, replay):
        self.shown, self.replay = chat, replay

    def rename(self, chat, title):
        self.renamed.append((chat.id, title))

    def close(self):
        pass

    def lab_changed(self):
        pass

    def prompt_changed(self):
        pass

    def models(self):
        return (Choice("small", "Small"), Choice("large", "Large", "more context"))

    def model(self):
        return self.chosen

    def choose(self, model):
        self.chosen = model
        self.level = next(iter(self.levels.get(model, ())), Choice("", "")).id or None
        self.changed()

    def efforts(self):
        return self.levels.get(self.chosen, ())

    def effort(self):
        return self.level

    def choose_effort(self, effort):
        self.level = effort
        self.changed()

    def context_limit(self):
        return self.limit

    def watch(self, changed):
        self.changed = changed


@pytest.fixture
def fake(session, providers, instructions):
    chat = FakeChat()
    assistant = AssistantModel(
        session, providers, instructions, CodexSettingsModel(), [chat]
    )
    yield chat, assistant
    assistant.close()


def test_what_a_chat_tells_becomes_the_items_of_its_mode(fake, wait):
    chat, assistant = fake
    busy = []
    assistant.busy_changed.connect(busy.append)
    assistant.send("hello")
    assert chat.started == [Said("hello")] and assistant.busy()
    turn = chat.turn

    def tell():  # from the chat's own thread
        turn.asking()
        turn.thought("hmm")
        turn.called(Call("c1", "read_device", {"ref": "sis_bias_1"}))
        turn.progress("c1", 1, 2)
        turn.answered("c1", "sis_bias_1: 0 V", False)
        turn.text("It is ")
        turn.text("0 V.")
        turn.usage(Used(100, 10, 4, 110))
        turn.ended(Outcome.ANSWERED, "")

    told = threading.Thread(target=tell)
    told.start()
    told.join()
    assert kinds(assistant) == [Kind.PERSON]  # told, not taken yet
    wait(lambda: not assistant.busy())
    assert kinds(assistant) == [Kind.PERSON, Kind.THOUGHT, Kind.CALL, Kind.ANSWER]
    thought, call, answer = assistant.items[1:4]
    assert thought.text == "hmm" and thought.state is State.DONE
    assert call.summary() == "read_device sis_bias_1 → done"
    assert call.text == "sis_bias_1: 0 V" and answer.text == "It is 0 V."
    assert assistant.items[-1].text.endswith(" s · 100 in · 10 out (4 reasoning)")
    assert busy == [True, False]


def test_stop_drops_what_the_stopped_turn_tells_after(fake, app):
    chat, assistant = fake
    assistant.send("hello")
    stopped = chat.turn
    stopped.text("half")
    app.processEvents()
    assistant.stop()
    assert chat.stopped == 1 and not assistant.busy()
    assert said(assistant).text == "Stopped."
    stopped.text(" and more")
    stopped.called(Call("c1", "list_devices"))
    stopped.ended(Outcome.ANSWERED, "")
    assistant.send("again")
    assert chat.started == [Said("hello"), Said("again")]
    stopped.text("late")  # while another turn runs
    chat.turn.text("Anew.")
    chat.turn.ended(Outcome.ANSWERED, "")
    app.processEvents()
    answers = [i.text for i in assistant.items if i.kind is Kind.ANSWER]
    assert answers == ["half", "Anew."] and Kind.CALL not in kinds(assistant)


def test_what_is_sent_during_a_turn_is_queued_to_the_chat_and_joins(fake, app):
    chat, assistant = fake
    assistant.send("one")
    assistant.send("two")
    assistant.send("three")
    assert chat.queued == [Said("two"), Said("three")] and len(chat.started) == 1
    two, three = assistant.items[1:3]
    assert two.queued and three.queued
    chat.turn.taken(1)  # "two" joined the turn's next step
    chat.turn.text("One and two.")
    chat.turn.ended(Outcome.ANSWERED, "")
    app.processEvents()
    # "three" came as it answered: a turn of its own answers what waits
    assert chat.started == [Said("one"), None] and assistant.busy()
    assert not two.queued and three.queued
    chat.turn.taken(1)
    chat.turn.ended(Outcome.ANSWERED, "")
    app.processEvents()
    assert not three.queued and not assistant.busy()
    assistant.send("four")
    assistant.send("five")
    chat.turn.ended(Outcome.FAILED, "the server is gone")
    app.processEvents()
    five = assistant.items[-3]
    assert five.text == "five" and five.unsent and not five.queued
    assert said(assistant).text == "the server is gone"
    assert chat.stopped == 1  # what waited in the chat is dropped


def test_a_long_kept_chat_makes_only_what_is_in_sight(fake, app, monkeypatch):
    """A kept chat of many turns opens with the widgets of its newest items
    alone, at its end; older ones are made as they scroll into sight, what
    is in sight staying put; a new width lays out only what is in sight, and
    what comes at the end stays in sight only while the person reads there."""
    from thzdaq_gui.docks import assistant as dock

    chat, assistant = fake
    made = []
    item_widget = dock.item_widget
    monkeypatch.setattr(
        dock,
        "item_widget",
        lambda item, answer, opener: made.append(item)
        or item_widget(item, answer, opener),
    )
    widget = dock.AssistantWidget(assistant)
    widget.resize(400, 500)
    widget.show()
    chat.kept = [Kept("k", "Long", time.time(), assistant.session.workspace.folder)]
    assistant.find_chats()
    app.processEvents()  # listed
    assistant.open_chat("k")
    for turn in range(200):
        chat.replay.began(Said(f"question {turn}"))
        chat.replay.called(Call(f"c{turn}", "read_device", {"ref": "sis_bias_1"}))
        chat.replay.answered(f"c{turn}", "0 V", False)
        chat.replay.text(f"answer {turn}\n\n" + "words " * (turn % 7 * 40))
        chat.replay.ended(Outcome.ANSWERED, "", 1.0)
    chat.replay.opened()
    app.processEvents()  # taken
    app.processEvents()  # its rows laid out
    items, messages = assistant.items, widget.messages
    bar = messages.verticalScrollBar()
    assert messages.count() == len(items) == 800
    assert 0 < len(made) < 20 and made[-1] is items[-1]  # the newest
    assert messages.widget(0) is None and bar.value() == bar.maximum() > 0

    newest = messages.widget(len(items) - 1)
    bar.setValue(bar.maximum() // 2)  # into the middle
    half = messages.viewport().height() // 2
    for _ in range(6):  # up: rows above made, what is in sight stays put
        # The row at the top: half a view lower it is still in sight, as a
        # row near the bottom is not (it is hidden where it was)
        row = [w for w in messages.widgets() if w.isVisible() and w.y() <= 0][-1]
        at = row.y()
        bar.setValue(bar.value() - half)
        assert row.y() == at + half
    bar.setValue(0)
    assert messages.widget(0).isVisible() and not newest.isVisible()
    assert messages.widget(len(items) - 40) is None  # never in sight
    first, laid = messages.widget(0), newest.width()
    widget.resize(360, 500)
    assert first.width() == messages.viewport().width() - 8 < laid
    assert newest.width() == laid  # laid out again once in sight

    assistant.send("and now?")  # the person reads the oldest meanwhile
    chat.turn.text("Now this.")
    app.processEvents()
    app.processEvents()
    assert bar.value() == 0 and messages.widget(len(assistant.items) - 1) is None
    widget.send("go on")  # to the end
    app.processEvents()
    assert bar.value() == bar.maximum()
    assert messages.widget(len(assistant.items) - 1).isVisible()
    widget.close()


def test_each_mode_is_a_chat_of_its_own_shown_anew_whole(
    session, providers, instructions, app, monkeypatch
):
    from thzdaq_gui.docks import assistant as dock

    first, second = FakeChat("First"), FakeChat("Second")
    assistant = AssistantModel(
        session, providers, instructions, CodexSettingsModel(), [first, second]
    )
    widget = dock.AssistantWidget(assistant)
    widget.resize(400, 600)
    widget.show()
    tabs = widget.modeTabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["First", "Second"]
    assistant.send("to the first")
    first.turn.text("First answers.")
    first.turn.ended(Outcome.ANSWERED, "")
    app.processEvents()  # taken
    app.processEvents()  # its rows laid out
    assert len(widget.messages.widgets()) == len(assistant.items) == 3
    tabs.setCurrentIndex(1)
    assert assistant.mode.chat is second and not widget.messages.count()
    assistant.send("to the second")
    assert second.started == [Said("to the second")]
    assert first.started == [Said("to the first")]
    assert not widget.stopButton.isHidden()  # the second one works
    made = []
    item_widget = dock.item_widget
    monkeypatch.setattr(
        dock,
        "item_widget",
        lambda item, answer, opener: made.append(item)
        or item_widget(item, answer, opener),
    )
    tabs.setCurrentIndex(0)
    app.processEvents()  # made in sight
    assert made == assistant.items  # a widget per item, once
    assert widget.messages.count() == 3 and widget.stopButton.isHidden()
    second.turn.text("Second answers.")  # its mode is not shown
    app.processEvents()
    assert len(widget.messages.widgets()) == 3 and len(made) == 3
    tabs.setCurrentIndex(1)
    app.processEvents()
    assert [i.kind for i in assistant.items] == [Kind.PERSON, Kind.ANSWER]
    assert widget.messages.widget(1).label.text() == "Second answers."
    assert not widget.stopButton.isHidden()
    assistant.close()
    widget.close()


def test_the_model_picker_lists_models_with_a_line_each_and_the_effort_apart(fake, app):
    from thzdaq_gui.docks.assistant import AssistantWidget

    chat, assistant = fake
    chat.levels = {"large": (Choice("low", "Low", "quick"), Choice("high", "High"))}
    widget = AssistantWidget(assistant)
    widget.resize(320, 500)
    widget.show()
    picker = widget.modelPicker
    assert picker.whole() == "Small"
    picker.click()
    popup = picker.popup
    assert popup.isVisible()
    rows = popup.rows
    assert [(row.text(), row.tip) for row in rows.values()] == [
        ("Small", ""), ("Large", "more context"),
    ]  # fmt: skip
    assert rows["small"].isChecked() and not rows["large"].isChecked()
    assert popup.efforts.isHidden()  # Small offers no efforts
    rows["large"].click()
    assert chat.chosen == "large" and not popup.isVisible()
    app.processEvents()
    assert picker.whole() == "Large · Low" and picker.toolTip() == "more context"
    picker.click()
    efforts = popup.efforts
    assert not efforts.isHidden() and list(efforts.buttons) == ["low", "high"]
    assert efforts.buttons["low"].isChecked()
    efforts.buttons["high"].click()
    assert chat.level == "high"
    app.processEvents()
    assert picker.whole() == "Large · High" and popup.rows["large"].isChecked()
    shot(popup, "assistant_model_popup")
    popup.hide()
    widget.close()


def test_the_model_picker_chooses_a_server_described_by_its_model_and_url(
    assistant, providers, model, app
):
    from thzdaq_gui.docks.assistant import AssistantWidget

    providers.save(Provider("vllm", model.url, "qwen-large", None, 32768), "other")
    widget = AssistantWidget(assistant)
    picker = widget.modelPicker
    rows = picker.popup.rows
    assert [(row.text(), row.tip) for row in rows.values()] == [
        ("local", f"qwen at {model.url}"), ("vllm", f"qwen-large at {model.url}"),
    ]  # fmt: skip
    assert picker.whole() == "local" and rows["local"].isChecked()
    rows["vllm"].click()
    assert providers.chosen().name == "vllm" and assistant.context_limit() == 32768
    app.processEvents()
    assert picker.whole() == "vllm"
    widget.close()


def test_the_ring_and_its_card_tell_the_context_and_the_tokens(fake, app):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QApplication
    from thzdaq_gui import theme
    from thzdaq_gui.docks.chat_bar import UNKNOWN
    from thzdaq_gui.docks.assistant import AssistantWidget

    chat, assistant = fake
    widget = AssistantWidget(assistant)
    widget.resize(320, 500)
    widget.show()
    ring, card = widget.ring, widget.ring.card
    at = QPointF(1, 1)
    QApplication.sendEvent(ring, QEnterEvent(at, at, at))  # hovered: the card
    assert card.hovering()
    assert ring.view.told() == [
        ["Context", "0 · limit not known"],
        ["This answer", *[UNKNOWN] * 4],
        ["This chat", *[UNKNOWN] * 4],
    ]
    QApplication.sendEvent(ring, QEvent(QEvent.Leave))
    assert not card.isVisible()
    assistant.send("one")  # two steps; the server tells no cached tokens
    for used in (Used(1200, 30, 0, 1230), Used(1300, 40, 10, 1340)):
        chat.turn.asking()
        chat.turn.usage(used)
    chat.turn.ended(Outcome.ANSWERED, "")
    app.processEvents()
    assert assistant.items[-1].text.endswith(
        " s · 2 steps · 2.5k in · 70 out (10 reasoning)"
    )
    chat.limit = 272000  # the model's limit is told
    chat.changed()
    assistant.send("two")  # the context is the last step's, not the sum
    chat.turn.usage(Used(46200, 100, 20, 46300, cached=40000))
    chat.turn.ended(Outcome.ANSWERED, "")
    app.processEvents()
    assert ring.share() == pytest.approx(46300 / 272000) and ring.color() == theme.MUTED
    ring.clicked.emit()  # clicked: the card stays until a click elsewhere
    assert card.isVisible() and not card.hovering()
    assert ring.view.told() == [
        ["Context", "46 300 / 272 000 · 17%"],
        ["This answer", "46 200", "40 000", "100", "20"],
        ["This chat", "48 700", "40 000", "170", "30"],
    ]
    stats = assistant.items[-1].text
    assert stats.endswith(" s · 46.2k in (40.0k cached) · 100 out (20 reasoning)")
    shot(card, "assistant_usage_card")
    chat.turn = None
    assistant.send("three")
    chat.turn.usage(Used(context=250000))  # near full: red
    chat.turn.ended(Outcome.ANSWERED, "")
    app.processEvents()
    assert ring.color() == theme.BAD
    assert ring.view.told()[0] == ["Context", "250 000 / 272 000 · 92%"]
    shot(widget, "assistant_bar")
    card.hide()
    widget.close()
