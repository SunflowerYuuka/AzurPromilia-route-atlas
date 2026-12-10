"""Minimap icon occlusion: icons must never be matching evidence, and their exclusion
must survive the HUD color-mask gate.

Repository atlas data only. Pure numpy/OpenCV, single-threaded, no GUI, no threads.
"""
import math
import unittest
from pathlib import Path

import cv2
import numpy as np

import minimap_symbols
import susu_tracker
from vision import load_gray

ROOT = Path(__file__).resolve().parents[1]
ATLAS = ROOT / 'assets' / 'susu' / '100000-a07a3df7b411.webp'
OTHER = ROOT / 'assets' / 'susu' / '101000-5aa1dd828a67.webp'
SIZE = 180
TRUTH = (1020., 1127.)
PALETTE = ((255, 196, 64), (238, 238, 238), (86, 150, 250), (96, 208, 122), (176, 128, 250))

YS, XS = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)


def atlas_rgb(path):
    bgr = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise unittest.SkipTest('atlas asset missing: %s' % path)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def crop(rgb, centre=TRUTH):
    half = (SIZE - 1) / 2
    scale = susu_tracker.MINIMAP_SCALE
    mapx = (np.float32(centre[0]) + (XS - half) * np.float32(scale)).astype(np.float32)
    mapy = (np.float32(centre[1]) + (YS - half) * np.float32(scale)).astype(np.float32)
    return cv2.remap(rgb, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


def icon_offsets(count, salt=0):
    """Deterministic golden-angle spiral of crop-space icon centres (14..60 px)."""
    out = []
    for index in range(count):
        angle = index * 2.399963 + salt * .7
        radius = 14. + 46. * ((index * 37 + salt * 11) % 100) / 99.
        out.append((radius * math.cos(angle), radius * math.sin(angle)))
    return out


def draw_icons(frame, count, salt=0, radius=8):
    """Opaque HUD-style marker: dark rim, coloured face, near-white inner glyph."""
    out = frame.copy()
    half = (SIZE - 1) / 2
    for index, (dx, dy) in enumerate(icon_offsets(count, salt)):
        x, y = int(round(half + dx)), int(round(half + dy))
        if not (radius + 1 <= x < SIZE - radius - 1 and radius + 1 <= y < SIZE - radius - 1):
            continue
        cv2.circle(out, (x, y), radius + 1, (26, 22, 20), -1)
        cv2.circle(out, (x, y), radius, PALETTE[index % len(PALETTE)], -1)
        cv2.circle(out, (x, y), max(2, radius - 4), PALETTE[1], -1)
    return out


class IconExclusion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.atlas = atlas_rgb(ATLAS)
        cls.other = atlas_rgb(OTHER)
        cls.local = susu_tracker.LocalTerrain(load_gray(ATLAS))

    def match(self, frame, centre=TRUTH, radius=8, mask=None):
        canonical = cv2.resize(frame, (SIZE, SIZE))
        return self.local.match(canonical, centre, susu_tracker.MINIMAP_SCALE, radius, mask)

    def test_icon_occlusion_does_not_hide_a_real_terrain_fix(self):
        """A frame the tracker can fix without icons must still be fixable with them."""
        clean = crop(self.atlas)
        self.assertIsNotNone(self.match(clean), 'control: clean crop must match on this machine')
        iconed = draw_icons(clean, 16)
        self.assertIsNotNone(
            self.match(iconed),
            'gold/white HUD icons hid a terrain fix that is present without them')

    def test_icons_are_not_matching_evidence(self):
        """Any accept found with icons must also be found from the terrain pixels alone."""
        clean = crop(self.atlas)
        iconed = draw_icons(clean, 20)
        without = self.match(clean)
        self.assertIsNotNone(without)
        with_icons = self.match(iconed)
        self.assertIsNotNone(with_icons)
        self.assertLess(math.dist(with_icons, without), 1.5,
                        'icons may not move or create the fix')

    def test_glyph_holes_ignore_large_bright_terrain(self):
        """Only icon-sized bright blobs are holes; a bright snowfield is terrain."""
        frame = np.full((SIZE, SIZE, 3), (46, 72, 52), np.uint8)
        frame[52:96, 44:88] = (250, 250, 250)          # large bright terrain
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertNotEqual(holes[74, 66], 0, 'large bright terrain was excluded as an icon')
        small = frame.copy()
        cv2.circle(small, (140, 60), 7, (250, 250, 250), -1)
        holes = minimap_symbols.glyph_holes(small)
        self.assertIsNotNone(holes)
        self.assertEqual(holes[60, 140], 0, 'icon-sized blob must be a hole')

    def test_glyph_holes_absent_without_glyphs(self):
        frame = np.full((SIZE, SIZE, 3), (38, 64, 44), np.uint8)
        self.assertIsNone(minimap_symbols.glyph_holes(frame))

    def test_clean_mask_does_not_count_icons_as_terrain(self):
        """Icons are excluded, never counted as extra clean terrain."""
        clean = crop(self.atlas)
        support = self.local.support > 0
        disk = np.count_nonzero(support)
        base = np.count_nonzero(support & (self.local.clean_mask(clean, None) > 0)) / disk
        iconed = draw_icons(clean, 24)
        with_icons = np.count_nonzero(support & (self.local.clean_mask(iconed, None) > 0)) / disk
        self.assertLessEqual(with_icons, base - .05,
                            'icons were counted as clean terrain (%.2f vs %.2f)' % (with_icons, base))

    def test_icons_do_not_relax_the_recovery_support_floor(self):
        """High icon density must abstain (floors kept), never accept on icon pixels.

        The retained recovery gate needs >=80% support and >=70% inner terrain;
        the icon-dense crop must stay below that budget, and the retained
        recovery path (recovery_match) must abstain on it.
        """
        clean = crop(self.atlas)
        iconed = draw_icons(clean, 24)
        keep = self.local.clean_mask(iconed, None)
        disk = np.count_nonzero(self.local.support)
        kept = np.count_nonzero(self.local.support & (keep > 0))
        self.assertLess(kept, .80 * disk,
                        'icon-dense frame must fall below the retained recovery support budget')
        self.assertIsNone(self.local.recovery_match(iconed, TRUTH, susu_tracker.MINIMAP_SCALE, 16., None),
                          'icon-dense frame must not satisfy the retained recovery floor')

    def test_heavy_occlusion_still_abstains(self):
        """Independent occlusion handling is unchanged."""
        clean = crop(self.atlas)
        occluded = clean.copy()
        occluded[40:140, 40:120] = 8
        self.assertIsNone(self.match(occluded), 'heavy occlusion must not confirm a fix')
        self.assertIsNone(self.local.recovery_match(occluded, TRUTH, susu_tracker.MINIMAP_SCALE, 16., None),
                          'the retained recovery path must abstain under heavy occlusion')

    def test_wrong_region_never_confirms_under_icons(self):
        """A frame from another area must not confirm, with or without icons."""
        wrong = crop(self.other)
        self.assertIsNone(self.match(wrong), 'wrong-region crop must not match')
        self.assertIsNone(self.match(draw_icons(wrong, 16)))


# --- Faded, multi-part world POI markers (verified local16 occlusion shape) ---
#
# The verified markers are line-art, not solid bright dots: their near-white ink
# mostly lands at 185-210 after capture/upscale, so the >210 glyph rule sees only
# a few fragments.  No screenshots are stored here; the fixtures below reproduce
# the geometry with a synthetic low-texture map and synthetic marker line-art.

CENTRE = (210., 205.)
MARKER_INK = ((200, 199, 196), (194, 193, 190))


def grass_map(seed=4, size=420):
    """Synthetic low-contrast terrain: map-like detail, no recognisable place."""
    rng = np.random.default_rng(seed)
    noise = cv2.GaussianBlur(rng.normal(0, 1, (size, size)).astype(np.float32), (0, 0), 7)
    noise /= noise.std()
    yy, xx = np.mgrid[0:size, 0:size]
    return np.clip(12. * noise + 6. * np.sin(xx / 47.) * np.cos(yy / 61.) + 90.,
                   0, 255).astype(np.uint8)


def grass_crop(gray, centre=CENTRE):
    scale = susu_tracker.MINIMAP_SCALE
    mapx = (np.float32(centre[0]) + (XS - 89.5) * np.float32(scale)).astype(np.float32)
    mapy = (np.float32(centre[1]) + (YS - 89.5) * np.float32(scale)).astype(np.float32)
    return cv2.cvtColor(cv2.remap(gray, mapx, mapy, cv2.INTER_LINEAR,
                                  borderMode=cv2.BORDER_REFLECT), cv2.COLOR_GRAY2RGB)


def faded_centres(count, salt=0):
    out = []
    for index in range(count):
        angle = index * 2.399963 + salt * .7
        radius = 18. + 42. * ((index * 37 + salt * 11) % 100) / 99.
        out.append((int(round(89.5 + radius * math.cos(angle))),
                    int(round(89.5 + radius * math.sin(angle)))))
    return out


def faded_marker(out, x, y, kind):
    """Opaque marker: dark rim, dull face, several separated near-white strokes."""
    cv2.circle(out, (x, y), 17, (58, 50, 44), -1)
    cv2.circle(out, (x, y), 16, (92, 76, 60), -1)
    ink, faint = MARKER_INK
    if kind == 0:      # ring marker: eight separate arcs + tick fragments
        for angle in range(0, 360, 45):
            cv2.ellipse(out, (x, y), (11, 11), 0, angle + 4, angle + 30, ink, 2)
        cv2.circle(out, (x, y), 2, faint, -1)
        for dx, dy in ((0, -14), (0, 14), (-14, 0), (14, 0)):
            cv2.line(out, (x + dx, y + dy), (x + dx // 2, y + dy // 2), faint, 1)
    elif kind == 1:    # tree marker: separated branches
        for index, half in enumerate((9, 7, 5, 3, 6, 8)):
            cv2.line(out, (x - half, y - 12 + index * 4), (x + half, y - 12 + index * 4),
                     ink if index % 2 else faint, 2)
        cv2.line(out, (x - 1, y - 14), (x - 1, y + 12), faint, 1)
    else:              # compass marker: split ring + detached ticks
        for angle in range(0, 360, 60):
            cv2.ellipse(out, (x, y), (9, 9), 0, angle + 5, angle + 35, ink, 2)
        for dx, dy in ((0, -14), (0, 14), (-14, 0), (14, 0)):
            cv2.line(out, (x + dx, y + dy), (x + dx // 2, y + dy // 2), ink, 1)
        cv2.line(out, (x - 4, y + 4), (x + 4, y - 4), faint, 2)


def draw_faded_icons(frame, count, salt=0):
    out = frame.copy()
    for index, (x, y) in enumerate(faded_centres(count, salt)):
        faded_marker(out, x, y, index % 3)
    return out


class FadedIconOcclusion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.gray = grass_map()
        cls.local = susu_tracker.LocalTerrain(cls.gray)
        cls.clean = grass_crop(cls.gray)

    def match(self, frame):
        return self.local.match(frame, CENTRE, susu_tracker.MINIMAP_SCALE, 26., None)

    def test_faded_multi_part_icons_are_holes(self):
        """Near-white marker ink below the old 210 threshold is still an icon."""
        frame = draw_faded_icons(self.clean, 3)
        holes = minimap_symbols.glyph_holes(frame)
        self.assertIsNotNone(holes, 'faded multi-part icons were not excluded at all')
        for index, (x, y) in enumerate(faded_centres(3)):
            body = holes[y - 18:y + 19, x - 18:x + 19]
            self.assertGreater((body == 0).mean(), .8,
                               'marker %d body was not excluded (%.2f)'
                               % (index, (body == 0).mean()))
        self.assertEqual(holes[5, 5], 255, 'clean terrain must stay terrain')

    def test_faded_multi_icon_occlusion_does_not_hide_a_real_fix(self):
        """Three faded markers must not turn a present terrain fix into a reject."""
        clean = self.match(self.clean)
        self.assertIsNotNone(clean, 'control: clean synthetic crop must match')
        found = self.match(draw_faded_icons(self.clean, 3))
        self.assertIsNotNone(found, 'faded multi-icon occlusion hid a real terrain fix')
        self.assertLess(math.dist(found, clean), 1.5, 'icons may not move the fix')

    def test_faded_rule_leaves_light_and_brown_terrain_alone(self):
        """Pale fields, brown soil and shaded pale paths are not icon bodies."""
        frame = np.full((SIZE, SIZE, 3), (52, 84, 56), np.uint8)
        frame[30:74, 90:150] = (210, 212, 208)     # broad pale field
        frame[120:150, 40:80] = (150, 120, 88)     # brown soil
        frame[60:100, 20:27] = (200, 198, 194)     # pale path
        frame[60:100, 27:33] = (46, 58, 40)        # shaded forest edge
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[50, 120], 255, 'pale field was excluded as an icon')
            self.assertEqual(holes[135, 60], 255, 'brown soil was excluded as an icon')
            self.assertEqual(holes[80, 23], 255, 'shaded pale path was excluded as an icon')

    def test_faded_icons_do_not_make_flat_ground_matchable(self):
        """Excluding icons can only remove evidence; flat ground still abstains."""
        frame = draw_faded_icons(np.full((SIZE, SIZE, 3), (70, 90, 74), np.uint8), 3)
        self.assertIsNone(self.match(frame))

    def test_faded_icons_never_confirm_a_wrong_region(self):
        """A marker-covered crop from another area must not confirm."""
        wrong = crop(atlas_rgb(OTHER))
        self.assertIsNone(self.match(wrong), 'wrong-region crop must not match')
        self.assertIsNone(self.match(draw_faded_icons(wrong, 3)))

    def test_high_frequency_terrain_is_not_an_icon_field(self):
        """Dense bright speckle is terrain or an unknown overlay, not markers."""
        gray = np.random.default_rng(24).integers(20, 235, (420, 420), np.uint8)
        local = susu_tracker.LocalTerrain(gray)
        frame = cv2.cvtColor(gray[120:300, 110:290], cv2.COLOR_GRAY2RGB)
        self.assertIsNotNone(local.match(frame, (200., 210.), 1., 16., None),
                             'dense bright speckle was painted away instead of matched')


# --- Boss gold-frame portrait markers (v0.2.6 local2, session 20261208-023125) ---
#
# The in-game world-boss minimap marker is a compact gold frame around a dark
# portrait.  The packaged palette measured on the session crops is a dull gold
# ring (~200,152,72) that the near-white (>210) and faded-ink (min >185) rules
# never see, so the portrait body stayed in the correlation as terrain.  These
# fixtures reproduce ring/portrait geometry on the same synthetic terrain; no
# screenshots are stored here.  Only shape evidence (compact gold frame, dark
# non-gold interior, uncut box) may exclude a whole portrait body.  The real
# ornate frame is not topologically closed (the beast head breaks it; observed
# gold covers ~30-47 of 48 directions), so an arc that covers fewer than 30
# directions is rejected while a wider partial frame can still qualify.

BOSS_GOLD = (200, 152, 72)
BOSS_FACE = (64, 52, 44)


def draw_boss_frame(frame, centre, radius=19, face=None):
    out = frame.copy()
    cv2.circle(out, centre, radius - 2, BOSS_FACE if face is None else face, -1)
    cv2.circle(out, centre, radius, BOSS_GOLD, 4)
    cv2.circle(out, centre, 2, BOSS_GOLD, -1)
    return out


class BossAvatarOcclusion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.gray = grass_map(11)
        cls.local = susu_tracker.LocalTerrain(cls.gray)
        cls.clean = grass_crop(cls.gray)

    def match(self, frame):
        return self.local.match(frame, CENTRE, susu_tracker.MINIMAP_SCALE, 26., None)

    def test_gold_frame_portrait_body_becomes_a_hole(self):
        """The whole gold frame and its dark portrait are excluded."""
        frame = draw_boss_frame(self.clean, (120, 60))
        holes = minimap_symbols.glyph_holes(frame)
        self.assertIsNotNone(holes, 'boss portrait body was not excluded at all')
        self.assertEqual(holes[60, 120], 0, 'portrait centre stayed terrain')
        self.assertEqual(holes[60, 128], 0, 'dark portrait face stayed terrain')
        self.assertEqual(holes[60, 152], 255, 'terrain away from the marker must stay terrain')

    def test_boss_body_exclusion_keeps_a_real_terrain_fix(self):
        """A frame with a boss portrait must still be fixable from terrain."""
        clean = self.match(self.clean)
        self.assertIsNotNone(clean, 'control: clean synthetic crop must match')
        found = self.match(draw_boss_frame(self.clean, (125, 55)))
        self.assertIsNotNone(found, 'boss portrait occlusion hid a real terrain fix')
        self.assertLess(math.dist(found, clean), 1.5, 'boss marker may not move the fix')

    def test_gold_frame_over_pale_terrain_is_not_masked(self):
        """A gold frame around pale/mid terrain is not a portrait body."""
        frame = draw_boss_frame(self.clean, (120, 60), face=(170, 168, 164))
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[60, 120], 255, 'pale interior was masked as a portrait')

    def test_wheat_like_warm_field_is_not_a_boss_body(self):
        """A broad warm field must stay terrain; compactness is required."""
        frame = self.clean.copy()
        frame[45:115, 60:170] = (205, 160, 80)
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[80, 120], 255, 'warm field was excluded as a boss body')

    def test_gold_road_is_not_a_boss_body(self):
        """A long gold road keeps its pixels; a frame is not a strip."""
        frame = self.clean.copy()
        cv2.line(frame, (30, 90), (170, 96), BOSS_GOLD, 6)
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[93, 100], 255, 'gold road was excluded as a boss body')

    def test_gold_player_arrow_is_not_a_boss_body(self):
        """The centre arrow is solid, not a dark portrait inside a frame."""
        frame = self.clean.copy()
        cv2.fillPoly(frame, [np.int32([(90, 80), (99, 98), (81, 98)])], BOSS_GOLD)
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[105, 90], 255, 'player arrow was expanded into a boss body')

    def test_truncated_gold_frame_is_not_a_boss_body(self):
        """A frame cut by the crop edge cannot prove a whole portrait."""
        frame = self.clean.copy()
        cv2.circle(frame, (10, 90), 17, BOSS_FACE, -1)
        cv2.circle(frame, (10, 90), 19, BOSS_GOLD, 4)
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[90, 10], 255, 'truncated frame was masked as a whole portrait')

    def test_open_gold_arc_is_not_a_boss_body(self):
        """An open arc is not a frame; gold must cover most directions."""
        frame = self.clean.copy()
        cv2.ellipse(frame, (120, 60), (19, 19), 0, 0, 180, BOSS_GOLD, 4)
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[60, 120], 255, 'open arc was masked as a whole portrait')

    def test_centred_gold_frame_is_not_masked(self):
        """A frame at the player arrow centre is left to the conservative path."""
        frame = draw_boss_frame(self.clean, (90, 90))
        holes = minimap_symbols.glyph_holes(frame)
        if holes is not None:
            self.assertEqual(holes[90, 90], 255, 'centre frame was masked without offset evidence')

    def test_one_portrait_keeps_the_recovery_support_budget(self):
        """One portrait leaves enough independent terrain for the retained gate."""
        frame = draw_boss_frame(self.clean, (125, 55))
        keep = self.local.clean_mask(frame, None)
        disk = np.count_nonzero(self.local.support)
        kept = np.count_nonzero(self.local.support & (keep > 0))
        self.assertGreaterEqual(kept, .80 * disk,
                                'one portrait must keep the retained recovery support budget')

    def test_dense_boss_bodies_do_not_relax_the_recovery_support_floor(self):
        """High boss density must abstain (support floors kept), never accept.

        The retained recovery gate needs >=80% support and >=70% inner terrain;
        four portraits must stay below that budget and the retained recovery
        path must abstain instead of accepting on portrait pixels.
        """
        frame = self.clean.copy()
        for centre in ((55, 55), (125, 55), (55, 125), (125, 125)):
            frame = draw_boss_frame(frame, centre)
        keep = self.local.clean_mask(frame, None)
        disk = np.count_nonzero(self.local.support)
        kept = np.count_nonzero(self.local.support & (keep > 0))
        self.assertLess(kept, .80 * disk,
                        'boss-dense frame must fall below the retained recovery support budget')
        self.assertIsNone(self.local.recovery_match(frame, CENTRE, susu_tracker.MINIMAP_SCALE, 16., None),
                          'boss-dense frame must not satisfy the retained recovery floor')


if __name__ == '__main__':
    unittest.main()
