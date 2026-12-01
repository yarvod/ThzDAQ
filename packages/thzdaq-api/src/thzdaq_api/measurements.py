"""Procedures and the measurements running in the daemon."""

import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

import msgspec

from thzdaq_api.devices import DeviceInfo, Prefix, Value
from thzdaq_api.measurement_file import PLOTS, Measurement
from thzdaq_api.operation import Operation, Rights
from thzdaq_api.procedures import current_name

DATA = "data"  # the folder of a workspace that holds its measurements
PLANNED = "planned"  # a run as a dry run of start_measurement says it would go

# Items of a list parameter typed as text: "4, 6; 8"
LIST_SEPARATORS = re.compile(r"[,;\s]+")


def split_list(text: str) -> List[str]:
    """ "4, 6; 8" -> ["4", "6", "8"]"""
    return [item for item in LIST_SEPARATORS.split(str(text).strip()) if item]


class Condition(msgspec.Struct, frozen=True):
    """Holds while the parameter named has one of the values (as JSON)."""

    parameter: str
    values: Tuple[Any, ...]

    def holds(self, values: Mapping[str, Any]) -> bool:
        return values.get(self.parameter) in self.values

    def __str__(self) -> str:
        """hot_cold=true; detector=spectrum|power_meter"""
        shown = "|".join(
            json.dumps(v) if isinstance(v, bool) else f"{v}" for v in self.values
        )
        return f"{self.parameter}={shown}"


class ParameterInfo(msgspec.Struct, frozen=True):
    """A parameter of a procedure; values in SI units, shown in display units
    (value / display_scale). A form shows it under its group, and only while
    all of shown_if hold (hot and cold load with hot/cold on): otherwise the
    run does not use it."""

    name: str
    label: str
    kind: str  # float, int, bool, choice, sweep, float_list, string_list, ...
    unit: str = ""
    display_unit: str = ""
    display_scale: float = 1.0
    default: Any = None  # as JSON: a sweep is {start, stop, points}
    required: bool = False
    help: str = ""
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    choices: Tuple[Any, ...] = ()
    max_points: Optional[int] = None  # of a sweep
    group: str = ""  # the title of the part of a form it is in
    shown_if: Tuple[Condition, ...] = ()

    def shown(self, values: Mapping[str, Any]) -> bool:
        """Used with the parameters' values (as JSON) given."""
        return all(condition.holds(values) for condition in self.shown_if)

    def used_when(self) -> str:
        """Its conditions as text: "hot_cold=true"; empty when it is always used."""
        return ", ".join(f"{condition}" for condition in self.shown_if)

    def typed(self, value: Any) -> str:
        """A value as people type it (typed): in the display unit, a sweep
        start:stop:points, a list comma separated."""
        scale = self.display_scale
        if value is None:
            return "--"
        if isinstance(value, dict):
            return f"{value['start'] / scale:g}:{value['stop'] / scale:g}:{value['points']}"
        if isinstance(value, list):
            return ", ".join(self.typed(item) for item in value)
        if isinstance(value, float):
            return f"{value / scale:g}"
        return f"{value}"


class SlotInfo(msgspec.Struct, frozen=True):
    """A device a procedure needs, by the capabilities it must have (none: any
    device)."""

    name: str
    title: str
    capabilities: Tuple[str, ...]
    # The device kind preferred: sis_bias, or the type of an instrument
    # (generic: one without a driver of its own)
    kind: Optional[str] = None

    def suits(self, device: DeviceInfo) -> bool:
        return set(self.capabilities) <= set(device.capabilities)

    def candidates(self, devices: Iterable[DeviceInfo]) -> List[DeviceInfo]:
        """Devices that suit it; only those of the preferred kind when there
        are any (a SIS bias slot lists SIS biases, not every supply channel)."""
        suitable = [device for device in devices if self.suits(device)]
        preferred = [d for d in suitable if self.kind in (d.kind, d.type)]
        return preferred or suitable


def fill_slots(
    slots: Iterable[SlotInfo], bench: Iterable[DeviceInfo], given: Mapping[str, str]
) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    """The devices given, and for a slot without one the only device that
    suits it; besides, the slots several devices suit, with those devices."""
    devices, choices = dict(given), {}
    bench = list(bench)
    for slot in slots:
        if slot.name in devices:
            continue
        suitable = [device.ref for device in slot.candidates(bench)]
        if len(suitable) == 1:
            devices[slot.name] = suitable[0]
        elif suitable:
            choices[slot.name] = suitable
    return devices, choices


GroupKey = Tuple[Any, ...]
LABEL_UNIT = ", "  # "Voltage, V": the unit of an axis after its title
CAPTION_GAP = "   "  # "p–t   Pressure (time)": the symbols, then the words


def plot_caption(symbols: str, words: str) -> str:
    """What people read as a graph's name: ("p–t", "Pressure (time)") ->
    "p–t   Pressure (time)"."""
    return f"{symbols}{CAPTION_GAP}{words}"


def unit_of(label: str) -> str:
    """ "Voltage, V" -> "V"; "" for a label without a unit."""
    title, separator, unit = label.rpartition(LABEL_UNIT)
    return unit if separator else ""


class PlotInfo(msgspec.Struct, frozen=True):
    """A plot of the records of one table, independent of any plotting library.

    Values in records are SI; x_scale / y_scale convert them for display
    (value / scale), e.g. x_scale=1e9 shows Hz as GHz. Records with different
    values of the group_by keys form separate curves; kind="map" draws z over
    x and y. A procedure declares its plots so; a viewer draws them so.

    title names the graph it is drawn in: layouts, into= of scripts and files
    hold it, so it never changes. caption is what people read as the graph's
    name (plot_caption: its quantities' symbols and what they are), free to
    change; empty: the title.
    """

    key: str
    title: str
    table: str
    x: str
    y: str
    x_label: str = ""
    y_label: str = ""
    x_scale: float = 1.0
    y_scale: float = 1.0
    group_by: Tuple[str, ...] = ()
    kind: str = "line"  # line, scatter or map (z over x and y)
    z: Optional[str] = None
    z_label: str = ""
    z_scale: float = 1.0
    analysis: Optional[str] = None  # an analysis a viewer may offer: iv
    # Only records with these values: (("plot", "P-t"),) in a monitor table
    where: Tuple[Tuple[str, Any], ...] = ()
    # The graph of a window it is drawn into (its title), with the curves of
    # other measurements; None, or a graph there is not or of other units:
    # a graph of its own
    into: Optional[str] = None
    caption: str = ""

    def shown_title(self) -> str:
        """The graph's name as people read it."""
        return self.caption or self.title

    def accepts(self, record: Mapping[str, Any]) -> bool:
        return all(record.get(key) == value for key, value in self.where)

    def group_key(self, record: Mapping[str, Any]) -> GroupKey:
        return tuple(record.get(key) for key in self.group_by)

    def label(self, group: GroupKey) -> str:
        return " ".join(f"{value}" for value in group if value is not None)

    def units(self) -> Tuple[str, str]:
        """The units of its axes, by their labels ("Voltage, V" -> V)."""
        return unit_of(self.x_label), unit_of(self.y_label)

    def point(self, record: Mapping[str, Any]) -> Optional[Tuple[float, ...]]:
        """Display coordinates of a record, None when a value is missing."""
        if not self.accepts(record):
            return None
        keys = (self.x, self.y) + ((self.z,) if self.kind == "map" else ())
        scales = (self.x_scale, self.y_scale) + (
            (self.z_scale,) if self.kind == "map" else ()
        )
        values = []
        for key, scale in zip(keys, scales):
            value = record.get(key)
            if value is None:
                return None
            values.append(value / scale)
        return tuple(values)

    def curves(
        self, records: Iterable[Mapping[str, Any]]
    ) -> Dict[GroupKey, List[Tuple[float, ...]]]:
        """Points per group in record order."""
        result: Dict[GroupKey, List[Tuple[float, ...]]] = {}
        for record in records:
            point = self.point(record)
            if point is not None:
                result.setdefault(self.group_key(record), []).append(point)
        return result


class ProcedureSummary(msgspec.Struct, frozen=True):
    name: str
    title: str
    description: str
    plots: Tuple[PlotInfo, ...] = ()  # every plot it may fill
    # Why the bench's own measurement (custom.<name>) cannot run: its script
    # is not described (a syntax error, a declaration after connect()), with
    # its traceback; empty when it can
    error: str = ""


def kept_plots(measurement: Measurement) -> Tuple[PlotInfo, ...]:
    """The plots a measurement keeps with it (none in files written before)."""
    return tuple(msgspec.convert(plot, PlotInfo) for plot in measurement.plots or ())


def saved_plots(
    measurement: Measurement, procedures: Iterable[ProcedureSummary]
) -> Tuple[PlotInfo, ...]:
    """The plots a saved measurement is drawn with: those its file keeps; of
    a file written before, those of its procedure (list_procedures, by its
    name now), then those it added while it ran (a script's m.plot)."""
    if measurement.plots is not None:
        return kept_plots(measurement)
    name = current_name(measurement.procedure)
    own = next((p.plots for p in procedures if p.name == name), ())
    added = measurement.metadata.get(PLOTS, ())
    return tuple(own) + tuple(msgspec.convert(plot, PlotInfo) for plot in added)


class ProcedureInfo(msgspec.Struct, frozen=True):
    """A procedure as a run with the parameters (and devices) described goes:
    the slots it needs, the plots it fills, its steps (None: no end known) and
    the seconds of x its live plots keep (None: all of it)."""

    name: str
    title: str
    description: str
    parameters: Tuple[ParameterInfo, ...]
    slots: Tuple[SlotInfo, ...]
    plots: Tuple[PlotInfo, ...]
    steps: Optional[int] = None
    plot_window: Optional[float] = None
    # How to measure with it: what to do first, what to look at in the result
    guide: str = ""


class RunInfo(msgspec.Struct, frozen=True):
    """A measurement started in the daemon: running or how it ended."""

    id: int
    procedure: str
    title: str
    status: str  # running, completed, cancelled, failed; planned for a dry run
    devices: Dict[str, str]  # slot -> device
    origin: str  # who started it
    comment: str = ""
    done: int = 0
    total: Optional[int] = None  # steps; None: no end known
    started: str = ""
    finished: Optional[str] = None
    error: Optional[str] = None
    path: Optional[str] = None  # the file it is saved in
    workspace: Optional[str] = None  # the folder whose data/ holds it
    # Conflicts accepted with share, as the measurement notes them
    conflicts: Tuple[Dict[str, Any], ...] = ()


class ListProcedures(Operation[Tuple[ProcedureSummary, ...]]):
    """Every procedure the bench can run, with what it measures."""


class DescribeProcedure(Operation[ProcedureInfo]):
    """A procedure's parameters (units, defaults, limits), the devices it needs,
    its plots and steps. Slots, plots and steps depend on the parameters, a
    monitor's plots on its devices (the units they read): pass them to see
    those of a run. Invalid parameters are refused, each one named."""

    procedure: str
    parameters: Dict[str, Any] = {}
    devices: Dict[str, str] = {}  # slot -> device
    typed: Dict[str, str] = {}  # parameters as people type them, as in start


class StartMeasurement(Operation[RunInfo]):
    """Start a procedure. parameters in SI units as describe_procedure lists
    them (a sweep: {"start", "stop", "points"}); devices maps slots to device
    refs. Returns at once; wait_measurement follows it. A device another
    measurement sweeps (or one this one sweeps that another uses) is a
    conflict unless share is true; both measurements record it. workspace is
    the folder of the experiment: the file goes to its data/ (the daemon's own
    folder when not given). dry_run checks all a start checks (parameters,
    devices, the limits of what it sets, conflicts) without opening an
    instrument or writing a file, and returns the run it would be, planned,
    with number 0. typed gives parameters as people type them, in the units
    they are shown in: a sweep as start:stop:points ("0:7:351" for mV), a list
    comma separated; the daemon parses them."""

    rights = Rights.RUN
    procedure: str
    parameters: Dict[str, Any] = {}
    devices: Dict[str, str] = {}
    comment: str = ""
    share: bool = False
    workspace: Optional[str] = None
    dry_run: bool = False
    typed: Dict[str, str] = {}


class ListRuns(Operation[Tuple[RunInfo, ...]]):
    """Measurements started in the daemon: those running and those that ended
    lately."""


class RunSnapshot(msgspec.Struct, frozen=True):
    """The published state of a run; follow events after seq to continue it.

    Rows use the same value encoding as MeasurementRecords. Pending batches
    are excluded: they will arrive in events after this snapshot. previews:
    the latest preview of each table (MeasurementPreview), while it runs.
    """

    run: RunInfo
    plots: Tuple[PlotInfo, ...]
    rows: Dict[str, Tuple[Dict[str, Any], ...]]
    seq: int
    previews: Dict[str, Tuple[Dict[str, Any], ...]] = {}


class GetRunSnapshot(Operation[RunSnapshot]):
    """Catch up with a running or recently finished measurement, including
    its published records and the plots of this particular run."""

    id: int


class WaitMeasurement(Operation[RunInfo]):
    """Wait until a measurement ends, at most `timeout` seconds (up to 60);
    returns how it stands. Call again while it runs."""

    long = True
    id: int
    timeout: float = 30.0


class CancelMeasurement(Operation[RunInfo]):
    """Stop a measurement: it ends after the step it is in and restores what
    it changed."""

    rights = Rights.STOP
    id: int


class ColumnSummary(msgspec.Struct, frozen=True):
    """A column of a table: what it holds and the range of its numbers (SI)."""

    key: str
    title: str
    unit: str = ""
    minimum: Optional[float] = None  # None when it holds no number
    maximum: Optional[float] = None
    prefixes: Tuple[Prefix, ...] = ()  # to show it in

    @property
    def label(self) -> str:
        return f"{self.title}, {self.unit}" if self.unit else self.title


class TableSummary(msgspec.Struct, frozen=True):
    name: str
    title: str
    records: int
    columns: Tuple[ColumnSummary, ...]


class MeasurementSummary(msgspec.Struct, frozen=True):
    """What a measurement holds, without its arrays: each table with its number
    of records and the range of each column, the results that are single
    values, and the length of those that are lists (the file has them). Its
    parameters as the run took them, in SI (describe_procedure gives units)."""

    run: RunInfo
    tables: Tuple[TableSummary, ...]
    parameters: Dict[str, Any] = {}
    results: Dict[str, Value] = {}
    series: Dict[str, int] = {}  # a list result -> its length


class SummarizeMeasurement(Operation[MeasurementSummary]):
    """What a running or ended measurement holds so far, without its arrays:
    the records of each table, the range of each column with its unit, and its
    results. The full data are in its file (run.path)."""

    id: int


ROWS = 200  # the records read_measurement gives unless asked for another number
MAX_ROWS = 2000  # the most it gives at once


def thinned(records: int, limit: int) -> Tuple[int, List[int]]:
    """Which of so many records to give when at most limit (2 or more) may go:
    every step-th from the first, and the last; (step, their indices)."""
    if records <= limit:
        return 1, list(range(records))
    step = -(-(records - 1) // (limit - 1))  # rounded up
    kept = list(range(0, records, step))
    if kept[-1] != records - 1:
        kept.append(records - 1)
    return step, kept


class MeasurementRows(msgspec.Struct, frozen=True):
    """Records of one table of a measurement, each row its values in the order
    of columns, in SI, encoded as records travel (a number not finite as
    {"__float__": "nan"}, a complex one as {"__complex__": [re, im]}). Of a
    table longer than asked, every step-th record from the first, and the last
    (thinned); records counts them all."""

    run: RunInfo
    table: str
    title: str
    columns: Tuple[ColumnSummary, ...]
    rows: Tuple[Tuple[Any, ...], ...]
    records: int
    step: int = 1


class ReadMeasurement(Operation[MeasurementRows]):
    """The records of a running or ended measurement, to look at its data
    yourself: one table (when none is named, its only one), the columns named
    (none: every one), at most limit rows (up to 2000). A longer table is
    thinned evenly from its first record to its last. Values are in SI with
    the unit of each column; summarize_measurement tells the tables and the
    columns first."""

    id: int
    table: Optional[str] = None
    columns: Tuple[str, ...] = ()
    limit: int = ROWS


class SetComment(Operation[None]):
    """The comment of a measurement, by its file: a running one keeps it and
    saves it with its data; a file that ended is written with it."""

    rights = Rights.RUN
    path: str
    comment: str


class AbortMeasurement(Operation[RunInfo]):
    """Stop a measurement that waits for a device that does not answer: breaks
    the connections of its devices (they reconnect on the next command)."""

    rights = Rights.STOP
    id: int
