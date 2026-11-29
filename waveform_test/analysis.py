"""Interval-first analysis for isolated pulse trains with observable idle gaps."""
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
    if max_idle < 4:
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
    if len(gaps) < 2:
        raise ValueError("至少需要两个完整间隔和下一轮输出，请延长记录或检查阈值")
    def close(a,b):
        return abs(a-b) <= max(4*dt,.10*max(a,b))
    longest = float(np.max(gaps))
    for i, pause in enumerate(gaps):
        if not close(pause, longest):
            continue
        candidates = [i+stages] if stages is not None else range(i+1,len(gaps))
        for j in candidates:
            if j >= len(gaps) or j <= i or not close(pause,gaps[j]):
                continue
            count = j-i
            # Check all available repetitions, including the clipped final segment.
            ok = True
            for k in range(j,len(gaps)):
                ref = i+(k-i)%count
                a,b = spans[ref+1]
                c,d = spans[k+1]
                observed, expected = (d-c)*dt, (b-a)*dt
                if not close(gaps[ref],gaps[k]):
                    ok = False
                    break
                if k+1 < len(spans)-1 and not close(expected,observed):
                    ok = False
                    break
                if k+1 == len(spans)-1 and observed > expected+max(4*dt,.1*expected):
                    ok = False
                    break
                # Compare pulse occupancy and amplitude on the common visible portion.
                n = min(b-a,d-c)
                if (signal[a]*signal[c] < 0 and
                        bipolar_lobes(chunks[ref+1], signal) is not None):
                    ok = False
                    break
                for u,w in zip(np.array_split(v[a:a+n]-baseline, min(4,n)), np.array_split(v[c:c+n]-baseline,min(4,n))):
                    p,q = np.mean(abs(u)>=threshold), np.mean(abs(w)>=threshold)
                    if abs(p-q) > .25 or abs(np.max(abs(u))-np.max(abs(w))) > max(threshold,.3*max(np.max(abs(u)),np.max(abs(w)))):
                        ok = False
                        break
                if not ok:
                    break
            recurrence = (spans[j+1][1]-spans[j+1][0])*dt
            if ok and recurrence >= min(.25,.5*(spans[i+1][1]-spans[i+1][0])*dt):
                parts = []
                for k in range(i,j):
                    parts.extend([(f"gap{k-i+1}",spans[k][1],spans[k+1][0]),
                                  (f"t{k-i+1}",*spans[k+1])])
                return parts, spans[j+1][0], recurrence, None
    raise ValueError("未确认从间隔开始的完整周期及可见复现。检查长记录、分段间隔和每轮段数")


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
