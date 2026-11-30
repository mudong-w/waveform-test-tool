"""Choose display values from resolved timing, repeated packets and matched phases."""
from math import floor

import numpy as np
from .modulation import nominal_level


def near_grid(value, step, tolerance, fallback):
    candidate = round(value/step)*step
    if candidate and abs(candidate-value) <= tolerance:
        return candidate
    return fallback


def half_second_duration(value):
    # Remove floating-point noise from sample intervals at exact midpoints.
    return floor(2*round(value,9)+.5)/2


def report_durations(parts, dt, alternating, *, basis=None, overrides=None):
    result = {}
    overrides = overrides or {}
    for key,i,j in parts:
        measured = (j-i)*dt
        if alternating:
            ms = measured*1000
            automatic = near_grid(ms,.5,min(.12,.015*ms),round(ms,1))/1000
            method = "phase_timing_ms"
        elif measured>=.5:
            automatic = half_second_duration(measured)
            method = "half_second_grid"
        else:
            automatic = round(measured,1) if measured>=.1 else round(measured,4)
            method = "measured_rounded"
        adopted = automatic if automatic>0 else measured
        decision = {"method":method}
        if key in overrides:
            supplied = float(overrides[key])
            if not np.isfinite(supplied) or supplied<=0:
                raise ValueError("校准阶段时长必须是有限正数")
            decision.update(automatic_s=adopted, supplied_s=supplied, final_source="durations_file")
            adopted = supplied
            if not alternating and supplied>=.5:
                adopted = half_second_duration(supplied)
                decision["method"] = "half_second_grid"
            else:
                decision["method"] = "supplied_duration"
        if decision["method"]=="half_second_grid":
            decision["grid_s"] = adopted
        result[key] = adopted
        if basis is not None:
            basis[key] = decision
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
