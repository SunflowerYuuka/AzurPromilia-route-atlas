"""Regression contract for the retired 「局部地形主定位」 experiment.

The experimental_continuous switch, its continuous/mosaic runtime and the HUD
estimated-position presentation are removed. These headless checks pin what
must remain true afterwards: the old setting is inert, only the legacy short
local follow is left, historical diagnostics still import byte-for-byte, and
the retired functions/vocabulary are gone. No GUI, game, threads or files
outside temporary directories are used.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import minimap_evidence
import overlay
from experimental_minimap import ExperimentFlags, runtime_experiment_flags
from susu_tracker import FastSusuTracker, LocalTerrain
from tracking_diagnostics import (DiagnosticEvent, DiagnosticSession, EXPERIMENT_KEYS,
                                  import_legacy_sessions, REASONS, SOURCES, STAGES)

REMOVED_LOCAL_HELPERS = ('continuous_motion', 'build_mosaic', 'independent_anchor',
                         'continuous_anchor', '_check_new_terrain')
REMOVED_TRACKER_STATE = ('continuous_enabled', 'mosaic_enabled', 'continuous_reference',
                         'continuous_reveal', 'continuous_steps', 'mosaic_pending',
                         'mosaic_history', 'estimated_position',
                         '_set_continuous_reference', '_continuous_update')


class RetiredSetting(unittest.TestCase):
    def test_old_continuous_setting_no_longer_produces_any_flag(self):
        for value in (True, 1, 'true'):
            with self.subTest(value=value):
                flags = runtime_experiment_flags({'experimental_continuous': value}, fast=True)
                self.assertFalse(hasattr(flags, 'continuous'))
                self.assertNotIn('continuous', ExperimentFlags.__dataclass_fields__)
                self.assertFalse(hasattr(ExperimentFlags(), 'continuous'))

    def test_old_setting_is_not_advertised_and_does_not_change_diagnostic_policy(self):
        self.assertNotIn('experimental_continuous', EXPERIMENT_KEYS)
        with patch('tracking_diagnostics.DiagnosticSession') as session:
            overlay._open_tracking_diagnostics({'experimental_continuous': True,
                                                'record_diagnostics': True})
            effective = session.call_args.kwargs['flags']
        self.assertNotIn('experimental_continuous', effective)
        self.assertIsNot(effective.get('diagnostic_screenshots'), False)
        self.assertIsNot(effective.get('diagnostic_coordinates'), False)

    def test_new_session_header_only_records_the_surviving_experiments(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = DiagnosticSession(Path(tmp), flags={'experimental_continuous': True,
                                                          'record_diagnostics': True})
            try:
                self.assertTrue(session.emit(DiagnosticEvent(event='locked', elapsed_ms=1.,
                                                             sample_id='1')))
            finally:
                session.close(timeout=2.0)
                session.worker.join(2.0)
            header = json.loads(next(Path(tmp).rglob('*.jsonl')).read_text().splitlines()[0])
        self.assertEqual(set(header['flags']),
                         {'experimental_coarse', 'experimental_recovery'})


class RetiredRuntime(unittest.TestCase):
    def test_continuous_and_mosaic_helpers_are_gone(self):
        for name in REMOVED_LOCAL_HELPERS:
            self.assertFalse(hasattr(LocalTerrain, name), name)
        self.assertFalse(hasattr(minimap_evidence, 'newly_visible_terrain'))

    def test_tracker_has_no_continuous_or_estimated_state(self):
        tracker = FastSusuTracker(Mock(spec=LocalTerrain), Mock(), Mock())
        for name in REMOVED_TRACKER_STATE:
            self.assertFalse(hasattr(tracker, name), name)

    def test_retired_diagnostic_vocabulary_is_no_longer_written(self):
        self.assertNotIn('continuous_verify', STAGES)
        for reason in ('no_comparable_change', 'motion_missing', 'normalization_skipped'):
            self.assertNotIn(reason, REASONS)
        for source in ('continuous', 'continuous_new_terrain', 'continuous_overlap',
                       'continuous_relaxed', 'mosaic_atlas'):
            self.assertNotIn(source, SOURCES)


class LegacyShortLocalFollow(unittest.TestCase):
    def tracker(self):
        local = Mock(spec=LocalTerrain)
        local.match.return_value = (201., 210.)
        tracker = FastSusuTracker(local, Mock(), Mock())
        tracker.position, tracker.last_good, tracker.scale = (200., 210.), 1.0, 1.0
        return tracker, local

    def test_legacy_short_local_follow_still_matches_inside_its_window(self):
        tracker, local = self.tracker()
        frame = np.full((150, 150, 3), 42, np.uint8)
        self.assertEqual(tracker.update(frame, 1.1, generation=1)[:2], ((201., 210.), True))
        self.assertEqual(tracker.last_method, 'local')
        local.match.assert_called_once()

    def test_legacy_short_local_follow_still_expires(self):
        tracker, local = self.tracker()
        frame = np.full((150, 150, 3), 42, np.uint8)
        tracker.update(frame, 2.0, generation=1)
        local.match.assert_not_called()


class HistoricalDiagnostics(unittest.TestCase):
    def test_old_session_with_the_retired_flag_imports_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'legacy'
            folder = source / ('session-' + 'a' * 32)
            folder.mkdir(parents=True)
            content = json.dumps({
                'record_type': 'session', 'version': '0.2.5-local12', 'capture_mode': 'fixed',
                'flags': {'experimental_coarse': False, 'experimental_recovery': False,
                          'experimental_continuous': True}}) + '\n'
            (folder / 'events.jsonl').write_bytes(content.encode('utf-8'))
            imported = Path(tmp) / 'new'
            result = import_legacy_sessions(source, imported)
            copied = imported / 'legacy-import' / folder.name / 'events.jsonl'
            self.assertEqual((result.copied, result.failed, result.skipped), (1, 0, 0))
            self.assertEqual(copied.read_bytes(), content.encode('utf-8'))


if __name__ == '__main__':
    unittest.main()
