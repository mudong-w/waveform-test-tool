import unittest

import numpy as np

from waveform_test.modulation import window_profile
from waveform_test.nominal import packet_duration_basis, report_durations


class ModulationTest(unittest.TestCase):
    def test_counted_packets_support_duration_on_both_captures(self):
        def windows(measured, count):
            starts = np.linspace(0, measured-.10, count)
            return [(s/measured, (s+.10)/measured) for s in starts]
        for measured in (20.2575, 20.3100):
            evidence = packet_duration_basis(windows(measured, 100), measured, .0025, 4.94)
            self.assertEqual(evidence["grid_s"], 20.)
            self.assertEqual(evidence["nearest_half_s"], 20.5)
        self.assertIsNone(packet_duration_basis(windows(20.49, 100), 20.49, .0025, 4.94))
        self.assertIsNone(packet_duration_basis(windows(20.31, 101), 20.31, .0025, 5.))
        irregular = windows(20.31, 100)
        left, right = irregular[50]
        irregular[50] = (left+.005, right+.005)
        self.assertIsNone(packet_duration_basis(irregular, 20.31, .0025, 4.94))

    def test_pause_quantization_and_composite_sum(self):
        dt = .0025
        outputs = [21.735,9.55,6.0475,13.0525,17.05,23.96]
        for gaps in ([4.0825,1.1475,.8675,1.2425,.8375,.8925],
                     [4.065,1.152,.88,1.24,.835,.89]):
            with self.subTest(gaps=gaps):
                parts = []
                index = 0
                for n,(pause,output) in enumerate(zip(gaps,outputs),1):
                    start = index+round(pause/dt)
                    end = start+round(output/dt)
                    parts.extend([(f"gap{n}",index,start),(f"t{n}",start,end)])
                    index = end
                basis = {}
                times = report_durations(parts,dt,False,basis=basis)
                self.assertEqual([times[f"gap{n}"] for n in range(1,7)],[4,1,1,1,1,1])
                self.assertEqual(sum(times.values()),100)
                self.assertEqual(basis["gap2"]["method"],"half_second_grid")

        values = report_durations([("gap1",0,1640),("t1",1640,3273)],dt,False)
        self.assertEqual(values,{"gap1":4.0,"t1":4.0})

    def test_half_second_boundaries_and_independent_cycle_sum(self):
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
        cases = [(1.8,2.),(2.2,2.),(4.1,4.),(4.249,4.),(4.25,4.5),
                 (4.4,4.5),(4.749,4.5),(4.75,5.),(.2,.2),(.08,.08)]
        for measured,expected in cases:
            with self.subTest(measured=measured):
                self.assertEqual(durations([measured])["gap1"],expected)
        # read_trace infers dt from timestamp differences.
        self.assertEqual(report_durations([("t1",0,1700)],.0025-1e-15,False)["t1"],4.5)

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
