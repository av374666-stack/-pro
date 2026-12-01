"""Fetch official daily index snapshots; missing data stays missing."""
import json, urllib.request, datetime as dt, pathlib, math
ROOT=pathlib.Path(__file__).resolve().parents[1]
OUT=ROOT/'data'/'indices.json'
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'ZhifuPro/2.0'}),timeout=30) as f:
        return json.load(f)
def num(v):
    x=float(str(v).replace(',','').replace('+','').strip())
    if not math.isfinite(x): raise ValueError('nonfinite')
    return x
def date(v):
    s=str(v).replace('/','').replace('-','')
    if len(s)==7: s=str(int(s[:3])+1911)+s[3:]
    return dt.datetime.strptime(s,'%Y%m%d').date().isoformat()
def row(value,change,day,url):
    v,c=num(value),num(change)
    if v<=0 or v-c<=0: raise ValueError('invalid index')
    return dict(value=v,change=c,percent=c/(v-c)*100,date=date(day),source_url=url,kind='daily')
def twse():
    url='https://openapi.twse.com.tw/v1/exchangeReport/FMTQIK'
    data=get(url)
    return max((row(x['TAIEX'],x['Change'],x['Date'],url) for x in data),key=lambda x:x['date'])
def tpex():
    url='https://www.tpex.org.tw/openapi/v1/tpex_index'
    data=get(url)
    return max((row(x['Index'],x['Change'],x['Date'],url) for x in data),key=lambda x:x['date'])
def taifex():
    url='https://openapi.taifex.com.tw/v1/DailyMarketReportFut'
    data=get(url)
    candidates=[x for x in data if x.get('Contract')=='TX' and str(x.get('ContractMonth(Week)','')).isdigit() and len(str(x.get('ContractMonth(Week)')))==6 and x.get('TradingSession') in ('一般','Regular','一般交易時段')]
    day=max(date(x['Date']) for x in candidates)
    x=min((x for x in candidates if date(x['Date'])==day),key=lambda x:x['ContractMonth(Week)'])
    result=row(x['Close'],x['Change'],x['Date'],url)
    result['contract']=x['ContractMonth(Week)']
    return result
def main():
    try: old=json.loads(OUT.read_text()).get('indices',{})
    except (OSError,ValueError): old={}
    result={}
    for key,fn in [('taiex',twse),('otc',tpex),('tx',taifex)]:
        try:
            v=fn()
            if v['date']<old.get(key,{}).get('date',''): raise ValueError('older snapshot')
            result[key]=v
        except Exception as e:
            print(key,type(e).__name__)
            if key in old: result[key]={**old[key],'stale':True}
    OUT.parent.mkdir(exist_ok=True)
    tmp=OUT.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(indices=result,checked_at=dt.datetime.now(dt.timezone.utc).isoformat()),ensure_ascii=False))
    tmp.replace(OUT)
if __name__=='__main__': main()
