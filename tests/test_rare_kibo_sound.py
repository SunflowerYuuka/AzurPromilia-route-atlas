"""Synthetic waveform tests for the default two-beat rare Kibo reminder.

The default is generated in memory; no audio asset is stored in the repository.
"""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

import rare_kibo


def decode(data):
    with wave.open(io.BytesIO(data), 'rb') as clip:
        params = clip.getparams()
        samples = np.frombuffer(clip.readframes(clip.getnframes()), dtype='<i2').astype(float)
    return params, samples


def envelope(samples, rate, seconds=.005):
    frame = max(1, round(rate*seconds))
    usable = len(samples)//frame*frame
    energy = np.sqrt(np.mean(samples[:usable].reshape(-1, frame)**2, axis=1))
    times = (np.arange(len(energy))+.5)*frame/rate
    return times, energy


def dominant_hz(window, rate):
    window = (window - window.mean())*np.hanning(len(window))
    spectrum = np.abs(np.fft.rfft(window))
    frequencies = np.fft.rfftfreq(len(window), 1/rate)
    band = (frequencies >= 300) & (frequencies <= 2000)
    return frequencies[band][np.argmax(spectrum[band])]


class DefaultBellTests(unittest.TestCase):
    def test_default_is_one_synchronous_two_beat_bell(self):
        calls = []
        with patch('rare_kibo._resolve_backend', return_value=calls.append):
            self.assertTrue(rare_kibo.play_sound(''))
        # One accepted buffer means one synchronous reminder, not two overlapping plays.
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], rare_kibo._BELL)
        params, samples = decode(calls[0])
        self.assertEqual(params.nchannels, 1)
        self.assertEqual(params.sampwidth, 2)
        rate = params.framerate
        duration = len(samples)/rate
        # A two-beat "ding-dong" is slightly longer than the old .32 s single strike,
        # while staying a short bounded reminder.
        self.assertGreater(duration, .45)
        self.assertLessEqual(duration, .8)
        self.assertLess(np.max(np.abs(samples)), 32767, 'default bell must not clip')
        self.assertGreater(np.max(np.abs(samples)), 1000)
        self.assertEqual(samples[0], 0)
        self.assertEqual(samples[-1], 0)

    def test_two_separated_onsets_high_then_low(self):
        params, samples = decode(rare_kibo._BELL)
        rate = params.framerate
        times, energy = envelope(samples, rate)
        first = int(np.argmax(energy[times < .20]))
        later = np.where(times > times[first]+.08, energy, -1)
        second = int(np.argmax(later))
        self.assertGreater(times[second], times[first]+.15, 'second beat starts too early')
        self.assertGreater(energy[second], energy[first]*.35, 'second beat is not audible')
        # The first beat decays away before the second starts, leaving a clear gap.
        between = (times > times[first]+.12) & (times < times[second]-.02)
        self.assertLess(np.max(energy[between]), .25*min(energy[first], energy[second]),
                        'the two beats must not blur into one')
        high = dominant_hz(samples[:round(rate*.14)], rate)
        low = dominant_hz(samples[round(rate*.28):round(rate*.40)], rate)
        self.assertGreater(high, low*1.3, 'ding must be higher than dong')

    def test_default_buffer_is_deterministic(self):
        self.assertIsInstance(rare_kibo._BELL, bytes)
        self.assertEqual(rare_kibo._bell_bytes(), rare_kibo._BELL)


class CustomWaveTests(unittest.TestCase):
    def make_wave(self, path):
        with wave.open(str(path), 'wb') as handle:
            handle.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            handle.writeframes(b'\1\0'*400)
        return path

    def test_custom_wav_still_replaces_the_default_and_plays_once(self):
        played = []
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make_wave(Path(tmp)/'alert.wav')
            self.assertTrue(rare_kibo.play_sound(
                str(path),
                lambda: self.fail('default played despite a valid custom WAV'),
                lambda data: played.append(data)))
        self.assertEqual(len(played), 1)
        self.assertTrue(played[0].startswith(b'RIFF'))
        self.assertNotEqual(played[0], rare_kibo._BELL)

    def test_missing_custom_wav_still_uses_the_new_default_once(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            with patch('rare_kibo._resolve_backend', return_value=calls.append):
                self.assertTrue(rare_kibo.play_sound(str(Path(tmp)/'missing.wav')))
        self.assertEqual(calls, [rare_kibo._BELL])
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
