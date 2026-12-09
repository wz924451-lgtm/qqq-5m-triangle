from scanner import C,now,eligible,events,headlines,emit,POOL
if not all(C[k] for k in ("key","secret","discord")):raise SystemExit("Missing GitHub secrets")
t=now()
names=eligible(t.date())
if names:
    stories=headlines(names,t)
    rows=[f"{t:%m-%d %H:%M} ET | 135期权链通过 {len(names)}/11"," ".join(sorted(names))]
    if POOL-names:rows.append("TV请手动关闭 "+" ".join(sorted(POOL-names)))
    rows += [f'{e["date"]} {e["symbol"]} {e["event"]}' for e in events(t.date()) if e["symbol"] in names]
    rows += [s+" | "+stories[s] for s in sorted(stories)] or ["24小时无匹配标题"]
    emit(rows)
else:print("休市或无符合条件的标的")
