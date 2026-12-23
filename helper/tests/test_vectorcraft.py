"""Reading artwork out of VectorCraft.

The rules about what is and is not cut have to match the Illustrator extractor:
getting one wrong puts a blade through material for something the person had
hidden, locked or parked out of the way.
"""

import pytest

from cameo_helper import vectorcraft
from fake_vectorcraft import FakeVectorCraft, node, path, text


def line(x0, y0, x1, y1):
    """One polyline in document points, as cut.preview returns them."""
    return [[[x0, y0], [x1, y1]]]


def layer(node_id, *children, **extra):
    return node(node_id, "Layer", *children, **extra)


def kinds(payload):
    return {w["type"]: w["count"] for w in payload["warnings"]}


@pytest.fixture
def app(tmp_path):
    with FakeVectorCraft(tmp_path) as fake:
        yield fake


def read(fake):
    return vectorcraft.read_document(str(fake.folder))


def test_points_become_millimetres_from_the_artboard_corner(app):
    app.layers = [layer(1, path(2))]
    app.lines = {2: line(72, 72, 144, 216)}

    payload = read(app)

    assert payload["ok"] and payload["source"] == "document"
    assert payload["paths"] == [[[25.4, 25.4], [50.8, 76.2]]]
    assert payload["artboard"]["width_mm"] == pytest.approx(254.0)
    assert payload["artboard"]["height_mm"] == pytest.approx(127.0)
    assert payload["stats"] == {"paths": 1, "points": 2, "flatness_mm": 0.05}


def test_the_active_artboard_is_the_origin(app):
    app.layers = [layer(1, path(2))]
    app.lines = {2: line(1072, 72, 1144, 72)}
    app.active_artboard = 1

    assert read(app)["paths"] == [[[25.4, 25.4], [50.8, 25.4]]]


def test_hidden_locked_guide_and_mask_art_is_never_asked_for(app):
    app.layers = [
        layer(1,
              path(2),
              path(3, visible=False),
              path(4, locked=True),
              node(5, "Guide", anchors=2),
              # children are listed top first: the mask is the last one
              node(6, "Clip Group", path(7), path(8)),
              node(9, "Group", path(10), locked=True),
              node(11, "Compound Path", path(12), path(13))),
        layer(20, path(21), visible=False),
        layer(30, path(31), locked=True),
    ]

    payload = read(app)

    assert app.calls("cut.preview") == [{"ids": [2, 7, 11], "tolerance": 0.05}]
    assert kinds(payload) == {"clipped_group": 1, "clipping_path": 1}


def test_live_objects_and_images_are_reported_not_cut(app):
    app.layers = [layer(1, node(2, "Image"), node(3, "Symbol"), node(4, "Blend"),
                        node(5, "Compound Shape", path(6)), node(7, "Mesh"))]

    payload = read(app)

    assert app.calls("cut.preview") == []
    assert kinds(payload) == {"raster": 1, "symbol": 1, "plugin_item": 2, "unsupported": 1}


def test_art_off_the_artboard_is_left_out_of_a_whole_document_cut(app):
    app.layers = [layer(1, path(2), path(3))]
    app.lines = {2: line(10, 10, 20, 20), 3: line(800, 10, 820, 20)}

    payload = read(app)

    assert len(payload["paths"]) == 1
    assert kinds(payload) == {"off_artboard": 1}


def test_a_selection_is_cut_as_selected(app):
    app.layers = [layer(1, path(2), path(3), path(4)),
                  layer(5, path(6), visible=False)]
    app.lines = {3: line(800, 10, 820, 20)}
    app.selection = [3, 6]  # one off the artboard, one on a hidden layer

    payload = read(app)

    assert payload["source"] == "selection"
    assert app.calls("cut.preview") == [{"ids": [3], "tolerance": 0.05}]
    assert len(payload["paths"]) == 1
    assert payload["warnings"] == []
    assert app.calls("select.set") == []  # nothing to move, so nothing moved


# Pen down along the bottom edge, 25.4mm in: x 25.4 -> 50.8, y = 127 - 25.4
PLOT = "IN;PU;SP1;PU1016,1016;PD2032,1016;PU;SP0;"


def test_text_is_plotted_one_object_at_a_time_and_the_selection_restored(app):
    app.layers = [layer(1, text(2, 72, 72), path(3))]
    app.plots = {2: PLOT}
    app.lines = {3: line(72, 72, 144, 72)}

    payload = read(app)

    assert payload["paths"][0] == [[25.4, 101.6], [50.8, 101.6]]
    assert len(payload["paths"]) == 2
    assert app.calls("select.set") == [{"ids": [2]}]
    assert app.log[-2][0] == "select.none"
    export = app.calls("document.export")[0]
    assert export["selectedOnly"] is True and export["artboard"] == 0


def test_the_persons_selection_comes_back_even_when_the_plot_fails(app):
    app.layers = [layer(1, node(4, "Group", text(2, 72, 72), path(3)))]
    app.selection = [4]
    app.errors = {"document.export": "disk full"}

    with pytest.raises(vectorcraft.VectorCraftError, match="disk full"):
        read(app)

    assert app.selection == [4]


def test_text_that_cannot_be_cut_is_reported(app):
    app.layers = [layer(1,
                        text(2, 72, 72),                 # unpainted: empty plot
                        text(3, 900, 72),                # off the artboard
                        node(4, "Clip Group", text(5, 72, 72), path(6)))]
    app.plots = {5: PLOT}

    payload = read(app)

    assert kinds(payload) == {"text_empty": 1, "off_artboard": 1, "text_clipped": 1,
                              "clipped_group": 1, "clipping_path": 1}
    assert [p["ids"] for p in app.calls("select.set")] == [[2], [5]]


def test_vectorcrafts_own_warnings_are_passed_on(app):
    app.layers = [layer(1, path(2))]
    app.preview_extra = {
        "registration": {"system": "silhouette"},
        "warnings": ["effects are not applied: expand them",
                     "clipping masks are not applied: the clipping path is cut too"],
    }

    messages = [w["message"] for w in read(app)["warnings"]]

    assert len(messages) == 2
    assert "registration marks" in messages[0]
    assert messages[1] == "Effects are not applied: expand them."


def test_hpgl_it_does_not_understand_is_refused():
    with pytest.raises(vectorcraft.VectorCraftError, match="unexpected"):
        vectorcraft.parse_hpgl("IN;SP1;PU0,0;AA10,10,90;", 100.0)


def test_nothing_is_sent_to_a_server_that_cannot_prove_itself(tmp_path):
    with FakeVectorCraft(tmp_path, token="ee" * 32) as impostor:
        with pytest.raises(vectorcraft.VectorCraftError, match="could not prove"):
            read(impostor)

    assert impostor.log == []


@pytest.mark.parametrize("name, error, message", [
    ("document.inspect", "command `document.inspect` is not available right now: "
     "no document open", "No document is open"),
    ("cut.preview", "unknown command `cut.preview`", "0.26 or newer"),
])
def test_refusals_are_explained(app, name, error, message):
    app.layers = [layer(1, path(2))]
    app.errors = {name: error}

    with pytest.raises(vectorcraft.VectorCraftError, match=message):
        read(app)


def test_without_a_connection_file_it_says_what_to_turn_on(tmp_path):
    with pytest.raises(vectorcraft.VectorCraftError, match="Let AI agents use this window"):
        vectorcraft.read_document(str(tmp_path))


def test_settings_folder_per_platform():
    find = vectorcraft.settings_dir
    assert find({"VECTORCRAFT_CONFIG_DIR": "/x"}, "darwin", "/h") == "/x"
    assert find({}, "darwin", "/h") == "/h/Library/Application Support/VectorCraft"
    assert find({}, "linux", "/h") == "/h/.config/vectorcraft"
    assert find({"XDG_CONFIG_HOME": "/c"}, "linux", "/h") == "/c/vectorcraft"
