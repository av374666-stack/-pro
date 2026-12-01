"""Import public FinMind historical datasets; never substitute missing dividends."""
import re, json, datetime as dt, pathlib, urllib.request, urllib.parse, time, os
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
def build(prices,dividends):
    events={}
    for r in dividends:
        date=r.get('CashExDividendTradingDate')
        cash=sum(float(r.get(k) or 0) for k in ('CashEarningsDistribution','CashStatutorySurplus'))
        if date and cash>0:
            events[date]=events.get(date,0)+cash
    rows=[]
    for r in sorted(prices,key=lambda x:x['date']):
        date=dt.date.fromisoformat(r['date'])
        close=float(r['close'])
        cash=sum(v for k,v in events.items() if date-dt.timedelta(days=365)<dt.date.fromisoformat(k)<=date)
        if close>0: rows.append(dict(date=str(date),close=close,trailing_cash=cash))
    return rows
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
            rows=build(prices,dividends)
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
            temp.write_text(json.dumps(dict(source='FinMind TaiwanStockPrice / TaiwanStockDividend',source_url=API,fetched_at=dt.datetime.now(dt.timezone.utc).isoformat(),rows=rows),ensure_ascii=False,separators=(',',':')))
            temp.replace(target)
            successes+=1
        except Exception as e:
            print(code,type(e).__name__)
        time.sleep(1)
    if not successes: raise SystemExit('No successful imports')
if __name__=='__main__': main()
