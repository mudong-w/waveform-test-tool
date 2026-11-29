"""Choose display values from resolved timing, repeated packets and matched phases."""
import numpy as np
from .modulation import nominal_level


def near_grid(value, step, tolerance, fallback):
    candidate = round(value/step)*step
    if candidate and abs(candidate-value) <= tolerance:
        return candidate
    return fallback


def report_durations(parts, dt, alternating):
    times = {key: (j-i)*dt for key,i,j in parts}
    result = {}
    for key,value in times.items():
        if alternating:
            ms = value*1000
            adopted = near_grid(ms, .5, min(.12, .015*ms), round(ms,1))/1000
        else:
            # Preserve ambiguous boundaries for review on composite sweeps.
            tolerance = min(.25, max(.055,.02*value))
            adopted = near_grid(value,.5,tolerance,round(value,1)) if value>=.1 else round(value,4)
        result[key] = adopted if adopted>0 else value
    # Adjacent stages with slow edges can scatter measured pauses around a
    # shared nominal duration. Pool only close pauses bracketing the same
    # grid line; leave distinctly repeated shorter/longer classes intact.
    families = {}
    for key,value in times.items():
        if key.startswith("gap") and value >= .5:
            families.setdefault(round(2*value)/2,[]).append((key,value))
    for nominal,members in families.items():
        values = np.sort([v for _,v in members])
        if len(values)<3 or not values[0]<nominal<values[-1]:
            continue
        spread = min(.25,nominal*.25)
        if max(abs(values-nominal))>spread or abs(np.mean(values)-nominal)>spread/4:
            continue
        split = int(np.argmax(np.diff(values)))+1
        low,high = values[:split],values[split:]
        distinct = min(len(low),len(high))>=2 and min(high)-max(low)>3*max(np.ptp(low),np.ptp(high),2*dt)
        if not distinct:
            result.update({key:nominal for key,_ in members})
    return result


def voltage_level(value):
    return near_grid(value,5,min(1,.03*abs(value)),round(value))


def phase_values(measured, rows):
    pulses = []
    for p,row in zip(measured["pulses"],rows):
        widths = [round(w*1000,1) for w in p["lobe_widths_s"]]
        interphase = max(0,round((p["pulse_width_s"]-sum(p["lobe_widths_s"]))*1000,1))
        width = round(sum(widths)+interphase,1)
        quiet = round(1000*row["duration_s"]-width,1)
        if quiet<0:
            raise ValueError("采用段长短于双相脉冲，请复核时长")
        pulses.append(dict(leading_polarity=p["leading_polarity"], lobe_ms=widths,
                           interphase_ms=interphase, pulse_ms=width, quiet_ms=quiet,
                           pulse_vpp=voltage_level(p["pulse_vpp"])))
    period = rows[-1]["end_s"]
    lo,hi = (voltage_level(measured[k]) for k in ("min_v","max_v"))
    return dict(pulses=pulses,waveform_rate_hz=round(1/period),pulse_rate_hz=round(len(pulses)/period),
                min_v=lo,max_v=hi,cycle_vpp=hi-lo)


def packet_levels(source, windows, dt, estimates, packet_hz):
    """Only turn settled, repeatable packet levels into horizontal profiles."""
    edges = np.rint(np.asarray(windows)*len(source)).astype(int)
    pauses = (edges[1:,0]-edges[:-1,1])*dt
    gap = float(np.median(pauses))
    summary = dict(measured_gap_s=gap, gap_s=near_grid(gap,.1,min(.01,.1*gap),round(gap,4)))
    curves = {}
    def constant(key, values, nominal):
        center = np.median(values)
        outside = abs(values-center)>.05*center
        # Permit an isolated quantization outlier in a long train; preserve
        # a consecutive excursion or a broad distribution as measured.
        if (len(values)>=3 and np.mean(outside)<=.02 and not np.any(outside[:-1]&outside[1:])
                and np.max(abs(values-center))<=.1*center):
            curves[key] = [[0,nominal],[1,nominal]]
    # Require both repeatable packet extrema and stable subwindows. A ramp
    # inside a long packet must survive even if all packet peaks are equal.
    levels = np.array([float(np.ptp(chunk)) for a,b in edges for chunk in
                       np.array_split(source[a:b],max(1,round((b-a)*dt/.1)))])
    constant("amplitude_vpp",levels,nominal_level(float(np.median(levels)),False))
    if estimates:
        rates = np.array([y for _,y in estimates])
        rate = float(np.mean(rates))
        if packet_hz is None or abs(rate-packet_hz)<=.05*rate:
            constant("frequency_hz",rates,near_grid(rate,10,min(5,.04*rate),round(rate)))
    return curves, summary
