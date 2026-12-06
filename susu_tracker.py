"""Offline north-up minimap localization in the selected Susu image's pixels."""
from concurrent.futures import CancelledError, ThreadPoolExecutor

import error_log
from enum import StrEnum
import logging
import math

import cv2
import numpy as np

from minimap_evidence import MotionEvidence, MotionHistory, canonical_mask, enough_terrain, estimate_translation, newly_visible_terrain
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

    def continuous_motion(self, previous, current, before, after):
        """Preserve strong raw motion; retry missing evidence with lighting removed."""
        motion = estimate_translation(previous, current, before, after)
        minimum = .80 * np.count_nonzero(self.support)
        if motion is not None or min(np.count_nonzero(before), np.count_nonzero(after)) < minimum:
            return motion
        return estimate_translation(self._normalize_frame(previous, before),
                                    self._normalize_frame(current, after), before, after)

    def recovery_match(self, canonical, anchor, scale, radius, mask):
        """Try photometric normalization only inside an existing candidate's search area."""
        result = self._normalized_match(canonical, anchor, scale, radius, self.clean_mask(canonical, mask),
                                        require_occlusion=True)
        return result[:2] if result is not None else None

    def _normalized_match(self, canonical, anchor, scale, radius, keep, *, require_occlusion, newly=None, relaxed=False):
        if not .3 <= scale <= 1.3 or not 0 < radius <= 64:
            return None
        # Don't invent texture when there is little independent terrain left.
        support = (self.support > 0) & (keep > 0)
        inner = (self.support > 0) & (cv2.erode(keep, np.ones((5,5), np.uint8)) > 0)
        if np.count_nonzero(support) < .80 * np.count_nonzero(self.support) or np.count_nonzero(inner) < .70 * np.count_nonzero(self.support):
            return None
        if require_occlusion and np.count_nonzero((self.support > 0) & (keep == 0)) < 12:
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
        weak = winner is None and relaxed
        if weak:
            winner = verifier.match(query, local_anchor, scale, radius, keep, peak_floor=.62)
        if winner is None:
            return None
        new_confirmed = verifier._check_new_terrain(query, winner, scale, newly) if newly is not None else None
        if new_confirmed is False:
            return None
        return (winner[0]+left, winner[1]+top), np.uint8(support), new_confirmed, weak

    def _check_new_terrain(self, query, xy, scale, newly):
        # Compare at the same atlas sampling footprint as the full correlation.
        footprint = 2 * math.ceil(1 / scale) + 1
        safe = cv2.erode(newly, np.ones((footprint, footprint), np.uint8),
                         borderType=cv2.BORDER_CONSTANT, borderValue=0)
        yy, xx = np.nonzero(safe)
        if len(xx) < 300 or max(np.ptp(xx), np.ptp(yy)) < 34:
            return None  # A narrow or largely covered strip cannot corroborate.
        gray = cv2.cvtColor(query, cv2.COLOR_RGB2GRAY)
        if scale < 1:
            gray = cv2.blur(gray, (footprint, footprint))
        values = gray[yy, xx].astype(np.float32)
        if values.std() < 5:
            return None
        mx = np.float32(xy[0] + scale * (xx-90))[None, :]
        my = np.float32(xy[1] + scale * (yy-90))[None, :]
        terrain = cv2.remap(self.gray, mx, my, cv2.INTER_LINEAR).ravel().astype(np.float32)
        terrain -= terrain.mean()
        values -= values.mean()
        norm = np.linalg.norm(terrain) * np.linalg.norm(values)
        return bool(norm > 0 and np.dot(terrain, values) / norm >= .68)

    def build_mosaic(self, observations, anchor, scale):
        """Align recent independently anchored observations to one 180px tile.

        A pixel needs two matching, unoccluded observations. Only the
        measured pixels are copied; this map is relative evidence, not an
        absolute fix or a source of synthetic current pixels.
        """
        if len(observations) < 3 or not .3 <= scale <= 1.3:
            return None
        aligned = []
        for xy, rgb, keep in observations[-3:]:
            dx, dy = (np.asarray(xy) - anchor) / scale
            if math.hypot(dx, dy) > 36:
                continue
            transform = np.float32([[1, 0, dx], [0, 1, dy]])
            clean = cv2.warpAffine(np.float32(keep > 0), transform, (180,180)) >= .999
            pixels = cv2.warpAffine(rgb, transform, (180,180))
            aligned.append((pixels.astype(np.int16), clean))
        tile = np.zeros((180,180,3), np.uint8)
        usable = np.zeros((180,180), dtype=bool)
        # Prefer the more recent pair if all three observations agree.
        for i, (a, ma) in enumerate(aligned):
            for b, mb in aligned[i+1:]:
                agree = ma & mb & (self.support > 0) & (np.max(np.abs(a-b), axis=2) <= 18)
                tile[agree] = ((a[agree]+b[agree])//2).astype(np.uint8)
                usable |= agree
        if np.count_nonzero(usable) < .65*np.count_nonzero(self.support):
            return None
        return tile, np.uint8(usable)

    def independent_anchor(self, canonical, xy, scale, keep):
        """Strict atlas verification without requiring a motion vector."""
        # Full-size search retains a real competing-peak test; the winning
        # position must subsequently be close to the last trusted anchor.
        result = self._normalized_match(canonical, xy, scale, 16, keep, require_occlusion=False)
        if result is None and keep[self.support != 0].all():
            candidate = self.match(canonical, xy, scale, 16, keep)
        else:
            candidate = result[0] if result is not None else None
        return candidate if candidate is not None and math.dist(candidate, xy) <= 6. else None

    def continuous_anchor(self, canonical, predicted, scale, motion, mask, *, reveal_motion=None, relaxed=False):
        """Confirm a motion prediction, never publish the prediction alone."""
        keep = self.clean_mask(canonical, mask)
        edge = motion if reveal_motion is None else reveal_motion
        newly = newly_visible_terrain(self.fov, keep & self.support, edge.dx, edge.dy,
                                     uncertainty=1. + edge.residual)
        # Keep support and the competing-peak margin even when allowing a
        # slightly weaker main peak after confirmed coherent movement.
        result = self._normalized_match(canonical, predicted, scale, 12, keep,
                                        require_occlusion=False, newly=newly, relaxed=relaxed)
        if result is None:
            # Normalization can erase useful broad contours. For a clean
            # crop with no substantial fresh strip, preserve strict raw
            # matching, still at the motion prediction. Never override a
            # potentially informative new-strip disagreement this way.
            if np.count_nonzero(newly) >= 300 or not keep[self.support != 0].all():
                return None
            raw = self.match(canonical, predicted, scale, 12, keep)
            if raw is None:
                return None
            result = raw, None, None, False
        xy, _, new_confirmed, weak = result
        limit = min(2., scale*(2.+motion.residual)) if weak else min(6., scale*(4.+2.*motion.residual))
        if math.dist(xy, predicted) > limit:
            return None
        return xy, 'relaxed' if weak else 'new_terrain' if new_confirmed else 'overlap'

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

    def _terrain(self, canonical):
        gray = cv2.cvtColor(canonical, cv2.COLOR_RGB2GRAY)
        enhanced = cv2.createCLAHE(3, (3, 3)).apply(gray)
        keys, descriptors = self.sift.detectAndCompute(enhanced, self.mask)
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
               allow_raw_fallback=False):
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
        self.motion.advance(canonical, frame.shape, mask)
        has_holes = mask is not None and not mask.all()
        # SIFT/LoFTR cannot exclude exact feature support end-to-end. Only
        # optional local symbol holes may use the original raw regional paths.
        retry_raw = has_holes and allow_raw_fallback and enough_terrain(mask)
        regional_eligible = not has_holes or retry_raw
        if self.recording is not None and (not regional_eligible or self.dense_fallback is None
                                           or t >= self.next_recording_probe):
            def accept_recording(local, recording_scale):
                xy = tuple((RECORDING_TO_VALLEY @ (*local, 1.)).tolist())
                scale = recording_scale * math.hypot(*RECORDING_TO_VALLEY[:, 0])
                return self._commit(xy, t, scale)

            mask_kwargs = {'terrain_mask': terrain_mask} if terrain_mask is not None else {}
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
        # SIFT's CLAHE/pyramid and LoFTR's proposal, receptive field and
        # attention have no exact per-pixel exclusion contract. Abstain on
        # this capture rather than manufacture evidence from filled pixels.
        if not regional_eligible:
            self.pending, self.locked = None, False
            return self.position, False, 0
        xy, votes, scale = self._terrain(canonical)
        self.last_method = 'sift' if xy is not None else 'none'
        if xy is None and self.dense_fallback is not None:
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
        self.next_search = -math.inf
        self.last_method = 'none'
        self.last_proposal_backend = ''
        self.recovery_pending = None
        self.recovery_followup = None
        self.continuous_reference = None
        self.continuous_reveal = None
        self.continuous_steps = []
        self.mosaic_pending = None
        self.mosaic_history = []
        self.estimated_position = None
        self.previous_generation = None
        self.last_stage = TrackingStage.INDEXING if self.warming is not None else TrackingStage.SEARCHING

    recovery_enabled = False
    continuous_enabled = False
    mosaic_enabled = False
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
        self.last_method = method
        self.last_stage = TrackingStage.LOCKED
        self.pending = self.recovery_pending = self.recovery_followup = self.mosaic_pending = None
        return xy, True, votes

    def _set_continuous_reference(self, canonical, clean, generation):
        if self.continuous_enabled and generation is not None:
            self.continuous_reference = canonical, np.uint8(clean & self.local.support), generation
            if self.mosaic_enabled and self.last_method != 'continuous_relaxed':
                frame, valid, _ = self.continuous_reference
                self.mosaic_history = [(xy, image, mask, when) for xy,image,mask,when in self.mosaic_history
                                       if self.last_good-when <= .8][-2:]
                self.mosaic_history.append((self.position, frame, valid, self.last_good))
            if self.continuous_reveal is None:
                self.continuous_reveal = self.position, self.last_good

    def _continuous_update(self, canonical, mask, t, generation, validate):
        if not self.continuous_enabled or self.continuous_reference is None:
            return None
        previous, clean_before, old_generation = self.continuous_reference
        if generation != old_generation or self.last_good is None or t-self.last_good > .8:
            self.continuous_reference = self.continuous_reveal = self.mosaic_pending = None
            self.mosaic_history.clear()
            self.continuous_steps.clear()
            return None
        keep = self.local.clean_mask(canonical, mask)
        current_clean = keep & self.local.support
        different = (np.any((previous != canonical) & (clean_before & current_clean)[:,:,None].astype(bool))
                     if self.mosaic_enabled else not np.array_equal(previous, canonical))
        motion = self.local.continuous_motion(previous, canonical, clean_before, current_clean) if different else None
        # A missing estimate has two distinguishable paths: the photometric retry
        # was never eligible because clean coverage is below the gate that would
        # enable it, or the retry ran and still found no translation. The former
        # records the path actually skipped, not coverage as a proved cause.
        normalization_skipped = False
        if different and motion is None:
            minimum = .80 * np.count_nonzero(self.local.support)
            normalization_skipped = min(np.count_nonzero(clean_before),
                                        np.count_nonzero(current_clean)) < minimum
        if self.mosaic_enabled and different and motion is None:
            recent = [(xy, frame, valid) for xy,frame,valid,when in self.mosaic_history if t-when <= .8]
            mosaic = self.local.build_mosaic(recent, self.position, self.scale)
            if mosaic is not None:
                tile, tile_mask = mosaic
                normalization_skipped = False
                motion = self.local.continuous_motion(tile, canonical, tile_mask, current_clean)
                if motion is None:
                    minimum = .80 * np.count_nonzero(self.local.support)
                    normalization_skipped = min(np.count_nonzero(tile_mask),
                                                np.count_nonzero(current_clean)) < minimum
        reason = ('no_comparable_change' if not different else
                  'normalization_skipped' if normalization_skipped else 'motion_missing')
        if motion is not None and math.hypot(motion.dx, motion.dy) > 40:
            pixels = self.previous_pixels
            self.reset_tracking()
            self.position = None
            self.last_time, self.previous_generation, self.previous_pixels = t, generation, pixels
            self._diagnose('motion_veto', 'motion_conflict', 'continuous', sample=self.current_sample,
                           generation=generation, captured_at=t)
            return None
        if motion is not None:
            scale = self.scale
            predicted = self.position[0]-scale*motion.dx, self.position[1]-scale*motion.dy
            edge_origin, edge_time = self.continuous_reveal
            # Difference between recent atlas-anchored positions advances
            # the visible strip over several slow frames without integrating
            # fractional motion error indefinitely. It never supplies xy.
            edge = MotionEvidence((edge_origin[0]-predicted[0])/scale,
                                  (edge_origin[1]-predicted[1])/scale, motion.support,
                                  motion.residual + 1./scale)
            step = np.array((motion.dx, motion.dy))
            speed = np.linalg.norm(step)
            relaxed = (len(self.continuous_steps) == 2 and t-self.last_good <= .35
                       and .75 <= speed <= 16 and motion.residual <= 1.
                       and all(np.dot(step, old) >= .85 * speed * np.linalg.norm(old)
                               and np.linalg.norm(step-old) <= max(2., .5*speed)
                               for old in self.continuous_steps))
            anchor = self.local.continuous_anchor(canonical, predicted, scale, motion, mask,
                                                  reveal_motion=edge, relaxed=relaxed)
            reason = 'correlation_failed'
            if anchor is not None:
                xy, support = anchor
                result = self._accept(xy, t, scale, 0, validate, 'continuous_'+support)
                if result[1]:
                    if support == 'new_terrain' or t-edge_time >= 2. or math.hypot(edge.dx, edge.dy) > 40:
                        self.continuous_reveal = None
                    if (support != 'relaxed' and .75 <= speed <= 16 and motion.residual <= 1.
                            and math.dist(xy, predicted) <= 1.5):
                        self.continuous_steps = [*self.continuous_steps[-1:], step]
                    else:
                        self.continuous_steps.clear()
                    self._set_continuous_reference(canonical, keep, generation)
                else:
                    self.continuous_steps.clear()
                return result
        if self.mosaic_enabled and motion is not None and relaxed:
            if validate is not None:
                validate()
            self.estimated_position = predicted
        self.continuous_steps.clear()
        if self.mosaic_enabled and motion is None:
            xy = self.local.independent_anchor(canonical, self.position, self.scale, keep)
            pending, self.mosaic_pending = self.mosaic_pending, None
            if xy is not None:
                clean = keep & self.local.support
                changed = (pending is None or np.any((canonical != pending[2]) &
                                                     (clean & pending[3])[:,:,None].astype(bool)))
                if (pending is not None and 0 < t-pending[1] <= .5
                        and changed and math.dist(xy, pending[0]) <= 2.):
                    result = self._accept(xy, t, self.scale, 0, validate, 'mosaic_atlas')
                    if result[1]:
                        self.continuous_reveal = None
                        self._set_continuous_reference(canonical, keep, generation)
                        # Keep the independently atlas-verified current sample
                        # as the first member of the next pair. Every accepted
                        # frame still needs its own match and fresh clean content.
                        self.mosaic_pending = xy, t, canonical, clean
                    return result
                if pending is not None and not changed and t-pending[1] <= .5:
                    self.mosaic_pending = pending
                else:
                    self.mosaic_pending = xy, t, canonical, clean
        else:
            self.mosaic_pending = None
        self._diagnose('continuous_verify', reason, 'continuous', sample=self.current_sample,
                       generation=generation, captured_at=t)
        self.last_stage = TrackingStage.REJECTED
        return self.position, False, 0

    def _recovery_agrees(self, anchor, scale, previous, previous_mask, current, current_mask, xy):
        evidence = self.recovery_motion(previous, current, previous_mask, current_mask)
        if evidence is None:
            return 'insufficient_evidence'
        predicted = (anchor[0]-scale*evidence.dx, anchor[1]-scale*evidence.dy)
        return ('correlation_succeeded' if math.dist(predicted, xy) <= min(6., scale*(4.+2.*evidence.residual))
                else 'motion_conflict')

    def update(self, rgb, captured_at, *, validate=None, terrain_mask=None, allow_raw_fallback=False, diagnostic_sample='', generation=None):
        frame, t = np.asarray(rgb), float(captured_at)
        self.notes.clear()
        self.estimated_position = None
        self.current_sample, self.current_generation = str(diagnostic_sample), generation
        self.last_method = 'none'
        if (not math.isfinite(t) or frame.dtype != np.uint8 or frame.ndim != 3
                or frame.shape[2] != 3 or min(frame.shape[:2]) < 40
                or self.last_time is not None and t <= self.last_time):
            self.reset_tracking()
            return self.position, False, 0
        if (self.last_time is not None and t - self.last_time > 1
                or self.motion.shape not in (None, frame.shape)
                or (self.recovery_enabled or self.continuous_enabled) and self.previous_generation is not None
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
        if self.last_good is not None and t - self.last_good >= 2:
            # Once the old anchor expires it cannot veto a verified teleport.
            self.motion.reset()
            self.last_good = None
        self.motion.advance(canonical, frame.shape, mask)
        local_result = self._continuous_update(canonical, mask, t, generation, validate)
        if local_result is not None:
            return local_result
        raw_matched = False
        if not self.continuous_enabled and self.last_good is not None and t - self.last_good <= .8:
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
                            if self.continuous_enabled:
                                self._set_continuous_reference(canonical, new_mask, generation)
                            else:
                                self.recovery_followup = t + .8, canonical, new_mask, generation
                            return result
                self._diagnose('verify_second', reason, 'recovery', votes,
                               sample=self.current_sample, generation=generation, captured_at=t,
                               scale=scale, backend='recovery')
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
                        if self.continuous_enabled:
                            self._set_continuous_reference(canonical, self.local.clean_mask(canonical, mask), generation)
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
                    xy, scale, votes = future.result()
                except CancelledError:
                    pass  # an invalidated search is not a failed search
                except Exception:
                    logging.getLogger(__name__).error('Background map search failed; see local error details')
                    outcome = outcome or TrackingStage.SEARCH_FAILED
                    self._diagnose('search_failed', source=source, sample=origin[0], generation=origin[1], captured_at=seen)
                else:
                    if xy is None:
                        outcome = outcome or TrackingStage.NO_CANDIDATE
                        self._diagnose('no_candidate', 'no_candidate', source, sample=origin[0],
                                       generation=origin[1], captured_at=seen)
                        if (source == 'standard' and self.coarse_enabled and self.coarse_search is not None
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
        if (self.job is None and t >= self.next_search
                and (mask is None or mask.all() or (allow_raw_fallback and enough_terrain(mask)))):
            self.origin_sample, self.origin_generation = str(diagnostic_sample), generation
            self._diagnose('search_started', source='standard', sample=self.origin_sample,
                           generation=generation, captured_at=t)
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
            return None, 1., 0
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
            if xy is not None: return xy, 1., 1
        return None, 1., 0


def propose_coarse(low_res, refine, *, now, next_allowed):
    values, _ = bounded_coarse_proposal(low_res, refine, now=now, next_allowed=next_allowed,
                                        epoch=0, expected_epoch=0)
    return (values[0] if values else None, now + 1.)


def tracker_for(area, *, loftr_weights=None, device='cpu', fast=False):
    """Use the established fast path unless an offline experiment requests LoFTR."""
    tracker = SusuTracker(area)
    if loftr_weights is not None:
        from dense_verify import DenseVerifier
        from sift_candidates import CandidateIndex
        verifier = DenseVerifier(loftr_weights, device)
        index = CandidateIndex(area)
        terrain = load_gray(area['image'])
        def fallback(frame, previous):
            candidates = list(index.propose(frame, limit=3))
            if previous is not None and not any(math.dist(previous, p) < 8 for p in candidates):
                candidates.append(previous)
            return verifier.verify(frame, terrain, candidates, MINIMAP_SCALE)
        tracker.dense_fallback = fallback
    if not fast:
        return tracker
    local = LocalTerrain(load_gray(area['image']))

    def search(frame):
        search.backend = ''
        canonical = cv2.resize(frame, (180, 180))
        xy, votes, scale = tracker._terrain(canonical)
        if xy is not None:
            search.backend = 'sift'
        if xy is None and tracker.dense_fallback is not None:
            xy, votes = tracker.dense_fallback(frame, None)
            scale = MINIMAP_SCALE
            search.backend = 'loftr' if xy is not None else ''
        return xy, scale, votes

    return FastSusuTracker(local, search, prepare=lambda: tracker._prepare_index(local.gray))
