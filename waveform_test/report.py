from pathlib import Path
import csv
import json
import shutil
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image
from openpyxl import Workbook
from openpyxl.drawing.image import Image as SheetImage
from .analysis import read_trace, identify_cycle, pulse_measurements
from .storage import write_json
from .profiles import active_windows, describe_profile, range_label, read_profiles, report_points
from .nominal import packet_levels, phase_values, report_durations, voltage_level
from .modulation import window_profile
from .peak_frequency import frequency_windows, resolved_intervals


def time_label(seconds):
    return f"{seconds*1000:.1f} ms" if 0 < seconds < .1 else f"{seconds:.1f} s"


def plot_trace(axis, xy, color, grouped=False):
    x,y = np.asarray(xy,dtype=float)
    if grouped and len(x)>1:
        # Separate on/off strokes so a hundred packets do not paint a solid block.
        jumps = np.flatnonzero((np.diff(x)==0) & ((y[:-1]==0) != (y[1:]==0)))+1
        x,y = np.insert(x,jumps,np.nan),np.insert(y,jumps,np.nan)
    axis.plot(x,y,color=color,lw=1.3,solid_capstyle="butt")


def envelope_trace(x, y, tolerance):
    """Preserve ramps and corners to a bounded vertical deviation in Vpp."""
    x,y = np.asarray(x),np.asarray(y)
    if len(y)<3 or tolerance<=0:
        return x,y
    middle = float(np.median(y))
    if np.max(abs(y-middle))<=tolerance:
        return [x[0],x[-1]],[middle]*2
    keep = {0,len(x)-1}
    pending = [(0,len(x)-1)]
    while pending:
        left,right = pending.pop()
        if right-left<=1:
            continue
        inside = x[left+1:right]
        error = abs(y[left+1:right]-np.interp(inside,x[[left,right]],y[[left,right]]))
        peak = int(np.argmax(error))
        if error[peak]>tolerance:
            mid = left+peak+1
            keep.add(mid)
            pending.extend([(left,mid),(mid,right)])
    indices = sorted(keep)
    return x[indices],y[indices]


def envelope_shift(cyan, indices, signal):
    """Register a continuous pulse envelope using resolved amplitude changes."""
    rows = np.arange(cyan.shape[0])[:,None]
    top = np.min(np.where(cyan,rows,cyan.shape[0]),axis=0)
    bottom = np.max(np.where(cyan,rows,-1),axis=0)
    height = np.maximum(0,bottom-top)
    high,low = np.zeros(800),np.zeros(800)
    np.maximum.at(high,indices,signal)
    np.minimum.at(low,indices,signal)
    def normalize(values, resolution):
        # At the screen scale neighboring pixels can belong to the same pulse.
        smooth = np.lib.stride_tricks.sliding_window_view(values,9).max(axis=1)
        lo,hi = np.quantile(smooth,[.1,.9])
        if hi-lo<resolution:
            raise ValueError("同帧包络缺少可分辨的幅度变化，截图横轴对齐待复核")
        return (smooth-lo)/(hi-lo)
    observed = normalize(height,6)
    predicted = normalize(high-low,max(np.ptp(signal)*.08,1e-9))
    bounds = np.arange(36,len(predicted)-36)
    costs = {s: np.mean(np.minimum(abs(observed[bounds+s]-predicted[bounds]),2))
             for s in range(-35,36)}
    shift = min(costs,key=lambda s:(costs[s],abs(s)))
    distant = min(cost for s,cost in costs.items() if abs(s-shift)>5)
    if costs[shift]>.15 or distant<=costs[shift]+.005:
        raise ValueError("截图与采样的幅度转折未能唯一对齐，请复核同帧记录")
    return shift


def screen_project(path, segments, t, volts, threshold, baseline, volts_per_div=None):
    """Match digitized activity to the native 800x480 full-width CH1 display."""
    img = Image.open(path).convert("RGB")
    if img.size != (800,480):
        raise ValueError("仅支持 800×480 全宽原生截图；可省略 --screen 导出采样重绘图")
    pixels = np.asarray(img)[49:380].astype(float)
    cyan = (pixels[:,:,1]>150) & (pixels[:,:,2]>150) & (pixels[:,:,0]<95)
    if not cyan[:,:10].any() or not cyan[:,-10:].any():
        raise ValueError("屏幕两端未见 CH1 走线，请等待长记录铺满全宽")
    activity = cyan.copy()
    activity[activity.mean(axis=1)>.95] = False
    actual = activity.sum(axis=0)>12
    indices = np.minimum(799, np.arange(len(t))*800//len(t))
    reference = np.bincount(indices, weights=(abs(volts-baseline)>=threshold), minlength=800)>0
    def edges(mask):
        return np.flatnonzero(mask[1:] != mask[:-1])+1
    # Match gap edges with the same direction. Small packet gaps can add extra edges.
    wanted = [p for p in edges(reference) if 8<=p<792 and
              (not reference[p-7:p].any() or not reference[p:p+7].any())]
    possible = range(-35,36)
    def cost(shift):
        bounds = np.arange(40,760)
        return np.mean(actual[bounds+shift] != reference[bounds])
    shift = min(possible,key=lambda s:(cost(s),abs(s)))
    boundaries = edges(actual)
    aligned = len(wanted)>=2 and cost(shift)<=.12 and all(
        np.any((abs(boundaries-p-shift)<=4) & (actual[boundaries]==reference[p]))
        for p in wanted)
    if not aligned:
        shift = envelope_shift(cyan,indices,volts-baseline)
        actual = cyan.sum(axis=0)>3
    elif np.mean(actual[:12] == reference[:12]) < .15 and not actual[:12].any():
        raise ValueError("屏幕左端与采样不符，请检查长记录是否铺满屏幕")
    def pixel(i):
        return round(i*800/len(t))+shift
    start,end = pixel(segments[0]["i"]),pixel(segments[-1]["j"])
    if start<0 or end>792 or not actual[end+2:].any():
        raise ValueError("原生截图未容纳完整周期和后续复现")
    objects = []
    def line(x1,x2,y,label,color):
        objects.append({
            "id": f"mark-{len(objects)+1}", "kind":"h-arrow",
            "x1":x1, "x2":x2, "y1":y, "y2":y, "text":label,
            "textDx":0, "textDy":0, "textBoxW":0, "textBoxH":0,
            "hidden":False, "locked":False, "autoMeasure":False, "measurePrefix":"",
            "color":color, "opacity":1, "shaftStyle":"solid", "headShape":"triangle",
            "arrowEnds":"both", "endTicks":False, "lineWidth":1.7, "arrowSize":5,
            "fillAlpha":.14, "fontFamily":"Segoe UI, Microsoft YaHei, sans-serif", "fontSize":10,
            "fontWeight":"600", "italic":False, "textPos":"above",
            "textBgMode":"pill", "textLeader":False,
        })
    colors = ("#46CBFF","#7EE5AE","#FFD475","#D7B8FF")
    for row in segments:
        stage = row["stage"]
        is_gap = stage.startswith("gap")
        if is_gap and row is not segments[0]:
            continue
        label = ("间隔" if is_gap else stage)+" "+time_label(row["duration_s"])
        color = "#B8C9D3" if is_gap else colors[(int(stage[1:])-1) % len(colors)]
        line(pixel(row["i"]),pixel(row["j"]),405,label,color)
    line(start,end,436,"T = "+time_label(segments[-1]["end_s"]),"#46cbff")
    # Place arrows on the native plotting grid (rows 40–440). Score the
    # space occupied by each shaft and by the editor's label above it.
    rgb = np.asarray(img)
    ink = (rgb[:,:,1]>135) & (rgb[:,:,2]>135) & (rgb[:,:,0]<110)
    def row_cost(marks,y):
        score = 0
        for mark in marks:
            left,right = mark["x1"],mark["x2"]
            center = (left+right)//2
            half = 6+4*len(mark["text"])
            score += ink[y-3:y+4,left:right+1].sum()
            score += ink[y-22:y-5,max(0,center-half):min(800,center+half+1)].sum()
        return int(score)
    candidates = range(64,437,2)
    stages_cost = {y:row_cost(objects[:-1],y) for y in candidates}
    period_cost = {y:row_cost(objects[-1:],y) for y in candidates}
    _,_,stage_y,period_y = min(
        (stages_cost[a]+period_cost[b],abs(a-405)+abs(b-436),a,b)
        for a in candidates for b in candidates if b-a>=25)
    for obj in objects:
        obj["y1"] = obj["y2"] = period_y if obj is objects[-1] else stage_y
    dt = (t[-1]-t[0])/(len(t)-1)
    return {"version":2, "objects":objects,
            "calX":{"pxPerUnit":800/(len(t)*dt),"unit":"s","decimals":"1","refVal":1},
            "calY":{"pxPerUnit":50/volts_per_div if volts_per_div else None,
                    "unit":"V","decimals":"1","refVal":volts_per_div or 1}}


def analyze(csv_path,out,threshold,gap,packet_gap,stages,baseline,screen=None,durations=None,profile=None,
            volts_per_div=None, peak_detect=None):
    if not np.isfinite(packet_gap) or not 0 < packet_gap < gap or (stages is not None and stages<1):
        raise ValueError("组间识别阈值须小于分段阈值；指定段数时必须为正数")
    t,v,dt = read_trace(csv_path)
    if volts_per_div is not None and (not np.isfinite(volts_per_div) or volts_per_div <= 0):
        raise ValueError("垂直量程须为有限正数 V/div")
    if threshold is None:
        threshold = float(.2 * np.quantile(abs(v-baseline), .999))
        if threshold == 0:
            raise ValueError("波形过于稀疏或没有输出，请复核原始数据并指定 threshold_v。")
    parts, repeat, visible, phase = identify_cycle(t,v,dt,threshold,gap,stages,baseline)
    settings = json.loads(Path(durations).read_text(encoding="utf-8-sig")) if durations else {}
    if not isinstance(settings,dict) or set(settings)-{p[0] for p in parts}:
        raise ValueError("时长校准键应与当前 gap1、t1 等阶段一致")
    profiles = read_profiles(profile, [key for key,_,_ in parts if key.startswith("t")])
    supplied_profiles = {k: dict(v) for k,v in profiles.items()}
    durations_s = report_durations(parts,dt,phase is not None)
    durations_s.update(settings)
    packet_summary = {}
    adopted = {}
    data = out/"data"
    data.mkdir()
    shutil.copyfile(csv_path,data/"waveform.csv")
    if screen:
        raw_screen = data/("screen-original"+Path(screen).suffix)
        shutil.copyfile(screen,raw_screen)
    rows, freq_points, envelope = [], [], []
    packet_envelopes = {}
    packet_windows = {}
    measured_frequency = {}
    cursor = 0.
    for key,i,j in parts:
        measured = (j-i)*dt
        duration = float(durations_s[key])
        if not np.isfinite(duration) or duration<=0:
            raise ValueError("校准阶段时长必须是有限正数")
        source = v[i:j]
        trace_t = t[i:j]
        is_active = key.startswith("t")
        ft,hz,group,packet_hz = pulse_measurements(trace_t,source,dt,threshold,baseline,packet_gap) if is_active and phase is None else ([],[],None,None)
        curves = profiles.get(key, {})
        estimates = []
        method = "unresolved"
        if phase:
            method = "alternating_pulse_onsets"
        elif is_active:
            if peak_detect is not False:
                estimates = frequency_windows(source,dt,threshold,baseline,packet_gap,group is not None)
            if estimates:
                method = "alternating_bipolar_buckets"
            else:
                estimates = resolved_intervals(np.asarray(ft)-t[i],hz,dt)
                if estimates:
                    method = "resolved_pulse_intervals"
            if estimates:
                measured_frequency[key] = [(cursor+x*duration/measured,y) for x,y in estimates]
        windows = active_windows(source,threshold,baseline,dt,packet_gap) if group is not None else None
        if windows:
            packet_windows[key] = windows
            if len(windows)>=3:
                automatic, summary = packet_levels(source,windows,dt,estimates,packet_hz)
                curves = {**automatic, **curves}
                if curves:
                    profiles[key] = curves
                summary.update(group_hz=round(group), count=len(windows),
                               min_v=voltage_level(float(min(source))),max_v=voltage_level(float(max(source))))
                levels = {p[1] for p in curves.get("amplitude_vpp",[])}
                if levels != {summary["max_v"]-summary["min_v"]}:
                    del summary["min_v"], summary["max_v"]
                packet_summary[key] = summary
        if windows:
            # Take both extrema inside a packet. A fixed window crossing its
            # edge can contain just one polarity and invent an amplitude dip.
            xx, yy = [cursor], [0.]
            for left,right in windows:
                first,last = round(left*len(source)),round(right*len(source))
                count = max(1,round((last-first)*dt/.1))
                bounds = np.linspace(first,last,min(last-first,count)+1,dtype=int)
                xx.append(cursor+duration*left)
                yy.append(0.)
                for a,b in zip(bounds,bounds[1:]):
                    value = float(np.ptp(source[a:b]))
                    xx.extend((cursor+duration*a/len(source),cursor+duration*b/len(source)))
                    yy.extend((value,value))
                xx.append(cursor+duration*right)
                yy.append(0.)
            xx.append(cursor+duration)
            yy.append(0.)
            packet_envelopes[key] = xx,yy
        # The bin width balances trend detail with enough samples to see both phases.
        window_s = .1
        if estimates and not windows:
            window_s = min(window_s, max(.05,4/np.median([y for _,y in estimates])))
        bin_size = min(len(source),max(2,round(window_s/dt)))
        bins = []
        bounds = np.linspace(0,len(source),max(1,round(len(source)/bin_size))+1,dtype=int)
        for k,end in zip(bounds,bounds[1:]):
            chunk = source[k:end]
            bins.append((cursor+duration*(k+len(chunk)/2)/len(source),float(np.ptp(chunk))))
        if is_active and phase is None and group is None:
            evidence = {"amplitude_vpp":[((x-cursor)*measured/duration,y) for x,y in bins],
                        "frequency_hz":estimates}
            curves = dict(curves)
            for quantity,points in evidence.items():
                if quantity not in curves:
                    if quantity=="amplitude_vpp" and (not estimates or
                            np.median([rate for _,rate in estimates])*window_s<2 or
                            np.mean([y<=threshold for _,y in bins])>.05):
                        continue
                    shape = window_profile(points,measured,duration,frequency=quantity=="frequency_hz")
                    if shape:
                        curves[quantity] = shape
            if curves:
                profiles[key] = curves
        if curves:
            adopted[key] = {kind: report_points(points,cursor,duration,windows) for kind,points in curves.items()}
        envelope.append(([cursor]+[x for x,_ in bins]+[cursor+duration],
                         [bins[0][1]]+[y for _,y in bins]+[bins[-1][1]]))
        freq_points.append(([cursor+(x-t[i])*duration/measured for x in ft],hz))
        rows.append(dict(stage=key,i=i,j=j,measured_s=measured,start_s=cursor,
                         end_s=cursor+duration,duration_s=duration,min_v=float(min(source)),
                         max_v=float(max(source)),vpp=float(np.ptp(source)),
                         pulse_hz_median=float(np.median(hz)) if hz else None,
                         group_hz=group,frequency_intervals=len(hz),packet_pulse_hz=packet_hz,
                         frequency_method=method,frequency_window_count=len(estimates)))
        cursor += duration
    report = dict(measured_period_s=sum(r["measured_s"] for r in rows),period_s=cursor,
                  visible_next_output_s=visible,sample_rate_hz=1/dt,threshold_v=threshold,
                  baseline_v=baseline,stage_gap_s=gap,packet_gap_s=packet_gap,overrides=settings,
                  screen_source="instrument" if screen else "samples",segments=rows)
    if supplied_profiles:
        report["reviewed_profiles"] = supplied_profiles
    nominal = dict(period_s=cursor,durations_s=durations_s,profiles=profiles,packets=packet_summary)
    report["adopted"] = nominal
    if phase:
        cycle = v[parts[0][1]:parts[-1][2]]
        phase.update(waveform_rate_hz=1/report["measured_period_s"], cycle_vpp=float(np.ptp(cycle)),
                     min_v=float(min(cycle)), max_v=float(max(cycle)))
        report["alternating_bipolar"] = phase
        paired = phase_values(phase,rows)
        nominal["alternating_bipolar"] = paired
    write_json(data/"report.json",report)
    def table(file,headers,items):
        with file.open("w",newline="",encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            writer.writerows(items)
    table(data/"segments.csv",rows[0].keys(),[r.values() for r in rows])
    table(data/"frequency.csv",["stage","report_time_s","pulse_hz"],
          ((r["stage"],x,y) for r,(xx,yy) in zip(rows,freq_points) for x,y in zip(xx,yy)))
    table(data/"frequency-windows.csv",["stage","report_time_s","pulse_hz"],
          ((stage,x,y) for stage,points in measured_frequency.items() for x,y in points))
    table(data/"amplitude.csv",["stage","report_time_s","window_vpp"],
          ((r["stage"],x,y) for r,(xx,yy) in zip(rows,envelope) for x,y in zip(xx,yy)))
    if packet_envelopes:
        table(data/"packet-amplitude.csv",["stage","report_time_s","window_vpp"],
              ((key,x,y) for key,(xx,yy) in packet_envelopes.items() for x,y in zip(xx,yy)))
    if profiles:
        table(data/"reviewed-curves.csv",["stage","quantity","report_time_s","adopted_value"],
              ((name,kind,x,y) for name,curves in adopted.items()
               for kind,(xx,yy) in curves.items() for x,y in zip(xx,yy)))
    marked = out/"cycle.png"
    if screen:
        from .editor_export import export_marked_png
        project = screen_project(raw_screen,rows,t,v,threshold,baseline,volts_per_div)
        project_path = data/"标注工程.json"
        write_json(project_path,project)
        export_marked_png(raw_screen,project_path,len(project["objects"]),marked)
    else:
        start,end = parts[0][1],parts[-1][2]
        right = min(len(t),repeat+max(2,round(visible/dt)),repeat+max(2,round(.35*(end-start))))
        fig,ax = plt.subplots(figsize=(10,3.5),layout="constrained")
        ax.plot(t[start:right]-t[start],v[start:right],lw=.45,color="#087d86")
        for r in rows:
            if r["stage"].startswith("t"):
                midpoint = (t[r["i"]]+t[r["j"]])/2-t[start]
                ax.text(midpoint,.95,r["stage"]+" "+time_label(r["duration_s"]),ha="center",va="top",transform=ax.get_xaxis_transform(),bbox=dict(facecolor="white",edgecolor="none",alpha=.8))
        ax.axvline(t[end]-t[start],color="#475569",ls="--")
        ax.set(xlabel="Measured time (s)",ylabel="Voltage (V)",title="Sample reconstruction   |   T = "+time_label(cursor))
        fig.savefig(marked,dpi=135)
        plt.close(fig)
    fig,axes = plt.subplots(2,1,sharex=True,figsize=(12,5.6),layout="constrained")
    signed_trace = phase and not any("amplitude_vpp" in c for c in profiles.values())
    for r,(x,y),(ft,hz) in zip(rows,envelope,freq_points):
        curves = adopted.get(r["stage"], {})
        if r["stage"].startswith("gap"):
            for ax,color in zip(axes,["#077d86","#2154a4"]):
                ax.plot([r["start_s"],r["end_s"]],[0,0],color=color)
        else:
            amplitude = curves.get("amplitude_vpp") or packet_envelopes.get(r["stage"])
            if signed_trace:
                i,j = r["i"],r["j"]
                amplitude = (r["start_s"] + np.arange(j-i)*r["duration_s"]/(j-i), v[i:j])
            elif amplitude is None:
                amplitude = envelope_trace(x,y,.015*r["vpp"])
            plot_trace(axes[0],amplitude,"#077d86",r["stage"] in packet_windows)
            if "frequency_hz" in curves:
                plot_trace(axes[1],curves["frequency_hz"],"#2154a4",r["stage"] in packet_windows)
            elif phase:
                axes[1].plot([r["start_s"],r["end_s"]],[paired["pulse_rate_hz"]]*2,color="#2154a4")
            elif points := measured_frequency.get(r["stage"]):
                px,py = np.asarray(points).T
                if r["stage"] in packet_windows:
                    for a,b in packet_windows[r["stage"]]:
                        lo,hi = r["start_s"]+np.array([a,b])*r["duration_s"]
                        sel = (px>=lo)&(px<=hi)
                        if sel.any():
                            plot_trace(axes[1],(np.r_[lo,px[sel],hi],np.r_[py[sel][0],py[sel],py[sel][-1]]),"#2154a4")
                else:
                    breaks = np.flatnonzero(np.diff(px)>.35*r["duration_s"]/r["measured_s"])+1
                    for indices in np.split(np.arange(len(px)), breaks):
                        axes[1].plot(px[indices],py[indices],color="#2154a4",marker=".",ms=2)
            elif r["packet_pulse_hz"] is None:
                axes[1].text((r["start_s"]+r["end_s"])/2,.5,"?",ha="center",
                             transform=axes[1].get_xaxis_transform())
            else:
                # The packet-level statistic has no within-stage time series.
                axes[1].plot([r["start_s"],r["end_s"]],[r["packet_pulse_hz"]]*2,ls=":",color="#2154a4")
        if r["stage"].startswith("t"):
            for ax in axes:
                ax.axvspan(r["start_s"],r["end_s"],color="#4982ac",alpha=.08)
            axes[0].text((r["start_s"]+r["end_s"])/2,.98,r["stage"],transform=axes[0].get_xaxis_transform(),ha="center",va="top")
    axes[0].set_ylabel("Voltage (V)" if signed_trace else "Amplitude (Vpp)")
    for ax in axes:
        ax.margins(y=.15)
        ax.grid(alpha=.2)
    axes[1].set(ylabel="Pulse frequency (Hz)",xlabel="Cycle time (s)",xlim=(0,cursor))
    if phase and cursor < .1:
        axes[1].xaxis.set_major_formatter(lambda x, pos: f"{1000*x:g}")
        axes[1].set_xlabel("Cycle time (ms)")
    trend = out/"trends.png"
    fig.savefig(trend,dpi=135)
    plt.close(fig)
    lines = [f"每轮 {time_label(cursor)}。"]
    if phase:
        lines.append(f'同一相序的完整波形频率 {paired["waveform_rate_hz"]} Hz，'
                     f'脉冲重复频率 {paired["pulse_rate_hz"]} Hz。整轮峰峰值 {paired["cycle_vpp"]} Vpp'
                     f'（{paired["min_v"]:g} 至 {paired["max_v"]:+g} V）。')
    for index,r in enumerate(rows):
        if r["stage"].startswith("gap"):
            lines.append(f'间隔 {time_label(r["duration_s"])}。')
            continue
        group = r["group_hz"]
        hz_text = "脉冲频率未确认"
        if estimates := measured_frequency.get(r["stage"]):
            values = [value for _,value in estimates]
            hz_text = f"窗口实测脉冲频率 {min(values):.0f}–{max(values):.0f} Hz"
        if r["packet_pulse_hz"] is not None and r["frequency_method"]!="alternating_bipolar_buckets":
            hz_text = f'组内脉冲频率 {r["packet_pulse_hz"]:.0f} Hz'
        group_text = f"，组重复频率 {group:.0f} Hz" if group else ""
        curves = profiles.get(r["stage"], {})
        amp_text = f'峰峰值 {r["vpp"]:.0f} Vpp'
        if phase:
            pulse = paired["pulses"][index]
            order = ("正相","负相") if pulse["leading_polarity"] > 0 else ("负相","正相")
            lobes = [f"{w:.1f} ms {sign}" for sign,w in zip(order,pulse["lobe_ms"])]
            if pulse["interphase_ms"]:
                lobes.insert(1,f'相间停顿 {pulse["interphase_ms"]:.1f} ms')
            amp_text = (f'先间隔 {pulse["quiet_ms"]:.1f} ms，依次输出'+"、".join(lobes)+
                        f'，单脉冲宽度 {pulse["pulse_ms"]:.1f} ms，单脉冲峰峰值 {pulse["pulse_vpp"]:g} Vpp')
            hz_text = f'脉冲重复频率 {paired["pulse_rate_hz"]} Hz'
        if "amplitude_vpp" in curves:
            amp_text = "采用峰峰值 " + describe_profile(curves["amplitude_vpp"],r["duration_s"],"Vpp")
        if "frequency_hz" in curves:
            hz_text = ("组内脉冲频率 " if group else "采用脉冲频率 ") + describe_profile(curves["frequency_hz"],r["duration_s"],"Hz")
        if summary := packet_summary.get(r["stage"]):
            group_text = f'，组重复频率 {summary["group_hz"]} Hz，组间停顿 {time_label(summary["gap_s"])}'
            if "min_v" in summary:
                group_text += f'，负峰值 {summary["min_v"]:g} V、正峰值 {summary["max_v"]:+g} V'
        if group and r["stage"] in packet_windows:
            group_text += f'，本轮 {len(packet_windows[r["stage"]])} 组'
        action = "持续" if phase else "输出"
        lines.append(f'{r["stage"]} {action} {time_label(r["duration_s"])}，{amp_text}，{hz_text}{group_text}。')
    (out/"说明.txt").write_text("\n".join(lines)+"\n",encoding="utf-8-sig")
    wb = Workbook()
    ws = wb.active
    ws.title = "实测对照"
    ws.append(["周期 (s)",cursor,"实测周期 (s)",report["measured_period_s"]])
    ws.append(["阶段","起始 (s)","结束 (s)","采用时长 (s)","实测时长 (s)","峰峰值 (Vpp)","逐脉冲频率中位数 (Hz)","组重复频率 (Hz)","组内脉冲频率 (Hz)"])
    keys = ["stage","start_s","end_s","duration_s","measured_s","vpp","pulse_hz_median","group_hz","packet_pulse_hz"]
    for r in rows:
        ws.append([r[k] for k in keys])
    ws.cell(2,10,"窗口实测频率下限 (Hz)")
    ws.cell(2,11,"窗口实测频率上限 (Hz)")
    for index,row in enumerate(rows,3):
        if points := measured_frequency.get(row["stage"]):
            rates = [y for _,y in points]
            ws.cell(index,10,min(rates))
            ws.cell(index,11,max(rates))
    for col in "ABCDEFGHIJK":
        ws.column_dimensions[col].width=23
    summary_sheet = wb.create_sheet("参数",0)
    wb.active = 0
    summary_sheet.append(["周期 (s)",cursor,"实测周期 (s)",report["measured_period_s"]])
    summary_sheet.append(["阶段","起始 (s)","结束 (s)","时长 (s)","幅度 (Vpp)","脉冲频率 (Hz)",
                          "组重复频率 (Hz)","组间停顿 (s)","组数","负峰值 (V)","正峰值 (V)"])
    for index,r in enumerate(rows):
        key = r["stage"]
        curves = profiles.get(key,{})
        summary = packet_summary.get(key,{})
        def display(kind,unit):
            points = curves.get(kind)
            if points:
                levels = {p[1] for p in points}
                return next(iter(levels)) if len(levels)==1 else range_label(points,unit)
        amplitude = display("amplitude_vpp","Vpp")
        rate = display("frequency_hz","Hz")
        if phase:
            amplitude = paired["pulses"][index]["pulse_vpp"] if amplitude is None else amplitude
            rate = paired["pulse_rate_hz"] if rate is None else rate
        elif key.startswith("t"):
            amplitude = round(r["vpp"]) if amplitude is None else amplitude
            if rate is None:
                evidence = measured_frequency.get(key,[])
                rate = range_label(evidence,"Hz") if evidence else "未确认"
        summary_sheet.append([key,r["start_s"],r["end_s"],r["duration_s"],amplitude,rate,
                              *(summary.get(k) for k in ("group_hz","gap_s","count","min_v","max_v"))])
    for col in "ABCDEFGHIJK":
        summary_sheet.column_dimensions[col].width=22
    if phase:
        sheet = wb.create_sheet("相序采用值")
        sheet.append(["整轮 (ms)","完整波形 (Hz)","脉冲 (Hz)","整轮峰峰值 (Vpp)","负峰值 (V)","正峰值 (V)"])
        sheet.append([1000*cursor,*(paired[k] for k in ("waveform_rate_hz","pulse_rate_hz","cycle_vpp","min_v","max_v"))])
        sheet.append(["阶段","时长 (ms)","首相","间隔 (ms)","首相宽度 (ms)","次相宽度 (ms)","相间停顿 (ms)","脉冲宽度 (ms)","单脉冲 (Vpp)"])
        for r,p in zip(rows,paired["pulses"]):
            sheet.append([r["stage"],1000*r["duration_s"],"正" if p["leading_polarity"]>0 else "负",
                          p["quiet_ms"],*p["lobe_ms"],p["interphase_ms"],p["pulse_ms"],p["pulse_vpp"]])
        for col in "ABCDEFGHI":
            sheet.column_dimensions[col].width=22
        sheet = wb.create_sheet("相序实测")
        sheet.append(["完整波形频率 (Hz)", "脉冲重复频率 (Hz)", "整轮峰峰值 (Vpp)", "负峰值 (V)", "正峰值 (V)"])
        sheet.append([phase[k] for k in ("waveform_rate_hz","pulse_rate_hz","cycle_vpp","min_v","max_v")])
        sheet.append(["阶段","首相","前置间隔 (ms)","首相宽度 (ms)","次相宽度 (ms)","单脉冲宽度 (ms)","单脉冲峰峰值 (Vpp)"])
        for row,pulse in zip(rows,phase["pulses"]):
            sheet.append([row["stage"],"正" if pulse["leading_polarity"]>0 else "负",1000*pulse["quiet_s"],
                          *(1000*w for w in pulse["lobe_widths_s"]),1000*pulse["pulse_width_s"],pulse["pulse_vpp"]])
        for col in "ABCDEFG":
            sheet.column_dimensions[col].width=24
    for name,path in [("周期标记",marked),("幅频趋势",trend)]:
        sheet = wb.create_sheet(name)
        sheet.add_image(SheetImage(str(path)),"A1")
    if profiles:
        sheet = wb.create_sheet("幅频采用值")
        sheet.append(["阶段","量","段内进度","周期内时间 (s)","采用值","单位"])
        for row in rows:
            for kind,points in profiles.get(row["stage"],{}).items():
                for fraction,value in points:
                    sheet.append([row["stage"],kind,fraction,row["start_s"]+fraction*row["duration_s"],
                                  value,"Vpp" if kind=="amplitude_vpp" else "Hz"])
        for col in "ABCDEF":
            sheet.column_dimensions[col].width = 21
    wb.save(out/"汇总表.xlsx")
    return {k:v for k,v in report.items() if k!="segments"}
