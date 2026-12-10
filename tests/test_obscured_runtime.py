"""Policy/wiring contracts for a default-off live recovery experiment."""
import unittest
from unittest.mock import patch
from experimental_minimap import runtime_experiment_flags
import overlay
from tracking_diagnostics import EXPERIMENT_KEYS


class ObscuredPolicy(unittest.TestCase):
    def test_experiment_is_opt_in_live_fast_only(self):
        for settings, fast, expected in (
            ({}, True, False), ({'experimental_recovery': 1}, True, False),
            ({'experimental_recovery': True}, False, False),
            ({'experimental_recovery': True}, True, True),
        ):
            self.assertEqual(getattr(runtime_experiment_flags(settings, fast=fast), 'recovery', False), expected)

    def test_retired_continuous_setting_is_inert(self):
        settings = {'susu_area': {'id': 'valley'}, 'experimental_continuous': True}
        for options, fast in ((settings, True), (settings, False)):
            flags = runtime_experiment_flags(options, fast=fast)
            self.assertFalse(hasattr(flags, 'continuous'))
            self.assertIs(flags.recovery, False)
        with patch('tracking_diagnostics.DiagnosticSession') as session:
            overlay._open_tracking_diagnostics(settings)
            effects = session.call_args.kwargs['flags']
        self.assertNotIn('experimental_continuous', effects)
        self.assertIsNot(effects.get('diagnostic_screenshots'), False)
        self.assertIsNot(effects.get('diagnostic_coordinates'), False)

    def test_enabled_log_flags_use_effective_policy(self):
        with patch('tracking_diagnostics.DiagnosticSession') as session:
            overlay._open_tracking_diagnostics({'susu_area': {'id': 'valley'}, 'experimental_recovery': True})
            self.assertIs(session.call_args.kwargs['flags'].get('experimental_recovery'), False,
                          'a positioning fallback must not start diagnostics by itself')
            self.assertIsNot(session.call_args.kwargs['flags'].get('diagnostic_screenshots'), False)
            self.assertIsNot(session.call_args.kwargs['flags'].get('diagnostic_coordinates'), False)
            overlay._open_tracking_diagnostics({'susu_area': {'id': 'valley'}, 'experimental_recovery': True,
                                               'record_diagnostics': True})
            self.assertIs(session.call_args.kwargs['flags'].get('experimental_recovery'), True)
            self.assertIsNot(session.call_args.kwargs['flags'].get('diagnostic_screenshots'), False)
            self.assertIsNot(session.call_args.kwargs['flags'].get('diagnostic_coordinates'), False)
            overlay._open_tracking_diagnostics({'experimental_recovery': True})
            self.assertIs(session.call_args.kwargs['flags'].get('experimental_recovery'), False)
        self.assertIn('experimental_recovery', EXPERIMENT_KEYS)
        self.assertNotIn('experimental_boss', EXPERIMENT_KEYS)
        self.assertNotIn('experimental_egg', EXPERIMENT_KEYS)

    def test_boss_and_egg_flags_are_not_exposed(self):
        with patch('tracking_diagnostics.DiagnosticSession') as session:
            overlay._open_tracking_diagnostics({'susu_area': {'id': 'valley'}, 'record_diagnostics': True})
            flags = session.call_args.kwargs['flags']
        self.assertNotIn('experimental_boss', flags)
        self.assertNotIn('experimental_egg', flags)
