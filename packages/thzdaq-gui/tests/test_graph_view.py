"""A graph as people see it: colours of its curves (a curve keeps the colour it
got, a new one never repeats a colour on its graph while the palette has a free
one) and the values next to the mouse."""

from PySide6.QtCore import QPointF, Qt
from thzdaq_api.measurements import PlotInfo
from thzdaq_gui import theme
from thzdaq_gui.graphs import Axis, GraphWidget, MapGraphWidget, close_views


def closed(graph):
    """Closed as a dock closes it: its views first (a map's colour bar holds
    a plain QGraphicsPixmapItem the collector must not free with the scene)."""
    close_views(graph)
    graph.close()


def colors(graph):
    return {
        key: item.opts["pen"].color().name().lower()
        for key, item in graph.items.items()
    }


def test_a_new_curve_after_a_removed_one_takes_a_colour_not_on_the_graph(app):
    graph = GraphWidget("P-t", Axis(), Axis())
    for n in range(3):
        graph.append(n, f"curve {n}", 0.0, 1.0)
    graph.remove(0)  # the first colour is free again
    before = colors(graph)
    graph.append(3, "curve 3", 0.0, 1.0)
    assert colors(graph)[1] == before[1] and colors(graph)[2] == before[2]
    assert len(set(colors(graph).values())) == 3
    assert colors(graph)[3] == theme.COLORS[0].lower()
    graph.close()


def hover(widget, view, plot, x, y):
    """The mouse over a point of the plot, in its coordinates."""
    position = plot.getViewBox().mapViewToScene(QPointF(x, y))
    view.scene().sigMouseMoved.emit(position)


def test_values_next_to_the_mouse_in_the_units_of_the_axes(app):
    graph = GraphWidget("I-V", Axis("Voltage, mV"), Axis("Current", "A"))
    graph.resize(500, 400)
    graph.show()
    plot = graph.plot.getPlotItem()
    plot.setXRange(0, 5, padding=0)
    plot.setYRange(0, 2e-4, padding=0)
    app.processEvents()
    hover(graph, graph.plot, plot, 2.5, 1e-4)
    assert graph.cursor.text() == "x = 2.5 mV\ny = 100 µA"
    # Off the plot's area (over an axis) it is gone
    graph.plot.scene().sigMouseMoved.emit(QPointF(1, 1))
    assert graph.cursor.text() == ""
    graph.close()


def test_a_map_shows_z_of_the_cell_under_the_mouse(app):
    spec = PlotInfo(
        "tn", "Tn", "map", "a", "b", x_label="SIS1, mV", y_label="SIS2, mV",
        kind="map", z="tn", z_label="K",
    )  # fmt: skip
    graph = MapGraphWidget(spec)
    graph.resize(500, 400)
    graph.show()
    for a in (1.0, 2.0):
        for b in (1.0, 2.0):
            graph.add_record({"a": a, "b": b, "tn": 10 * a + b})
    plot = graph.cursor.plot
    plot.setXRange(0, 3, padding=0)
    plot.setYRange(0, 3, padding=0)
    app.processEvents()
    hover(graph, graph.view, plot, 2.1, 0.9)
    assert graph.cursor.text() == "x = 2.1 mV\ny = 0.9 mV\nz = 21 K"
    hover(graph, graph.view, plot, 0.2, 0.2)  # no cell there
    assert graph.cursor.text() == "x = 0.2 mV\ny = 0.2 mV"
    closed(graph)


def ring(graph):
    """Where the map marks the cell measured last."""
    xs, ys = graph.current.getData()
    return list(zip(xs, ys))


def test_a_map_marks_the_cell_measured_last_while_its_run_goes(app):
    spec = PlotInfo(
        "tn", "Tn", "map", "a", "b", x_label="SIS1, mV", y_label="SIS2, mV",
        kind="map", z="tn", z_label="K",
    )  # fmt: skip
    graph = MapGraphWidget(spec)
    graph.add_record({"a": 1.0, "b": 1.0, "tn": 11.0}, live=True)
    graph.add_record({"a": 2.0, "b": 1.0, "tn": 21.0}, live=True)
    assert ring(graph) == [(2.0, 1.0)]
    graph.end()
    assert ring(graph) == []
    graph.add_record({"a": 1.0, "b": 2.0, "tn": 12.0})  # of a saved file
    assert ring(graph) == []
    graph.add_record({"a": 2.0, "b": 2.0, "tn": 22.0}, live=True)
    graph.btnClear.click()
    assert graph.empty() and ring(graph) == []
    closed(graph)


def tn_map(**options) -> MapGraphWidget:
    spec = PlotInfo(
        "tn", "Tn", "map", "a", "b", kind="map", z="tn", z_label="K",
    )  # fmt: skip
    return MapGraphWidget(spec, **options)


def test_a_map_shows_a_histogram_of_its_values_beside_a_fixed_colour_map(app):
    import pyqtgraph as pg

    graph = tn_map()
    graph.show_records(
        {"a": a, "b": 1.0, "tn": tn}
        for a, tn in ((1.0, 30.0), (2.0, 50.0), (3.0, float("nan")))
    )
    (scale,) = [
        i for i in graph.view.scene().items() if isinstance(i, pg.HistogramLUTItem)
    ]
    edges, counts = scale.plot.getData()
    assert counts.sum() == 2  # the finite values
    assert edges.min() == 30.0 and edges.max() == 50.0
    # Its colour map is the theme's and stays: no ticks to drag, no clicks
    gradient = scale.gradient
    assert gradient.ticks and not any(tick.isVisible() for tick in gradient.ticks)
    assert gradient.acceptedMouseButtons() == Qt.NoButton and not gradient.allowAdd
    stops = gradient.colorMap().getColors(mode="qcolor")
    turbo = pg.colormap.get(theme.COLOR_MAP).getColors(mode="qcolor")
    assert stops[0] == turbo[0] and stops[-1] == turbo[-1]
    assert graph.levels() == (30.0, 50.0)  # fitted to the measurement
    assert tuple(graph.image.getLevels()) == (30.0, 50.0)
    assert not hasattr(graph, "btnDelete")  # a built-in plot's map stays
    closed(graph)


def test_a_maps_levels_stay_while_cells_come_in_until_auto(app):
    graph = tn_map()
    graph.add_record({"a": 1.0, "b": 1.0, "tn": 40.0}, live=True)
    low, high = graph.levels()
    assert low < 40.0 < high  # one value: a span around it
    for a in (2.0, 3.0, 4.0):
        graph.add_record({"a": a, "b": 1.0, "tn": 10.0 * a}, live=True)
    assert graph.levels() == (low, high)  # not refitted per cell
    # A person drags the region: the colours span it, and keep it
    graph.scale.region.setRegion((15.0, 35.0))
    assert tuple(graph.image.getLevels()) == (15.0, 35.0)
    graph.add_record({"a": 5.0, "b": 1.0, "tn": 90.0}, live=True)
    assert graph.levels() == (15.0, 35.0)
    graph.btnLevels.click()  # Auto: the values on the map now
    assert graph.levels() == (20.0, 90.0)
    assert tuple(graph.image.getLevels()) == (20.0, 90.0)
    # Clear forgets the levels with the cells: the next values are fitted
    graph.btnClear.click()
    edges, counts = graph.scale.plot.getData()
    assert graph.empty() and (counts is None or not len(counts))
    graph.add_record({"a": 1.0, "b": 1.0, "tn": 100.0})
    graph.add_record({"a": 2.0, "b": 1.0, "tn": 200.0})
    assert graph.levels()[0] < 100.0 < graph.levels()[1] < 200.0
    closed(graph)


def test_a_saved_measurement_fits_the_levels_to_all_its_cells(app):
    graph = tn_map()
    graph.add_record({"a": 1.0, "b": 1.0, "tn": 500.0})
    graph.show_records([{"a": a, "b": 1.0, "tn": 10.0 * a} for a in (1.0, 2.0, 3.0)])
    assert graph.levels() == (10.0, 30.0)
    xs, _, _ = graph.grid()
    assert xs == [1.0, 2.0, 3.0]  # in place of what it showed
    # Its cells told again (a run's snapshot): the levels a person chose stay
    graph.scale.region.setRegion((12.0, 18.0))
    graph.remove_cells()
    graph.add_record({"a": 1.0, "b": 1.0, "tn": 10.0})
    assert graph.levels() == (12.0, 18.0)
    closed(graph)
