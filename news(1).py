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

from scanner import pages, DATA, dt
from datetime import timedelta
import os, sys, subprocess, tempfile, zipfile
from pathlib import Path

MIN_STARS=3
MAX_ITEMS=10
TRANSLATE=True
# Stars are editorial priorities, not predicted returns.
RULES=[
(5,0,"回购限制或窗口变化",r"buy.?back (?:ban|window|restriction)|repurchase restriction|allowed to (?:buy back|repurchase)"),
(5,-1,"暂停或取消回购",r"(?:halt|suspend|cancel|pause)\w* .{0,35}(?:buy.?back|repurchase)"),
(4,1,"回购计划或授权",r"(?:authoriz|approv|announc|increas|expand)\w* .{0,65}(?:buy.?back|repurchase)"),
(4,0,"股份回购动态",r"buy.?backs?|share repurchase|repurchases? .{0,28}shares"),
(5,-1,"下调业绩指引",r"(?:cut|lower|slash|reduce|trim)\w* .{0,55}(?:outlook|guidance|forecast)|(?:guidance|outlook|forecast) (?:below|cut|lowered)"),
(5,1,"上调业绩指引",r"(?:rais|lift|boost|increas)\w* .{0,55}(?:guidance|outlook|forecast)|(?:guidance|outlook|forecast) (?:above|raised)"),
(4,1,"业绩超预期",r"(?:eps|sales|earnings|revenue|profit)\b.{0,48}\b(?:beats?|tops?|above estimates)|beats? .{0,20}(?:estimates|expectations)"),
(4,-1,"业绩不及预期",r"(?:eps|sales|earnings|revenue|profit)\b.{0,48}\b(?:miss\w*|below estimates)|misses .{0,20}(?:estimates|expectations)"),
(4,0,"财报或业绩指引",r"\b(?:earnings|eps|quarterly results|guidance|outlook|revenue)\b"),
(5,1,"获得订单或合同",r"(?:wins?|secures?|lands?|awarded|receives?) .{0,62}(?:contract|orders?|deal)\b"),
(5,-1,"出口或监管限制",r"export (?:ban|curb|restriction|control)|antitrust (?:lawsuit|fine)|regulatory ban"),
(4,-1,"股票增发或配售",r"(?:stock|share|equity|secondary|public) offering|offering of .{0,30}shares"),
(4,0,"并购或收购",r"\b(?:merger|acquisition|acquires?|takeover|buyout)\b"),
(4,0,"重大业务合作或合同",r"strategic partnership|supply agreement|multi.year deal|\bcontract worth"),
(3,1,"评级上调",r"\bupgrad(?:e|es|ed)\b.{0,55}\b(?:to|buy|overweight|outperform)\b"),
(3,-1,"评级下调",r"\bdowngrad(?:e|es|ed)\b"),
(3,1,"目标价上调",r"(?:raises?|lifts?|boosts?) .{0,40}(?:price target|\bpt\b)"),
(3,-1,"目标价下调",r"(?:cuts?|lowers?|trims?) .{0,40}(?:price target|\bpt\b)"),
(3,0,"芯片或硬件发布",r"(?:launch|unveil|introduc)\w* .{0,50}\b(?:gpu|cpu|chips?|processors?|accelerators?|data centers?)\b"),
(2,0,"普通产品或服务动态",r"\blaunch\w*|rolls? out|introduces?")]
def grade(h):
    hits=[(v,d,l) for v,d,l,p in RULES if re.search(p,h,re.I)]
    if not hits:return None
    stars=max(x[0] for x in hits)
    if stars<MIN_STARS:return None
    tags=[l for _,_,l in hits if l not in ("财报或业绩指引","股份回购动态","普通产品或服务动态")]
    dirs={d for _,d,_ in hits if d}
    uncertain=re.search(r"\?|\b(?:may|could|might|rumor\w*|denies|not|no|preview|ahead of|expected|reportedly|would|if)\b",h,re.I)
    direction="待核实" if uncertain else "多空混合" if len(dirs)>1 else "中性待判" if not dirs or any(l.startswith("回购限制") for l in tags) else "偏利好" if 1 in dirs else "偏利空"
    return stars,direction,"、".join(tags[:2]) if tags else hits[0][2]

def collect(names,t):
    seen=set(); result=[]
    for batch in pages(DATA+"/v1beta1/news","news",symbols=",".join(sorted(names)),start=(t-timedelta(hours=24)).isoformat(),end=t.isoformat(),limit=50,sort="desc"):
        for item in batch:
            h=" ".join((item.get("headline") or "").split())
            symbols=sorted(set(item.get("symbols") or [])&names)
            g=grade(h)
            if not symbols or not g or h.casefold() in seen:continue
            seen.add(h.casefold())
            stars,side,label=g
            if len(set(item["symbols"]))>1:side="多股关联·待核实"
            result.append((stars,dt(item["created_at"]),"/".join(symbols),side,label,h,item.get("url") or ""))
    return sorted(result,reverse=True)[:MAX_ITEMS]

# Only model files are downloaded. No headlines or secrets go to a translation API.
WORKER="""
import sys,json,zipfile,os
from pathlib import Path
from urllib.request import urlopen
import ctranslate2,sentencepiece
with urlopen('https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json',timeout=12) as f:
    pkg=next(x for x in json.load(f) if x.get('from_code')=='en' and x.get('to_code')=='zh' and x.get('type','translate')=='translate')
link=next(u for u in pkg['links'] if u.startswith('https://'))
with urlopen(link,timeout=35) as f,open('model.zip','wb') as out:
    while chunk:=f.read(1048576):
        out.write(chunk)
        if out.tell()>250000000: raise ValueError()
with zipfile.ZipFile('model.zip') as z:
    for a in z.infolist():
        if a.filename.endswith('sentencepiece.model') or '/model/' in a.filename or a.filename.startswith('model/'):
            z.extract(a)
root=next(Path('.').rglob('sentencepiece.model')).parent
sp=sentencepiece.SentencePieceProcessor(model_file=str(root/'sentencepiece.model'))
tr=ctranslate2.Translator(str(root/'model'),device='cpu',intra_threads=2)
src=[sp.encode(x,out_type=str) for x in json.load(sys.stdin)]
out=tr.translate_batch(src,beam_size=3,max_decoding_length=180)
print(json.dumps([''.join(x.hypotheses[0]).replace(chr(9601),' ').strip() for x in out]))
"""
def translate(items):
    if not items or not TRANSLATE:return {}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LD_LIBRARY_PATH','SYSTEMROOT','TEMP','TMP')}
            env['HOME']=tmp
            opts=dict(cwd=tmp,env=env,text=True,capture_output=True,check=True)
            subprocess.run([sys.executable,'-I','-m','pip','install','--only-binary=:all:','--target','libs','ctranslate2==4.6.0','sentencepiece==0.2.1'],timeout=75,**opts)
            res=subprocess.run([sys.executable,'-I','-c',"import sys; sys.path.insert(0,'libs')\n"+WORKER],input=json.dumps(items),timeout=85,**opts)
            return {h:z for h,z in zip(items,json.loads(res.stdout)) if re.search('[一-鿿]',z)}
    except Exception as e:
        print("翻译模型不可用，使用中文事件标签和英文原题",type(e).__name__)
        return {}

def main():
    for k, name in (("key","ALPACA_API_KEY"),("secret","ALPACA_SECRET_KEY"),("discord","PREMARKET_DISCORD")):
        if not C[k].strip():raise SystemExit("缺少 "+name)
    t=now(); names=eligible(t.date())
    if not names:
        print("休市或无符合条件的标的");return
    rows=[f"{t:%m-%d %H:%M} 美东 | 135期权链通过 {len(names)}/{len(POOL)}"," ".join(sorted(names))]
    if POOL-names:rows.append("本次未通过，待核对 "+" ".join(sorted(POOL-names)))
    rows.extend(f'📅 {e["date"]} {e["symbol"]} {e["event"]}' for e in events(t.date()) if e["symbol"] in names)
    items=collect(names,t)
    if not items:rows.append("过去24小时暂无符合筛选条件的重要新闻")
    else:rows.append("过去24小时｜星级表示关注优先级，方向按标题初判")
    zh=translate([x[5] for x in items])
    print("入选新闻",len(items),"翻译成功",len(zh))
    for stars,stamp,s,side,label,h,url in items:
        text=f"\n{'★'*stars} {s}｜{side}｜{stamp:%m-%d %H:%M} ET\n{label} · "+(zh.get(h) or "原题 "+h)[:320]
        if re.fullmatch(r'https://[^\s<>]{1,400}',url):text+="\n<"+url+">"
        if len("\n".join(rows))+len(text)>1550:
            send(rows);rows=[]
        rows.append(text)
    send(rows)

if __name__=="__main__":main()
