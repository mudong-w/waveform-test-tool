"""Fit plateaus and ramps to measured windows on a single output stage."""
import numpy as np


def fit_spans(x, y, noise):
    """Least-squares segmented regression with a cost for every new span."""
    n = len(x)
    sums = np.c_[x, y, x*x, x*y, y*y].cumsum(axis=0)
    sums = np.vstack((np.zeros(5),sums))
    cost = np.full(n+1,np.inf)
    previous = np.zeros(n+1,int)
    cost[0] = 0
    for end in range(3,n+1):
        starts = np.arange(end-2)
        count = end-starts
        sx,sy,sxx,sxy,syy = (sums[end]-sums[starts]).T
        xx = sxx-sx*sx/count
        xy = sxy-sx*sy/count
        residual = np.maximum(0,syy-sy*sy/count - xy**2/np.maximum(xx,1e-15))
        scores = cost[starts]+residual+(4*noise)**2
        best = int(np.argmin(scores))
        cost[end],previous[end] = scores[best],best
    spans = []
    end = n
    while end:
        start = previous[end]
        xx,yy = x[start:end],y[start:end]
        slope,intercept = np.polyfit(xx,yy,1)
        if abs(slope)*np.ptp(xx)<=2*noise:
            slope,intercept = 0.,float(np.median(yy))
        spans.append((start,end,slope,intercept))
        end = start
    return spans[::-1]


def nominal_level(value, frequency):
    value = max(0.,value)
    if frequency:
        decade = round(value/10)*10
        if decade and abs(decade-value)<=min(4,.045*value):
            return decade
    coarse = round(value/5)*5
    if coarse and abs(coarse-value)<= (1.25 if frequency else 2.5):
        return coarse
    return round(value)


def repeated_ramps(x,y,measured,noise):
    """Find regularly spaced amplitude resets, verifying each intervening ramp."""
    differences = np.diff(y)
    spacing = np.median(np.diff(x))
    candidates = np.flatnonzero(abs(differences)>max(5*noise,.35*np.ptp(y)))
    groups = []
    for direction in (-1,1):
        same = candidates[np.sign(differences[candidates])==direction]
        if len(same)<3:
            continue
        edges = np.array([np.mean(x[g]+spacing/2) for g in
                          np.split(same,np.flatnonzero(np.diff(same)>1)+1)])
        if len(edges)<3:
            continue
        period,offset = np.polyfit(np.arange(len(edges)),edges,1)
        if np.max(abs(edges-offset-period*np.arange(len(edges))))>max(spacing,.07*period):
            continue
        start,end = max(0.,offset-period),min(measured,offset+len(edges)*period)
        if min(edges[0]-start,end-edges[-1]) < .72*period:
            continue
        limits = np.r_[start,edges,end]
        extrema = []
        for a,b in zip(limits,limits[1:]):
            inside = (x>a+.08*period)&(x<b-.08*period)
            if inside.sum()<5:
                break
            slope,intercept = np.polyfit(x[inside],y[inside],1)
            error = y[inside]-slope*x[inside]-intercept
            if slope*direction>=0 or np.sqrt(np.mean(error**2))>2*noise:
                break
            # A reset window may contain both sides of the jump. Bound the
            # inferred endpoints by the extremes actually seen over the ramp.
            values = y[(x>=a)&(x<=b)]
            extrema.append(np.clip(slope*np.array([a,b])+intercept,min(values)-noise,max(values)))
        if len(extrema)==len(limits)-1:
            levels = [nominal_level(v,False) for v in np.median(extrema,axis=0)]
            groups.append((start,end,*levels,len(extrema)))
    runs = []
    cursor = 0.
    for start,end,first,last,count in sorted(groups):
        if start<cursor-spacing or first==last:
            return None
        if start<=cursor+spacing:
            start = cursor
        if measured-end<=spacing:
            end = measured
        if start>cursor:
            middle = y[(x>cursor+spacing/2)&(x<start-spacing/2)]
            if len(middle)<2 or np.ptp(middle)>3*noise:
                return None
            level = nominal_level(np.median(middle),False)
            runs.append((cursor,start,level,level,1))
        runs.append((start,end,first,last,count))
        cursor = end
    if runs and cursor<measured:
        tail = y[x>cursor+spacing/2]
        if len(tail)<2 or np.ptp(tail)>3*noise:
            return None
        level = nominal_level(np.median(tail),False)
        runs.append((cursor,measured,level,level,1))
    return runs


def covers_stage(points, measured):
    if len(points)<5:
        return False
    x = np.asarray(points)[:,0]
    spacing = np.median(np.diff(x))
    return (spacing>0 and max(x[0],measured-x[-1])<=max(.08*measured,2*spacing)
            and max(np.diff(x))<=max(4*spacing,.045*measured))


def window_profile(points, measured, duration, frequency=False):
    """Use full-stage fits only when the evidence covers the stage."""
    if len(points)>1500 or not covers_stage(points,measured):
        return None
    x,y = np.asarray(points,dtype=float).T
    spacing = np.median(np.diff(x))
    noise = max(.6,.012*np.median(y))
    spans = fit_spans(x,y,noise)
    edges = [0.]
    for left,right in zip(spans,spans[1:]):
        end = left[1]
        lo,hi = x[end-1:end+1]
        edge = (lo+hi)/2
        # Continuous ramps and plateaus meet at their line intersection.
        if left[2]!=right[2]:
            cross = (right[3]-left[3])/(left[2]-right[2])
            if lo-spacing <= cross <= hi+spacing:
                edge = np.clip(cross,lo,hi)
        edges.append(edge)
    edges.append(measured)
    runs = []
    for index,(start,end,slope,intercept) in enumerate(spans):
        observed = y[start:end]
        endpoints = slope*np.array(edges[index:index+2])+intercept
        # Across a jump the midpoint between windows is uncertain. At a
        # continuous join the adjacent plateau supports extrapolation.
        for side,neighbor in ((0,index-1),(1,index+1)):
            if 0<=neighbor<len(spans):
                neighbor_line = spans[neighbor]
                adjacent = neighbor_line[2]*edges[index+side]+neighbor_line[3]
                if abs(adjacent-endpoints[side])<=2*noise:
                    if neighbor_line[2]==0:
                        endpoints[side] = adjacent
                else:
                    endpoints[side] = np.clip(endpoints[side],min(observed)-noise,max(observed)+noise)
        a,b = (nominal_level(value,frequency) for value in endpoints)
        left,right = edges[index:index+2]
        # After a step, the first few windows may hold before the ramp.
        if index and slope and len(observed)>=8:
            level = np.median(observed[:3])
            step = level-y[start-1]
            departures = np.flatnonzero(abs(observed-level)>2.1*noise)
            hold = int(departures[0]) if len(departures) else 0
            if step*slope<0 and abs(step)>3*noise and 3<=hold<=len(observed)//3:
                knee = (x[start+hold-1]+x[start+hold])/2
                if abs(slope)*(knee-left)>noise:
                    a = nominal_level(level,frequency)
                    runs.append((left,knee,a,a,1))
                    left = knee
        runs.append((left,right,a,b,1))
    if not frequency:
        runs = repeated_ramps(x,y,measured,noise) or runs
    result = []
    for i,(start,end,a,b,count) in enumerate(runs):
        left = result[-1][0] if result else 0.
        right = 1.
        if i+1<len(runs):
            t = end*duration/measured
            grid = round(t*2)/2
            adjacent = min(end-start,runs[i+1][1]-end)
            # Neither neighboring span may disappear under time rounding.
            if 0<grid<duration and abs(t-grid)<=min(max(.1,1.5*spacing),.24,adjacent*.24):
                t = grid
            right = t/duration
        if right<=left:
            return None
        cuts = np.linspace(left,right,count+1)
        for lo,hi in zip(cuts,cuts[1:]):
            for point in ([float(lo),a],[float(hi),b]):
                if not result or result[-1]!=point:
                    result.append(point)
    # Remove interior control points on the same nominal line.
    simplified = []
    for point in result:
        simplified.append(point)
        while len(simplified)>=3:
            a,b,c = simplified[-3:]
            if b[0]<=a[0] or c[0]<=b[0]:
                break
            error = abs(b[1]-np.interp(b[0],[a[0],c[0]],[a[1],c[1]]))
            same_direction = (b[1]-a[1])*(c[1]-b[1])>0
            tolerance = max(noise,2.5) if same_direction and not frequency else noise
            if error>tolerance or (a[1]==b[1])!=(b[1]==c[1]):
                break
            simplified.pop(-2)
    return simplified
