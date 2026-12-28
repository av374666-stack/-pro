"""Read-only real Pages verification in Android-sized Chromium, not Android hardware.

Only the isolated browser's dummy cash is used. Never substitute market fixtures,
submit a trade, request notification permission, or access a user's storage.
"""
import argparse
from decimal import Decimal
import hashlib
import re
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect

BASE = "https://av374666-stack.github.io/-pro/"
KEYS = ("zhifuHoldings", "zhifuClosed", "zhifuSyncedTradesV1", "daily-execution-ledger-v1")
CAPITAL = Decimal("100000")

def verify(browser, sha, require_research=False, require_autopilot=False, require_intraday=False):
    assert re.fullmatch(r"[0-9a-f]{40}", sha), "expected full revision"
    context = browser.new_context(viewport={"width":393,"height":873}, is_mobile=True,
        has_touch=True, device_scale_factor=2.75, timezone_id="Asia/Taipei",
        service_workers="block", extra_http_headers={"Cache-Control":"no-cache"})
    try:
        version = context.request.get(BASE+"release-version.json?release="+sha, timeout=30000)
        assert version.ok, "release manifest unavailable"
        manifest = version.json()
        assert manifest["sha"] == sha, "public release does not match expected SHA"
        if require_autopilot: assert re.fullmatch(r"[0-9a-f]{64}",manifest.get("listed_autopilot_sha256","")), "autopilot digest absent"
        if require_intraday: assert re.fullmatch(r"[0-9a-f]{64}",manifest.get("listed_intraday_sha256","")), "intraday digest absent"
        if require_research: assert re.fullmatch(r"[0-9a-f]{64}",manifest.get("listed_research_sha256","")), "research digest absent"
        context.add_init_script("""if (location.origin === 'https://av374666-stack.github.io') {
          for (const key of ['zhifuHoldings','zhifuClosed','zhifuSyncedTradesV1','daily-execution-ledger-v1'])
            if (localStorage.getItem(key) === null) localStorage.setItem(key,'[]');
        }""")
        page = context.new_page()
        responses = {}
        def record(response):
            u = urlsplit(response.url)
            if u.netloc == "av374666-stack.github.io" and u.path.startswith("/-pro/data/"):
                responses[u.path.rsplit("/",1)[-1]] = response.status
        page.on("response", record)
        response = page.goto(BASE+"index.html?release="+sha, wait_until="domcontentloaded", timeout=60000)
        assert response and response.ok, "public homepage unavailable"
        assert hashlib.sha256(response.body()).hexdigest() == manifest["index_sha256"], "homepage hash mismatch"
        expect(page.locator('meta[name="release-sha"]')).to_have_attribute("content",sha)
        before = page.evaluate("(keys)=>keys.map(k=>localStorage.getItem(k))", list(KEYS))
        page.get_by_text("一鍵智慧投資",exact=True).first.click(timeout=30000)
        heading = page.get_by_role("heading",name="上市股票精選（最多5檔）")
        expect(heading).to_be_visible(timeout=60000)
        money = page.get_by_placeholder("請輸入可用現金")
        money.fill(str(CAPITAL))
        money.press("Tab")
        budget = page.locator(".daily-budget-summary")
        expect(budget).to_be_visible(timeout=60000)
        expect(money).to_have_value("100,000")
        expect(page.get_by_text("10萬",exact=True).first).to_be_visible()
        status = page.locator(".daily-hero h3").first.inner_text()
        count = page.locator(".daily-result-table tbody tr").count()
        assert 0 <= count <= 5, "too many selections"
        if count == 0:
            assert status == "暫時觀望", "zero selections not safely labeled"
            expect(page.get_by_text("目前無符合條件標的，暫不建議投入。",exact=True)).to_be_visible()
        else:
            assert status == f"規則精選 {count} 檔", "selection mismatch"
        def amount(label):
            value = budget.locator("div").filter(has=page.get_by_text(label,exact=True)).locator("strong").inner_text()
            return Decimal(value.replace(",","").replace("元","").strip())
        invested, remaining = amount("建議投入"), amount("剩餘現金")
        assert Decimal(0) <= invested <= CAPITAL*Decimal("0.75"), "budget risk limit"
        assert remaining >= 0 and abs(invested+remaining-CAPITAL) <= Decimal("0.02"), "budget not conserved"
        if count == 0:
            assert invested == 0 and remaining == CAPITAL, "unqualified investment"
        for name in ("quotes.json","listed-ordinary-reference.json","listed-fundamentals.json"):
            assert responses.get(name) == 200, f"real public data not loaded: {name}"
        if manifest.get("listed_autopilot_sha256"):
            evidence=context.request.get(BASE+"data/listed-autopilot-status.json?release="+sha,timeout=30000)
            assert evidence.ok and hashlib.sha256(evidence.body()).hexdigest()==manifest["listed_autopilot_sha256"]
            auto=evidence.json()
            assert auto["release_sha"]==sha and auto["production_eligible"] is False and auto["real_orders"] is False
            page.locator(".daily-shadow-fold summary").click()
            panel=page.locator(".daily-autopilot-panel")
            expect(panel).to_have_attribute("data-status","verified-autopilot-only",timeout=30000)
            expect(panel).to_contain_text("不自動下單")
            assert responses.get("listed-autopilot-status.json")==200
            page.locator(".daily-shadow-fold summary").click()
            print("PASS public autonomous virtual driving:",auto["state"],"market",auto["market_date"],"coverage",auto["covered"],auto["universe"],"captured days",auto["captured_days"],"paired",auto["paired_trials"])
        if manifest.get("listed_intraday_sha256"):
            evidence=context.request.get(BASE+"data/listed-intraday-status.json?release="+sha,timeout=30000)
            assert evidence.ok and hashlib.sha256(evidence.body()).hexdigest()==manifest["listed_intraday_sha256"]
            intraday=evidence.json()
            assert intraday["release_sha"]==sha and intraday["real_orders"] is False and intraday["production_eligible"] is False
            expect(page.locator(".daily-intraday-brief")).to_be_visible(timeout=30000)
            if "latest_capture_check" in intraday:
                brief=page.locator(".daily-hero .daily-intraday-brief")
                expect(brief).to_be_visible()
                check=intraday["latest_capture_check"]
                readiness=intraday.get("opening_readiness")
                if readiness:
                    expect(brief).to_contain_text("開盤前")
                    expect(brief).to_contain_text("等待實際盤中觀察")
                    print("PASS public preopen readiness:",readiness["status"],readiness["baseline_day"],readiness["watch_count"])
                elif check and check["fresh_count"] is not None:
                    expect(brief).to_contain_text(f"{check['fresh_count']}／{check['watch_count']} 檔")
                elif check:
                    expect(brief).to_contain_text("覆蓋未核驗")
                elif intraday["observed_sessions"]:
                    expect(brief).to_contain_text(f"{intraday['marks_count']}／{intraday['watch_count']} 檔")
                print("PASS public phone first-screen capture health:",check["outcome"] if check else "historical observation only")
            page.locator(".daily-shadow-fold summary").click()
            panel=page.locator(".daily-intraday-panel")
            expect(panel).to_have_attribute("data-status","verified-intraday-only",timeout=30000)
            expect(panel).to_contain_text("不自動下單")
            batch=intraday.get("next_capture_policy")
            if batch:
                policy=batch["policy"]
                assert policy["rule"]=="prospective_opening_batch_v1" and policy["mode"] in ("full_first","split_first")
                mode="全批先取" if policy["mode"]=="full_first" else "分批先取"
                expect(panel).to_contain_text("擷取自主精進｜"+mode)
                expect(panel).to_contain_text(f"全批 {policy['full_windows']} 次／分批 {policy['split_windows']} 次")
                print("PASS public capture batch adaptation:",policy)
            if not intraday["observed_sessions"]:
                expect(panel).to_contain_text("等待首筆有效盤中觀察")
                expect(panel).to_contain_text("尚無完成試驗，不顯示損益")
            if require_intraday:
                assert intraday["adaptive_rule"]=="matched_nonoverlap_pair_v1"
                expect(panel).to_contain_text("盤中自主精進")
                expect(panel).to_contain_text(f"成熟非重疊對照 {intraday['completed_matched_pairs']} 組")
                if intraday["completed_matched_pairs"]==0:
                    expect(panel).to_contain_text("尚無成熟雙策略對照")
                print("PASS public intraday adaptive policy:",intraday["next_policy"],"matched pairs",intraday["completed_matched_pairs"])
                rule=intraday["watch_selection_rule"]
                if not intraday["observed_sessions"]:
                    assert rule is None and intraday["watch_min_marks"]==0
                elif rule=="prior_close_diverse_watch_v2":
                    assert intraday["watch_count"]<=20 and intraday["watch_min_marks"]==(intraday["watch_count"]*4+4)//5
                    expect(panel).to_contain_text(f"盤中分散觀察 {intraday['watch_count']} 檔")
                    expect(panel).to_contain_text("非全市場即時排行")
                else:
                    assert rule=="previous_close_bounded_watch_v1" and intraday["watch_min_marks"]==intraday["watch_count"]<=10
                print("PASS public intraday watch coverage:",rule,intraday["watch_count"],intraday["watch_min_marks"])
                staged=intraday["staged"]
                assert staged["rule"]=="prospective_five_frame_split_v1"
                expect(panel).to_contain_text("分批虛擬買賣研究")
                expect(panel).to_contain_text(f"完成 {staged['completed']} 組單批／雙批對照")
                if not staged["completed"]:
                    assert staged["last_trial"] is None
                    expect(panel).to_contain_text("尚無完成分批對照")
                print("PASS public intraday staged trial:",staged["completed"],"incomplete",staged["incomplete"])
            assert responses.get("listed-intraday-status.json")==200
            page.locator(".daily-shadow-fold summary").click()
            print("PASS public intraday evidence:",intraday["plan_state"],"days",intraday["observed_sessions"],"frames",intraday["observed_frames"],"proxy trials",intraday["completed_proxy_trials"])
        if manifest.get("listed_research_sha256"):
            evidence=context.request.get(BASE+"data/listed-forecast-research.json?release="+sha,timeout=30000)
            assert evidence.ok and hashlib.sha256(evidence.body()).hexdigest()==manifest["listed_research_sha256"]
            report=evidence.json()
            assert report["release_sha"]==sha and report["production_eligible"] is False
            assert [h["sessions"] for h in report["horizons"]]==[5,20,126]
            page.locator(".daily-shadow-fold summary").click()
            panel=page.locator(".daily-research-panel")
            expect(panel).to_have_attribute("data-status","verified-research-only",timeout=30000)
            expect(panel.locator(".daily-research-horizon")).to_have_count(3)
            assert responses.get("listed-forecast-research.json")==200
            print("PASS public independent research evidence:",[(h["sessions"],h["date_folds"],h["oos_folds"]) for h in report["horizons"]],"reports",report["verified_reports"])
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2"), "mobile viewport overflow"
        assert page.evaluate("(keys)=>keys.map(k=>localStorage.getItem(k))",list(KEYS)) == before, "holdings or trade history changed"
        end = context.request.get(BASE+"release-version.json?release="+sha, timeout=30000)
        assert end.ok and end.json() == manifest, "release changed during verification"
        print(f"PASS public mobile 393x873 SHA={sha} selections={count} test_cash={CAPITAL} invested={invested} remaining={remaining}; real Pages files=200; isolated holdings/history unchanged")
    finally:
        context.close()

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--sha",required=True)
    parser.add_argument("--require-research",action="store_true")
    parser.add_argument("--require-autopilot",action="store_true")
    parser.add_argument("--require-intraday",action="store_true")
    args=parser.parse_args()
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:
            verify(browser,args.sha,args.require_research,args.require_autopilot,args.require_intraday)
        finally:
            browser.close()
