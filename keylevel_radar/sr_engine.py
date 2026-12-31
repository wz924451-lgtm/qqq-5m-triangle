# Adapted from Support Resistance - Dynamic v2, © LonesomeTheBlue.
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# https://mozilla.org/MPL/2.0/
PIVOT = 10
USE_HIGH_LOW = True
KEEP_PIVOTS = 20
WIDTH_PERCENT = 10
MAX_LEVELS = 5
MIN_STRENGTH = 2
# QQQ、SPY 默认 0.01美元。用于水平线中点取整，其他品种按最小报价单位修改。
MIN_TICK = 0.01

def levels_for(points, width):
    zones = []
    for seed in points:
        lo = seed
        hi = seed
        strength = 0
        for price in points:
            new_lo = min(lo, price)
            new_hi = max(hi, price)
            if new_hi - new_lo <= width:
                lo = new_lo
                hi = new_hi
                strength += 1
        accept = True
        for j in range(len(zones)):
            old = zones[j]
            if lo <= old[0] <= hi or lo <= old[1] <= hi:
                if strength >= old[2]:
                    zones.pop(j)
                else:
                    accept = False
                break
        if accept and strength >= MIN_STRENGTH:
            pos = 0
            while pos < len(zones) and zones[pos][2] >= strength:
                pos += 1
            if pos < MAX_LEVELS:
                zones.insert(pos, (lo, hi, strength))
                if len(zones) > MAX_LEVELS:
                    zones.pop()
    result = []
    for zone in zones:
        ticks = (zone[0] + zone[1]) / (2.0 * MIN_TICK)
        result.append(round(int(ticks + 0.5000000001) * MIN_TICK, 10))
    return result

def scan(highs, lows, opens, closes, level_history=None):
    tops = []
    bottoms = []
    pivots = []
    levels = []
    up = [(0, 0.0)]
    down = [(0, 0.0)]
    for i in range(len(closes)):
        if USE_HIGH_LOW:
            tops.append(highs[i])
            bottoms.append(lows[i])
        else:
            tops.append(max(opens[i], closes[i]))
            bottoms.append(min(opens[i], closes[i]))
        if i < 2 * PIVOT:
            if level_history is not None:
                level_history.append([])
            continue
        p = i - PIVOT
        start = p - PIVOT
        pivot = None
        if tops[p] >= max(tops[start:p]) and tops[p] > max(tops[p+1:i+1]):
            pivot = tops[p]
        elif bottoms[p] <= min(bottoms[start:p]) and bottoms[p] < min(bottoms[p+1:i+1]):
            pivot = bottoms[p]
        if pivot is not None:
            pivots.insert(0, pivot)
            if len(pivots) > KEEP_PIVOTS:
                pivots.pop()
            left = max(0, i - 299)
            width = (max(highs[left:i+1]) - min(lows[left:i+1])) * WIDTH_PERCENT / 100.0
            levels = levels_for(pivots, width)
        if level_history is not None:
            level_history.append(levels[:])
        u = 0.0
        d = 0.0
        for mid in levels:
            if closes[i-1] <= mid and closes[i] > mid:
                u = 1.0
            if closes[i-1] >= mid and closes[i] < mid:
                d = 1.0
        if up[-1][1] != u:
            up.append((i, u))
        if down[-1][1] != d:
            down.append((i, d))
    return levels, up, down

