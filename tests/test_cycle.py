import json
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
from waveform_test.demo import demo
from waveform_test.analysis import CycleUnconfirmed, read_trace, find_cycle, identify_cycle, pulse_metrics, pulse_measurements


class PulseRecordTest(unittest.TestCase):
    def test_multistage_start_survives_screen_rotation_or_requests_review(self):
        # From the same periodic source, present every screen phase. A short
        # internal pause must never become gap1 simply because it recurs.
        frame = np.concatenate([np.r_[np.zeros(g),np.full(w,level)]
                                for g,w,level in ((50,130,3),(10,90,5),(10,100,7),(10,140,4))])
        period = len(frame)
        source = np.tile(frame,4)
        passed = reviewed = 0
        for offset in range(0,period,5):
            v = source[offset:offset+int(1.85*period)]
            with self.subTest(offset=offset):
                try:
                    parts,_,_,_ = identify_cycle(np.arange(len(v))*.01,v,.01,1,.08,None,0)
                except CycleUnconfirmed:
                    reviewed += 1
                else:
                    self.assertEqual((parts[0][1]+offset)%period,0)
                    self.assertEqual(parts[0][2]-parts[0][1],50)
                    self.assertEqual(parts[-1][2]-parts[0][1],period)
                    passed += 1
        self.assertGreater(passed,0)
        self.assertGreater(reviewed,0)
        # The long pause is only present once here, with multiple recurring
        # internal pauses and enough context to estimate the entire period.
        v = source[90:90+int(1.75*period)]
        with self.assertRaises(CycleUnconfirmed) as result:
            identify_cycle(np.arange(len(v))*.01,v,.01,1,.08,None,0)
        observations = result.exception.observations
        self.assertIsNone(observations["period_s"])
        self.assertAlmostEqual(observations["candidate_period_s"],period*.01)
        self.assertEqual(len(observations["candidate_start_gaps"]),1)
        self.assertEqual(observations["candidate_start_gaps"][0]["duration_s"],.5)

    def test_equivalent_pauses_do_not_set_the_stage_numbers(self):
        blocks = [np.r_[np.zeros(50),np.full(100,level)] for level in (3,8,5)]
        v = np.tile(np.concatenate(blocks),3)
        with self.assertRaisesRegex(CycleUnconfirmed,"不能唯一定位起点"):
            identify_cycle(np.arange(len(v))*.01,v,.01,1,.2,None,0)

    def test_local_repeats_in_a_composite_record(self):
        from waveform_test.workflow import run_waveform_test
        # X A B A A A: the right side and a hand-picked first A look alike.
        # The visible predecessor of each candidate start also has to agree.
        blocks = [np.r_[np.zeros(80),np.ones(width)*6] for width in (230,120,310,120,120,120)]
        v = np.concatenate(blocks)
        t = np.arange(len(v))*.001
        for count in (None,1,4):
            with self.assertRaises(CycleUnconfirmed):
                identify_cycle(t,v,.001,1,.06,count,0)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source,screen = root/"waveform.csv",root/"screen-original.bmp"
            np.savetxt(source,np.c_[t,v],delimiter=",",header="time_s,CH1_V",comments="")
            from PIL import Image
            Image.new("RGB",(800,480)).save(screen)
            reply = run_waveform_test(str(root/"review"),csv_file=str(source),
                                      threshold_v=1,stage_gap_s=.06)
            self.assertEqual(reply["status"],"needs_review")
            evidence = json.loads(Path(reply["observations_file"]).read_text(encoding="utf-8"))
            self.assertIsNone(evidence["period_s"])
            self.assertEqual(len(evidence["output_intervals"]),6)
            self.assertEqual((Path(reply["data_directory"])/screen.name).read_bytes(),screen.read_bytes())
            self.assertFalse((root/"review"/"cycle.png").exists())

    def test_amplitude_steps_without_stage_gaps_on_native_grid(self):
        from PIL import Image
        from waveform_test.report import screen_project
        samples = np.arange(48000)
        t = samples*.0001
        levels = np.array([6,14,10])[(samples//4000)%3]
        v = np.where(samples%20<4,levels,0)
        parts,repeat,visible,phase = identify_cycle(t,v,.0001,1,.35,None,0)
        self.assertEqual([p[0] for p in parts],["t1","t2","t3"])
        self.assertEqual(repeat-parts[0][1],12000)
        self.assertGreater(visible,0)
        self.assertIsNone(phase)
        segments = [dict(stage=name,i=i,j=j,duration_s=(j-i)*.0001,
                         end_s=(j-parts[0][1])*.0001) for name,i,j in parts]
        with TemporaryDirectory() as tmp:
            screen = Path(tmp)/"screen.bmp"
            raster = np.zeros((480,800,3),dtype=np.uint8)
            for x,h in enumerate(v.reshape(800,-1).max(axis=1)):
                raster[240-5*h:241,x,1:] = 255
            Image.fromarray(raster).save(screen)
            project = screen_project(screen,segments,t,v,1,0)
            self.assertEqual(len(project["objects"]),4)
            self.assertAlmostEqual(project["objects"][0]["x1"],parts[0][1]/60,delta=2)
            Image.fromarray(raster[:,::-1]).save(screen)
            with self.assertRaises(ValueError):
                screen_project(screen,segments,t,v,1,0)
        v[:4000] *= 3
        with self.assertRaises(CycleUnconfirmed):
            identify_cycle(t,v,.0001,1,.35,None,0)

    def test_phase_order_with_automatic_and_explicit_gap(self):
        dt = .0001
        t = np.arange(770)*dt
        baseline = 3.
        voltage = np.full(len(t), baseline)
        for n, start in enumerate(range(0, len(t), 100)):
            sign = (-1)**n
            voltage[start:start+4] += sign*8
            voltage[start+5:start+10] -= sign*5
        for gap in (.35, .004):
            parts, repeat, _, phase = identify_cycle(t,voltage,dt,2,gap,None,baseline)
            self.assertEqual([name for name,_,_ in parts], ["t1","t2"])
            self.assertEqual(parts[-1][2]-parts[0][1],200)
            self.assertGreater(repeat,parts[-1][2])
            self.assertEqual([p["leading_polarity"] for p in phase["pulses"]],[1,-1])
            self.assertAlmostEqual(phase["pulse_rate_hz"],100)
            self.assertEqual(phase["pulses"][0]["pulse_vpp"],13)
            with self.assertRaises(ValueError):
                find_cycle(t,voltage,dt,2,gap,1,baseline)
        # Same-polarity bipolar pulses really do repeat after one spacing.
        for start in range(100, len(t), 200):
            voltage[start:start+10] = 2*baseline-voltage[start:start+10]
        parts, _, _, phase = identify_cycle(t,voltage,dt,2,.004,None,baseline)
        self.assertIsNone(phase)
        self.assertEqual(parts[-1][2]-parts[0][1],100)

    def test_opposite_phase_is_insufficient_recurrence(self):
        t = np.arange(240)*.0001
        voltage = np.zeros(len(t))
        for start, sign in [(0,-1),(100,1),(200,-1)]:
            voltage[start:start+4] = sign*8
            voltage[start+4:start+8] = -sign*5
        with self.assertRaises(ValueError):
            find_cycle(t,voltage,.0001,2,.004,None,0)

    def test_packet_average_reduces_sample_grid_bias(self):
        dt = .001
        samples = np.arange(1600)
        voltage = np.zeros(len(samples))
        for start in range(0, 1500, 150):
            edges = start + np.rint(np.arange(15)*7.4).astype(int)
            voltage[edges] = 4
        _, intervals, repetition, pulse = pulse_measurements(samples*dt, voltage, dt, 2, 0, .025)
        expected = 1/(7.4*dt)
        self.assertGreater(abs(np.median(intervals)-expected), 5)
        self.assertAlmostEqual(pulse, expected, delta=1)
        self.assertAlmostEqual(repetition, 1/.15)
        continuous = np.where(samples % 8 == 0, 4, 0)
        self.assertEqual(pulse_measurements(samples*dt, continuous, dt, 2, 0, .025)[2:], (None, None))

    def test_native_report_embeds_editor_output_verbatim(self):
        from PIL import Image
        from openpyxl import load_workbook
        from waveform_test.report import analyze
        from waveform_test.storage import new_run
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo(root)
            csv_path = root / "waveform.csv"
            _, volts, _ = read_trace(csv_path)
            columns = np.minimum(799, np.arange(len(volts))*800//len(volts))
            active = np.bincount(columns, weights=np.abs(volts)>=3, minlength=800)>0
            raster = np.zeros((480,800,3), dtype=np.uint8)
            raster[240,:,1:] = 255
            raster[82:413,active,1:] = 255
            screen = root / "screen.bmp"
            Image.fromarray(raster).save(screen)
            target = root / "report"
            def editor(source, project_file, count, output):
                self.assertEqual(source.read_bytes(),screen.read_bytes())
                project = json.loads(project_file.read_text(encoding="utf-8"))
                self.assertEqual(count,len(project["objects"]))
                self.assertEqual(count,3)
                gap,stage,period = project["objects"]
                self.assertEqual(gap["y1"],stage["y1"])
                self.assertLess(stage["y1"],82)
                self.assertLessEqual(period["y1"],436)
                self.assertGreater(period["y1"],stage["y1"])
                Image.new("RGB",(800,480),"navy").save(output)
            with patch("waveform_test.editor_export.export_marked_png",side_effect=editor) as export:
                with new_run(target) as out:
                    analyze(csv_path,out,3,.35,.05,1,0,screen)
            export.assert_called_once()
            wb = load_workbook(target/"汇总表.xlsx")
            try:
                picture, = wb["周期标记"]._images
                self.assertEqual(picture._data(),(target/"cycle.png").read_bytes())
            finally:
                wb.close()

    def test_physical_units_and_partial_first_cycle(self):
        with TemporaryDirectory() as tmp:
            demo(Path(tmp))
            t,v,dt = read_trace(Path(tmp)/"waveform.csv")
        parts,repeat,visible = find_cycle(t,v,dt,3,.35,None,0)
        self.assertEqual([p[0] for p in parts],["gap1","t1"])
        self.assertAlmostEqual((parts[-1][2]-parts[0][1])*dt,4,places=2)
        self.assertGreater(visible,.25)
        _,a,b = parts[1]
        _,hz,rate = pulse_metrics(t[a:b],v[a:b],dt,3,0,.05)
        self.assertAlmostEqual(float(np.median(hz)),100,places=1)
        self.assertAlmostEqual(rate,5,places=1)
        self.assertEqual(np.ptp(v[a:b]),20)
        with self.assertRaises(ValueError):
            find_cycle(t[:repeat],v[:repeat],dt,3,.35,None,0)

    def test_report_uses_calibrated_duration_and_preserves_input(self):
        from openpyxl import load_workbook
        from zipfile import ZipFile
        from waveform_test.report import analyze
        from waveform_test.storage import new_run
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            demo(folder)
            source = folder / "waveform.csv"
            calibration = folder / "calibration.json"
            calibration.write_text('{"gap1": 1.1, "t1": 3.3}', encoding="utf-8")
            target = folder / "report"
            with new_run(target) as out:
                analyze(source, out, 3, .35, .05, 1, 0, durations=calibration)
            meta = json.loads((target/"data/report.json").read_text(encoding="utf-8"))
            self.assertAlmostEqual(meta["period_s"],4.5)
            self.assertEqual(meta["adopted"]["durations_s"],{"gap1":1.,"t1":3.5})
            self.assertEqual(meta["duration_basis"]["t1"]["supplied_s"],3.3)
            self.assertAlmostEqual(meta["measured_period_s"],4)
            self.assertEqual((target/"data/waveform.csv").read_bytes(),source.read_bytes())
            self.assertIn("4.5 s",(target/"说明.txt").read_text(encoding="utf-8-sig"))
            book = target/"汇总表.xlsx"
            wb = load_workbook(book)
            self.assertAlmostEqual(wb["参数"]["B1"].value,4.5)
            self.assertAlmostEqual(wb["参数"]["C4"].value,4.5)
            wb.close()
            with ZipFile(book) as archive:
                images = [archive.read(k) for k in archive.namelist() if k.startswith("xl/media/")]
            self.assertCountEqual(images,[(target/n).read_bytes() for n in ("cycle.png","trends.png")])
            with self.assertRaises(ValueError):
                with new_run(target):
                    pass
