"""Isolated Android-sized browser flow. All market data are synthetic fixtures."""
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
ORIGIN="http://127.0.0.1:8765"
TW="https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
PRIOR="https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX"
OTC="https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
today=datetime.now(ZoneInfo("Asia/Taipei")).date()
day=today.isoformat()
previous=(today-timedelta(days=1)).isoformat()

def scenario(browser, case):
    context=browser.new_context(viewport={"width":393,"height":873},is_mobile=True,has_touch=True,
                                device_scale_factor=2.75,timezone_id="Asia/Taipei",service_workers="block")
    context.add_init_script("""localStorage.setItem('zhifuHoldings','[]');
        localStorage.setItem('zhifuClosed','[]');
        localStorage.setItem('zhifuSyncedTradesV1','[]');""")
    listed=[dict(code=str(1001+i),name="測試股票"+str(i),market="TWSE",close="100",previous_close="99",
                 date=day,previous_date=previous,source=TW,previous_source=PRIOR) for i in range(35)]
    otc=[dict(x,market="TPEx",source=OTC,previous_source=OTC) for x in listed]
    financials=[dict(code=x["code"],market="TWSE",source_url=TW,as_of=previous,publication_date=previous,
                     publication_date_verified=True,ttm_eps=10,roe_pct=25,debt_pct=30,
                     operating_cash_flow=1000000,revenue_growth_pct=20,profit_growth_pct=20,
                     cash_dividend=5,industry_pe=15) for x in listed[:8]]
    quote={"rows":listed+otc,"status":{"TWSE":{"ok":True,"source":TW},"TPEx":{"ok":False,"cached":True}}}
    if case=="cached-listed":
        quote["status"]["TWSE"]={"ok":False,"cached":True}
    elif case=="wrong-venue":
        for x in listed: x["source"]=OTC
    elif case=="wrong-financial-venue":
        for f in financials: f["source_url"]=OTC
    elif case=="insufficient":
        financials=financials[:2]
    data={"quotes.json":quote,"fundamentals.json":{"normalized":financials},"paper-shadow.json":{"observations":[]}}
    def route(r):
        u=urlsplit(r.request.url)
        if f"{u.scheme}://{u.netloc}"!=ORIGIN:
            return r.abort()
        path=u.path.lstrip("/") or "index.html"
        if path in ("index.html","scripts/shadow-model-core.js","scripts/listed-navigation-core.js"):
            return r.fulfill(status=200,content_type="text/html" if path.endswith(".html") else "application/javascript",body=(ROOT/path).read_text(encoding="utf-8"))
        if path.startswith("data/"):
            name=path.split("/",1)[1]
            return r.fulfill(status=200,content_type="application/json",body=json.dumps(data.get(name,{}),ensure_ascii=False))
        return r.fulfill(status=404,body="fixture intentionally unavailable")
    context.route("**/*",route)
    page=context.new_page()
    page.goto(ORIGIN+"/",wait_until="domcontentloaded")
    page.get_by_text("一鍵智慧投資",exact=True).first.click(timeout=15000)
    expect(page.get_by_role("heading",name="上市股票精選（最多5檔）")).to_be_visible(timeout=15000)
    money=page.get_by_placeholder("請輸入可用現金")
    money.fill("100000")
    money.press("Tab")
    expected=5 if case=="healthy-listed" else 2 if case=="insufficient" else 0
    status=page.locator(".daily-hero h3").first
    if expected:
        expect(status).to_have_text(f"規則精選 {expected} 檔",timeout=15000)
        expect(page.locator(".daily-result-table tbody tr")).to_have_count(expected)
        expect(page.locator(".daily-budget-summary")).to_be_visible()
        assert page.locator(".daily-result-table").evaluate("(e)=>e.closest('div').scrollWidth>e.closest('div').clientWidth")
    else:
        expect(status).to_have_text("暫時觀望",timeout=15000)
        expect(page.get_by_text("目前無符合條件標的，暫不建議投入。",exact=True)).to_be_visible()
        expect(page.locator(".daily-result-table tbody tr")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2"), "mobile body overflows viewport"
    assert page.evaluate("['zhifuHoldings','zhifuClosed','zhifuSyncedTradesV1'].every(k=>localStorage.getItem(k)==='[]')"), "personal holdings fixture modified"
    print(f"393x873 mobile navigation {case}: {expected} synthetic selections, no holdings writes")
    context.close()

if __name__=="__main__":
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        for case in ("healthy-listed","cached-listed","wrong-venue","wrong-financial-venue","insufficient"):
            scenario(browser,case)
        browser.close()
