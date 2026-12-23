"""Job plumbing: parameter handling, bbox shape, progress and cancellation."""

import re
import threading

import pytest

from cameo_helper import driver, jobs, simulator


def test_unknown_params_are_ignored():
    """An older helper must not fall over on a field a newer panel sends."""
    params = jobs.CutParams.from_dict(
        {"paths": [[(0, 0), (1, 1)]], "passes": 2, "future_option": True}
    )

    assert params.passes == 2
    assert not hasattr(params, "future_option")


def test_validation_rejects_nonsense():
    with pytest.raises(ValueError, match="passes"):
        jobs.CutParams(paths=[[(0, 0), (1, 1)]], passes=0).validate()
    with pytest.raises(ValueError, match="end_position"):
        jobs.CutParams(paths=[[(0, 0), (1, 1)]], end_position="sideways").validate()
    with pytest.raises(ValueError, match="media_width"):
        jobs.CutParams(paths=[[(0, 0), (1, 1)]], media_width=0).validate()


def test_bbox_is_flattened(square):
    result = jobs.run_cut(jobs.CutParams(paths=square, dry_run=True))

    # The driver's own nested shape must not leak through.
    assert "bbox" not in result.bbox
    assert result.bbox["llx"] == pytest.approx(10.0)
    assert result.bbox["urx"] == pytest.approx(30.0)
    assert result.bbox["width_mm"] == pytest.approx(20.0)
    assert result.bbox["height_mm"] == pytest.approx(20.0)


def test_flatten_bbox_tolerates_missing_data():
    """A cancelled or empty job returns no usable extents rather than KeyError."""
    assert jobs._flatten_bbox(None) == {}
    assert jobs._flatten_bbox({}) == {}
    assert jobs._flatten_bbox({"bbox": {"only": False}}) == {}


def test_progress_callback_is_forwarded(square, monkeypatch):
    """The callback the driver invokes must reach our caller unchanged.

    The driver only reports progress from inside its USB write loop, which a dry
    run skips, so the callback is exercised directly here rather than by cutting.
    """
    seen = []
    captured = {}

    original = jobs.driver.SilhouetteCameo

    def capture(*args, **kwargs):
        captured["progress_cb"] = kwargs.get("progress_cb")
        return original(*args, **kwargs)

    monkeypatch.setattr(jobs.driver, "SilhouetteCameo", capture)
    jobs.run_cut(
        jobs.CutParams(paths=square, dry_run=True),
        progress_cb=lambda done, total, flags: seen.append((done, total, flags)),
    )

    # The job itself now reports real progress (see the patch in
    # cameo_helper.patches), so isolate the manual call from those.
    seen.clear()
    captured["progress_cb"](32, 128, "t")
    assert seen == [(32, 128, "t")]


def test_cancellation_raises_out_of_the_callback(square, monkeypatch):
    """A set cancel event must abort the plot via the progress callback."""
    captured = {}
    original = jobs.driver.SilhouetteCameo

    def capture(*args, **kwargs):
        captured["progress_cb"] = kwargs.get("progress_cb")
        return original(*args, **kwargs)

    monkeypatch.setattr(jobs.driver, "SilhouetteCameo", capture)

    event = threading.Event()
    jobs.run_cut(jobs.CutParams(paths=square, dry_run=True), cancel_event=event)

    event.set()
    with pytest.raises(jobs.JobCancelled):
        captured["progress_cb"](1, 100, "")


def _long_design(count=300):
    return [[(10.0, 10.0 + i * 0.4), (100.0, 10.0 + i * 0.4)] for i in range(count)]


def test_progress_is_reported_while_plotting():
    """Regression: progress was never reported for the actual cut.

    plot() sends geometry via safe_write in <=1024-byte packets, but write()
    only reported from a 4096-byte chunk loop that also skipped its first pass —
    so a packet produced exactly one iteration with o == 0 and no callback ever
    fired. The bar sat still for the whole job. See cameo_helper.patches.
    """
    events = []
    jobs.run_cut(
        jobs.CutParams(paths=_long_design(), dry_run=True),
        progress_cb=lambda done, total, flags: events.append((done, total)),
    )

    assert len(events) > 1, "no progress reported during the plot"


def test_progress_is_monotonic_and_bounded():
    """A bar that jumps backwards or past 100% reads as broken.

    safe_write polls the device between packets, and those status queries go
    through write() too — counting them pushed `done` past `total`.
    """
    events = []
    jobs.run_cut(
        jobs.CutParams(paths=_long_design(), dry_run=True),
        progress_cb=lambda done, total, flags: events.append((done, total)),
    )

    done = [d for d, _ in events]
    assert done == sorted(done), f"progress went backwards: {done}"
    assert all(d <= t for d, t in events), f"progress exceeded total: {events}"
    assert events[-1][0] == events[-1][1], "did not finish at 100%"


def test_cancel_stops_the_job_partway():
    """Cancel must actually stop sending, not just set a flag at the end."""
    full = jobs.run_cut(jobs.CutParams(paths=_long_design(), dry_run=True))

    cancel = threading.Event()
    cancel.set()
    cancelled = jobs.run_cut(
        jobs.CutParams(paths=_long_design(), dry_run=True), cancel_event=cancel
    )

    assert cancelled.cancelled is True
    assert len(cancelled.transcript) < len(full.transcript), (
        "cancelling sent as many bytes as a full job — it did not stop early"
    )


def test_pen_is_inferred_from_the_media_preset():
    """Media 113 is a pen, and MatFree must be told before it reorders.

    The driver infers this in setup(), which runs after the strategy. Coercing
    an unset value would make MatFree extend every stroke by its 0.2mm blade
    overshoot — correct for a blade, visible ink past the corners for a pen.
    """
    assert _pen_for(media=113) is True
    assert _pen_for(media=132) is False

    # An explicit setting always wins over the media default.
    assert _pen_for(media=113, pen=False) is False
    assert _pen_for(media=132, pen=True) is True


def _pen_for(media, pen=None):
    return jobs._resolve_pen(jobs.CutParams(paths=[[(0, 0), (1, 1)]], media=media, pen=pen))


def test_pen_media_suppresses_matless_overshoot():
    """The user-visible consequence of the pen inference above."""
    shapes = [
        [(10.0, 10.0), (30.0, 10.0), (30.0, 30.0), (10.0, 30.0), (10.0, 10.0)],
        [(50.0, 50.0), (70.0, 50.0), (60.0, 70.0), (50.0, 50.0)],
    ]
    blade = jobs.run_cut(
        jobs.CutParams(paths=shapes, dry_run=True, matless=True, media=132)
    )
    pen = jobs.run_cut(
        jobs.CutParams(paths=shapes, dry_run=True, matless=True, media=113)
    )

    blade_w = blade.bbox["width_mm"]
    pen_w = pen.bbox["width_mm"]
    assert pen_w < blade_w, (
        f"pen media should not overshoot: pen {pen_w} vs blade {blade_w}"
    )


def test_paths_accept_lists_as_well_as_tuples():
    """JSON gives lists; the driver wants points it can index. Both must work."""
    result = jobs.run_cut(
        jobs.CutParams(paths=[[[10, 10], [30, 10], [30, 30]]], dry_run=True)
    )

    assert result.path_count == 1
    assert result.point_count == 3


def test_extra_point_components_are_tolerated():
    """MatFree emits [x, y, attrs]; only the coordinates should be used."""
    paths = [[[10, 10, {"sharp": True}], [30, 10, {}], [30, 30, {}]]]
    result = jobs.run_cut(jobs.CutParams(paths=paths, dry_run=True))

    assert result.bbox["width_mm"] == pytest.approx(20.0)


def test_mirror_flips_the_design_where_it_is():
    """Heat-transfer vinyl is cut back to front; the design must not move."""
    flag = [[(10.0, 10.0), (50.0, 10.0), (10.0, 30.0), (10.0, 10.0)]]

    result = jobs.run_cut(jobs.CutParams(paths=flag, dry_run=True, mirror=True))

    decoded = simulator.parse(result.transcript)
    assert decoded.bbox() == pytest.approx((10.0, 10.0, 50.0, 30.0))
    # The upright edge was on the left; now it is on the right.
    assert [list(p) for p in decoded.paths[0]] == [
        pytest.approx([x, y]) for x, y in [(50, 10), (10, 10), (50, 30), (50, 10)]
    ]


def test_mirror_is_off_unless_asked_for(square):
    plain = jobs.run_cut(jobs.CutParams(paths=square, dry_run=True))
    explicit = jobs.run_cut(jobs.CutParams(paths=square, dry_run=True, mirror=False))

    assert plain.transcript == explicit.transcript


OFF_THE_EDGE = [[(-5.0, 10.0), (20.0, 10.0), (20.0, 30.0)]]


def test_points_outside_the_cutting_area_are_counted(square):
    inside = jobs.run_cut(jobs.CutParams(paths=square, dry_run=True))
    outside = jobs.run_cut(jobs.CutParams(paths=OFF_THE_EDGE, dry_run=True))

    assert inside.clipped_points == 0
    assert outside.clipped_points == 1


def test_a_clipped_job_can_be_refused_before_the_machine_is_touched():
    """With no cutter attached a real send fails on finding the device, so
    getting ClippedError instead shows the check comes first."""
    params = jobs.CutParams(paths=OFF_THE_EDGE, refuse_clipped=True)

    with pytest.raises(jobs.ClippedError):
        jobs.run_cut(params)


def test_refusing_does_not_get_in_the_way_of_simulating():
    result = jobs.run_cut(
        jobs.CutParams(paths=OFF_THE_EDGE, refuse_clipped=True, dry_run=True)
    )

    assert result.clipped_points == 1


@pytest.mark.parametrize(
    "model", driver.device_catalog(), ids=lambda model: model["name"]
)
def test_the_slider_limits_are_what_the_cutter_receives(model, square):
    """The panel's sliders stop at these values. If the driver clamped lower, or
    would accept more, a slider would be lying about what the machine gets."""
    limits = model["tool_limits"]

    def sent(speed, pressure):
        result = jobs.run_cut(
            jobs.CutParams(
                paths=square, dry_run=True, force_hardware=model["name"],
                speed=speed, pressure=pressure,
            )
        )
        commands = result.transcript.decode("latin-1").split("\x03")

        def last(prefix):
            found = [re.match(prefix + r"(\d+)", c) for c in commands]
            return [int(m.group(1)) for m in found if m][-1]

        return last("!"), last("FX")

    low = (limits["speed"][0], limits["pressure"][0])
    high = (limits["speed"][1], limits["pressure"][1])

    assert sent(*low) == low
    assert sent(*high) == high
    assert sent(high[0] + 1, high[1] + 1) == high


#: Models with no motorised blade adjustment.
NO_AUTOBLADE = {
    "Silhouette_Cameo", "Silhouette_Cameo2", "Silhouette_Portrait",
    "Silhouette_Portrait2", "Craft_Robo_CC200-20", "Craft_Robo_CC300-20",
    "Silhouette_SD_1", "Silhouette_SD_2",
}


def _depth_commands(square, **params):
    result = jobs.run_cut(jobs.CutParams(paths=square, dry_run=True, **params))
    commands = result.transcript.decode("latin-1").split("\x03")
    return [c for c in commands if c.startswith("TF")], result.depth_skipped


@pytest.mark.parametrize(
    "model", [m["name"] for m in driver.device_catalog()]
)
def test_a_chosen_depth_is_sent_or_reported(model, square):
    able = model not in NO_AUTOBLADE
    low, high = next(
        m["tool_limits"]["depth"]
        for m in driver.device_catalog() if m["name"] == model
    )

    for asked, expected in ((low, low), (high, high), (high + 1, high)):
        sent, skipped = _depth_commands(square, force_hardware=model, depth=asked)

        assert sent == ([f"TF{expected},1"] if able else [])
        assert skipped == (None if able else "this cutter cannot adjust the blade")


@pytest.mark.parametrize(
    "model", [m["name"] for m in driver.device_catalog()]
)
def test_the_blade_is_left_alone_unless_a_depth_is_chosen(model, square):
    """The material presets carry a depth of their own. It must not start
    reaching cutters just because depth can now be sent."""
    assert _depth_commands(square, force_hardware=model) == ([], None)


def test_only_tool_holder_1_can_be_adjusted(square):
    sent, skipped = _depth_commands(
        square, force_hardware="Silhouette_Cameo4", depth=5, toolholder=2
    )

    assert sent == []
    assert "tool holder 1" in skipped


@pytest.mark.parametrize("loaded, adjusted", [
    ("2,0", True),   # AutoBlade
    ("0,0", True),   # the driver treats an empty holder as fair game
    ("1,0", False),  # ratchet blade
    ("7,2", False),  # a pen in holder 1; the AutoBlade is in holder 2
])
def test_depth_goes_only_to_an_autoblade(square, monkeypatch, loaded, adjusted):
    monkeypatch.setattr(
        jobs.driver.SilhouetteCameo, "get_tool_setup", lambda self: loaded
    )

    sent, skipped = _depth_commands(
        square, force_hardware="Silhouette_Cameo4", depth=5
    )

    assert sent == (["TF5,1"] if adjusted else [])
    assert skipped == (None if adjusted else "the tool in holder 1 is not an AutoBlade")


def test_nothing_is_said_about_depth_with_no_cutter(square):
    assert _depth_commands(square, depth=5) == ([], None)


class FakeCutter:
    """Stands in for the USB link to an attached, idle Cameo 4."""

    location = "fake"

    def __init__(self):
        self.received = b""

    def write_bytes(self, data, timeout):
        self.received += bytes(data)
        return len(data)

    def read_bytes(self, size, timeout):
        return b"0\x03"  # "ready", and an empty tool holder

    def close(self):
        pass


def test_a_preview_never_moves_the_blade(square, monkeypatch):
    """A depth command turns a motor, so look at what actually goes down the
    wire and not only at the transcript of what would have."""
    cutter = FakeCutter()

    class Attached(jobs.driver.SilhouetteCameo):
        def __init__(self, *args, **kwargs):
            dry_run = kwargs.get("dry_run", False)
            kwargs.update(dry_run=True, force_hardware="Silhouette_Cameo4")
            super().__init__(*args, **kwargs)
            self.transport, self.dry_run = cutter, dry_run

    monkeypatch.setattr(jobs.driver, "SilhouetteCameo", Attached)

    jobs.run_cut(jobs.CutParams(paths=square, depth=5, dry_run=True))
    assert b"TF" not in cutter.received

    jobs.run_cut(jobs.CutParams(paths=square, depth=5))
    assert b"TF5,1\x03" in cutter.received
