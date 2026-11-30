"""Confirm the modulation cycle against the visible record."""
import csv
from pathlib import Path
import numpy as np


def read_trace(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if not {"time_s", "CH1_V"}.issubset(rows.fieldnames or []):
            raise ValueError("CSV 需要 time_s 和 CH1_V 两列")
        data = np.array([(float(r["time_s"]), float(r["CH1_V"])) for r in rows])
    if len(data) < 4 or not np.isfinite(data).all():
        raise ValueError("样本不足或含无效值")
    t, v = data.T
    steps = np.diff(t)
    dt = np.median(steps)
    if dt <= 0 or not np.allclose(steps, dt, rtol=.01, atol=dt*1e-5):
        raise ValueError("时间戳必须等间隔、递增且无缺样")
    return t, v, float(dt)


def bipolar_lobes(indices, signal):
    """Return the two resolved, opposite lobes of one isolated pulse."""
    signs = np.signbit(signal[indices])
    changes = np.flatnonzero(signs[1:] != signs[:-1]) + 1
    if len(changes) != 1:
        return None
    split = changes[0]
    if min(split, len(indices)-split) < 2:
        return None
    return indices[:split], indices[split:]


def alternating_cycle(active, signal, dt, stages):
    # An isolated pulse train has a recurring quiet interval. Infer its
    # scale from this record before applying the macro-stage gap setting.
    spacing = np.diff(active)
    if not len(spacing):
        return None
    max_idle = spacing.max() - 1
    if max_idle < 4 or max(active[0],len(signal)-1-active[-1])>1.1*max_idle+4:
        return None
    pulses = np.split(active, np.flatnonzero(spacing-1 >= max_idle/2) + 1)
    # Keep complete edge pulses as evidence; a clipped pulse cannot establish
    # its leading phase or either lobe's duration.
    first_complete = int(pulses[0][0] == 0)
    stop = len(pulses) - int(pulses[-1][-1] == len(signal)-1)
    interior = pulses[first_complete:stop]
    if len(interior) < 3:
        return None
    lobes = [bipolar_lobes(p, signal) for p in interior]
    if any(pair is None for pair in lobes):
        return None
    leading = np.sign(signal[[p[0] for p in interior]])
    if np.any(leading[1:] == leading[:-1]):
        return None
    # A phase must recur with comparable timing and signed extrema.
    # Reject grouped trains and longer amplitude/timing modulation.
    for polarity in (1, -1):
        selected = [pair for pair, sign in zip(lobes, leading) if sign == polarity]
        for first_or_second in (0, 1):
            runs = [pair[first_or_second] for pair in selected]
            widths = np.array([r[-1]-r[0]+1 for r in runs])
            peaks = np.array([np.max(abs(signal[r])) for r in runs])
            if np.ptp(widths) > max(3, .1*np.median(widths)) or np.ptp(peaks) > .1*np.median(peaks):
                return None
    starts = np.array([p[0] for p in interior])
    steps = np.diff(starts)
    if np.ptp(steps) > max(4, .1*np.median(steps)):
        return None
    # Prefer a complete predecessor for the quiet-start boundary. Require
    # a full positive-leading recurrence to the right of the marked cycle.
    candidates = [k for k in range(len(interior)-2) if leading[k] > 0 and first_complete+k > 0]
    if not candidates:
        return None
    k = next((i for i in candidates if i > 0), candidates[0])
    if stages not in (None, 2):
        raise ValueError("检测到首相交替的两个双相脉冲，请复核指定段数")
    start = int(pulses[first_complete+k-1][-1])+1
    parts, evidence = [], []
    for name, pair in zip(("t1", "t2"), lobes[k:k+2]):
        first, second = pair
        end = int(second[-1])+1
        parts.append((name, start, end))
        evidence.append(dict(leading_polarity=int(np.sign(signal[first[0]])),
                             quiet_s=(int(first[0])-start)*dt,
                             pulse_width_s=(end-int(first[0]))*dt,
                             lobe_widths_s=[(int(r[-1]-r[0])+1)*dt for r in pair],
                             pulse_vpp=float(np.ptp(signal[first[0]:end]))))
        start = end
    repeat = interior[k+2]
    return (parts, int(repeat[0]), (int(repeat[-1]-repeat[0])+1)*dt,
            dict(pulses=evidence, pulse_rate_hz=1/(np.mean(steps)*dt)))


class CycleUnconfirmed(ValueError):
    """The samples are available, but a full modulation period is unresolved."""

    def __init__(self, spans, length, dt, gap, reason=None):
        super().__init__(reason or "整轮周期 T 未确认。请在已保存的记录中复核有辨识度的段序、幅频变化或相序；局部重复可单独记录。")
        self.observations = {
            "period_s": None, "time_origin": "首个采样点", "stage_gap_s": gap,
            "note": "按阈值划出的可见输出区间，首末区间可能被截断；区间数不代表模式数。",
            "record_duration_s": float((length-1)*dt),
            "output_intervals": [
                {"start_s": float(i*dt), "end_s_exclusive": float(j*dt),
                 "visible_duration_s": float((j-i)*dt)} for i,j in spans],
        }
        if reason:
            self.observations["reason"] = reason


def plateau_cycle(signal, active, threshold, stages):
    """Recognize recurring amplitude steps in a resolved regular pulse train."""
    runs = np.split(active, np.flatnonzero(np.diff(active)>1)+1)
    runs = [r for r in runs if r[0]>0 and r[-1]<len(signal)-1]
    if len(runs)<9:
        return None
    starts = np.array([r[0] for r in runs])
    spacing = np.diff(starts)
    if np.ptp(spacing)>max(2, .05*np.median(spacing)):
        return None
    if max(active[0],len(signal)-1-active[-1])>1.1*np.max(spacing)+2:
        return None
    peaks = np.array([[signal[r].min(),signal[r].max()] for r in runs])
    levels = np.max(abs(peaks),axis=1)
    widths = np.array([len(r) for r in runs])
    tolerance = max(.05*levels.max(), threshold*.15)
    changes = np.flatnonzero(abs(np.diff(levels))>3*tolerance)+1
    if len(changes)<3 or min(np.diff(changes))<3:
        return None
    if any(np.ptp(block)>tolerance for block in np.split(levels,changes)):
        return None
    for a in range(len(changes)-2):
        i = changes[a]
        for b in range(a+2,len(changes)):
            j = changes[b]
            count = b-a
            if stages not in (None,count) or len(runs)-j<3:
                continue
            offset = j-i
            if (np.any(abs(peaks[offset:]-peaks[:-offset])>tolerance)
                    or np.any(abs(widths[offset:]-widths[:-offset])>1)
                    or np.ptp(starts[offset:]-starts[:-offset])>max(2,.05*np.median(spacing))):
                continue
            edges = starts[changes[a:b+1]]
            parts = [(f"t{k}",int(left),int(right))
                     for k,(left,right) in enumerate(zip(edges,edges[1:]),1)]
            return parts,int(edges[-1]),int(runs[j+2][-1]+1-edges[-1])
    return None


def matching_output(left, right, threshold):
    # Compare aligned portions only. Each quarter retains its local envelope,
    # activity and resolved rising-edge count, including frequency changes.
    quarters = min(4,len(left))
    for u,w in zip(np.array_split(left,quarters),np.array_split(right,quarters)):
        if abs(np.mean(abs(u)>=threshold)-np.mean(abs(w)>=threshold))>.25:
            return False
        for x,y in ((u.max(),w.max()),(u.min(),w.min())):
            if abs(x-y)>max(threshold,.3*max(abs(x),abs(y))):
                return False
        counts = [np.count_nonzero((v[1:]>=threshold)&(v[:-1]<threshold)) for v in (u,w)]
        if abs(counts[0]-counts[1])>max(3,.25*max(counts)):
            return False
    return True


def record_matches(signal, spans, gaps, count, threshold, dt, stage_gap):
    def close(x,y):
        return abs(x-y)<=max(4*dt,.1*max(x,y))
    x,y = gaps[:-count],gaps[count:]
    if np.any(abs(x-y)>np.maximum(4*dt,.1*np.maximum(x,y))):
        return False
    leading, trailing = spans[0][0]*dt,(len(signal)-spans[-1][1])*dt
    if (leading>gaps[count-1]+max(4*dt,.1*gaps[count-1]) or
            trailing>gaps[-count]+max(4*dt,.1*gaps[-count])):
        return False
    for k,((a,b),(c,d)) in enumerate(zip(spans,spans[count:])):
        left,right = b-a,d-c
        first = k==0 and leading<stage_gap
        last = k+count==len(spans)-1 and trailing<stage_gap
        if not close(left*dt,right*dt):
            if not ((first and left<right) or (last and right<left)):
                return False
        if first and last and left!=right:
            continue  # Two clipped ends have no common timing reference.
        n = min(left,right)
        if first and not last:
            a,c = b-n,d-n
        if a==spans[k][0] and c==spans[k+count][0] and signal[a]*signal[c]<0:
            active = np.flatnonzero(abs(signal[a:a+n])>=threshold)
            if bipolar_lobes(active,signal[a:a+n]) is not None:
                return False
        if not matching_output(signal[a:a+n],signal[c:c+n],threshold):
            return False
    return True


def distinct_transitions(signal, spans, gaps, count, dt, threshold):
    # The earlier copy of each gap + output is complete. In the later copy
    # the final output may only be a prefix; compare the part actually seen.
    a,b = spans[1]
    for k in range(1,len(gaps)-count):
        c,d = spans[k+1]
        later_start,later_end = spans[k+count+1]
        if abs(gaps[0]-gaps[k])>max(4*dt,.1*max(gaps[0],gaps[k])):
            return True
        if (k+count+1<len(spans)-1 or later_end-later_start>b-a) and (
                abs((b-a)-(d-c))>max(4,.1*max(b-a,d-c))):
            return True
        n = min(b-a,d-c,later_end-later_start)
        if not matching_output(signal[a:a+n],signal[c:c+n],threshold):
            return True
    return False


def identify_cycle(t, v, dt, threshold, gap, stages, baseline):
    if not np.isfinite([threshold, gap, baseline]).all() or threshold <= 0 or gap <= dt:
        raise ValueError("阈值和分段间隔必须为有效正数，分段间隔应大于采样间隔")
    signal = v-baseline
    active = np.flatnonzero(np.abs(signal) >= threshold)
    if not len(active):
        raise ValueError("阈值范围内没有脉冲")
    alternating = alternating_cycle(active, signal, dt, stages)
    if alternating is not None:
        return alternating
    chunks = np.split(active, np.flatnonzero(np.diff(active)*dt >= gap)+1)
    spans = [(int(c[0]), int(c[-1]+1)) for c in chunks]
    gaps = np.array([(b[0]-a[1])*dt for a,b in zip(spans,spans[1:])])
    if len(spans)==1:
        stepped = plateau_cycle(signal,active,threshold,stages)
        if stepped:
            parts,repeat,samples = stepped
            return parts,repeat,samples*dt,None
    # Validate the shortest supported sequence before choosing where to mark it.
    candidates = [stages] if stages is not None else range(1,len(gaps))
    for count in candidates:
        if not 0<count<len(gaps) or not record_matches(signal,spans,gaps,count,threshold,dt,gap):
            continue
        if count>1 and not distinct_transitions(signal,spans,gaps,count,dt,threshold):
            continue
        # Infer the phase from every observed transition, including a long
        # pause seen only once. Cropping must never rotate the stage names.
        phase = 0
        if count > 1:
            by_phase = [gaps[k::count] for k in range(count)]
            phase = int(np.argmax([np.median(group) for group in by_phase]))
            shortest_anchor = float(min(by_phase[phase]))
            longest_other = max(float(max(group)) for k,group in enumerate(by_phase) if k != phase)
            if shortest_anchor-longest_other <= max(4*dt, .1*shortest_anchor):
                raise CycleUnconfirmed(spans,len(t),dt,gap,
                    "段序存在重复，但各相位的停顿不能唯一定位起点。请用已知的模式起始特征复核段序。")
        for i in range(phase,len(gaps)-count,count):
            j = i+count
            recurrence = (spans[j+1][1]-spans[j+1][0])*dt
            if recurrence >= min(.25,.5*(spans[i+1][1]-spans[i+1][0])*dt):
                parts = []
                for k in range(i,j):
                    parts.extend([(f"gap{k-i+1}",spans[k][1],spans[k+1][0]),
                                  (f"t{k-i+1}",*spans[k+1])])
                return parts,spans[j+1][0],recurrence,None
        if count > 1:
            error = CycleUnconfirmed(spans,len(t),dt,gap,
                "已找到候选重复段序，当前帧未收全起始长停顿、整轮及下一轮可辨输出。请补采覆盖这些特征的长记录。")
            error.observations.update(candidate_stages=int(count), candidate_period_s=float(
                np.median([(spans[k+count][1]-spans[k][1])*dt for k in range(len(gaps)-count)])),
                candidate_start_gaps=[{"start_s": spans[k][1]*dt, "duration_s": float(gaps[k])}
                                      for k in range(phase,len(gaps),count)])
            raise error
    raise CycleUnconfirmed(spans,len(t),dt,gap)


def find_cycle(t, v, dt, threshold, gap, stages, baseline):
    return identify_cycle(t, v, dt, threshold, gap, stages, baseline)[:3]


def pulse_measurements(t,v,dt,threshold,baseline,packet_gap):
    # One polarity avoids double-counting the two phases of bipolar pulses.
    y = v-baseline
    polarity = 1 if np.max(y) >= abs(np.min(y))*.8 else -1
    high = polarity*y >= threshold
    events = np.flatnonzero(high & ~np.r_[False, high[:-1]])
    times = t[events]
    delta = np.diff(times)
    if not len(delta):
        return [], [], None, None
    packets = np.split(times,np.flatnonzero(delta >= packet_gap)+1)
    within = delta < packet_gap
    if np.any(within) and np.median(delta[within]) < 4*dt*(1-1e-5):
        within[:] = False
    f_t = ((times[:-1]+times[1:])/2)[within]
    hz = 1/delta[within]
    group_hz = None
    packet_pulse_hz = None
    if len(packets)>=3 and all(len(p)>=2 for p in packets[1:-1]):
        periods = np.diff([p[0] for p in packets])
        if np.max(abs(periods-np.median(periods))) <= .2*np.median(periods):
            group_hz = float(1/np.median(periods))
            # End packets can be clipped. Spanning several intervals reduces
            # edge quantization without counting the silent part of a packet.
            rates = [(len(p)-1)/(p[-1]-p[0]) for p in packets[1:-1] if len(p)>=3]
            if hz.size and rates:
                packet_pulse_hz = float(np.median(rates))
    return f_t.tolist(), hz.tolist(), group_hz, packet_pulse_hz


def pulse_metrics(t,v,dt,threshold,baseline,packet_gap):
    """Return interval samples and the packet repetition rate."""
    return pulse_measurements(t,v,dt,threshold,baseline,packet_gap)[:3]
