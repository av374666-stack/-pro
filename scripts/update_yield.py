"""Import public FinMind historical datasets; never substitute missing dividends."""
import math, re, json, datetime as dt, pathlib, urllib.request, urllib.parse, time, os
ROOT=pathlib.Path(__file__).resolve().parents[1]
OUT=ROOT/'data'/'yield'
API='https://api.finmindtrade.com/api/v4/data'
def fetch(dataset,code,start,end):
    params=dict(dataset=dataset,data_id=code,start_date=str(start),end_date=str(end))
    if os.getenv('FINMIND_TOKEN'): params['token']=os.environ['FINMIND_TOKEN']
    with urllib.request.urlopen(API+'?'+urllib.parse.urlencode(params),timeout=60) as r:
        obj=json.load(r)
    if obj.get('status')!=200 or not isinstance(obj.get('data'),list):
        raise ValueError('provider error')
    return obj['data']
def dividend_events(dividends):
    events={}
    for r in dividends:
        date=r.get('CashExDividendTradingDate')
        cash=sum(float(r.get(k) or 0) for k in ('CashEarningsDistribution','CashStatutorySurplus'))
        if date and cash>0:
            events[date]=events.get(date,0)+cash
    return [{"date":k,"cash":v} for k,v in sorted(events.items())]

def build(prices,dividends,splits=()):
    events=dividend_events(dividends)
    def factor(a,b):
        return math.prod(e['ratio'] for e in splits if a<e['date']<=b)
    rows=[]
    for r in sorted(prices,key=lambda x:x['date']):
        date=dt.date.fromisoformat(r['date'])
        close=float(r['close'])
        cash=sum(e['cash']/factor(e['date'],str(date)) for e in events if date-dt.timedelta(days=365)<dt.date.fromisoformat(e['date'])<=date)
        if close>0: rows.append(dict(date=str(date),close=close,trailing_cash=cash))
    return rows
def verified_splits(code):
    path=ROOT/'data'/'verified-splits.json'
    if not path.exists(): return None
    entry=json.loads(path.read_text()).get(code)
    if not entry or not entry.get('coverage_start') or not entry.get('coverage_end'): return None
    events=entry.get('events',[])
    for e in events:
        dt.date.fromisoformat(e['date'])
        if not math.isfinite(e['ratio']) or e['ratio']<=0 or not e.get('source_url','').startswith(('https://www.twse.com.tw/','https://www.tpex.org.tw/','https://mops.twse.com.tw/')):
            raise ValueError('Unverified split evidence')
    if len({e['date'] for e in events})!=len(events): raise ValueError('Duplicate split date')
    return entry

def main():
    today=dt.date.today()
    start=today-dt.timedelta(days=3660)
    try:
        quotes=json.loads((ROOT/'data'/'quotes.json').read_text()).get('rows',[])
    except (OSError,ValueError):
        quotes=[]
    codes=sorted({str(x['code']) for x in quotes if re.fullmatch(r'(?:[1-9][0-9]{3}|00[0-9]{2,4})',str(x['code'])) and not re.search(r'權證|ETN|特別股',str(x.get('type',''))+' '+str(x.get('category','')))})
    OUT.mkdir(parents=True,exist_ok=True)
    # Rotate batches to respect public API limits; existing valid files survive failures.
    batch=int(os.getenv('YIELD_BATCH','30'))
    offset=(today.toordinal()*batch)%max(1,len(codes))
    priority=['2330','2317','0050','0056','00878','006201','00928','00877']
    selected=list(dict.fromkeys(priority+(codes+codes)[offset:offset+min(batch,len(codes))]))
    successes=0
    for code in selected:
        try:
            prices=fetch('TaiwanStockPrice',code,start,today)
            dividends=fetch('TaiwanStockDividend',code,start-dt.timedelta(days=366),today)
            entry=verified_splits(code)
            verified=bool(entry and entry['coverage_start']<=str(start-dt.timedelta(days=366)) and entry['coverage_end']>=str(today))
            splits=entry['events'] if verified else []
            rows=build(prices,dividends,splits)
            event_dir=OUT/'events'
            event_dir.mkdir(exist_ok=True)
            event_path=event_dir/(code+'.json')
            payload=dict(source=API,code=code,requested_start=str(start-dt.timedelta(days=366)),requested_end=str(today),raw_record_count=len(dividends),dividends=dividend_events(dividends),splits=splits,split_coverage_verified=verified)
            event_tmp=event_path.with_suffix('.tmp')
            event_tmp.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
            event_tmp.replace(event_path)
            if not rows or not any(r['trailing_cash']>0 for r in rows): raise ValueError('no verified positive cash dividends')
            dates=[r['date'] for r in rows]
            if len(set(dates))!=len(dates) or any(not start<=dt.date.fromisoformat(d)<=today for d in dates):
                raise ValueError('invalid history dates')
            print(code,'price rows',len(rows),'dividend records',len(dividends),'range',dates[0],dates[-1])
            target=OUT/(code+'.json')
            if target.exists():
                previous=json.loads(target.read_text()).get('rows',[])
                if previous and (dates[-1]<previous[-1]['date'] or dates[0]>previous[0]['date']):
                    raise ValueError('refusing to replace broader history')
            temp=target.with_suffix('.tmp')
            temp.write_text(json.dumps(dict(source='FinMind TaiwanStockPrice / TaiwanStockDividend',source_url=API,fetched_at=dt.datetime.now(dt.timezone.utc).isoformat(),rows=rows,split_coverage_verified=verified),ensure_ascii=False,separators=(',',':')))
            temp.replace(target)
            successes+=1
        except Exception as e:
            print(code,type(e).__name__)
        time.sleep(1)
    if not successes: raise SystemExit('No successful imports')
if __name__=='__main__': main()
