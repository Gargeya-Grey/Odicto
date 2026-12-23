"""The setup page's look: readable text in every theme, light instead of lines, no network, one leaf painter.

The page is HTML and CSS, so these tests read assets/setup_template.html. They work its colours out by themselves, the
way a browser does (light-dark, oklch, color-mix in OKLab); they do not import app/theme.py. The table in
page_contrast_checks says which text lies on which ground. What the finished page shows is measured in a browser by
.agents/skills/verify-odicto/scripts/page_sweep.mjs.
"""

from __future__ import annotations

import math
import re
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(
    encoding="utf-8")
CSS = re.sub(r"/\*.*?\*/", "", SOURCE[SOURCE.index("<style>") + len("<style>"):SOURCE.index("</style>")], flags=re.S)
SCHEMES = ("dark", "light")


def rules() -> list:
    """Every rule of the page: (its media query, its selector, [(property, value)])."""
    found, media, start = [], "", 0
    for brace in re.finditer(r"[{}]", CSS):
        if brace.start() < start:
            continue
        head = " ".join(CSS[start:brace.start()].split())
        if brace.group() == "}":
            media = ""
        elif head.startswith(("@media", "@keyframes", "@starting-style", "@supports")):
            media = head
        else:
            end = CSS.index("}", brace.end())
            pairs = [one.split(":", 1) for one in CSS[brace.end():end].split(";") if ":" in one]
            found.append((media, head, [(name.strip(), " ".join(value.split())) for name, value in pairs]))
            start = end + 1
            continue
        start = brace.end()
    return found


ROOT = next(dict(declared) for media, selector, declared in rules() if selector == ":root" and not media)


def _gamma(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_srgb(lightness: float, chroma: float, hue: float):
    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))
    l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def oklch_to_srgb(lightness: float, chroma: float, hue: float):
    """Gamma-encoded sRGB in 0..1. A colour outside the gamut loses chroma, never lightness."""
    def fits(c):
        return all(-1e-6 <= v <= 1 + 1e-6 for v in _linear_srgb(lightness, c, hue))
    if not fits(chroma):
        lo, hi = 0.0, chroma
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if fits(mid) else (lo, mid)
        chroma = lo
    return tuple(min(1.0, max(0.0, _gamma(v))) for v in _linear_srgb(lightness, chroma, hue))


def _oklab(rgb):
    r, g, b = (_linear(c) for c in rgb)
    l = math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m = math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s = math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def mix(first, share: float, second):
    """color-mix(in oklab, first share, second), each as (rgb, alpha)."""
    (one, alpha_one), (two, alpha_two) = first, second
    alpha = alpha_one * share + alpha_two * (1 - share)
    lightness, a, b = ((x * alpha_one * share + y * alpha_two * (1 - share)) / alpha for x, y in zip(_oklab(one), _oklab(two)))
    return oklch_to_srgb(lightness, math.hypot(a, b), math.degrees(math.atan2(b, a))), alpha


def _hex(value: str):
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _parts(text: str) -> list:
    """Split at the commas that are in no bracket."""
    parts, depth = [""], 0
    for sign in text:
        depth += (sign == "(") - (sign == ")")
        if sign == "," and not depth:
            parts.append("")
        else:
            parts[-1] += sign
    return [part.strip() for part in parts]


def page_colour(value: str, hue: float, k: float, scheme: str):
    """What a browser makes of one colour of the page in one theme and scheme: (rgb 0..1, alpha)."""
    if value == "transparent":
        return (0.0, 0.0, 0.0), 0.0
    if value.startswith("#"):
        return _hex(value), 1.0
    kind, inside = re.fullmatch(r"([a-z-]+)\((.+)\)", value).groups()
    if kind == "var":
        return page_colour(ROOT[inside], hue, k, scheme)
    if kind == "light-dark":
        return page_colour(_parts(inside)[scheme == "dark"], hue, k, scheme)
    if kind == "color-mix":
        space, first, second = _parts(inside)
        assert space == "in oklab", value
        first, share = first.rsplit(" ", 1)
        return mix(page_colour(first, hue, k, scheme), float(share.rstrip("%")) / 100, page_colour(second, hue, k, scheme))
    numbers, _, alpha = inside.partition("/")
    numbers = re.sub(r"calc\(([0-9.]+) \* var\(--k\)\)", lambda found: str(float(found[1]) * k), numbers)
    one, two, three = map(float, numbers.replace("var(--h)", str(hue)).split())
    rgb = {"oklch": lambda: oklch_to_srgb(one, two, three), "rgb": lambda: (one / 255, two / 255, three / 255)}[kind]()
    return rgb, float(alpha or 1)


def over(fg, alpha: float, bg):
    """A browser blends in gamma-encoded sRGB."""
    return tuple(f * alpha + b * (1 - alpha) for f, b in zip(fg, bg))


def luminance(rgb) -> float:
    r, g, b = (_linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# Which text lies on which ground: colour, least contrast, grounds. "x > y" is the see-through x over y.
SKY = "sky 55% > canvas"  # the light behind the headline of Home, at its centre
TEXTS = (
    ("text", 4.5, ("canvas", SKY, "surface", "field", "float", "raise", "raise-hi", "chosen", "row-hover", "cap", "cap-top", "press",
                   "tint > canvas", "tint > surface", "tint > field", "tint > float", "hover > canvas", "hover > surface",
                   "hover > field", "hover > float", "accent 24% > field")),
    ("muted", 4.5, ("canvas", SKY, "surface", "field", "float", "raise", "raise-hi", "chosen", "row-hover")),
    ("faint", 4.5, ("canvas", "surface", "field")),
    ("accent", 4.5, ("canvas", "surface", "field", "float", "raise", "raise-hi", "chosen", "row-hover", "tint > canvas",
                     "tint > surface", "tint > field", "tint > float", "tint > chosen", "tint > row-hover")),
    ("on-lit", 4.5, ("lit", "lit-hi", "lit-press")),
    ("warn", 4.5, ("warn 14% > float", "raise", "raise-hi")),
    ("danger", 4.5, ("canvas", "surface", "float", "raise", "raise-hi", "danger 13% > surface", "danger 13% > canvas")),
)
# What is no text and still has to be seen (WCAG 1.4.11 asks 3:1): the marks, the resting caret and the chevron that
# tell a field from its panel, the soft ring of the field in use, the lit key, the thumb of a switch.
MARKS = (
    ("logo-stem", 3.0, ("canvas",)), ("moon", 3.0, ("canvas", "surface", "float", "row-hover")),
    ("faint", 3.0, ("row-hover",)), ("legend", 3.0, ("cap", "cap-top")), ("accent", 3.0, ("field",)),
    ("ring", 3.0, ("canvas", "surface", "float", "field")), ("lit", 3.0, ("canvas", SKY, "surface", "chosen")),
    ("knob", 3.0, ("off",)),
)


def page_contrast_checks(hue: float, k: float, scheme: str = "dark") -> list:
    """(label, ratio, minimum) for every text and every mark on every ground it is used on."""
    def seen(ground: str):
        top, _, below = ground.partition(" > ")
        name, _, share = top.partition(" ")
        rgb, alpha = page_colour("var(--%s)" % name, hue, k, scheme)
        alpha *= float(share.rstrip("%")) / 100 if share else 1.0
        assert below or alpha == 1.0, ground
        return over(rgb, alpha, seen(below)) if below else rgb

    return [("%s on %s" % (name, ground), contrast(seen(name), seen(ground)), minimum)
            for name, minimum, grounds in TEXTS + MARKS for ground in grounds]


def failing(checks: list) -> list:
    return ["%s: %.2f, needs %.1f" % (label, ratio, minimum) for label, ratio, minimum in checks if ratio < minimum]


class TestPageContrast(unittest.TestCase):
    def test_the_converter_matches_known_colours(self) -> None:
        for (lightness, chroma, hue), expected in (
                ((0.87, 0.088, 165), (156, 231, 198)), ((1.0, 0.0, 0.0), (255, 255, 255)),
                ((0.0, 0.0, 0.0), (0, 0, 0)), ((0.5, 0.0, 90.0), (99, 99, 99))):
            got = tuple(round(255 * c) for c in oklch_to_srgb(lightness, chroma, hue))
            for g, e in zip(got, expected):
                self.assertLessEqual(abs(g - e), 1, (lightness, chroma, hue, got))

    def test_the_mixer_matches_known_mixes(self) -> None:
        # What Chrome 159 paints for them.
        for value, expected, alpha in (
                ("color-mix(in oklab, #ffffff 50%, #000000)", (99, 99, 99), 1.0),
                ("color-mix(in oklab, #ff0000 40%, #0000ff)", (117, 81, 182), 1.0),
                ("color-mix(in oklab, #8a5600 14%, #f6f8f7)", (231, 224, 215), 1.0),
                ("color-mix(in oklab, #237356 13%, transparent)", (35, 115, 86), 0.13)):
            rgb, got = page_colour(value, 165, 1.0, "light")
            self.assertEqual((tuple(round(255 * c) for c in rgb), round(got, 4)), (expected, alpha), value)

    def test_forest_text_is_readable_on_every_ground_in_both_schemes(self) -> None:
        for scheme in SCHEMES:
            checks = page_contrast_checks(165, 1.0, scheme)
            self.assertGreaterEqual(len(checks), 75, scheme)  # a changed table must not empty this test
            self.assertEqual(failing(checks), [], scheme)

    def test_a_pair_that_fails_is_reported(self) -> None:
        # The checker must be able to fail: pale grey text on the light panel is not readable.
        pale = contrast(oklch_to_srgb(0.75, 0.01, 165), oklch_to_srgb(0.995, 0.004, 165))
        self.assertEqual(len(failing([("pale on a panel", pale, 4.5)])), 1)
        self.assertEqual(failing([("dark on a panel", contrast((0.1, 0.1, 0.1), (1, 1, 1)), 4.5)]), [])

    def test_every_colour_that_a_text_has_is_in_the_table(self) -> None:
        used = {value for _, _, declared in rules() for name, value in declared if name == "color"}
        known = {"var(--%s)" % name for name, _, _ in TEXTS + MARKS} | {"inherit", "#f6f8f7"}  # the caption on the video
        self.assertEqual(used - known, set())

    def test_the_marks_and_the_logo_keep_their_colour_in_every_theme(self) -> None:
        # The meaning never follows the theme colour, only the scheme's lightness. The owner's mark keeps its own green.
        self.assertEqual({name: ROOT["--" + name] for name in ("warn", "danger", "moon", "logo-stem")},
                         {"warn": "light-dark(#835100, #f2c27a)", "danger": "light-dark(#a0322c, #f2a39b)",
                          "moon": "light-dark(#296898, #b2d6f4)", "logo-stem": "light-dark(#237356, #8edcbb)"})


class TestEverySchemeIsComplete(unittest.TestCase):
    def test_every_colour_has_a_light_and_a_dark_value_in_one_place(self) -> None:
        # One line holds both, so a colour can not be changed for one scheme and forgotten for the other.
        made = re.compile(r"oklch|rgb|#[0-9a-f]{3}")
        alone = {name for name, value in ROOT.items() if made.search(value) and not value.startswith("light-dark(")}
        self.assertEqual(alone, {"--stage", "--stage-glow"})  # behind the pill, which is dark on every page
        self.assertGreaterEqual(sum(value.startswith("light-dark(") for value in ROOT.values()), 27)
        for media, selector, declared in rules():
            if selector == ":root" and media:
                self.assertEqual(("prefers-contrast: more" in media, {value for _, value in declared}), (True, {"var(--text)"}))

    def test_the_two_schemes_are_different_colours(self) -> None:
        for name, value in ROOT.items():
            if value.startswith("light-dark("):
                self.assertNotEqual(*_parts(value[len("light-dark("):-1]), name)

    def test_no_part_of_the_page_brings_a_colour_of_its_own(self) -> None:
        own = [(selector, value) for media, selector, declared in rules() if selector != ":root"
               for name, value in declared if re.search(r"oklch|rgb|#[0-9a-f]{3}|\b(white|black|gr[ae]y)\b", value) and "mask" not in name]
        allowed = {".swatch .sw-body", ".swatch .sw-stem",  # each leaf shows its own theme
                   ".sub-video-frame", ".sub-video-frame video", ".sub-overlay"}  # a film is dark on every page
        self.assertEqual({selector for selector, _ in own}, allowed, own)

    def test_the_page_follows_the_system_unless_a_scheme_is_chosen(self) -> None:
        schemes = {selector: dict(declared)["color-scheme"] for _, selector, declared in rules() if "color-scheme" in dict(declared)}
        self.assertEqual(schemes, {":root": "light dark", ':root[data-scheme="light"]': "light",
                                   ':root[data-scheme="dark"]': "dark", ".leaf-stage": "dark", ".look-art": "dark"})
        self.assertIn('<meta name="color-scheme" content="__SETUP_COLOR_SCHEME__">', SOURCE)
        self.assertIn('<html lang="en" data-scheme="__SETUP_SCHEME__">', SOURCE)

    def test_the_stage_for_the_hud_is_dark_in_both_schemes(self) -> None:
        # The HUD is dark in every scheme, so the preview stage must not follow the page into light.
        for scheme in SCHEMES:
            self.assertLess(luminance(page_colour("var(--stage)", 165, 1.0, scheme)[0]), 0.03, scheme)
        stage = next(dict(declared) for _, selector, declared in rules() if selector == ".leaf-stage")
        self.assertEqual(stage["color"], "var(--text)")  # its own scheme needs its own text colour

    def test_a_panel_and_a_field_are_told_from_their_ground_by_tone(self) -> None:
        for scheme in SCHEMES:
            canvas, surface, field = (luminance(page_colour("var(--%s)" % name, 165, 1.0, scheme)[0]) for name in ("canvas", "surface", "field"))
            self.assertGreater(surface, canvas, scheme)
            self.assertGreater((max(surface, field) + 0.05) / (min(surface, field) + 0.05), 1.1, scheme)


class TestLightInsteadOfLines(unittest.TestCase):
    """What you can press is a key with a lower edge. A panel is told by its tone and its shadow. The only line round a
    box is the ring of the one that is in use, and what a person gets who asks the system for more contrast."""

    MARKS = re.compile(r"dot|run-mark|spinner|-mark, \.pc-radio\)::after|look-face::before")  # round marks and the tick
    IN_USE = re.compile(r":focus|\.open |\.over\b")

    def test_no_box_has_a_line_round_it(self) -> None:
        lines = []
        for media, selector, declared in rules():
            if "prefers-contrast" in media or "forced-colors" in media or self.MARKS.search(selector):
                continue
            for name, value in declared:
                border = re.fullmatch(r"border(-(top|right|bottom|left|width|style|color))*", name) and value not in ("0", "none")
                ring = name == "box-shadow" and re.search(r"(^|, )(inset )?0 0 0 (?!var\(--(low|cap-edge|lit-edge)\))", value)
                outline = name == "outline" and value != "none" and not self.IN_USE.search(selector)
                if border or ring or outline:
                    lines.append((selector, name, value))
        self.assertEqual(lines, [])

    def test_the_pointer_changes_the_tone_and_nothing_else(self) -> None:
        # No line, no movement, no growth: what lies under the pointer gets a little lighter or darker, at once.
        allowed = {"color", "background-color", "transition-duration", "opacity", "text-decoration", "text-underline-offset"}
        under = [(selector, name) for _, selector, declared in rules() if ":hover" in selector for name, _ in declared]
        self.assertGreaterEqual(len(under), 20)
        self.assertEqual([one for one in under if one[1] not in allowed], [])

    def test_a_key_goes_down_when_it_is_pressed(self) -> None:
        pressed = [dict(declared) for _, selector, declared in rules() if ":active" in selector and ".btn" in selector]
        self.assertEqual([one["transform"] for one in pressed], ["translateY(var(--drop))"])
        self.assertTrue(all(one["box-shadow"].startswith("0 0 0 var(--low)") for one in pressed))

    def test_a_person_who_needs_lines_gets_them(self) -> None:
        for media in ("prefers-contrast: more", "forced-colors: active"):
            self.assertTrue(any(media in one and ".btn" in selector and any(name == "border" for name, _ in declared)
                                for one, selector, declared in rules()), media)


class TestPageLoadsNothingFromTheNetwork(unittest.TestCase):
    def _is_network(self, value: str) -> bool:
        value = value.strip().strip("'\"")
        return bool(re.match(r"(?i)(https?:)?//", value))

    def test_no_src_stylesheet_font_or_css_url_reaches_the_network(self) -> None:
        offenders = []
        for match in re.finditer(r"""\ssrc\s*=\s*(["'])(.*?)\1""", SOURCE, re.S):
            if self._is_network(match.group(2)):
                offenders.append(("src", match.group(2)))
        for tag in re.finditer(r"<link\b[^>]*>", SOURCE, re.S):
            href = re.search(r"""\shref\s*=\s*(["'])(.*?)\1""", tag.group(0), re.S)
            if href and self._is_network(href.group(2)):
                offenders.append(("link href", href.group(2)))
        for match in re.finditer(r"url\(\s*([^)]*?)\s*\)", SOURCE):
            if self._is_network(match.group(1)):
                offenders.append(("css url", match.group(1)))
        for match in re.finditer(r"@import\s+([^;]+);", SOURCE):
            offenders.append(("css import", match.group(1)))
        self.assertEqual(offenders, [])

    def test_the_script_makes_no_cross_origin_request(self) -> None:
        script = SOURCE[SOURCE.index("<script>"):]
        for pattern in (r"fetch\(\s*['\"`]https?:", r"XMLHttpRequest", r"new\s+WebSocket", r"importScripts",
                        r"\.src\s*=\s*['\"`]https?:", r"sendBeacon\(\s*['\"`]https?:"):
            self.assertIsNone(re.search(pattern, script), pattern)

    def test_the_font_comes_from_the_install(self) -> None:
        self.assertIn("url('/assets/fonts/InstrumentSans-VF.ttf')", SOURCE)


class TestOneLeafPainter(unittest.TestCase):
    def test_the_hero_and_the_preview_share_one_painter(self) -> None:
        for name in ("leafDraw", "leafSurface", "leafBrush", "leafLabel", "leafCaption", "leafStem"):
            self.assertEqual(len(re.findall(r"function %s\(" % name, SOURCE)), 1, name)
        self.assertEqual(re.findall(r"(?<!function )leafDraw\([^)]*", SOURCE),
                         ["leafDraw(ctx, this.leaf, canvas.width / 2 / sc, v.BOTTOM * dpr / sc, sc"])

    def test_the_hero_leaf_has_a_canvas_on_home(self) -> None:
        home = SOURCE[SOURCE.index('id="view-overview"'):SOURCE.index('id="view-connections"')]
        self.assertIn('<canvas id="hero_leaf"', home)


class TestPageShell(unittest.TestCase):
    def test_motion_levels_and_the_reduced_motion_preference_still_stop_animation(self) -> None:
        self.assertRegex(CSS, r'html\[data-motion="off"\] \*[^{]*\{\s*animation: none !important;\s*transition: none !important;')
        self.assertRegex(CSS, r'html\[data-motion="reduced"\] \{ --t-fast: 60ms')
        start = CSS.index("@media (prefers-reduced-motion: reduce)")
        self.assertIn("animation: none !important", CSS[start:start + 200])

    def test_a_setting_has_the_list_beside_it_or_a_way_back(self) -> None:
        def shown(selector: str) -> dict:
            return {media: dict(declared)["display"] for media, one, declared in rules()
                    if selector in one.split(", ") and "display" in dict(declared)}
        self.assertEqual(shown(".list"), {"": "none"})
        self.assertEqual(shown('.app[data-place="setting"] .list'), {"@media (min-width: 901px)": "flex"})
        self.assertEqual(shown('.app[data-place="setting"] .back'), {"@media (max-width: 900px)": "inline-flex"})

    def test_a_part_is_hidden_in_one_way(self) -> None:
        # With `hidden`: then the page's own tests, a screen reader and the eye agree on what is there. The styles hide
        # what is empty, the other views, what belongs to another place or width, and the parts of a drawing.
        hidden = [selector for _, selector, declared in rules() if ("display", "none") in declared]
        self.assertEqual(hidden, [
            ".nav-dot", ".list, .back", ".view", ".permission-confirmation:empty", ".sheet-err:empty", ".model-chips:empty",
            ".result-tag:empty, .status:empty", ".disclosure > summary::-webkit-details-marker", ".vocab-chips:empty",
            ".swatch.custom.filled .sw-dash, .swatch.custom.filled .sw-plus", ".swatch.custom:not(.filled) .sw-body, .swatch.custom:not(.filled) .sw-stem",
            ".brand-word", ".cue-idx", ".savebar-sub, .dirty-more"])
        self.assertNotRegex(SOURCE, r'style\.(display|visibility)|style="[^"]*(display|visibility)')

    def test_the_light_behind_home_comes_from_the_theme(self) -> None:
        self.assertRegex(CSS, r"\.app::before \{[^}]*opacity: 0\.55;[^}]*radial-gradient\([^;]*var\(--sky\)")  # the share in SKY

    def test_the_brand_row_keeps_the_mark_and_the_version_label(self) -> None:
        self.assertIn('v__APP_VERSION__', SOURCE)
        # The page shows the original Odicto mark (assets/odicto-mark.svg), not a leaf.
        self.assertIn('<svg class="brand-mark" viewBox="18 18 72 72"', SOURCE)
        self.assertIn('<line x1="65.00" y1="54.00" x2="83.00" y2="54.00"/>', SOURCE)


if __name__ == "__main__":
    unittest.main()
