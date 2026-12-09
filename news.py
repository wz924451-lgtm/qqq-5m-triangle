from scanner import C, now, eligible, events, headlines, POOL
import json, re, time
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlsplit, parse_qsl, urlencode

def send(rows):
    hook = C["discord"].strip()
    if not re.fullmatch(r"https://discord\.com/api/(?:v\d+/)?webhooks/\d+/[\w.-]+/?(?:\?[^\s#]*)?", hook):
        raise SystemExit("PREMARKET_DISCORD 格式错误，请重新复制文字频道的完整 Webhook URL")
    url = urlsplit(hook)
    params = dict(parse_qsl(url.query))
    params["wait"] = "true"
    target = url._replace(query=urlencode(params)).geturl()
    message = "\n".join(rows)
    for i in range(0, len(message), 1700):
        data = json.dumps({"content": message[i:i+1700], "allowed_mentions":{"parse":[]}}).encode()
        req = Request(target, data=data, headers={"Content-Type":"application/json",
            "User-Agent":"DiscordBot (https://github.com/wz924451-lgtm/qqq-5m-triangle, 2.1)"})
        for attempt in range(3):
            try:
                with urlopen(req, timeout=15) as response:
                    if response.status != 200 or not json.load(response).get("id"):
                        raise SystemExit("Discord 未返回消息确认，请先查看频道")
                print("Discord 已确认收到第", i//1700+1, "段消息")
                break
            except HTTPError as exc:
                try:
                    body = json.loads(exc.read(8192))
                    if not isinstance(body,dict): body={}
                except Exception:
                    body={}
                code = body.get("code")
                code = code if type(code) is int else "未知"
                if exc.code == 429 and attempt < 2:
                    try: delay=float(body.get("retry_after",exc.headers.get("Retry-After",5)))
                    except (ValueError,TypeError,AttributeError): delay=5
                    if 0<=delay<=90:
                        print("Discord 限流，等待后重试")
                        time.sleep(delay+0.5)
                        continue
                hint={400:"检查消息格式或频道是否需要指定帖子",401:"检查 Webhook 令牌",
                      403:"请求被拒，检查频道权限或网络拦截",404:"核对 Webhook 是否存在或已被删除",
                      429:"发送受限，请稍后再试"}.get(exc.code,"请检查 Discord 服务状态")
                raise SystemExit(f"Discord HTTP {exc.code}，错误码 {code}，{hint}") from None
            except Exception as exc:
                raise SystemExit("Discord 未确认，先查看频道。错误类型 "+type(exc).__name__) from None

def main():
    for k, name in (("key","ALPACA_API_KEY"),("secret","ALPACA_SECRET_KEY"),("discord","PREMARKET_DISCORD")):
        if not C[k].strip():raise SystemExit("缺少 "+name)
    t=now()
    names=eligible(t.date())
    if not names:
        print("休市或无符合条件的标的")
        return
    stories=headlines(names,t)
    rows=[f"{t:%m-%d %H:%M} ET | 135期权链通过 {len(names)}/{len(POOL)}"," ".join(sorted(names))]
    if POOL-names:rows.append("本次未通过，待核对 "+" ".join(sorted(POOL-names)))
    rows += [f'日历 {e["date"]} {e["symbol"]} {e["event"]}' for e in events(t.date()) if e["symbol"] in names]
    rows += [s+" | "+stories[s] for s in sorted(stories)] or ["24小时无匹配标题"]
    print("匹配新闻标的数",len(stories))
    send(rows)

if __name__=="__main__":
    main()
