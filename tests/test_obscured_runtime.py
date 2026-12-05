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
            ({'experimental_recovery': True, 'video': 'mock.mp4'}, True, False),
            ({'experimental_recovery': True}, True, True),
        ):
            self.assertEqual(getattr(runtime_experiment_flags(settings, fast=fast), 'recovery', False), expected)

    def test_enabled_log_flags_use_effective_policy(self):
        with patch('tracking_diagnostics.DiagnosticSession') as session:
            overlay._open_tracking_diagnostics({'susu_area': {'id': 'valley'}, 'experimental_recovery': True})
            self.assertIs(session.call_args.kwargs['flags'].get('experimental_recovery'), True)
            self.assertIs(session.call_args.kwargs['flags']['diagnostic_screenshots'], False)
            self.assertIs(session.call_args.kwargs['flags']['diagnostic_coordinates'], False)
            overlay._open_tracking_diagnostics({'experimental_recovery': True})
            self.assertIs(session.call_args.kwargs['flags'].get('experimental_recovery'), False)
        self.assertIn('experimental_recovery', EXPERIMENT_KEYS)
