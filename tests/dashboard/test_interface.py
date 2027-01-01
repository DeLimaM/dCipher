"""The files of the interface: what each page holds, and its agreement with the catalogue."""

import re

import pytest
from dashdata import measures

from dcipher.composition.dashboard_app import STATIC_DIR
from dcipher.web.dashboard.routes import SCRIPTS, STATIC_FILES


def script(name):
    return (STATIC_DIR / f"{name}.js").read_text(encoding="utf-8")


def test_every_page_is_known_and_drawn():
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    view = (STATIC_DIR / "view.js").read_text(encoding="utf-8")
    scripts = "".join((STATIC_DIR / f"{name}.js").read_text(encoding="utf-8") for name in SCRIPTS)
    buttons = re.findall(r'data-page="([a-z]+)"', page)
    registry = re.search(r"definePages\(\{\n(.*?)\n  \}\);", script("app"), re.S).group(1)
    pages = re.findall(r"^    (\w+): \{ (draw|load): (\w+),", registry, re.M)
    assert buttons == ["dash", "meas", "stats", "all", "diag"]
    assert sorted(name for name, _, _ in pages) == sorted(buttons)
    for _, _, function in pages:
        assert re.search(rf"^export (async )?function {function}\(view\)", scripts, re.M), function
    # Old shared links: their tabs lead to the page that replaces them.
    assert 'OLD_TABS = { dashboard: "dash", charts: "meas", stats: "stats", diagnostics: "diag" }' in view
    assert 'tab === "overall"' in view


def test_the_low_fuel_bit_is_not_on_the_dashboard():
    """The bus bit `fuel_low` is not the cluster's lamp: diagnostics only, neither a telltale nor a state."""
    assert not any("fuel_low" in p.read_text(encoding="utf-8") for p in STATIC_DIR.glob("*.js"))
    assert "fuel_low" not in measures.MEASURE_BY_ID and "fuel_low" in measures.DIAGNOSTIC_ONLY


def test_every_type_of_measure_has_its_colour():
    sheet = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    drawing = (STATIC_DIR / "plot.js").read_text(encoding="utf-8")
    for type_ in {m["type"] for m in measures.MEASURES}:
        assert f"--c-{type_}:" in sheet and f'[data-c="{type_}"]' in sheet, type_
        assert f'"{type_}"' in drawing.split("const TYPES = ", 1)[1].split("\n", 1)[0], type_


def test_the_pages_name_existing_measures():
    gauges = script("gauges")
    icons = script("icons")
    known = set(measures.MEASURE_BY_ID)
    chosen = re.search(r"const PICK = \{(.*?)\};", gauges, re.S).group(1)
    for ident in re.findall(r'"([a-z_0-9]+)"', chosen):
        assert ident in known, ident
    bars = re.search(r"const BAR_SCALE = \{(.*?)\};", gauges, re.S).group(1)
    assert set(re.findall(r"\b([a-z_0-9]+): \[", bars)) <= known
    lines = re.search(r"const RANGE_ROWS = \[(.*?)\];", (STATIC_DIR / "stats.js").read_text(encoding="utf-8")).group(1)
    assert set(re.findall(r'"([a-z_0-9]+)"', lines)) <= known
    drawn = re.search(r"const MEASURE_ICON = \{(.*?)\};", icons, re.S).group(1)
    assert set(re.findall(r"\b([a-z_0-9]+): ", drawn)) <= known


def test_every_state_has_an_icon():
    source = script("icons")
    drawn = set(re.findall(r"^  (\w+): '<", re.search(r"const ICONS = \{(.*?)\n\};", source, re.S).group(1), re.M))
    table = re.search(r"const MEASURE_ICON = \{(.*?)\};", source, re.S).group(1)
    icons = dict(re.findall(r"\b([a-z_0-9]+): \"(\w+)\"", table))
    statuses = {m["id"] for m in measures.MEASURES if m.get("state")}
    assert statuses <= set(icons), statuses - set(icons)
    assert set(icons.values()) <= drawn, set(icons.values()) - drawn


def test_the_interface_needs_nothing_from_outside():
    """No network in the car: everything must be served locally."""
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    scripts = [p.read_text(encoding="utf-8") for p in STATIC_DIR.glob("*.js")]
    assert len(scripts) == len(SCRIPTS) == 21
    for text in (page, *scripts):
        assert "http://" not in text and "https://" not in text


def test_every_script_of_the_page_is_served():
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    classic, module = re.findall(r'<script (?:type="module" )?src="([^"]+)"', page)
    assert classic == "/theme.js" and module == "/app.js"
    ahead = re.findall(r'<link rel="modulepreload" href="([^"]+)"', page)  # asked at once, not one layer after another
    paths = [classic, *ahead, module]
    assert paths == [f"/{name}.js" for name in SCRIPTS]
    for path in paths:
        assert (STATIC_DIR / STATIC_FILES[path][0]).is_file()


def test_the_modules_are_layered():
    """A module only uses those before it in SCRIPTS: no two of them need each other."""
    for rank, name in enumerate(SCRIPTS):
        for used in re.findall(r'from "\./(\w+)\.js"', script(name)):
            assert used in SCRIPTS[:rank], f"{name} uses {used}"


def test_the_title_of_the_page():
    assert "<title>dCipher</title>" in (STATIC_DIR / "index.html").read_text(encoding="utf-8")


def test_tracks_are_drawn_in_layers_without_a_library():
    """Track background (grid, curves) kept off-screen: each frame only redraws cursor and selection."""
    drawing = (STATIC_DIR / "plot.js").read_text(encoding="utf-8")
    assert "drawImage(layer.base" in drawing and "if (layer.key !== full) {" in drawing
    assert "new ResizeObserver(" in drawing  # sizes observed, never read on each frame
    view = (STATIC_DIR / "view.js").read_text(encoding="utf-8")
    assert "uPlot" not in drawing + view and 'addEventListener("dblclick", resetZoom)' in (
        STATIC_DIR / "app.js"
    ).read_text(encoding="utf-8")


def test_a_phone_shows_one_column_with_the_pages_at_the_bottom():
    """Phone: one column that scrolls, tracks of a fixed height, the pages at the bottom, targets of 44 px."""
    sheet = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    phone = sheet[sheet.index("@media (max-width: 700px) {\n") :].split("\n}", 1)[0]
    assert "body { flex-direction: column-reverse; }" in phone
    assert ".dash { grid-template-columns: minmax(0, 1fr); }" in phone
    assert ".lane .plot { height: 5.5rem; min-height: 0; }" in phone
    assert "min-height: 44px" in phone and "env(safe-area-inset-bottom)" in phone
    # Comes after the tablet block, which it overrides at equal specificity.
    assert sheet.index("@media (max-width: 700px)") > sheet.index("@media (max-width: 1100px)")


def test_touch_screens():
    """iOS: no text inflation in landscape, no hover state stuck after a tap, swiping over a curve scrolls."""
    sheet = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    assert "-webkit-text-size-adjust: 100%" in sheet
    hover = sheet[sheet.index("@media (hover: hover) {") :].split("\n}", 1)[0]
    outside_hover = sheet.replace(hover, "")
    assert ":hover" not in outside_hover and "button.trip:not([aria-current]):hover" in hover
    for rule in (".plot {", ".when {"):
        assert "touch-action: pan-y;" in sheet[sheet.index(rule) :].split("}", 1)[0], rule
    tooltip = script("tooltip")
    assert '"mouseover"' not in tooltip and 'if (event.pointerType === "touch") return;' in tooltip
    app = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert '"pointercancel", onPointerCancel' in app  # a swipe taken over by scrolling does not jump in time


def test_a_computer_screen_does_not_scroll():
    sheet = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    body = sheet[sheet.index("\nbody {") :].split("}", 1)[0]
    assert "overflow: hidden" in body and "height: 100dvh" in body
    large = sheet[sheet.index("@media (min-width: 1101px)") :].split("\n}", 1)[0]
    assert ".stats { height: 100%; }" in large


def test_every_colour_has_its_two_themes():
    """Each colour holds its light and its dark value: none stays as in the other theme."""
    sheet = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    root = re.search(r"^:root \{(.*?)^\}", sheet, re.S | re.M).group(1)
    tokens = dict(re.findall(r"--([\w-]+): ([^;]+);", root))
    colours = {name: value for name, value in tokens.items() if "#" in value}
    assert {"ground", "card", "ink", "sub", "c-speed", "c-temperature", "bad", "warn"} <= set(colours)
    for name, value in colours.items():
        light, dark = re.fullmatch(r"light-dark\((#\w{6}), (#\w{6})\)", value).groups()
        assert light != dark, name
    assert not re.findall(r"#[0-9a-f]{3,6}\b", sheet.replace(root, ""))  # no colour outside the tokens
    for theme in ("light", "dark"):
        assert f':root[data-theme="{theme}"] {{ color-scheme: {theme}; }}' in sheet


def test_the_scale_follows_the_window():
    """1rem = 16 px at 1920×1080 and 1920×1200, 19 px at 2560×1440, 14 px under a computer screen."""
    sheet = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    pattern = r"html \{ font-size: clamp\(([\d.]+)px, min\(100vw / ([\d.]+), 100vh / ([\d.]+)\), ([\d.]+)px\);"
    low, width, height, high = map(float, re.search(pattern, sheet).groups())

    def rem(w, h):
        return min(max(low, min(w / width, h / height)), high)

    assert rem(1920, 1080) == pytest.approx(16) and rem(1920, 1200) == pytest.approx(16)
    assert rem(2560, 1440) == pytest.approx(19)
    assert "@media (max-width: 1100px) {\n  html { font-size: 14px; }" in sheet


def test_help_is_in_tooltips_rather_than_in_sentences():
    """No sentences in the page: names first, explanations in tooltips (data-tip)."""
    scripts = {p.name: p.read_text(encoding="utf-8") for p in STATIC_DIR.glob("*.js")}
    for name in ["dash.js", "stats.js", "alltrips.js", "measures.js", "board.js"]:
        assert '"data-tip"' in scripts[name], name
    assert ".tip {" in (STATIC_DIR / "style.css").read_text(encoding="utf-8")
    # A modal dialog goes above #tip: the bubble goes inside it while it is shown.
    assert 'closest("dialog[open]")' in scripts["tooltip.js"]


def test_each_statistics_page_has_its_cards():
    """The same frame for a trip and for all of them; in time, forces and driving only make sense for one."""
    trip = (STATIC_DIR / "stats.js").read_text(encoding="utf-8").split("async function renderTripStats", 1)[1]
    every = (STATIC_DIR / "alltrips.js").read_text(encoding="utf-8").split("async function renderAll", 1)[1]
    for board in ("distributionCard(", "mapCard(", "rangesCard("):
        assert board in trip and board in every, board
    own = {
        "trajet": ("timelineCard(", "forcesCard(", "drivingCard("),
        "tous": ("recordsCard(", "habitsCard(", "consumptionCard("),
    }
    assert all(board in trip and board not in every for board in own["trajet"])
    assert all(board in every and board not in trip for board in own["tous"])


def test_the_telltales_are_drawn_and_tied_to_the_catalogue():
    """Each telltale has its drawing, a name, a group, and reads the catalogue."""
    source = (STATIC_DIR / "lamps.js").read_text(encoding="utf-8")
    block = re.search(r"const LAMPS = \[\n(.*?)\n\];", source, re.S).group(1)
    lamps = re.findall(r'^  \{ k: "(\w+)", at: "(\w+)", ids: (\[[^\]]*\]|DOORS), on: .*, nm: "[^"]+" \},$', block, re.M)
    assert len(lamps) == len(block.splitlines()) == 23
    icons = script("icons")
    drawn = set(re.findall(r"^  (\w+): '<", re.search(r"const ICONS = \{(.*?)\n\};", icons, re.S).group(1), re.M))
    doors = re.findall(r'"(\w+)"', re.search(r"const DOORS = \[(.*?)\];", source).group(1))
    groups = re.findall(r'\["(\w+)", "[^"]+"\]', re.search(r"const LAMP_GROUPS = \[(.*?)\];", source).group(1))
    assert groups == ["stop", "check", "info"]
    for name, place, ids in lamps:
        assert name in drawn, name
        assert place in groups, place
        for ident in doors if ids == "DOORS" else re.findall(r'"(\w+)"', ids):
            assert ident in measures.MEASURE_BY_ID, ident
    assert "lamp_check" in measures.MEASURE_BY_ID
    assert "ECO</text>" in icons  # the ECO telltale is the word, as on the cluster


def test_the_measures_page_follows_the_sections_of_the_catalogue():
    """No list of measures of its own; what the trip did not record is absent, without a word."""
    page = (STATIC_DIR / "measures.js").read_text(encoding="utf-8")
    assert "Object.values(S.measures)" in page and "if (!resolve(id)" in page
    assert "recorded in this trip" not in page.lower()
