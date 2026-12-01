"""Fetch official daily index snapshots; missing data stays missing."""
import json, urllib.request, datetime as dt, pathlib, math, os, urllib.parse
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
def twse_backup():
    url='https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?response=json'
    data=get(url)
    if data.get('stat')!='OK': raise ValueError('TWSE status')
    fields=data['fields']
    i=fields.index('發行量加權股價指數')
    j=fields.index('漲跌點數')
    return max((row(x[i],x[j],x[0],url) for x in data['data']),key=lambda x:x['date'])
def licensed_backup(key):
    # Only enable a provider explicitly authorized for public redistribution.
    if os.getenv('INDEX_BACKUP_REDISTRIBUTION_ALLOWED')!='true':
        raise ValueError('backup not authorized')
    url=os.environ['INDEX_BACKUP_URL']
    if urllib.parse.urlparse(url).scheme!='https': raise ValueError('HTTPS required')
    req=urllib.request.Request(url,headers={'Authorization':'Bearer '+os.environ['INDEX_BACKUP_TOKEN']})
    with urllib.request.urlopen(req,timeout=30) as f: x=json.load(f)['indices'][key]
    if x.get('kind')!='daily' or x.get('instrument')!=key: raise ValueError('instrument or session mismatch')
    if key=='tx' and not str(x.get('contract','')).isdigit(): raise ValueError('missing contract')
    source=x['source_url']
    if urllib.parse.urlparse(source).scheme!='https': raise ValueError('invalid source')
    v=row(x['value'],x['change'],x['date'],source)
    if key=='tx': v['contract']=x['contract']
    return v
def finmind_backup(key):
    if os.getenv('FINMIND_INDEX_ALLOWED')!='true': raise ValueError('FinMind permission not configured')
    if key!='taiex': raise ValueError('unsupported instrument')
    params={'dataset':'TaiwanStockPrice','data_id':'TAIEX','start_date':(dt.date.today()-dt.timedelta(days=14)).isoformat()}
    url='https://api.finmindtrade.com/api/v4/data?'+urllib.parse.urlencode(params)
    token=os.getenv('FINMIND_TOKEN')
    req=urllib.request.Request(url,headers={'Authorization':'Bearer '+token} if token else {})
    with urllib.request.urlopen(req,timeout=30) as f: data=json.load(f)
    rows=sorted(data['data'],key=lambda x:x['date'])
    a,b=rows[-2:]
    return row(b['close'],num(b['close'])-num(a['close']),b['date'],url)
def yahoo_backup(key):
    if os.getenv('YAHOO_INDEX_ALLOWED')!='true': raise ValueError('Yahoo permission not configured')
    if key!='taiex': raise ValueError('unsupported instrument')
    url='https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?range=5d&interval=1d'
    x=get(url)['chart']['result'][0]
    if x['meta']['symbol']!='^TWII': raise ValueError('wrong symbol')
    pairs=[(t,c) for t,c in zip(x['timestamp'],x['indicators']['quote'][0]['close']) if c is not None]
    a,b=pairs[-2:]
    day=dt.datetime.fromtimestamp(b[0],dt.timezone(dt.timedelta(hours=8))).date()
    if day>=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date(): raise ValueError('daily bar not confirmed closed')
    return row(b[1],num(b[1])-num(a[1]),day,url)
def choose(key, providers, previous):
    errors=[]
    for name,fn in providers:
        try:
            v=fn()
            if v['date']<previous.get('date',''): raise ValueError('older snapshot')
            if v['date']>dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat(): raise ValueError('future date')
            return {**v,'provider':name,'stale':False},errors
        except Exception as e:
            errors.append({'provider':name,'error':type(e).__name__})
    return ({**previous,'stale':True} if previous else None),errors
def main():
    try: old=json.loads(OUT.read_text()).get('indices',{})
    except (OSError,ValueError): old={}
    result={}
    diagnostics={}
    for key,fn in [('taiex',twse),('otc',tpex),('tx',taifex)]:
        providers=[('official',fn)]
        if key=='taiex': providers.append(('TWSE alternate',twse_backup))
        if key=='taiex': providers.extend([('FinMind',lambda: finmind_backup(key)),('Yahoo Finance',lambda: yahoo_backup(key))])
        providers.append(('licensed backup',lambda key=key: licensed_backup(key)))
        v,errors=choose(key,providers,old.get(key,{}))
        diagnostics[key]=errors
        if v: result[key]=v
        print(key,errors)
    OUT.parent.mkdir(exist_ok=True)
    tmp=OUT.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(indices=result,diagnostics=diagnostics,checked_at=dt.datetime.now(dt.timezone.utc).isoformat()),ensure_ascii=False))
    tmp.replace(OUT)
if __name__=='__main__': main()
