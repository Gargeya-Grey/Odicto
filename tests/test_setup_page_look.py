"""The setup page's look: readable text, no network, one leaf painter.

The page is HTML and CSS, so these tests read assets/setup_template.html. The contrast test converts the
page's oklch tokens to sRGB itself (it does not import app/theme.py), blends each translucent panel over
the canvas the way a browser does, and checks every text colour against every surface it sits on.
"""

from __future__ import annotations

import math
import re
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(
    encoding="utf-8")

_TOKEN = re.compile(
    r"--([a-z0-9-]+):\s*oklch\(\s*([0-9.]+)\s+"
    r"(?:calc\(\s*([0-9.]+)\s*\*\s*var\(--k\)\s*\)|([0-9.]+))\s+"
    r"(?:var\(--h\)|([0-9.]+))(?:\s*/\s*([0-9.]+))?\s*\)\s*;")


SCHEMES = ("dark", "light")
LIGHT_SELECTOR = ':root[data-scheme="light"] {'
LIGHT_MEDIA_SELECTOR = ':root:not([data-scheme="dark"]) {'


def root_block(scheme: str = "dark") -> str:
    """The token block of one scheme. Dark is the base :root; light is the forced block."""
    if scheme == "light":
        start = SOURCE.index(LIGHT_SELECTOR)
        return SOURCE[start:SOURCE.index("\n}", start)]
    start = SOURCE.index(":root {")
    return SOURCE[start:SOURCE.index("\n}", start)]


def light_media_block() -> str:
    """The same light tokens, for System with a light operating system (the first, not the @supports copy)."""
    start = SOURCE.index("@media (prefers-color-scheme: light) {")
    start = SOURCE.index(LIGHT_MEDIA_SELECTOR, start)
    return SOURCE[start:SOURCE.index("\n  }\n}", start)]


def _declarations(block: str) -> list:
    """The custom-property declarations of a block, comments dropped, one normalised string each."""
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    body = block[block.index("{") + 1:]
    return [" ".join(d.split()) for d in re.findall(r"(--[a-z0-9-]+\s*:[^;]+;|color-scheme\s*:[^;]+;)", body)]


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


def page_tokens(hue: float, k: float, scheme: str = "dark") -> dict:
    """Every oklch token of the page at one --h and --k, as name -> (rgb 0..1, alpha).
    The light scheme sets only what differs; the rest (the action fill) is inherited from the base block."""
    tokens = {}
    for block in ([root_block()] if scheme == "dark" else [root_block(), root_block("light")]):
        for name, lightness, ck, cf, hf, alpha in _TOKEN.findall(block):
            chroma = float(ck) * k if ck else float(cf)
            h = float(hf) if hf else hue
            tokens[name] = (oklch_to_srgb(float(lightness), chroma, h), float(alpha) if alpha else 1.0)
    return tokens


def scheme_facts(scheme: str) -> dict:
    """The non-oklch numbers a scheme fixes: the status colours and the logo (hex, the same in every theme),
    the control border's share of the text colour, and how strong the ground light is."""
    tokens = {}
    for block in ([root_block()] if scheme == "dark" else [root_block(), root_block("light")]):
        for name, value in re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6});", block):
            tokens[name] = _hex(value.lower())
    border = None
    sky = None
    for block in ([root_block()] if scheme == "dark" else [root_block(), root_block("light")]):
        found = re.search(r"--border-ctl:\s*color-mix\(in srgb, var\(--text\) (\d+)%, transparent\)", block)
        border = int(found.group(1)) / 100 if found else border
        found = re.search(r"--sky-a:\s*color-mix\(in srgb, var\(--accent\) (\d+)%, transparent\)", block)
        sky = int(found.group(1)) / 100 if found else sky
    return {"warn": tokens["warn"], "danger": tokens["danger"], "moon": tokens["moon"], "logo": tokens["logo-stem"],
            "border": border, "sky": sky}


def _hex(value: str):
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


def over(fg, alpha: float, bg):
    """A browser blends in gamma-encoded sRGB."""
    return tuple(f * alpha + b * (1 - alpha) for f, b in zip(fg, bg))


def luminance(rgb) -> float:
    r, g, b = (_linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def surfaces(tokens: dict, sky: float = 0.06) -> dict:
    """The surfaces text sits on, each blended over the canvas with the top light at its strongest."""
    def solid(name):
        return tokens[name][0]

    def tint(name, base):
        rgb, alpha = tokens[name]
        return over(rgb, alpha, base)

    canvas = solid("canvas")
    light = over(solid("accent"), sky, canvas)  # .app::before, at its centre
    glass = tint("glass", light)
    return {
        "canvas": light,
        "rail": solid("rail"),
        "glass": glass,
        "glass-hi": tint("glass-hi", glass),
        "well": tint("well", glass),
        "float": solid("float"),
        "accent-soft": tint("accent-soft", glass),
    }


def page_contrast_checks(hue: float, k: float, scheme: str = "dark") -> list:
    """(label, ratio, minimum) for every text colour on every surface it is used on, and for the non-text marks
    (control border, status dot, logo) that WCAG 1.4.11 asks 3:1 for."""
    tokens = page_tokens(hue, k, scheme)
    facts = scheme_facts(scheme)
    ground = surfaces(tokens, facts["sky"])
    warn, danger, moon, logo = facts["warn"], facts["danger"], facts["moon"], facts["logo"]
    on = lambda *names: {n: ground[n] for n in names}
    rules = [
        ("text", tokens["text"][0], 4.5, ground),
        ("muted", tokens["muted"][0], 4.5, ground),
        ("faint", tokens["faint"][0], 3.0, on("canvas", "rail", "glass", "well", "float")),
        ("accent", tokens["accent"][0], 4.5, on("canvas", "rail", "glass", "float", "accent-soft")),
        ("warn", warn, 4.5, on("canvas", "glass", "float", "well")),
        ("danger", danger, 4.5, on("canvas", "glass", "float", "well")),
        ("moon", moon, 3.0, on("canvas", "glass", "float")),  # the AI and info dot, not text
        ("logo", logo, 3.0, on("rail")),
    ]
    # A tinted chip: the status colour as text on its own 13-14 % wash over a panel.
    ground["warn-chip"] = over(warn, 0.14, ground["glass"])
    ground["danger-chip"] = over(danger, 0.13, ground["glass"])
    rules.append(("warn", warn, 4.5, on("warn-chip")))
    rules.append(("danger", danger, 4.5, on("danger-chip")))
    # The switch on the pill's stage, where the stage is brightest. The stage is dark in both schemes.
    stage, glow = tokens.get("stage", tokens["well"]), tokens.get("stage-glow", tokens["accent-soft"])
    lit = over(*glow, over(*stage, ground["canvas"]))
    knob = over((1.0, 1.0, 1.0), 0.09, over((0.0, 0.0, 0.0), 0.32, lit))
    rules.append(("stage-text", tokens["stage-text"][0], 4.5, {"stage": lit, "knob": knob}))
    rules.append(("stage-muted", tokens["stage-muted"][0], 4.5, {"stage": lit}))
    rules.append(("stage-accent", tokens["stage-accent"][0], 3.0, {"stage": lit, "knob": knob}))  # the mark and the focus ring
    checks = []
    for name, colour, minimum, surfaces_ in rules:
        for surface, rgb in surfaces_.items():
            checks.append(("%s on %s" % (name, surface), contrast(colour, rgb), minimum))
    for surface in ("canvas", "rail", "glass", "well", "float"):  # the edge of a control
        ring = over(tokens["text"][0], facts["border"], ground[surface])
        checks.append(("border-ctl on %s" % surface, contrast(ring, ground[surface]), 3.0))
    on_action = tokens["on-action"][0]
    for end in ("action-hi", "action"):
        checks.append(("on-action on %s" % end, contrast(on_action, tokens[end][0]), 4.5))
    return checks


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

    def test_forest_text_is_readable_on_every_surface_in_both_schemes(self) -> None:
        for scheme in SCHEMES:
            checks = page_contrast_checks(165, 1.0, scheme)
            self.assertGreaterEqual(len(checks), 45, scheme)  # a changed token table must not empty this test
            self.assertEqual(failing(checks), [], scheme)

    def test_a_scheme_that_fails_is_reported(self) -> None:
        # The checker must be able to fail: pale grey text on the light panel is not readable.
        pale = contrast(oklch_to_srgb(0.75, 0.01, 165), oklch_to_srgb(0.995, 0.004, 165))
        self.assertEqual(len(failing([("pale on glass", pale, 4.5)])), 1)
        self.assertEqual(failing([("dark on glass", contrast((0.1, 0.1, 0.1), (1, 1, 1)), 4.5)]), [])

    def test_the_token_table_has_every_surface_and_text_colour(self) -> None:
        tokens = page_tokens(165, 1.0)
        for name in ("canvas", "rail", "glass", "glass-hi", "well", "float", "text", "muted", "faint",
                     "accent", "accent-soft", "action", "action-hi", "on-action"):
            self.assertIn(name, tokens)

    def test_status_colours_and_the_ai_accent_are_fixed(self) -> None:
        # Fixed hex in each scheme: the meaning never follows the theme colour, only the scheme's lightness.
        for scheme, colours in (("dark", (("warn", "#f2c27a"), ("danger", "#f2a39b"), ("moon", "#b2d6f4"))),
                                ("light", (("warn", "#8a5600"), ("danger", "#a83630"), ("moon", "#296898")))):
            for name, value in colours:
                self.assertRegex(root_block(scheme), r"--%s:\s*%s;" % (name, value))

    def test_the_logo_never_follows_the_theme(self) -> None:
        # The owner's Odicto mark keeps its own green: #8edcbb on the dark rail, the same hue and chroma darker
        # (#237356, oklch 0.50 0.09 165) on the light rail, where the pale green would not show.
        for scheme, value in (("dark", "#8edcbb"), ("light", "#237356")):
            match = re.search(r"--logo-stem:\s*([^;]+);", root_block(scheme))
            self.assertIsNotNone(match, scheme)
            self.assertEqual(match.group(1).strip(), value, scheme)
        self.assertGreaterEqual(contrast(_hex("#237356"), _hex("#e9f0ec")), 4.5)

    def test_every_oklch_token_has_a_hex_fallback(self) -> None:
        block = SOURCE[SOURCE.index("@supports not (color: oklch"):]
        block = block[:block.index("\n}\n}") if "\n}\n}" in block else block.index("html[data-motion")]
        fallback = set(re.findall(r"--([a-z0-9-]+):", block))
        self.assertEqual(set(page_tokens(165, 1.0)) - fallback, set())

    def test_every_light_oklch_token_has_a_light_hex_fallback(self) -> None:
        # The light block is read by an engine without oklch() too, so each of its oklch tokens needs a hex copy,
        # in the forced block and in the System media block, or that engine would paint a half-dark page.
        light = {name for name in set(page_tokens(165, 1.0, "light")) if name in set(_declared(root_block("light")))}
        start = SOURCE.index("@supports not (color: oklch", SOURCE.index(LIGHT_SELECTOR))
        fallback_forced = SOURCE[SOURCE.index(LIGHT_SELECTOR, start):SOURCE.index("@media", start)]
        fallback_media = SOURCE[SOURCE.index(LIGHT_MEDIA_SELECTOR, start):SOURCE.index("html[data-motion", start)]
        for label, block in (("forced", fallback_forced), ("system", fallback_media)):
            have = set(re.findall(r"--([a-z0-9-]+):", block))
            self.assertEqual(light - have, set(), label)


def _declared(block: str) -> list:
    return [re.match(r"--([a-z0-9-]+)", d).group(1) for d in _declarations(block) if d.startswith("--")]


# Tokens the light block need not repeat: shape, motion, type and layout are not colours, and the filled action,
# the leaf colours and the derived hairlines read the tokens the light block does set. What is written on the
# pill's stage is the same in both schemes, because the stage is dark in both.
_SHARED = {"h", "k", "r-group", "r-control", "r-option", "r-pill", "ease", "t-fast", "t-med", "t-slow", "font", "mono",
           "rail-w", "col", "action", "action-hi", "leaf-a", "leaf-b", "vein", "hover", "sel-line", "halo",
           "hi-edge", "stage-text", "stage-muted", "stage-accent", "stage-lamp"}


class TestLightSchemeIsComplete(unittest.TestCase):
    def test_every_token_the_dark_block_sets_is_set_in_light_or_shared_on_purpose(self) -> None:
        missing = set(_declared(root_block())) - set(_declared(root_block("light"))) - _SHARED
        self.assertEqual(missing, set())

    def test_the_light_block_sets_no_token_the_dark_block_lacks(self) -> None:
        self.assertEqual(set(_declared(root_block("light"))) - set(_declared(root_block())), set())

    def test_the_system_block_is_the_forced_block(self) -> None:
        # "System" with a light computer and "Light" must look the same, so the two lists are one list.
        self.assertEqual(_declarations(root_block("light")), _declarations(light_media_block()))
        self.assertGreaterEqual(len(_declarations(root_block("light"))), 40)

    def test_the_scheme_switch_never_lets_the_media_query_win_over_a_forced_dark(self) -> None:
        self.assertIn('@media (prefers-color-scheme: light) {\n  :root:not([data-scheme="dark"]) {', SOURCE)

    def test_each_scheme_tells_the_browser_its_own_colour_scheme(self) -> None:
        self.assertIn("color-scheme: dark;", root_block())
        self.assertIn("color-scheme: light;", root_block("light"))
        self.assertIn("color-scheme: light;", light_media_block())
        self.assertIn('<meta name="color-scheme" content="__SETUP_COLOR_SCHEME__">', SOURCE)
        self.assertIn('<html lang="en" data-scheme="__SETUP_SCHEME__">', SOURCE)

    def test_the_stage_for_the_hud_is_dark_in_both_schemes(self) -> None:
        # The HUD is dark in every scheme, so the preview stage must not follow the page into light.
        for scheme in SCHEMES:
            stage = page_tokens(165, 1.0, scheme).get("stage")
            if stage is None:  # dark: the stage is the well, a token the dark block names by reference
                stage = (surfaces(page_tokens(165, 1.0))["well"], 1.0)
            self.assertLess(luminance(stage[0]), 0.03, scheme)

    def test_a_light_panel_is_told_from_the_canvas_by_a_hairline_and_a_shadow(self) -> None:
        # Glass over the canvas is only 1.1:1, so the light scheme draws a ring and a short shadow itself.
        tokens = page_tokens(165, 1.0, "light")
        ground = surfaces(tokens, scheme_facts("light")["sky"])
        self.assertLess(contrast(ground["glass"], ground["canvas"]), 1.3)
        panel = re.search(r"--shadow-panel:\s*([^;]+);", root_block("light")).group(1)
        self.assertRegex(panel, r"^0 0 0 1px color-mix")

    def test_the_wells_are_darker_than_the_panels_in_light(self) -> None:
        tokens = page_tokens(165, 1.0, "light")
        ground = surfaces(tokens, scheme_facts("light")["sky"])
        self.assertLess(luminance(ground["well"]), luminance(ground["glass"]))
        self.assertGreater(luminance(tokens["knob"][0]), luminance(ground["well"]))  # the thumb is lifted out of it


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
        self.assertRegex(SOURCE, r'html\[data-motion="off"\] \*[^{]*\{\s*animation: none !important;\s*transition: none !important;')
        self.assertRegex(SOURCE, r'html\[data-motion="reduced"\] \{ --t-fast: 60ms')
        start = SOURCE.index("@media (prefers-reduced-motion: reduce)")
        self.assertIn("animation: none !important", SOURCE[start:start + 200])

    def test_the_rail_keeps_icons_only_below_900px(self) -> None:
        narrow = SOURCE[SOURCE.index("@media (max-width: 900px)"):]
        narrow = narrow[:narrow.index("@media (max-width: 720px)")]
        self.assertIn("--rail-w: 64px", narrow)
        self.assertIn(".nav-label", narrow)

    def test_the_ground_has_a_top_light_and_a_grain(self) -> None:
        self.assertRegex(SOURCE, r"\.app::before \{[^}]*radial-gradient")
        self.assertRegex(SOURCE, r"\.app::after \{[^}]*var\(--grain\)[^}]*opacity: var\(--grain-opacity\)")
        self.assertIn("--grain-blend: overlay; --grain-opacity: 0.045;", root_block())  # the dark grain is unchanged

    def test_the_brand_row_keeps_the_version_label(self) -> None:
        self.assertIn('<span class="brand-ver" title="Odicto version">v__APP_VERSION__</span>', SOURCE)
        # The rail shows the original Odicto mark (assets/odicto-mark.svg), not a leaf.
        self.assertIn('<svg class="brand-mark" viewBox="18 18 72 72"', SOURCE)
        self.assertIn('<line x1="65.00" y1="54.00" x2="83.00" y2="54.00"/>', SOURCE)


if __name__ == "__main__":
    unittest.main()
