#!/usr/bin/env python3
"""DSMG XML/RSS official-data adapter; Python standard library only."""
import datetime as dt
import html
import json
from pathlib import Path
import re
import urllib.request
import xml.etree.ElementTree as ET

HERE=Path(__file__).resolve().parent
TARGET=HERE/"data"/"latest.json"
SOURCES={
"seven_day":["https://xml.dsmg.gov.mo/c_7daysforecast.xml","https://xml.smg.gov.mo/c_7daysforecast.xml","https://rss.smg.gov.mo/c_WForecast7days_rss.xml"],
"seven_day_bulletin":["https://rss.smg.gov.mo/c_WForecast7days_rss.xml"],
"forecast":["https://rss.smg.gov.mo/c_WForecast_rss.xml","https://xml.smg.gov.mo/c_forecast.xml"],
"warnings":["https://rss.smg.gov.mo/c_WSignal_rss.xml"],
"temperature_alert":["https://rss.smg.gov.mo/c_temperatureAlert_rss.xml"],
"temperature_drop":["https://rss.smg.gov.mo/c_tempDropAlert_rss.xml"]}
def tag(e):return e.tag.rsplit("}",1)[-1].lower()
def clean(s):return re.sub(r"\s+"," ",html.unescape(re.sub(r"<[^>]+>"," ",s or ""))).strip()
def txt(node,*names):
    names={x.lower() for x in names}
    for e in node.iter():
        if tag(e) in names and e.text and e.text.strip():return clean(e.text)
    return ""
def value(x,kind="temp"):
    match=re.search(r"[-+]?\d+(?:\.\d+)?",str(x or ""))
    if not match:return None
    n=float(match.group())
    if kind=="temp" and not -20<=n<=55:return None
    if kind=="rh" and not 0<=n<=100:return None
    return int(n) if n.is_integer() else n
def date(x):
    if not x:return None
    m=re.search(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})",x)
    if m: y,mo,d=map(int,m.groups())
    else:
        m=re.search(r"(\d{1,2})[-/](\d{1,2})[-/](20\d{2})",x)
        if not m:return None
        d,mo,y=map(int,m.groups())
    try:return dt.date(y,mo,d).isoformat()
    except ValueError:return None
def rss(root):
    items=[]
    for el in root.iter():
        if tag(el)!="item":continue
        item={}
        for child in el:
            k=tag(child)
            if k in ("title","description","pubdate","link"):
                s=clean(" ".join(child.itertext()))
                if s:item[k]=s[:10000]
        if item:items.append(item)
    return items
def daily(root):
    records=[]
    for e in root.iter():
        if tag(e) not in ("weatherforecast","forecastday","forecast","day","dailyforecast"):continue
        day=date(txt(e,"validfor","date","forecastdate","validdate"))
        if not day:continue
        lo=value(txt(e,"mintemperature","mintemp","temperaturemin","lowtemperature","minhumidity-no-match"))
        hi=value(txt(e,"maxtemperature","maxtemp","temperaturemax","hightemperature"))
        if lo is None and hi is None and tag(e)=="weatherforecast":
            ts=[x for x in e if tag(x)=="temperature"]
            if len(ts)>=2:
                a,b=value(txt(ts[0],"value")),value(txt(ts[1],"value"))
                if a is not None and b is not None and a>=b:hi,lo=a,b
        rhlo=value(txt(e,"minhumidity","humiditymin","minrh"),"rh")
        rhhi=value(txt(e,"maxhumidity","humiditymax","maxrh"),"rh")
        if all(v is None for v in (lo,hi,rhlo,rhhi)):continue
        if lo is not None and hi is not None and lo>hi:continue
        if day not in [x["date"] for x in records]:
            records.append({"date":day,"low":lo,"high":hi,"humidityLow":rhlo,"humidityHigh":rhhi,"description":txt(e,"description","weatherdescription","forecastdescription","weatherdesc"),"wind":txt(e,"wind","winddirection","windforce"),"weatherCode":txt(e,"weatherstatus","weathercode")})
    return sorted(records,key=lambda x:x["date"])[:7]
def daily_rss(items):
    records=[]
    for item in items:
        for part in re.split("預測於",item.get("description",""))[1:]:
            d=date(part)
            if not d:continue
            tm=re.search(r"溫度[：:]\s*(-?\d+(?:\.\d+)?)\s*(?:℃|度|°C)?\s*(?:至|－|–|-|~)\s*(-?\d+(?:\.\d+)?)",part)
            rh=re.search(r"濕度[：:]\s*(\d+)\s*%?\s*(?:至|－|–|-|~)\s*(\d+)\s*%",part)
            if not tm:continue
            lo,hi=value(tm.group(1)),value(tm.group(2))
            if lo is None or hi is None:continue
            lo,hi=sorted((lo,hi))
            rlo,rhi=(sorted((int(rh.group(1)),int(rh.group(2)))) if rh else (None,None))
            if rlo is not None and (rlo<0 or rhi>100):rlo=rhi=None
            if d not in [x["date"] for x in records]:
                records.append({"date":d,"low":lo,"high":hi,"humidityLow":rlo,"humidityHigh":rhi,"description":part.strip()[:1000],"wind":"","weatherCode":""})
    return sorted(records,key=lambda x:x["date"])[:7]
def fetch(url):
    req=urllib.request.Request(url,headers={"User-Agent":"DSMG-Weather-Outlook/0.1","Accept":"application/xml,text/xml,application/rss+xml"})
    with urllib.request.urlopen(req,timeout=18) as res:
        raw=res.read(2000001)
        if len(raw)>2000000:raise ValueError("XML too large")
        return ET.fromstring(raw),len(raw),res.url
def main():
    old=json.loads(TARGET.read_text("utf-8")) if TARGET.exists() else {}
    stamp=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    feeds=old.get("feeds",{})
    records=old.get("days",[])
    received=old.get("daysReceivedAt")
    diagnostics=[]
    for name,urls in SOURCES.items():
        errors=[]
        for url in urls:
            try:
                root,size,final=fetch(url)
                items=rss(root)
                parsed=(daily(root) or daily_rss(items)) if name=="seven_day" else []
                if not items and not parsed and not txt(root,"description","forecast","weather","warning"):raise ValueError("unrecognized XML schema")
                if name=="seven_day" and parsed:records,received=parsed,stamp
                if name in ("forecast","seven_day_bulletin") and items and records:
                    # Official RSS contains daily dated prose with humidity and wind.
                    # Merge only into an exactly matching official XML forecast date.
                    body=" ".join(x.get("description","") for x in items)
                    for segment in re.split(r"預測於\s*",body)[1:]:
                        day=date(segment)
                        if not day:continue
                        humidity=re.search(r"相對濕度介乎百分之\s*(\d+)\s*至\s*(\d+)",segment)
                        wind=re.search(r"(吹[^。]{2,90}風(?:及有陣風)?。)",segment)
                        for rec in records:
                            if rec["date"]!=day:continue
                            if humidity:
                                aa,bb=map(int,humidity.groups())
                                if 0<=aa<=bb<=100:
                                    rec["humidityLow"],rec["humidityHigh"]=aa,bb
                            if wind:rec["wind"]=wind.group(1)

                feeds[name]={"url":final,"receivedAt":stamp,"rss":items[:12],"text":txt(root,"description","forecast","weather","warning")[:10000]}
                diagnostics.append({"feed":name,"status":"ok" if parsed or name!="seven_day" else "text_only","records":len(parsed) if name=="seven_day" else len(items),"bytes":size,"url":final})
                break
            except Exception as e:errors.append(url+": "+str(e)[:150])
        else:diagnostics.append({"feed":name,"status":"failed","errors":errors,"cached":name in feeds})
    output={"version":"0.1.0","checkedAt":stamp,"daysReceivedAt":received,"days":records,"feeds":feeds,"diagnostics":diagnostics,"source":"Macao DSMG","prototype":True}
    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf-8")
    print("days",len(records),"feeds",[(d["feed"],d["status"]) for d in diagnostics])
if __name__=="__main__":main()
