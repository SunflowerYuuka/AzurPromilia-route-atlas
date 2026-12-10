"""Offline north-up minimap localization in the selected Susu image's pixels."""
from concurrent.futures import CancelledError, ThreadPoolExecutor

import error_log
from enum import StrEnum
import logging
import math

import cv2
import numpy as np

from minimap_evidence import MotionHistory, canonical_mask, enough_terrain, estimate_translation
from minimap_symbols import glyph_holes
from vision import Tracker, load_gray
from experimental_minimap import ExperimentDiagnostic, bounded_coarse_proposal

# RANSAC similarity fit from the 1120x760 recording map to this image revision.
# 153 inliers. The small off-diagonal terms account for subpixel fit noise.
VALLEY_IMAGE = '100000-a07a3df7b411.webp'
RECORDING_TO_VALLEY = np.array([[.326512, .00013335, 554.3774],
                                [-.00013335, .326512, 1046.5686]])
MINIMAP_SCALE = 1.75 * .326512


def _match_scores(stats):
    """Bounded (peak, second, margin, support ratio) for diagnostics only.

    Never an input to acceptance, thresholds or the returned centre; returns None
    when no score was produced (bounds/window/support/flat rejections).
    """
    if not stats or 'peak' not in stats:
        return None
    peak = float(stats['peak'])
    second = float(stats['second'])
    if not math.isfinite(peak):
        return None
    if not math.isfinite(second):
        second = -1.
    margin = peak - second
    ratio = float(stats.get('support_ratio', 0.))
    if not (math.isfinite(margin) and math.isfinite(ratio)):
        return None
    return (round(peak, 4), round(second, 4), round(margin, 4), round(ratio, 4))


class LocalTerrain:
    """Check current terrain against a bounded neighborhood in atlas pixels."""
    def __init__(self, gray):
        self.gray = np.ascontiguousarray(gray)
        self.support = np.zeros((180, 180), np.uint8)
        cv2.circle(self.support, (90, 90), 76, 1, -1)
        self.fov = self.support.copy()
        cv2.circle(self.support, (90, 90), 13, 0, -1)

    def clean_mask(self, canonical, mask):
        """A conservative positive terrain mask, independent of matched positions."""
        r, g, b = canonical.astype(np.int16).transpose(2, 0, 1)
        pigment = (r >= 85) & (r-g >= 23) & (r-b >= 16)
        keep = 1 - cv2.dilate(pigment.astype(np.uint8), np.ones((7,7), np.uint8))
        # Icon holes are icon-sized bright/gold blobs, so they stay excluded even
        # when the HUD color mask is withheld for lacking enough clean terrain.
        holes = glyph_holes(canonical)
        if holes is not None:
            keep &= holes > 0
        if mask is not None:
            keep &= mask > 0
        return keep

    @staticmethod
    def _normalize_frame(canonical, keep):
        valid = keep.astype(np.float32)
        den = cv2.GaussianBlur(valid, (0,0), 10)
        rgb = canonical.astype(np.float32)
        low = cv2.GaussianBlur(rgb * valid[:,:,None], (0,0), 10) / np.maximum(den[:,:,None], .01)
        return np.uint8(np.clip(rgb - low + 128, 0, 255))

    def recovery_match(self, canonical, anchor, scale, radius, mask):
        """Try photometric normalization only inside an existing candidate's search area."""
        return self._normalized_match(canonical, anchor, scale, radius,
                                      self.clean_mask(canonical, mask))

    def _normalized_match(self, canonical, anchor, scale, radius, keep):
        if not .3 <= scale <= 1.3 or not 0 < radius <= 64:
            return None
        # Don't invent texture when there is little independent terrain left.
        support = (self.support > 0) & (keep > 0)
        inner = (self.support > 0) & (cv2.erode(keep, np.ones((5,5), np.uint8)) > 0)
        if np.count_nonzero(support) < .80 * np.count_nonzero(self.support) or np.count_nonzero(inner) < .70 * np.count_nonzero(self.support):
            return None
        if np.count_nonzero((self.support > 0) & (keep == 0)) < 12:
            return None
        query = self._normalize_frame(canonical, keep)
        # Compute the map normalization locally with a kernel halo; never scan
        # a new region or reuse masked data in regional SIFT/LoFTR proposals.
        blur_sigma = 10 * scale
        pad = math.ceil(radius) + math.ceil(76*scale) + math.ceil(5*blur_sigma) + 4
        x, y = anchor
        left, top = max(0, math.floor(x)-pad), max(0, math.floor(y)-pad)
        right, bottom = min(self.gray.shape[1], math.ceil(x)+pad), min(self.gray.shape[0], math.ceil(y)+pad)
        patch = self.gray[top:bottom,left:right].astype(np.float32)
        if patch.size == 0:
            return None
        terrain = np.uint8(np.clip(patch-cv2.GaussianBlur(patch,(0,0),blur_sigma)+128,0,255))
        verifier = LocalTerrain(terrain)
        local_anchor = (x-left, y-top)
        winner = verifier.match(query, local_anchor, scale, radius, keep)
        if winner is None:
            return None
        return (winner[0]+left, winner[1]+top), np.uint8(support)

    def match(self, canonical, anchor, scale, radius, mask, *, peak_floor=.68, stats=None):
        """Return the verified centre; optionally explain the decision in ``stats``.

        ``stats`` is a caller-owned dict (or None). Filling it never changes a
        threshold, the return value or any acceptance decision; it is read-only
        diagnostics for the candidate/rejection telemetry.
        """
        def report(value, reason, **fields):
            if stats is not None:
                stats.clear()
                stats.update(reason=reason, **fields)
            return value

        if not .3 <= scale <= 1.3 or not 0 < radius <= 64:
            return report(None, 'bounds')
        half = math.ceil(76 * scale)
        size = 2 * half + 1
        gray = cv2.cvtColor(canonical, cv2.COLOR_RGB2GRAY)
        if mask is None:
            # Without a HUD mask the icons would otherwise enter the correlation
            # as if they were terrain; remove only icon-sized bright/gold blobs.
            holes = glyph_holes(canonical)
            keep = self.support if holes is None else self.support & (holes > 0)
        else:
            keep = self.support & (mask > 0)
        # Reserve source support for all interpolation taps. At subpixel
        # scales the area prefilter also needs a fully clean neighborhood.
        footprint = 2 * math.ceil(1 / scale) + 1
        keep = cv2.erode(np.uint8(keep), np.ones((footprint, footprint), np.uint8),
                         borderType=cv2.BORDER_CONSTANT, borderValue=0)
        if scale < 1:
            gray = cv2.blur(gray, (footprint, footprint))
        transform = np.float32([[scale, 0, half - 90 * scale], [0, scale, half - 90 * scale]])
        mask = cv2.warpAffine(keep, transform, (size, size), flags=cv2.INTER_NEAREST)
        support = int(np.count_nonzero(mask))
        required = .42 * math.pi * (76 * scale)**2
        if support < required:
            return report(None, 'support', support=float(support), required=float(required),
                          support_ratio=float(support / required) if required else 0.)
        tpl = cv2.warpAffine(gray, transform, (size, size))
        deviation = float(tpl[mask != 0].std())
        if deviation < 5:
            return report(None, 'flat', std=deviation,
                          support_ratio=float(support / required) if required else 0.)
        ax, ay = anchor
        pad = math.ceil(radius) + half
        x0, y0 = max(0, math.floor(ax) - pad), max(0, math.floor(ay) - pad)
        x1, y1 = min(self.gray.shape[1], math.ceil(ax) + pad + 1), min(self.gray.shape[0], math.ceil(ay) + pad + 1)
        if min(x1 - x0, y1 - y0) < size:
            return report(None, 'window')
        scores = cv2.matchTemplate(self.gray[y0:y1, x0:x1], tpl, cv2.TM_CCOEFF_NORMED, mask=mask)
        scores[~np.isfinite(scores) | (scores > 1.001)] = -np.inf
        yy, xx = np.ogrid[:scores.shape[0], :scores.shape[1]]
        scores[(xx+x0+half-ax)**2 + (yy+y0+half-ay)**2 > radius**2] = -np.inf
        _, peak, _, (x, y) = cv2.minMaxLoc(scores)
        ratio = float(support / required) if required else 0.
        scores[(xx-x)**2 + (yy-y)**2 <= max(3, round(10 * scale))**2] = -np.inf
        second = float(cv2.minMaxLoc(scores)[1])
        if peak < peak_floor:
            return report(None, 'peak', peak=float(peak), second=second,
                          margin=float(peak-second), support_ratio=ratio, std=deviation)
        if peak - second < .09:
            return report(None, 'ambiguous', peak=float(peak), second=second,
                          margin=float(peak-second), support_ratio=ratio, std=deviation)
        return report((float(x0 + x + half), float(y0 + y + half)), 'ok',
                      peak=float(peak), second=second, margin=float(peak-second),
                      support_ratio=ratio, std=deviation)


class SusuTracker:
    def __init__(self, area):
        self.area = area
        self.dense_fallback = None
        self.next_recording_probe = -math.inf
        self.last_method = 'none'
        self.recording = Tracker() if (area['id'] == '100000' and
                                       area['image'].name == VALLEY_IMAGE) else None
        self.sift = cv2.SIFT_create(contrastThreshold=.008)
        self.index = None
        self.position = self.pending = self.last_time = self.last_good = None
        self.locked = False
        self.motion = MotionHistory()
        self.mask = np.zeros((180, 180), np.uint8)
        cv2.circle(self.mask, (90, 90), 76, 255, -1)
        cv2.circle(self.mask, (90, 90), 13, 0, -1)

    def _prepare_index(self, terrain=None):
        if self.index is not None:
            return True
        if terrain is None:
            terrain = load_gray(self.area['image'])
        enhanced_map = cv2.createCLAHE(3, (32, 32)).apply(terrain)
        points, features = self.sift.detectAndCompute(enhanced_map, None)
        if features is None or len(points) < 2:
            return False
        index = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=80))
        index.add([features])
        index.train()
        self.points = np.float32([k.pt for k in points])
        self.index = index
        return True

    def _query_features(self, canonical, mask=None):
        """SIFT query features whose support never crosses an excluded region.

        OpenCV's SIFT descriptor patch is roughly 1.8x the keypoint size on
        each side. Detection is restricted to the usable terrain and every
        remaining keypoint's square descriptor support must stay inside that
        eroded terrain, so avatar pixels can never contribute to a descriptor
        even indirectly through a boundary keypoint.
        """
        gray = cv2.cvtColor(canonical, cv2.COLOR_RGB2GRAY)
        if mask is not None:
            usable = (self.mask > 0) & (np.asarray(mask) > 0)
            if not usable.any():
                return [], None
            # A constant placeholder taken from usable pixels keeps the
            # photometric transform and scale space independent of the occluder
            # content. It is never evidence: detection is restricted to the
            # eroded usable mask below and every descriptor support box must
            # stay inside it. The caller's crop is not modified.
            placeholder = int(np.median(gray[usable]))
            gray = gray.copy()
            gray[~usable] = placeholder
        enhanced = cv2.createCLAHE(3, (3, 3)).apply(gray)
        valid = self.mask
        if mask is not None:
            # Keep detected centres away from the hole boundary as well; the
            # scale-space blur reads a neighborhood around each keypoint.
            valid = cv2.erode(np.uint8(usable), np.ones((9, 9), np.uint8),
                              borderType=cv2.BORDER_CONSTANT, borderValue=0)
        keys, descriptors = self.sift.detectAndCompute(enhanced, valid)
        if mask is None or not keys:
            return keys, descriptors
        h, w = valid.shape
        kept = []
        for index, key in enumerate(keys):
            radius = int(math.ceil(1.8 * float(key.size))) + 2
            x, y = int(key.pt[0]), int(key.pt[1])
            if (x - radius < 0 or y - radius < 0 or x + radius >= w or y + radius >= h
                    or not valid[y-radius:y+radius+1, x-radius:x+radius+1].all()):
                continue
            kept.append(index)
        if not kept:
            return [], None
        return [keys[index] for index in kept], descriptors[kept]

    def _terrain(self, canonical, mask=None):
        keys, descriptors = self._query_features(canonical, mask)
        if descriptors is None or len(keys) < 6 or not self._prepare_index():
            return None, 0, MINIMAP_SCALE
        matches = [m for m, n in self.index.knnMatch(descriptors, k=2)
                   if m.distance < .88 * n.distance]
        if len(matches) < 6:
            return None, 0, MINIMAP_SCALE
        offsets = np.float32([keys[m.queryIdx].pt for m in matches]) - 90
        target = self.points[[m.trainIdx for m in matches]]
        # With a north-up camera, independent terrain features vote for a
        # common center. Try nearby scales for region or HUD zoom differences.
        best_xy, best_votes, best_scale = None, 0, MINIMAP_SCALE
        for scale in (MINIMAP_SCALE, MINIMAP_SCALE*.8, MINIMAP_SCALE*1.25,
                      MINIMAP_SCALE*.65, MINIMAP_SCALE*1.6, MINIMAP_SCALE*2):
            centers = target - scale*offsets
            distances = np.linalg.norm(centers[:, None] - centers, axis=2)
            groups = distances < 2.8
            group = groups[groups.sum(axis=1).argmax()]
            # Multiple SIFT orientations on one landmark are a single vote.
            locations = np.unique(np.round(target[group]/3), axis=0)
            votes = len(locations)
            if votes < 6 or votes <= best_votes:
                continue
            if min(np.linalg.eigvalsh(np.cov(offsets[group].T))) < 55:
                continue
            xy = np.median(centers[group], axis=0)
            if 0 <= xy[0] < self.area['width'] and 0 <= xy[1] < self.area['height']:
                best_xy, best_votes, best_scale = tuple(map(float, xy)), votes, scale
        return best_xy, best_votes, best_scale

    def reset_tracking(self):
        self.pending, self.locked, self.last_good = None, False, None
        self.motion.reset()
        self.next_recording_probe = -math.inf
        if self.recording is not None:
            self.recording.reset_tracking()

    def _commit(self, xy, t, scale):
        if not self.motion.commit(xy, t, scale):
            self.pending, self.locked = None, False
            return False
        self.position, self.pending, self.locked, self.last_good = xy, None, True, t
        return True

    def update(self, rgb_numpy_minimap, t_seconds, *, validate=None, terrain_mask=None,
               allow_raw_fallback=False, boss_mask=None):
        frame = np.asarray(rgb_numpy_minimap)
        t = float(t_seconds)
        self.last_method = 'none'
        if (not math.isfinite(t) or frame.ndim != 3 or frame.shape[2] != 3 or
                frame.dtype != np.uint8 or min(frame.shape[:2]) < 40 or
                (self.last_time is not None and t <= self.last_time)):
            self.reset_tracking()
            return self.position, False, 0
        if (self.last_time is not None and t-self.last_time > 1
                or self.motion.shape not in (None, frame.shape)
                or self.last_good is not None and t-self.last_good >= 3):
            self.reset_tracking()
        self.last_time = t
        canonical = cv2.resize(frame, (180, 180))
        mask = canonical_mask(terrain_mask, frame.shape)
        boss = canonical_mask(boss_mask, frame.shape)
        if boss is not None:
            mask = boss if mask is None else np.minimum(mask, boss)
            if not boss.all():
                # A confirmed boss portrait is a hard occluder: the raw regional
                # fallback would put its pixels back into the search. Ordinary
                # HUD icon holes stay excluded too, even when only the portrait
                # mask is supplied by the caller.
                allow_raw_fallback = False
                icons = glyph_holes(canonical)
                if icons is not None:
                    mask = np.minimum(mask, icons)
        self.motion.advance(canonical, frame.shape, mask)
        has_holes = mask is not None and not mask.all()
        # A confirmed boss portrait is a hard occluder, but the rest of the
        # frame is still valid terrain: SIFT is searched with the mask applied
        # instead of dropping the frame. LoFTR has no per-pixel exclusion.
        bossed = boss is not None and not boss.all()
        masked_sift = bossed and has_holes and enough_terrain(mask)
        # Old non-boss partial-mask gate: only optional symbol holes may use the
        # original raw regional paths, and only when enough clean terrain remains.
        retry_raw = (has_holes and not bossed and allow_raw_fallback
                     and enough_terrain(mask))
        regional_eligible = not has_holes or retry_raw or masked_sift
        if self.recording is not None and (not regional_eligible or self.dense_fallback is None
                                           or t >= self.next_recording_probe):
            def accept_recording(local, recording_scale):
                xy = tuple((RECORDING_TO_VALLEY @ (*local, 1.)).tolist())
                scale = recording_scale * math.hypot(*RECORDING_TO_VALLEY[:, 0])
                return self._commit(xy, t, scale)

            mask_kwargs = {'terrain_mask': mask} if mask is not None else {}
            if retry_raw:
                mask_kwargs['allow_raw_fallback'] = True
            _, ok, votes = self.recording.update(frame, t, validate=validate, accept=accept_recording, **mask_kwargs)
            if ok:
                self.last_method = 'recording'
                return self.position, True, votes
            # Give the recorded terrain's first observation one confirmation
            # frame before building the larger full-region feature index.
            if self.recording.pending is not None:
                self.pending, self.locked = None, False
                return self.position, False, votes
            # Outside the small reference area, three global template searches
            # cost more than local verification. Probe periodically, not every frame.
            if regional_eligible:
                self.next_recording_probe = t + 4.
        # SIFT is queried with the mask applied; LoFTR's receptive field and
        # attention have no exact per-pixel exclusion contract, so it is skipped
        # for this frame instead of being run on the raw pixels.
        if not regional_eligible:
            self.pending, self.locked = None, False
            return self.position, False, 0
        xy, votes, scale = self._terrain(canonical, mask if masked_sift else None)
        self.last_method = 'sift' if xy is not None else 'none'
        if xy is None and self.dense_fallback is not None and not masked_sift:
            previous = self.position if self.last_good is not None else None
            xy, votes = self.dense_fallback(frame, previous)
            scale = MINIMAP_SCALE  # The verifier samples the map at this fixed scale.
            if xy is not None:
                self.last_method = 'loftr'
        if xy is None or not self.motion.gate.agrees(xy, t, self.motion.evidence, scale):
            self.pending, self.locked = None, False
            return self.position, False, votes
        continuous = self.motion.evidence is not None and self.motion.gate.position is not None
        if not (self.locked and (continuous or math.dist(self.position, xy) <= 25) or
                self.pending is not None and math.dist(self.pending, xy) <= 15):
            self.pending, self.locked = xy, False
            return self.position, False, votes
        if validate is not None:
            validate()
        trusted = self._commit(xy, t, scale)
        return self.position, trusted, votes


class TrackingStage(StrEnum):
    INDEXING = 'indexing'
    SEARCHING = 'searching'
    WAITING = 'waiting'
    NO_CANDIDATE = 'no_candidate'
    SEARCH_FAILED = 'search_failed'
    EXPIRED = 'expired'
    REJECTED = 'rejected'
    DUPLICATE = 'duplicate'
    LOCKED = 'locked'


# Bounded evidence for a completed search that returned no candidate. A search
# callable may publish one of these; anything else is reported as the generic
# no_candidate and never as free text.
SEARCH_DETAILS = frozenset({'sift_miss', 'loftr_not_configured', 'no_index_candidate',
                            'inference_rejected', 'precheck_skipped', 'no_match', 'no_candidate'})


def _submit_logged(pool, stage, fn, *args):
    """Observe actual failures once, even if this proposal has since expired."""
    future = pool.submit(fn, *args)

    def completed(result):
        if not result.cancelled():
            exc = result.exception()
            if exc is not None and not isinstance(exc, CancelledError):
                error_log.record_error_async(stage, exc)

    future.add_done_callback(completed)
    return future


class FastSusuTracker:
    """The capture loop owns trust; the single background job only proposes."""
    def __init__(self, local, search, pool=None, *, prepare=None, coarse_search=None):
        self.local, self.search = local, search
        self.coarse_search = coarse_search
        self.coarse_enabled = False
        self.coarse_next_search = -math.inf
        self.coarse_sample = ''
        self.coarse_generation = None
        self.coarse_origin_sample = ''
        self.coarse_query_time = None
        self.origin_sample = ''
        self.origin_generation = None
        self.notes = []  # Only the current update, drained by the capture worker.
        self.last_proposal_source = 'standard'
        self.last_proposal_backend = ''
        self.current_sample = ''
        self.current_generation = None
        self.pool = pool if pool is not None else ThreadPoolExecutor(max_workers=1, thread_name_prefix='map-search')
        self.warming = _submit_logged(self.pool, 'navigation.index', prepare) if prepare is not None else None
        self.position = None
        self.anchor = None
        self.motion = MotionHistory()
        self.job = None
        self.epoch = 0
        self.reset_tracking()

    def reset_tracking(self):
        self.epoch += 1
        if self.job is not None:
            self.job[0].cancel()
        self.motion.reset()
        self.last_time = self.last_good = self.scale = self.pending = self.previous_pixels = None
        self.normalized_pending = None
        self.next_search = -math.inf
        self.last_method = 'none'
        self.last_proposal_backend = ''
        self.recovery_pending = None
        self.recovery_followup = None
        self.previous_generation = None
        self.last_stage = TrackingStage.INDEXING if self.warming is not None else TrackingStage.SEARCHING

    recovery_enabled = False
    recovery_pending = None
    recovery_motion = staticmethod(estimate_translation)

    def configure_experiments(self, *, coarse_enabled=False, coarse_search=None):
        self.coarse_enabled = coarse_enabled is True
        if coarse_search is not None:
            self.coarse_search = coarse_search
        elif self.coarse_enabled and self.coarse_search is None:
            self.coarse_search = CoarseTerrain(self.local)

    def _diagnose(self, phase, reason='', source='none', votes=0, candidate=None, sample='', generation=None,
                  captured_at=None, *, scale=None, scores=None, backend=''):
        self.notes.append(ExperimentDiagnostic(phase, reason, source, str(sample), generation,
                                               captured_at, candidate, candidate_count=votes,
                                               scale=scale, scores=scores, backend=backend))

    def pop_diagnostics(self):
        pending = tuple(self.notes)
        self.notes.clear()
        return pending

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _accept(self, xy, t, scale, votes, validate, method):
        if not self.motion.gate.agrees(xy, t, self.motion.evidence, scale):
            self._diagnose('motion_veto', 'motion_conflict', method, votes, xy, sample=self.current_sample, generation=self.current_generation, captured_at=t)
            return self.position, False, 0
        if validate is not None:
            validate()
        if not self.motion.commit(xy, t, scale):
            return self.position, False, 0
        self.position, self.scale, self.last_good = xy, scale, t
        # Search-only anchor for the next bounded fallback. It records the
        # capture generation and scale that produced the trusted fix; a reset
        # within the same generation keeps it, a different generation must never
        # use it. Without a scale there is no usable search footprint.
        self.anchor = ((xy, float(scale), self.current_generation)
                       if scale is not None else None)
        self.last_method = method
        self.last_stage = TrackingStage.LOCKED
        self.pending = self.recovery_pending = self.recovery_followup = None
        self.normalized_pending = None
        return xy, True, votes

    def _recovery_agrees(self, anchor, scale, previous, previous_mask, current, current_mask, xy):
        evidence = self.recovery_motion(previous, current, previous_mask, current_mask)
        if evidence is None:
            return 'insufficient_evidence'
        predicted = (anchor[0]-scale*evidence.dx, anchor[1]-scale*evidence.dy)
        return ('correlation_succeeded' if math.dist(predicted, xy) <= min(6., scale*(4.+2.*evidence.residual))
                else 'motion_conflict')

    def update(self, rgb, captured_at, *, validate=None, terrain_mask=None, allow_raw_fallback=False,
               boss_mask=None, diagnostic_sample='', generation=None):
        frame, t = np.asarray(rgb), float(captured_at)
        self.notes.clear()
        self.current_sample, self.current_generation = str(diagnostic_sample), generation
        self.last_method = 'none'
        if (not math.isfinite(t) or frame.dtype != np.uint8 or frame.ndim != 3
                or frame.shape[2] != 3 or min(frame.shape[:2]) < 40
                or self.last_time is not None and t <= self.last_time):
            self.reset_tracking()
            return self.position, False, 0
        if (self.last_time is not None and t - self.last_time > 1
                or self.motion.shape not in (None, frame.shape)
                or self.recovery_enabled and self.previous_generation is not None
                and generation != self.previous_generation):
            self.reset_tracking()
        self.last_time = t
        self.previous_generation = generation
        pixels = frame.tobytes()
        independent = pixels != self.previous_pixels
        self.previous_pixels = pixels
        if not independent:
            self.last_stage = TrackingStage.DUPLICATE
            self._diagnose('duplicate', 'duplicate', sample=self.current_sample, generation=generation, captured_at=t)
            return self.position, False, 0
        canonical = cv2.resize(frame, (180, 180))
        mask = canonical_mask(terrain_mask, frame.shape)
        boss = canonical_mask(boss_mask, frame.shape)
        if boss is not None:
            mask = boss if mask is None else np.minimum(mask, boss)
            if not boss.all():
                # A confirmed boss portrait is a hard occluder: the raw regional
                # fallback would put its pixels back into the search. Ordinary
                # HUD icon holes stay excluded too, even when only the portrait
                # mask is supplied by the caller.
                allow_raw_fallback = False
                icons = glyph_holes(canonical)
                if icons is not None:
                    mask = np.minimum(mask, icons)
        if self.last_good is not None and t - self.last_good >= 2:
            # Once the old anchor expires it cannot veto a verified teleport.
            self.motion.reset()
            self.last_good = None
        self.motion.advance(canonical, frame.shape, mask)
        raw_matched = False
        if self.last_good is not None and t - self.last_good <= .8:
            radius = min(32., 8 + 40 * (t - self.last_good))
            xy = self.local.match(canonical, self.position, self.scale, radius, mask)
            if xy is not None:
                raw_matched = True
                result = self._accept(xy, t, self.scale, 0, validate, 'local')
                if result[1]:
                    if self.job is not None and self.job[1] == self.epoch:
                        self.epoch += 1  # A new local lock supersedes the outstanding search.
                        self.job[0].cancel()
                    return result
        outcome = None  # A completed attempt takes precedence over its newly queued retry.
        if self.recovery_followup is not None:
            until, old_frame, old_mask, old_generation = self.recovery_followup
            self.recovery_followup = None  # One broken link ends the chain.
            if not raw_matched and self.recovery_enabled and generation == old_generation and t <= until:
                match = self.local.recovery_match(canonical, self.position, self.scale, 16, mask)
                if match is not None:
                    xy, new_mask = match
                    reason = self._recovery_agrees(self.position, self.scale, old_frame, old_mask, canonical, new_mask, xy)
                    if reason == 'correlation_succeeded':
                        result = self._accept(xy, t, self.scale, 0, validate, 'recovery_local')
                        if result[1]:
                            self.recovery_followup = until, canonical, new_mask, generation
                            return result
                    elif reason == 'motion_conflict':
                        self._diagnose('motion_veto', reason, 'recovery_local', sample=self.current_sample,
                                       generation=generation, captured_at=t)
        if self.recovery_pending is not None:
            anchor, scale, votes, seen, old_frame, old_mask, old_generation = self.recovery_pending
            self.recovery_pending = None
            if self.recovery_enabled and generation == old_generation and 0 < t-seen <= .8:
                outcome = TrackingStage.REJECTED
                match = self.local.recovery_match(canonical, anchor, scale, 16, mask)
                reason = 'correlation_failed'
                if match is not None:
                    xy, new_mask = match
                    reason = self._recovery_agrees(anchor, scale, old_frame, old_mask, canonical, new_mask, xy)
                    if reason == 'correlation_succeeded':
                        result = self._accept(xy, t, scale, votes, validate, 'relock')
                        if result[1]:
                            self._diagnose('verify_second', reason, 'recovery', votes,
                                           sample=self.current_sample, generation=generation, captured_at=t,
                                           scale=scale, backend='recovery')
                            self.last_proposal_source = 'recovery'
                            self.last_proposal_backend = 'recovery'
                            self.recovery_followup = t + .8, canonical, new_mask, generation
                            return result
                self._diagnose('verify_second', reason, 'recovery', votes,
                               sample=self.current_sample, generation=generation, captured_at=t,
                               scale=scale, backend='recovery')
        if self.normalized_pending is not None:
            anchor, scale, seen, seen_generation = self.normalized_pending
            self.normalized_pending = None
            # A bounded normalized candidate is evidence only for the capture
            # generation that produced it, even when recovery is disabled.
            if generation == seen_generation and 0 < t - seen <= .8:
                outcome = TrackingStage.REJECTED
                stats = {}
                xy = self.local.match(canonical, anchor, scale, 16, mask, stats=stats)
                reason = 'correlation_failed' if xy is None else 'correlation_succeeded'
                self._diagnose('verify_second', reason, 'recovery', 0,
                               sample=self.current_sample, generation=generation, captured_at=t,
                               scale=scale, scores=_match_scores(stats), backend='recovery')
                if xy is not None:
                    result = self._accept(xy, t, scale, 0, validate, 'relock')
                    if result[1]:
                        return result
        if self.pending is not None:
            anchor, scale, votes, seen, sample, sample_generation = self.pending
            self.pending = None
            if 0 < t - seen <= .8:
                outcome = TrackingStage.REJECTED
                stats = {}
                xy = self.local.match(canonical, anchor, scale, 16, mask, stats=stats)
                reason = 'correlation_failed' if xy is None else 'correlation_succeeded'
                self._diagnose('verify_second', reason, self.last_proposal_source, votes,
                               sample=self.current_sample, generation=generation, captured_at=t,
                               scale=scale, scores=_match_scores(stats),
                               backend=self.last_proposal_backend)
                if xy is not None:
                    result = self._accept(xy, t, scale, votes, validate, 'relock')
                    if result[1]:
                        return result
            else:
                outcome = TrackingStage.EXPIRED
                self._diagnose('timeout', 'timeout', self.last_proposal_source, sample=sample,
                               generation=sample_generation, captured_at=seen)
        if self.job is not None and self.job[0].done():
            future, epoch, seen, source = self.job
            self.job = None
            origin = (self.coarse_sample, self.coarse_generation) if source == 'coarse' else (self.origin_sample, self.origin_generation)
            if epoch == self.epoch and 0 < t - seen <= 2:
                try:
                    result = future.result()
                    xy, scale, votes = result[:3]
                    detail = result[3] if len(result) == 4 else ''
                except CancelledError:
                    pass  # an invalidated search is not a failed search
                except Exception:
                    logging.getLogger(__name__).error('Background map search failed; see local error details')
                    outcome = outcome or TrackingStage.SEARCH_FAILED
                    self._diagnose('search_failed', source=source, sample=origin[0], generation=origin[1], captured_at=seen)
                else:
                    if xy is None:
                        outcome = outcome or TrackingStage.NO_CANDIDATE
                        # The reason travels with this future's own result, so a
                        # retired job or a replaced coarse callable cannot leak.
                        if not isinstance(detail, str) or detail not in SEARCH_DETAILS:
                            detail = 'no_candidate'
                        self._diagnose('no_candidate', detail, source, sample=origin[0],
                                       generation=origin[1], captured_at=seen)
                        # Masked SIFT is the only engine that can honour the whole
                        # portrait hole; when it finds nothing, retry the remaining
                        # terrain with the established normalized regional matcher,
                        # bounded to the last trusted fix. That fix only bounds the
                        # search and must belong to this capture generation; the
                        # candidate still has to pass the unchanged local recheck
                        # and the unchanged two-frame arrival gate.
                        anchor = self.anchor
                        if (source == 'standard' and anchor is not None
                                and anchor[2] == generation
                                and boss is not None and not boss.all()
                                and mask is not None and not mask.all()
                                and enough_terrain(mask)):
                            anchor_xy, anchor_scale = anchor[0], float(anchor[1])
                            bounded = self.local.recovery_match(canonical, anchor_xy,
                                                                anchor_scale, 64., mask)
                            if bounded is not None:
                                proposal = tuple(float(value) for value in bounded[0])
                                stats = {}
                                confirmed = self.local.match(canonical, proposal, anchor_scale,
                                                            16., mask, stats=stats)
                                if confirmed is not None:
                                    self.last_proposal_source = 'recovery'
                                    self.last_proposal_backend = 'recovery'
                                    self._diagnose('verify_current', 'candidate', 'recovery', 0,
                                                   confirmed, sample=self.current_sample,
                                                   generation=generation, captured_at=t,
                                                   scale=anchor_scale,
                                                   scores=_match_scores(stats), backend='recovery')
                                    self.normalized_pending = (confirmed, anchor_scale, t, generation)
                                    self.last_stage = TrackingStage.SEARCHING
                                    return self.position, False, 0
                        if (source == 'standard' and self.coarse_enabled and self.coarse_search is not None
                                # The coarse proposal compares the whole raw crop,
                                # so a masked frame skips it explicitly.
                                and t >= self.coarse_next_search and (mask is None or mask.all())):
                            self.coarse_next_search = t + 1.0
                            self.coarse_origin_sample = origin[0]
                            self.coarse_sample, self.coarse_generation = str(diagnostic_sample), generation
                            self.coarse_query_time = t
                            self._diagnose('search_started', source='coarse', sample=self.coarse_sample,
                                           generation=generation, captured_at=t)
                            future = _submit_logged(self.pool, 'navigation.search', self.coarse_search, frame.copy())
                            self.job = future, epoch, t, 'coarse'
                    else:
                        backend = getattr(self.search if source == 'standard' else self.coarse_search,
                                          'backend', '')
                        self.last_proposal_source = source
                        self.last_proposal_backend = backend
                        if source == 'coarse':
                            self._diagnose('coarse_candidate', 'proposal', source, votes, xy,
                                           sample=origin[0], generation=origin[1], captured_at=seen,
                                           scale=scale, backend=backend)
                        stats = {}
                        current = self.local.match(canonical, xy, scale, min(64., 12+40*(t-seen)), mask,
                                                   stats=stats)
                        self._diagnose('verify_current', 'candidate', source, votes, xy,
                                       sample=self.current_sample, generation=generation, captured_at=t,
                                       scale=scale, scores=_match_scores(stats), backend=backend)
                        if current is not None:
                            self.pending = current, scale, votes, t, self.current_sample, generation
                            self.last_stage = TrackingStage.SEARCHING
                            return self.position, False, votes
                        if (self.recovery_enabled and source == 'standard'
                                and generation is not None and generation == self.origin_generation):
                            recovery = self.local.recovery_match(canonical, xy, scale, min(64., 12+40*(t-seen)), mask)
                            if recovery is not None:
                                center, support = recovery
                                self._diagnose('verify_current', 'pending_recheck', 'recovery', votes, center,
                                               sample=self.current_sample, generation=generation, captured_at=t,
                                               scale=scale, backend='recovery')
                                self.recovery_pending = center, scale, votes, t, canonical, support, generation
                                self.last_stage = TrackingStage.SEARCHING
                                return self.position, False, votes
                        outcome = TrackingStage.REJECTED
                        self._diagnose('rejected', 'correlation_failed', source, votes, xy,
                                       sample=self.current_sample, generation=generation, captured_at=t,
                                       scale=scale, scores=_match_scores(stats), backend=backend)
            elif epoch == self.epoch:
                outcome = outcome or TrackingStage.EXPIRED
                self._diagnose('timeout', 'timeout', source, sample=origin[0],
                               generation=origin[1], captured_at=seen)
        if self.warming is not None:
            if not self.warming.done():
                self.last_stage = TrackingStage.INDEXING
                return self.position, False, 0
            try:
                if self.warming.result() is False:
                    outcome = outcome or TrackingStage.SEARCH_FAILED
            except CancelledError:
                pass
            except Exception:
                logging.getLogger(__name__).error('Map index preparation failed; see local error details')
                outcome = outcome or TrackingStage.SEARCH_FAILED
            self.warming = None
        has_holes = mask is not None and not mask.all()
        # A confirmed boss portrait is a hard occluder, yet the rest of the
        # frame is still terrain: SIFT is searched with the mask applied. LoFTR
        # and the coarse proposal cannot exclude pixels, so they stay skipped.
        bossed = boss is not None and not boss.all()
        masked_sift = bossed and has_holes and enough_terrain(mask)
        if (self.job is None and t >= self.next_search
                and (mask is None or mask.all() or masked_sift
                     or (allow_raw_fallback and not bossed and enough_terrain(mask)))):
            self.origin_sample, self.origin_generation = str(diagnostic_sample), generation
            self._diagnose('search_started', source='standard', sample=self.origin_sample,
                           generation=generation, captured_at=t)
            if masked_sift:
                future = _submit_logged(self.pool, 'navigation.search', self.search, frame.copy(), mask)
            else:
                future = _submit_logged(self.pool, 'navigation.search', self.search, frame.copy())
            self.job = future, self.epoch, t, 'standard'
            self.next_search = t + .5
        searching = self.job is not None and self.job[1] == self.epoch
        self.last_stage = outcome or (TrackingStage.SEARCHING if searching else TrackingStage.WAITING)
        return self.position, False, 0


class CoarseTerrain:
    """Bounded lower-resolution shortlist, refined only by the strict local matcher."""
    def __init__(self, local):
        self.local = local
        self.next_search = -math.inf
        self.backend = 'coarse'

    def __call__(self, frame, previous=None):
        import time
        now = time.monotonic()
        if now < self.next_search:
            return None, 1., 0, ''  # Throttled: not a completed search attempt.
        self.next_search = now + 1.
        query = cv2.cvtColor(cv2.resize(frame, (90, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
        terrain = cv2.resize(self.local.gray, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
        score = cv2.matchTemplate(terrain, query, cv2.TM_CCOEFF_NORMED)
        score[~np.isfinite(score)] = -1
        candidates = []
        for _ in range(3):
            _, peak, _, (x,y) = cv2.minMaxLoc(score)
            if peak < .52: break
            candidates.append((2*x+90, 2*y+90)); cv2.circle(score, (x,y), 10, -1, -1)
        for anchor in candidates:
            xy = self.local.match(cv2.resize(frame, (180,180)), anchor, 1., 64, None)
            if xy is not None: return xy, 1., 1, ''
        return None, 1., 0, 'no_match'


def propose_coarse(low_res, refine, *, now, next_allowed):
    values, _ = bounded_coarse_proposal(low_res, refine, now=now, next_allowed=next_allowed,
                                        epoch=0, expected_epoch=0)
    return (values[0] if values else None, now + 1.)


def tracker_for(area, *, loftr_weights=None, device='cpu', fast=False):
    """Use the established fast path unless an offline experiment requests LoFTR."""
    tracker = SusuTracker(area)
    dense_search = None
    if loftr_weights is not None:
        from dense_verify import DenseVerifier
        from sift_candidates import CandidateIndex
        verifier = DenseVerifier(loftr_weights, device)
        index = CandidateIndex(area)
        terrain = load_gray(area['image'])

        def dense_search(frame, previous):
            """Return (xy, votes, bounded reason); never a shared mutable channel."""
            candidates = list(index.propose(frame, limit=3))
            if previous is not None and not any(math.dist(previous, p) < 8 for p in candidates):
                candidates.append(previous)
            if not candidates:
                return None, 0, 'no_index_candidate'  # No hypothesis, so no inference ran.
            if not verifier.ready:
                return None, 0, 'loftr_not_configured'
            ran = verifier.inferences
            xy, votes = verifier.verify(frame, terrain, candidates, MINIMAP_SCALE)
            if xy is not None:
                return xy, votes, ''
            # Ready does not prove the model ran: verify() has cheap input guards.
            return None, votes, ('inference_rejected' if verifier.inferences > ran else 'precheck_skipped')

        def fallback(frame, previous):
            xy, votes, _ = dense_search(frame, previous)
            return xy, votes
        tracker.dense_fallback = fallback
    if not fast:
        return tracker
    local = LocalTerrain(load_gray(area['image']))

    def search(frame, mask=None):
        """Return (xy, scale, votes, bounded reason) for this one search job."""
        search.backend = ''
        canonical = cv2.resize(frame, (180, 180))
        xy, votes, scale = tracker._terrain(canonical, mask)
        if xy is not None:
            search.backend = 'sift'
            return xy, scale, votes, ''
        if mask is not None and not np.all(np.asarray(mask) > 0):
            # SIFT is the only engine that can honour a partial mask. LoFTR's
            # receptive field/attention and the coarse proposal have no exact
            # per-pixel exclusion, so they are skipped for this frame rather
            # than run on the raw pixels. SIFT was the only stage here.
            return xy, scale, votes, 'sift_miss'
        if dense_search is None:
            # SIFT was the only stage; the configured profile says whether a
            # dense fallback was available at all.
            return xy, scale, votes, 'sift_miss'
        xy, votes, detail = dense_search(frame, None)
        search.backend = 'loftr' if xy is not None else ''
        return xy, MINIMAP_SCALE, votes, detail

    return FastSusuTracker(local, search, prepare=lambda: tracker._prepare_index(local.gray))
