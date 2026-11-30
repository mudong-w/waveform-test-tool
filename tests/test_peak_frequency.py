import unittest

import numpy as np

from waveform_test.peak_frequency import frequency_windows, pulses_cross_pause, recover_frequency_windows, resolved_intervals
from waveform_test.modulation import window_profile


class PeakDetectTest(unittest.TestCase):
    def test_interval_fallback_keeps_packets_separate(self):
        # A 20 ms interval centered at 75 ms crosses the first packet end.
        times = [.01,.03,.05,.075,.175,.185,.195,.205]
        rates = [50,50,50,50,100,100,100,100]
        points = resolved_intervals(times,rates,.001,[(0,.08),(.17,.25)])
        np.testing.assert_allclose(points,[(.03,50),(.19,100)])

    def test_weak_pulses_restore_plateau_but_silence_remains_unresolved(self):
        dt = .0025
        v = np.zeros(3200)
        for n,sec in enumerate(np.arange(0,8,1/80)):
            i = 2*int(sec/(2*dt))
            level = 2 if sec<1.5 else 10
            sign = 1 if n%2 else -1
            v[i:i+2] = [sign*level,-sign*level]
        weak_gap = [(0,.05),(.12,1)]
        self.assertTrue(pulses_cross_pause(v,dt,3,0,weak_gap))
        points = frequency_windows(v,dt,3,0,.05,False)
        self.assertIsNone(window_profile(points,8,8,True))
        recovered = recover_frequency_windows(v,dt,3,0,.05,points)
        self.assertEqual(window_profile(recovered,8,8,True),[[0,80],[1,80]])
        v[:600] = 0
        self.assertFalse(pulses_cross_pause(v,dt,3,0,weak_gap))
        points = frequency_windows(v,dt,3,0,.05,False)
        self.assertIsNone(window_profile(recover_frequency_windows(v,dt,3,0,.05,points),8,8,True))

    def test_alternating_bipolar_buckets_across_rate_change(self):
        dt = .0025
        volts = np.zeros(1600)
        for start,rate in [(0,82.),(2,118.)]:
            buckets = np.floor((start + np.arange(0,2,1/rate))/(2*dt)).astype(int)
            for index,bucket in enumerate(buckets):
                volts[2*bucket:2*bucket+2] = [12,-10] if index%2==0 else [-10,12]
        points = np.array(frequency_windows(volts,dt,3,0,.05,False))
        for low,high,expected in [(.15,1.85,82),(2.15,3.85,118)]:
            actual = points[(points[:,0]>low)&(points[:,0]<high),1]
            self.assertGreater(len(actual),5)
            self.assertAlmostEqual(float(np.median(actual)),expected,delta=1.5)
        self.assertEqual(frequency_windows(abs(volts),dt,3,0,.05,False),[])
        self.assertEqual(resolved_intervals(np.arange(10)*.01,[100]*10,dt),[])
