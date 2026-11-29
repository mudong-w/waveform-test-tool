import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from waveform_test.demo import demo
from waveform_test.profiles import read_profiles, report_points
from waveform_test.report import analyze
from waveform_test.storage import new_run
from waveform_test.nominal import packet_levels, phase_values, report_durations
import numpy as np


class ReviewedProfilesTest(unittest.TestCase):
    def test_nominal_timing_and_two_phase_budget(self):
        durations = report_durations([("gap1",0,998),("t1",998,20940)],.001,False)
        self.assertEqual(durations,{"gap1":1., "t1":20.})
        durations = report_durations([("t1",0,9978),("t2",9978,19920)],.000001,True)
        self.assertEqual(durations,{"t1":.01,"t2":.01})
        pulse = dict(leading_polarity=1,lobe_widths_s=[.000302,.000303],
                     pulse_width_s=.000608,pulse_vpp=45.2)
        phase = phase_values(dict(pulses=[pulse,{**pulse,"leading_polarity":-1}],
                                  min_v=-24.8,max_v=24.4),
                             [dict(duration_s=.01,end_s=end) for end in [.01,.02]])
        self.assertEqual((phase["cycle_vpp"], phase["waveform_rate_hz"],phase["pulse_rate_hz"]),(50,50,100))
        for p in phase["pulses"]:
            self.assertEqual((p["quiet_ms"],p["lobe_ms"],p["pulse_vpp"]),(9.4,[.3,.3],45))
            self.assertAlmostEqual(p["quiet_ms"]+p["pulse_ms"],10)

    def test_settled_packet_levels_keep_sweeps(self):
        packet = np.tile([-24.8,24.4],50)
        source = np.tile(np.r_[packet,np.zeros(100)],8)
        windows = [(i/8,(i+.5)/8) for i in range(8)]
        rates = [(i*.2,96.5) for i in range(8)]
        curves,summary = packet_levels(source,windows,.001,rates,96.4)
        self.assertEqual(curves,{"amplitude_vpp":[[0,50],[1,50]],"frequency_hz":[[0,100],[1,100]]})
        self.assertAlmostEqual(summary["gap_s"],.1)
        rising = [(t,rate+3*i) for i,(t,rate) in enumerate(rates)]
        self.assertNotIn("frequency_hz",packet_levels(source,windows,.001,rising,105)[0])

    def test_steps_and_measurement_evidence(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo(root)
            config = root / "profile.json"
            config.write_text(json.dumps({"t1":{"amplitude_vpp":[[0,18],[1,18]],
                                                "frequency_hz":[[0,98],[1,98]]}}))
            with new_run(root/"report") as out:
                analyze(root/"waveform.csv",out,3,.35,.05,1,0,profile=config)
            out = root/"report"
            raw = json.loads((out/"data/report.json").read_text())
            self.assertEqual(raw["segments"][1]["vpp"],20)
            self.assertIn("18 Vpp",(out/"说明.txt").read_text(encoding="utf-8-sig"))
            with (out/"data/reviewed-curves.csv").open(encoding="utf-8-sig") as f:
                levels = {float(row["adopted_value"]) for row in csv.DictReader(f) if row["quantity"]=="amplitude_vpp"}
            self.assertEqual(levels,{0,18})
            book = load_workbook(out/"汇总表.xlsx")
            self.assertEqual(book["幅频采用值"]["E2"].value,18)
            for name,file in [("周期标记","cycle.png"),("幅频趋势","trends.png")]:
                self.assertEqual(book[name]._images[0]._data(),(out/file).read_bytes())
            book.close()
        self.assertEqual(report_points([[0,5],[.5,10],[.5,7],[1,7]],1,2,None),
                         ([1,2,2,3],[5,10,7,7]))

    def test_invalid_profiles(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"p.json"
            for spec in ({"t2":{}},{"t1":{"amplitude_vpp":[[.1,3],[1,3]]}},
                         {"t1":{"frequency_hz":[[0,-1],[1,3]]}},
                         {"t1":{"frequency_hz":[[0,1],[.8,1],[.2,1],[1,1]]}}):
                path.write_text(json.dumps(spec))
                with self.assertRaises(ValueError):
                    read_profiles(path,["t1"])
