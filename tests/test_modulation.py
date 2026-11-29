import unittest

import numpy as np

from waveform_test.modulation import window_profile
from waveform_test.nominal import report_durations


class ModulationTest(unittest.TestCase):
    def test_pause_families_and_independent_cycle_sum(self):
        def durations(gaps):
            parts = []
            start = 0
            for n,gap in enumerate(gaps,1):
                end = start+round(gap*1000)
                parts.extend([(f"gap{n}",start,end),(f"t{n}",end,end+4000)])
                start = end+4000
            return report_durations(parts,.001,False)
        close = durations([1.83,2.05,2.12])
        self.assertEqual(sum(close.values()),18)
        separate = durations([1.8,1.81,2.18,2.2])
        self.assertNotEqual(separate["gap1"],separate["gap4"])

    def test_sweep_with_final_hold(self):
        x = np.arange(.05,8,.1)
        profile = window_profile(list(zip(x,60+5*np.minimum(x,4))),8,8,True)
        self.assertEqual(profile,[[0,60],[.5,80],[1,80]])

    def test_repeated_envelope_and_discontinuous_frequency(self):
        x = np.arange(.025,6,.05)
        ramp = 10+20*(x%1)
        profile = window_profile(list(zip(x,ramp)),6,6)
        rises = [(a,b) for a,b in zip(profile,profile[1:]) if b[1]>a[1]]
        self.assertEqual(len(rises),6)
        self.assertTrue(all((a[1],b[1])==(10,30) for a,b in rises))
        self.assertEqual(window_profile(list(zip(x,np.where(x<2,70,110))),6,6,True),
                         [[0,70],[2/6,70],[2/6,110],[1,110]])
        holes = [(t,80.) for t in x if t<2 or t>4]
        self.assertIsNone(window_profile(holes,6,6,True))
