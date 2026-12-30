"""Isolated Android-sized browser flow. All market data are synthetic fixtures."""
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import hashlib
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
    fixture_holdings=[dict(s="1008",q=100,c=120,fee=20,div=0,sellfee=0),dict(s="1009",q=10,c=80,fee=10,div=0,sellfee=0)] if case.startswith("held-") else []
    context.add_init_script("localStorage.setItem('zhifuHoldings',"+json.dumps(json.dumps(fixture_holdings))+");"+
        "localStorage.setItem('zhifuClosed','[]');localStorage.setItem('zhifuSyncedTradesV1','[]');")
    listed=[dict(code=str(1001+i),name="測試股票"+str(i),market="TWSE",close="100",previous_close="99",
                 date=day,previous_date=previous,source=TW,previous_source=PRIOR) for i in range(700)]
    otc=[dict(x,market="TPEx",source=OTC,previous_source=OTC) for x in listed]
    financials=[dict(code=x["code"],market="TWSE",source_url=TW,as_of=previous,publication_date=previous,
                     publication_date_verified=True,ttm_eps=10,roe_pct=25,debt_pct=30,
                     operating_cash_flow=1000000,revenue_growth_pct=20,profit_growth_pct=20,
                     cash_dividend=5,industry_pe=15) for x in listed[:8]]
    quote={"rows":listed+otc,"status":{"TWSE":{"ok":True,"source":TW},"TPEx":{"ok":False,"cached":True}}}
    def isin_for(code):
        prefix="TW"+code.zfill(9)
        digits="".join(str(ord(c)-55) if c.isalpha() else c for c in prefix)+"0"
        total=sum((int(c)*(2 if i%2 else 1))//10+(int(c)*(2 if i%2 else 1))%10 for i,c in enumerate(reversed(digits)))
        return prefix+str((-total)%10)
    reference=dict(schema_version=1,source="https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2",
                   retrieved_at=day+"T01:00:00+08:00",source_sha256="a"*64,scope="current_listed_ordinary_identity_only",
                   historical_membership_verified=False,count=len(listed),
                   securities=[dict(code=x["code"],name=x["name"],market="TWSE",security_type="ordinary",
                                    cfi="ESVUFR",isin=isin_for(x["code"]),listed_on="2000-01-01") for x in listed])
    if case in ("cached-listed","held-stale"):
        quote["status"]["TWSE"]={"ok":False,"cached":True}
    elif case=="wrong-venue":
        for x in listed: x["source"]=OTC
    elif case=="wrong-financial-venue":
        for f in financials: f["source_url"]=OTC
    elif case=="insufficient":
        financials=financials[:2]
    elif case=="missing-reference":
        reference=None
    elif case=="stale-reference":
        reference["retrieved_at"]=(today-timedelta(days=5)).isoformat()+"T01:00:00+08:00"
    elif case=="duplicate-reference":
        reference["securities"][0]=reference["securities"][1]
    elif case=="partial-coverage":
        quote["rows"]=listed[:100]+otc
    if case=="insufficient":
        quote["rows"].append(dict(listed[0],code="9999",name="不在普通股主檔"))
        financials.append(dict(financials[0],code="9999"))
    projection=dict(schema_version=1,scope="current_twse_normalized_projection_only",source_sha256="a"*64,normalized_sha256="b"*64,
                    source_normalized_count=len(financials),listed_count=len(financials),excluded_count=0,normalized=financials)
    if case=="missing-financial-projection": projection=None
    elif case=="invalid-financial-projection": projection["listed_count"]+=1
    data={"quotes.json":quote,"fundamentals.json":{"normalized":financials},"listed-fundamentals.json":projection,
          "paper-shadow.json":{"observations":[]},"listed-ordinary-reference.json":reference}
    if case in ("research-valid","research-invalid"):
        def horizon(s,folds=0,oos=0):
            return dict(sessions=s,complete_segments=1 if folds else 0,date_folds=folds,oos_folds=oos,
                        oos_rows=900 if oos else 0,missing_oos_rows=5 if oos else 0,
                        mae=.032 if oos else None,zero_mae=.031 if oos else None,momentum_mae=.05 if oos else None,
                        status="insufficient_independent_folds",required_oos_folds=20,production_eligible=False)
        data["listed-forecast-research.json"]=dict(schema_version=1,scope="twse_raw_close_multisegment_research_only",release_sha="a"*40,
            as_of=day,latest_report=previous,verified_reports=60,verified_segments=2,latest_segment_sessions=20,longest_segment_sessions=40,
            historical_membership_verified=False,corporate_actions_verified=False,publication_time_verified=False,net_return_verified=False,
            production_eligible=case=="research-invalid",horizons=[horizon(5,6,3),horizon(20),horizon(126)])
    if case in ("autopilot-valid","autopilot-invalid"):
        data["listed-autopilot-status.json"]=dict(schema_version=1,scope="twse_prospective_close_proxy_only",release_sha="a"*40,
            as_of=day,market_date=previous,covered=710,universe=720,state="waiting_next_verified_close",captured_days=0,
            last_capture=None,policy=dict(selected="moderate",reason="warmup",paired_count=0,mean_proxy_pnl=dict(moderate=None,momentum=None)),
            paired_trials=0,last_result=None,virtual_cash=100000,max_trial_allocation=50000,last_selected_count=0,
            production_eligible=case=="autopilot-invalid",real_orders=False,execution_verified=False,corporate_actions_verified=False,
            portfolio_performance_verified=False)
    if case in ("intraday-empty","intraday-preopen-ready","intraday-preopen-activity","intraday-preopen-blocked","intraday-valid","intraday-invalid","intraday-wrong-release","intraday-adaptive-paused","intraday-adaptive-invalid","intraday-diverse-valid","intraday-diverse-activity","intraday-diverse-invalid","intraday-health-failed","intraday-health-invalid","intraday-staged-valid","intraday-staged-invalid"):
        observed=today-timedelta(days=1)
        while observed.weekday()>=5: observed-=timedelta(days=1)
        has=case not in ("intraday-empty","intraday-preopen-ready","intraday-preopen-activity","intraday-preopen-blocked")
        adaptive_case=case.startswith("intraday-adaptive-")
        diverse_case=case.startswith(("intraday-diverse-","intraday-health-"))
        staged_case=case.startswith("intraday-staged-")
        stage=dict(rule="prospective_five_frame_split_v1",completed=0,incomplete=0,last_trial=None,pending=None)
        if staged_case:
            times=[observed.isoformat()+"T"+t+":00+08:00" for t in ("09:00","09:15","09:30","09:45","10:00")]
            def leg(cap,b,e,debit,credit):
                return dict(code="1001",capital_cap=cap,buy_time=times[b],sell_time=times[e],buy_proxy=100,sell_proxy=101,shares=90 if cap==10000 else 45,buy_debit=debit,sell_credit=credit,net_pnl=credit-debit)
            stage.update(completed=1,last_trial=dict(signal_at=times[0],closed_at=times[4],observed_at=times,picks=["1001"],
                single_legs=[leg(10000,1,4,9100,9200)],split_legs=[leg(5000,1,3,4550,4600),leg(5000,2,4,4550,4610)],
                single_net_pnl=100,split_net_pnl=999 if case=="intraday-staged-invalid" else 110))
        warm=dict(selected="momentum",reason="warmup",paired_count=0,mean_proxy_pnl=dict(momentum=None,gentle=None))
        paused=dict(selected="observe",reason="both_nonpositive",paired_count=5,mean_proxy_pnl=dict(momentum=-300,gentle=-100))
        instant=datetime.now(ZoneInfo("Asia/Taipei")).isoformat()
        data["listed-intraday-status.json"]=dict(schema_version=1,scope="twse_intraday_trade_proxy_research_only",
            rule="previous_close_bounded_watch_v1",release_sha=("b" if case=="intraday-wrong-release" else "a")*40,generated_at=instant,
            source="https://mis.twse.com.tw/stock/api/getStockInfo.jsp",ledger_sha256="c"*64,
            observed_sessions=1 if has else 0,observed_frames=(16 if adaptive_case else 5 if staged_case else 3) if has else 0,last_day=observed.isoformat() if has else None,
            last_observed_at=observed.isoformat()+"T10:00:00+08:00" if has else None,last_frame_count=(16 if adaptive_case else 5 if staged_case else 3) if has else 0,
            watch_count=(20 if diverse_case else 10 if adaptive_case else 5) if has else 0,marks_count=((15 if case=="intraday-diverse-invalid" else 16) if diverse_case else 10 if adaptive_case else 5) if has else 0,
            watch_selection_rule=("prior_close_diverse_watch_v2" if diverse_case else "previous_close_bounded_watch_v1") if has else None,
            watch_min_marks=(16 if diverse_case else 10 if adaptive_case else 5) if has else 0,
            watch_market_covered=800 if diverse_case else None,watch_market_universe=1000 if diverse_case else None,watch_eligible_count=700 if diverse_case else None,plan_state=("observe_policy_paused" if adaptive_case else "observe_risk_or_no_candidate") if has else "waiting_first_observation",
            pick_codes=[],previous_picks=["1001","1002"] if has else None,completed_proxy_trials=1 if has else 0,
            last_proxy_pnl=-200 if has else None,staged=stage,adaptive_rule="matched_nonoverlap_pair_v1",completed_matched_pairs=5 if adaptive_case else 0,
            next_policy=(dict(paused,selected="gentle") if case=="intraday-adaptive-invalid" else paused) if adaptive_case else warm,
            last_decision_policy=paused if adaptive_case else warm if has else None,
            virtual_cash_per_trial=100000,slot_budget=10000,max_plan_allocation=50000,
            planned_budget_cap=0,unallocated_budget=100000,real_orders=case=="intraday-invalid",execution_verified=False,
            production_eligible=False,portfolio_performance_verified=False)
        if case=="intraday-diverse-activity":
            prior=observed-timedelta(days=1)
            while prior.weekday()>=5:prior-=timedelta(days=1)
            data["listed-intraday-status.json"]["watch_activity"]=dict(rule="prior_same_report_activity_only_v1",report_day=prior.isoformat(),matched_count=700,independent_close_check=False)
        if case.startswith("intraday-preopen-"):
            opening_day=observed
            baseline=opening_day-timedelta(days=1)
            while baseline.weekday()>=5:baseline-=timedelta(days=1)
            ready=case in ("intraday-preopen-ready","intraday-preopen-activity")
            d=data["listed-intraday-status.json"]
            d["opening_readiness"]=dict(rule="prospective_preopen_readiness_v1",checked_at=opening_day.isoformat()+"T08:40:00+08:00",
                status="ready_activity_only" if case=="intraday-preopen-activity" else "ready_liquidity" if ready else "blocked_baseline",baseline_day=baseline.isoformat() if ready else None,
                watch_count=20 if ready else 0,minimum=16 if ready else 0,market_covered=800 if ready else 0,market_universe=1000 if ready else 0,archive_repaired=case=="intraday-preopen-ready")
            d["next_capture_policy"]=dict(watch_count=20,watch_rule="prior_close_diverse_watch_v2",policy=dict(rule="prospective_opening_batch_v1",
                mode="full_first",reason="warmup",full_windows=0,split_windows=0,full_utility=0,split_utility=0)) if ready else None
        if case.startswith("intraday-health-"):
            data["listed-intraday-status.json"]["latest_capture_check"]=dict(rule="prospective_capture_health_v1",
                source="https://mis.twse.com.tw/stock/api/getStockInfo.jsp",checked_at=observed.isoformat()+"T10:30:00+08:00",
                watch_rule="prior_close_diverse_watch_v2",watch_count=20,minimum=16,outcome="no_fresh_window_marks",
                fresh_count=1 if case=="intraday-health-invalid" else 0,frame_at=None,attempt_count=2,transport_failures=1,stale_rows=18,missing_trade_rows=2)
            opening=dict(rule="prospective_opening_batch_v1",mode="full_first",reason="warmup",full_windows=0,split_windows=0,full_utility=0,split_utility=0)
            data["listed-intraday-status.json"]["latest_capture_check"].update(opening_policy=opening,opening_requested=20)
            data["listed-intraday-status.json"]["next_capture_policy"]=dict(watch_count=20,watch_rule="prior_close_diverse_watch_v2",
                policy=dict(opening,mode="split_first",full_windows=1))
    requested=[]
    pinned_requests=[]
    manifest={}
    def route(r):
        u=urlsplit(r.request.url)
        if f"{u.scheme}://{u.netloc}"!=ORIGIN:
            return r.abort()
        path=u.path.lstrip("/") or "index.html"
        if path in ("index.html","scripts/shadow-model-core.js","scripts/listed-navigation-core.js"):
            body=(ROOT/path).read_text(encoding="utf-8")
            if path=="index.html" and case.startswith(("intraday-","research-","autopilot-")):
                body=body.replace('<meta charset="utf-8">','<meta charset="utf-8"><meta name="release-sha" content="'+"a"*40+'"><meta name="intraday-reader-sha" content="'+"d"*64+'">',1)
            return r.fulfill(status=200,content_type="text/html" if path.endswith(".html") else "application/javascript",body=body)
        if path=="release-version.json":
            return r.fulfill(status=200,content_type="application/json",body=json.dumps(manifest))
        if path.startswith("data/"):
            name=path.split("/",1)[1]
            requested.append(name)
            payload=data.get(name,{})
            if name in ("listed-forecast-research.json","listed-autopilot-status.json") and case.startswith(("research-","autopilot-")):
                pinned_requests.append((name,u.query))
                # Simulate a CDN serving a previous data-only release for the
                # unversioned path. The version-keyed request must get the
                # current data and the existing validator must still run.
                if u.query!="release="+"a"*40:
                    payload=dict(payload,release_sha="b"*40)
            return r.fulfill(status=200,content_type="application/json",body=json.dumps(payload,ensure_ascii=False))
        return r.fulfill(status=404,body="fixture intentionally unavailable")
    context.route("**/*",route)
    page=context.new_page()
    if case=="intraday-valid":page.clock.install()
    page.goto(ORIGIN+"/",wait_until="domcontentloaded")
    page.get_by_text("一鍵智慧投資",exact=True).first.click(timeout=15000)
    if case.startswith("intraday-preopen-"):
        brief=page.locator(".daily-hero .daily-intraday-brief")
        expect(brief).to_contain_text("開盤前")
        expect(brief).to_contain_text("官方前日成交活躍排序・非獨立交叉驗證" if case=="intraday-preopen-activity" else "前日活躍名單已準備" if case=="intraday-preopen-ready" else "收盤基準未核驗・觀望")
        expect(brief).to_contain_text("等待實際盤中觀察")
        assert brief.evaluate("(node) => node.parentElement.firstElementChild===node")
    if case=="intraday-health-failed":
        brief=page.locator(".daily-hero .daily-intraday-brief")
        expect(brief).to_contain_text("0／20 檔")
        expect(brief).to_contain_text("觀望")
        # Verify the actual first screen immediately on opening, before any
        # automated scrolling, inputs, selections or opening detail panels.
        assert brief.evaluate("(node) => node.parentElement.firstElementChild===node"), "later layout moved capture check away from first position"
        geometry=page.evaluate("""() => {
            const r=document.querySelector('.daily-hero .daily-intraday-brief').getBoundingClientRect();
            const nav=document.querySelector('#nav')?.getBoundingClientRect();
            return {top:r.top,bottom:r.bottom,viewport:innerHeight,navTop:nav?.top??innerHeight,scrollY:scrollY};
        }""")
        print("Initial 393x873 capture-check geometry",geometry)
        assert 0<=geometry["top"]<geometry["bottom"]<=min(geometry["viewport"],geometry["navTop"]), "capture check not fully visible before interaction"
        print("PASS initial 393x873 capture check without scrolling")
    if case in ("missing-financial-projection","invalid-financial-projection"):
        expect(page.locator(".daily-hero h3").first).to_have_text("資料不足・觀望",timeout=15000)
        assert page.evaluate("['zhifuHoldings','zhifuClosed','zhifuSyncedTradesV1'].every(k=>localStorage.getItem(k)==='[]')")
        assert "listed-fundamentals.json" in requested
        print(f"393x873 mobile navigation {case}: fail closed, no holdings writes")
        context.close()
        return
    expect(page.get_by_role("heading",name="上市股票精選（最多5檔）")).to_be_visible(timeout=15000)
    money=page.get_by_placeholder("請輸入可用現金")
    money.fill("100000")
    money.press("Tab")
    expected=5 if case in ("healthy-listed","held-listed","research-valid","research-invalid","research-missing","autopilot-valid","autopilot-invalid","autopilot-missing","intraday-empty","intraday-preopen-ready","intraday-preopen-activity","intraday-preopen-blocked","intraday-valid","intraday-invalid","intraday-wrong-release","intraday-missing","intraday-adaptive-paused","intraday-adaptive-invalid","intraday-diverse-valid","intraday-diverse-activity","intraday-diverse-invalid","intraday-health-failed","intraday-health-invalid","intraday-staged-valid","intraday-staged-invalid") else 2 if case=="insufficient" else 0
    status=page.locator(".daily-hero h3").first
    if expected:
        expect(status).to_have_text(f"規則精選 {expected} 檔",timeout=15000)
        expect(page.locator(".daily-result-table tbody tr")).to_have_count(expected)
        assert "9999" not in page.locator(".daily-result-table").inner_text()
        expect(page.locator(".daily-budget-summary")).to_be_visible()
        picks = page.locator(".daily-result-table input[type=checkbox]")
        budget = page.locator(".daily-budget-summary")
        def amount(label):
            return float(budget.locator("div").filter(has=page.get_by_text(label,exact=True)).locator("strong").inner_text().replace(",","").replace("元","").strip())
        expect(picks).to_have_count(expected)
        assert picks.evaluate_all("(xs)=>xs.every(x=>!x.checked&&!x.disabled)")
        assert amount("建議投入")==0 and amount("剩餘現金")==100000
        picks.nth(0).check()
        expect(page.get_by_text(f"已勾選 1／{expected} 檔；僅計入勾選標的",exact=True)).to_be_visible()
        first=amount("建議投入")
        assert 0<first<=15000 and abs(first+amount("剩餘現金")-100000)<.02
        assert 0<amount("新增部位停損情境")<=1000
        plans=page.locator(".daily-batch-plan")
        expect(plans).to_be_visible()
        expect(plans.locator(".daily-batch-card")).to_have_count(1)
        rows=plans.locator(".daily-batch-row")
        assert rows.count() in (1,2)
        sums=rows.evaluate_all("(rs)=>rs.reduce((a,r)=>[a[0]+Number(r.dataset.reserve),a[1]+Number(r.dataset.loss)], [0,0])")
        assert abs(sums[0]-first)<.02 and abs(sums[1]-amount("新增部位停損情境"))<.02
        picks.nth(1).check()
        expect(plans.locator(".daily-batch-card")).to_have_count(2)
        assert first<amount("建議投入")<=30000
        picks.nth(0).uncheck()
        assert 0<amount("建議投入")<=15000
        picks.nth(1).uncheck()
        expect(plans).to_be_hidden()
        assert amount("建議投入")==0 and amount("剩餘現金")==100000
        picks.nth(0).check()
        money.fill("200000")
        expect(status).to_have_text("金額已變更")
        expect(picks).to_have_count(0)
        expect(budget).to_have_count(0)
        money.press("Tab")
        expect(status).to_have_text(f"規則精選 {expected} 檔",timeout=15000)
        expect(picks).to_have_count(expected)
        assert picks.evaluate_all("(xs)=>xs.every(x=>!x.checked&&!x.disabled)")
        assert amount("建議投入")==0 and amount("剩餘現金")==200000
        assert page.locator(".daily-result-table").evaluate("(e)=>e.closest('div').scrollWidth>e.closest('div').clientWidth")
    else:
        expect(status).to_have_text("暫時觀望",timeout=15000)
        expect(page.get_by_text("目前無符合條件標的，暫不建議投入。",exact=True)).to_be_visible()
        expect(page.locator(".daily-result-table tbody tr")).to_have_count(0)
    if case.startswith("held-"):
        expect(page.get_by_label("今日剩餘可投資現金（元）")).to_be_visible()
        analysis=page.get_by_role("button",name="✓ 分析完成",exact=True)
        expect(analysis).to_be_visible()
        assert analysis.bounding_box()["height"] >= 56
        page.locator(".daily-holding-fold summary").click()
        comparison=page.locator(".daily-holding-comparison")
        expect(comparison).to_be_visible()
        row=comparison.locator('[data-code="1008"]')
        expect(row).to_be_visible()
        if case=="held-listed":
            expect(row).to_contain_text("-2,020 元")
            expect(row).to_contain_text("精選範圍")
            expect(comparison.locator('[data-code="1009"]')).to_contain_text("資料或市場條件不足")
        else:
            expect(comparison).to_contain_text("上市行情未通過核驗")
            expect(row).to_contain_text("上市價差：資料不足")
            assert "觀察比值" not in row.inner_text()
        assert page.evaluate("JSON.parse(localStorage.getItem('zhifuHoldings'))")==fixture_holdings
    if case=="healthy-listed":
        model=page.evaluate("dailyScenario(100,10,15,100000,true)")
        assert len(model["batches"])==2 and model["batches"][1]["limit"]<model["batches"][0]["limit"]
        assert sum(b["shares"] for b in model["batches"])==model["shares"]
        assert abs(sum(b["buy"] for b in model["batches"])-model["buy"])<1e-7
        assert abs(sum(b["loss"] for b in model["batches"])-model["loss"])<1e-7
        assert 0<model["buy"]<=15000 and 0<model["loss"]<=1000
        for b in model["batches"]:
            assert b["buy"]>=b["shares"]*100*1.002+20-1e-7
        empty=page.evaluate("dailyScenario(100,10,15,0,true)")
        assert empty["batches"]==[] and empty["buy"]==0 and empty["loss"]==0
        paper=page.evaluate("""() => {
          const model=dailyScenario(100,10,15,100000,true);
          let p=dailyPaperCreate('2026-12-21',100000,[{code:'2330',label:'測試',short:true,model}],.002);
          const step=(day,close,eligible=true,hour='06')=>{
            const row={code:'2330',date:day,market:'TWSE',close};
            return dailyPaperAdvance(p,{TWSE:{ready:true,date:day,rows:[row],up:10,down:1}},eligible?[{x:row,v:{ttm_eps:10,industry_pe:15}}]:[],Date.parse(day+'T'+hour+':00:00Z'));
          };
          if(step('2026-12-21',99)!==p||step('2026-12-22',99,true,'05')!==p)throw Error('same-day/pre-close fill');
          p=step('2026-12-22',100);const a=dailyPaperReplay(p);
          if(step('2026-12-22',99)!==p)throw Error('duplicate day');
          p=step('2026-12-23',99,false);const b=dailyPaperReplay(p);
          p=step('2026-12-24',99);const c=dailyPaperReplay(p);
          p=step('2026-12-25',109);const d=dailyPaperReplay(p);
          let bad=false;try{dailyPaperReplay({...p,observations:[...p.observations,p.observations[0]]})}catch(e){bad=true}
          return {a,b,c,d,bad};
        }""")
        assert len(paper["a"]["events"])==1 and paper["a"]["reserved"]>0
        assert len(paper["b"]["events"])==1 and paper["b"]["positions"][0]["batches"][1]["state"]=="pending"
        assert len(paper["c"]["events"])==2 and paper["c"]["reserved"]==0
        assert len(paper["d"]["events"])==4 and paper["d"]["net"]>0 and not paper["d"]["active"]
        assert abs(paper["d"]["cash"]-100000-paper["d"]["realized"])<1e-6 and paper["bad"]
        # Separate daily cohorts: migrate schema 1, reject duplicate dates, and
        # independently replay an observation against each day's capital.
        assert page.evaluate("""() => {
          const make=(day,capital,code='2330')=>dailyPaperCreate(day,capital,[{
            code,label:'測試',short:true,model:dailyScenario(100,10,15,capital,true)}],.002);
          const old=make('2026-12-21',100000), second=make('2026-12-22',200000);
          const original=JSON.stringify(old);
          let book=dailyPaperBookAdd(dailyPaperBook(old),second);
          let duplicate=false,invalid=false;
          try{dailyPaperBookAdd(book,second)}catch(e){duplicate=true}
          try{dailyPaperBook({schema:2,plans:[second,old]})}catch(e){invalid=true}
          const row={code:'2330',date:'2026-12-23',market:'TWSE',close:100};
          const pulse={TWSE:{ready:true,date:row.date,rows:[row],up:10,down:1}};
          const candidates=[{x:row,v:{ttm_eps:10,industry_pe:15}}];
          const now=Date.parse(row.date+'T06:00:00Z');
          book=dailyPaperBookAdvance(book,pulse,candidates,now);
          const report=dailyPaperBookSummary(book);
          const again=dailyPaperBookAdvance(book,pulse,candidates,now);
          // Missing quotes for a different cohort must not prevent a valid cohort from advancing.
          const mixed=dailyPaperBookAdd(dailyPaperBook(old),make('2026-12-22',200000,'2317'));
          const advanced=dailyPaperBookAdvance(mixed,pulse,candidates,now);
          return duplicate&&invalid&&original===JSON.stringify(old)&&
            report.totals.capital===300000&&report.totals.buys===2&&report.totals.active===2&&
            Math.abs(report.totals.net-report.totals.realized-report.totals.unrealized)<1e-6&&
            report.watch.day===second.day&&again===book&&
            advanced.plans[0].observations.length===1&&advanced.plans[1].observations.length===0;
        }""")
        # Authorized-price transport is exercised with a fake socket, never a real credential.
        result=page.evaluate("""() => {
          const now=Date.parse('2026-12-21T02:00:00Z');
          const rows={symbol:'2330',type:'EQUITY',exchange:'TWSE',market:'TSE',price:100,size:1,time:(now-1000)*1000,serial:1};
          const msg={event:'data',channel:'trades',data:rows};
          const trade=dailyFugleTrade(msg,['2330'],now);
          if(!trade)return false;
          for(const bad of [
             {...rows,time:(now-61000)*1000},{...rows,time:(now+1000)*1000},
             {...rows,market:'OTC'},{...rows,isTrial:true},{...rows,isLimitDownHalt:true},
             {...rows,size:0},{...rows,symbol:'9999'},{...rows,price:'100'}]){
            if(dailyFugleTrade({...msg,data:bad},['2330'],now))return false;
          }
          if(dailyFugleTrade(msg,['2330'],now,trade))return false;
          if(dailyFugleTrade(msg,['2330'],Date.parse('2026-12-21T06:00:00Z')))return false;
          const model=dailyScenario(100,10,15,100000,true);
          const plan=dailyPaperCreate('2026-12-18',100000,[{code:'2330',label:'測試',short:true,model}],.002);
          const p=dailyPaperReplay(plan).positions[0];
          const next={...p,batches:p.batches.map((b,i)=>i===0?{...b,state:'open',buyDay:'2026-12-18'}:b)};
          return dailyIntradayCondition(plan,p,trade,true).key==='first'&&dailyIntradayCondition(plan,p,trade,false).key==='wait'&&
            dailyIntradayCondition(plan,next,{...trade,price:99},true).key==='second'&&
            dailyIntradayCondition(plan,next,{...trade,price:90},true).key==='stop'&&
            dailyIntradayCondition(plan,next,{...trade,price:110},true).key==='target';
        }""")
        assert result
        page.evaluate("""() => {
          window.__savedClock=Date.now;window.__testNow=Date.parse('2026-12-21T02:00:00Z');Date.now=()=>window.__testNow;
          window.__savedSocket=window.WebSocket;
          window.WebSocket=class {constructor(url){this.url=url;this.sent=[];window.__fakeFeed=this;queueMicrotask(()=>this.onopen?.())}
            send(s){this.sent.push(JSON.parse(s))} close(){this.closed=true;this.onclose?.()}
            emit(msg){this.onmessage?.({data:JSON.stringify(msg)})}};
        }""")
        page.get_by_text("盤中行情與買點提醒",exact=True).click()
        page.get_by_label("富果行情 API 金鑰（僅本次頁面）").fill("synthetic_only_do_not_persist")
        page.get_by_role("button",name="連接盤中行情",exact=True).click()
        assert page.evaluate("window.__fakeFeed.url==='wss://api.fugle.tw/marketdata/v1.0/stock/streaming'")
        assert page.evaluate("window.__fakeFeed.sent[0].event==='auth'")
        assert page.get_by_label("富果行情 API 金鑰（僅本次頁面）").input_value()==""
        page.evaluate("window.__fakeFeed.emit({event:'authenticated'})")
        assert page.evaluate("window.__fakeFeed.sent[1].data.symbol==='2330'")
        event="({event:'data',channel:'trades',data:{symbol:'2330',type:'EQUITY',exchange:'TWSE',market:'TSE',price:100,size:1,time:(window.__testNow-1000)*1000,serial:1}})"
        page.evaluate("window.__fakeFeed.emit("+event+")")
        expect(page.locator(".daily-live-row")).to_contain_text("100 元")
        expect(page.locator(".daily-live-status")).to_contain_text("新鮮成交行情")
        page.evaluate("window.__fakeFeed.emit({..."+event+",data:{..."+event+".data,isTrial:true}})")
        expect(page.locator(".daily-live-row")).to_contain_text("等待有效新鮮成交")
        assert page.evaluate("!JSON.stringify(localStorage).includes('synthetic_only_do_not_persist')&&!JSON.stringify(sessionStorage).includes('synthetic_only_do_not_persist')")
        page.get_by_role("button",name="停止行情連線",exact=True).click()
        assert page.evaluate("window.__fakeFeed.closed===true")
        page.evaluate("() => {Date.now=window.__savedClock;window.WebSocket=window.__savedSocket;}")
        picks.nth(0).check()
        page.get_by_role("button",name="開始虛擬實戰",exact=True).click()
        expect(page.get_by_role("button",name="已建立虛擬實戰",exact=True)).to_be_disabled()
        assert page.evaluate("JSON.parse(localStorage.getItem('daily-paper-closing-v1')).plans[0].capital")==200000
        assert page.evaluate("dailyPaperBookSummary(JSON.parse(localStorage.getItem('daily-paper-closing-v1'))).totals.buys")==0
        # Simulate an existing schema-1 plan from a preceding date, then reload
        # and append today's distinct amount through the actual mobile controls.
        legacy=page.evaluate("""(day) => {
          const plan=dailyPaperCreate(day,100000,[{code:'2330',label:'舊計畫',short:true,
            model:dailyScenario(100,10,15,100000,true)}],.002);
          localStorage.setItem('daily-paper-closing-v1',JSON.stringify(plan));return plan;
        }""",previous)
        page.reload(wait_until="domcontentloaded")
        if page.get_by_text("分批虛擬實戰",exact=True).count()==0:
            page.get_by_text("一鍵智慧投資",exact=True).first.click(timeout=15000)
        expect(page.get_by_text("分批虛擬實戰",exact=True)).to_be_visible()
        money.fill("200000")
        money.press("Tab")
        expect(picks).to_have_count(expected)
        picks.nth(0).check()
        page.get_by_role("button",name="開始虛擬實戰",exact=True).click()
        saved=page.evaluate("JSON.parse(localStorage.getItem('daily-paper-closing-v1'))")
        assert saved["schema"]==2 and saved["plans"][0]==legacy
        assert saved["plans"][1]["capital"]==200000 and saved["plans"][1]["day"]==day
        expect(page.get_by_text("累計獨立起始資金：300,000 元",exact=True)).to_be_visible()
        page.reload(wait_until="domcontentloaded")
        if page.get_by_text("分批虛擬實戰",exact=True).count()==0:
            page.get_by_text("一鍵智慧投資",exact=True).first.click(timeout=15000)
        expect(page.get_by_text("分批虛擬實戰",exact=True)).to_be_visible()
        money.fill("200000")
        money.press("Tab")
        expect(picks).to_have_count(expected)
        picks.nth(0).check()
        expect(page.get_by_role("button",name="今日已建立虛擬實戰",exact=True)).to_be_disabled()
        assert page.evaluate("JSON.parse(localStorage.getItem('daily-paper-closing-v1'))")==saved

    if case.startswith("research-"):
        page.locator(".daily-shadow-fold summary").click()
        panel=page.locator(".daily-research-panel")
        expect(panel).to_be_visible()
        assert "listed-forecast-research.json" in requested
        assert ("listed-forecast-research.json","release="+"a"*40) in pinned_requests
        if case=="research-valid":
            expect(panel).to_have_attribute("data-status","verified-research-only")
            expect(panel.locator(".daily-research-horizon")).to_have_count(3)
            expect(panel.locator('[data-sessions="5"]')).to_contain_text("3.20%")
            expect(panel.locator('[data-sessions="126"]')).to_contain_text("尚無可驗證的樣本外誤差")
        else:
            expect(panel).to_have_attribute("data-status","unavailable")
            expect(panel.locator(".daily-research-horizon")).to_have_count(0)
    if case.startswith("autopilot-"):
        page.locator(".daily-shadow-fold summary").click()
        panel=page.locator(".daily-autopilot-panel")
        assert "listed-autopilot-status.json" in requested
        assert ("listed-autopilot-status.json","release="+"a"*40) in pinned_requests
        if case=="autopilot-valid":
            expect(panel).to_have_attribute("data-status","verified-autopilot-only")
            expect(panel).to_contain_text("等待下一個核驗收盤")
            expect(panel).to_contain_text("不自動下單")
        else:
            expect(panel).to_have_attribute("data-status","unavailable")
    if case.startswith("intraday-"):
        brief=page.locator(".daily-hero .daily-intraday-brief")
        expect(brief).to_be_visible()
        if case=="intraday-health-failed":
            expect(brief).to_contain_text("0／20 檔")
            expect(brief).to_contain_text("觀望")
        elif case=="intraday-health-invalid":
            expect(brief).to_contain_text("尚未核驗")
        page.locator(".daily-shadow-fold summary").click()
        panel=page.locator(".daily-intraday-panel")
        assert "listed-intraday-status.json" in requested
        if case in ("intraday-empty","intraday-preopen-ready","intraday-preopen-activity","intraday-preopen-blocked","intraday-valid","intraday-adaptive-paused","intraday-diverse-valid","intraday-diverse-activity","intraday-health-failed","intraday-staged-valid"):
            expect(panel).to_have_attribute("data-status","verified-intraday-only")
            if case.startswith("intraday-preopen-"):
                expect(panel).to_contain_text("開盤前準備核驗")
                expect(panel).to_contain_text("等待實際盤中觀察")
                expect(panel).to_contain_text("等待首筆有效盤中觀察")
            elif case=="intraday-empty":
                expect(panel).to_contain_text("等待首筆有效盤中觀察")
                expect(panel).to_contain_text("尚無完成試驗，不顯示損益")
                expect(panel).to_contain_text("尚無成熟雙策略對照")
                expect(panel).to_contain_text("尚無完成分批對照，不顯示假損益")
            elif case=="intraday-health-failed":
                expect(panel).to_contain_text("本次未新增有效觀察")
                expect(panel).to_contain_text("過期 18 筆")
                expect(brief).to_contain_text("全批先取")
                expect(panel).to_contain_text("擷取自主精進｜分批先取")
                expect(panel).to_contain_text("全批 1 次／分批 0 次")
            elif case=="intraday-staged-valid":
                expect(panel).to_contain_text("完成 1 組單批／雙批對照")
                expect(panel).to_contain_text("單批 100 元｜雙批 110 元")
                expect(panel).to_contain_text("買入代理 45 股")
            elif case in ("intraday-diverse-valid","intraday-diverse-activity"):
                if case=="intraday-diverse-activity":expect(panel).to_contain_text("非獨立交叉驗證、非即時行情")
                expect(panel).to_contain_text("前日可核驗上市行情 800／1000 檔")
                expect(panel).to_contain_text("盤中分散觀察 20 檔（至少 16 檔新鮮報價")
            elif case=="intraday-adaptive-paused":
                expect(panel).to_contain_text("策略暫停・只觀察")
                expect(panel).to_contain_text("成熟非重疊對照 5 組")
                expect(panel).to_contain_text("兩策略成本後平均皆非正")
            else:
                expect(panel).to_contain_text("風險或無合格候選・觀望")
                expect(panel).to_contain_text("移除 1001、1002")
                expect(panel).to_contain_text("-200 元")
                expect(panel).to_contain_text("非即時行情")
        else:
            expect(panel).to_have_attribute("data-status","unavailable")
            expect(panel).not_to_contain_text("-200 元")
        if case=="intraday-valid":
            # The same open page refreshes on foreground return and on its
            # 60-second timer; mismatched release evidence stays fail-closed.
            old_cash=money.input_value()
            count=requested.count("listed-intraday-status.json")
            data["listed-intraday-status.json"]["release_sha"]="b"*40
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(brief).to_contain_text("資料版本不一致")
            expect(panel).to_have_attribute("data-status","unavailable")
            expect(panel).not_to_contain_text("-200 元")
            assert requested.count("listed-intraday-status.json")>count
            count=requested.count("listed-intraday-status.json")
            data["listed-intraday-status.json"]["release_sha"]="a"*40
            page.clock.fast_forward(61000)
            expect(panel).to_have_attribute("data-status","verified-intraday-only")
            expect(panel).to_contain_text("手機前景每60秒")
            assert requested.count("listed-intraday-status.json")>count
            assert money.input_value()==old_cash
            # New data-only release: exact reader fingerprint and evidence bytes
            # permit the open page to refresh without touching user input.
            evidence=data["listed-intraday-status.json"]
            evidence["release_sha"]="b"*40
            evidence["last_proxy_pnl"]=-201
            manifest.update(sha="b"*40,index_sha256="e"*64,intraday_reader_sha256="d"*64,
                listed_intraday_sha256=hashlib.sha256(json.dumps(evidence,ensure_ascii=False).encode()).hexdigest())
            page.clock.fast_forward(61000)
            expect(panel).to_have_attribute("data-status","verified-intraday-only")
            expect(panel).to_contain_text("-201 元")
            assert money.input_value()==old_cash
            # A hash mismatch, even with a compatible reader, is never shown.
            evidence["last_proxy_pnl"]=-202
            page.clock.fast_forward(61000)
            expect(panel).to_have_attribute("data-status","unavailable")
            expect(panel).not_to_contain_text("-202 元")
            # Correct evidence hash is insufficient if the reader has changed.
            manifest.update(intraday_reader_sha256="f"*64,
                listed_intraday_sha256=hashlib.sha256(json.dumps(evidence,ensure_ascii=False).encode()).hexdigest())
            page.clock.fast_forward(61000)
            expect(panel).to_have_attribute("data-status","unavailable")
            assert money.input_value()==old_cash
    assert "listed-fundamentals.json" in requested
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2"), "mobile body overflows viewport"
    assert page.evaluate("JSON.parse(localStorage.getItem('zhifuHoldings'))")==fixture_holdings, "personal holdings fixture modified"
    assert page.evaluate("['zhifuClosed','zhifuSyncedTradesV1'].every(k=>localStorage.getItem(k)==='[]')"), "trade history modified"
    print(f"393x873 mobile navigation {case}: {expected} synthetic selections, no holdings writes")
    context.close()

if __name__=="__main__":
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        for case in ("healthy-listed","held-listed","held-stale","research-valid","research-invalid","research-missing","autopilot-valid","autopilot-invalid","autopilot-missing","intraday-empty","intraday-preopen-ready","intraday-preopen-activity","intraday-preopen-blocked","intraday-valid","intraday-invalid","intraday-wrong-release","intraday-missing","intraday-adaptive-paused","intraday-adaptive-invalid","intraday-diverse-valid","intraday-diverse-activity","intraday-diverse-invalid","intraday-health-failed","intraday-health-invalid","intraday-staged-valid","intraday-staged-invalid","cached-listed","wrong-venue","wrong-financial-venue","insufficient","missing-reference","stale-reference","duplicate-reference","partial-coverage","missing-financial-projection","invalid-financial-projection"):
            scenario(browser,case)
        browser.close()
