"""Mini App interaction checks against synthetic API responses, not production."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "app/miniapp/index.html").read_text(encoding="utf-8")
ORIGIN = "https://miniapp.test"
OFFERS = [dict(id=i, name=f"Тестовый оффер {i}", lead_type="РКО", platform="RKO Group", active=True,
               requires=[], logo="", partner_reward=1000, client_payout=0) for i in range(1, 25)]
CARDS = [dict(id=o["id"], name=o["name"], category="РКО", mode="assisted", description="Тест",
              published=False, has_card=True, direct_available=False, assisted_available=True,
              logo_available=False, benefits=[], conditions="") for o in OFFERS]
ANALYTICS = {"days":30,"sources":[dict(source=s, views=1, clicks=0, requests=0, converted=0) for s in ("threads","tiktok","instagram","telegram","vk","direct")],
             "totals":{"views":6,"clicks":2,"requests":1,"converted":1},
             "products":[dict(offer_id=1,name="Тестовый продукт",clicks=2,requests=1,converted=1)]}


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in (320,390,1440):
            page = browser.new_page(viewport={"width":width,"height":800}, has_touch=width<500)
            errors = []
            calls = []
            request_item = dict(request_id="synthetic", telegram_id=1234, username="test_user", display_name="Test Client", source="threads", product_name="РКО", offer_id=1, status="new", lead_id=None, created_at="2026-01-01 10:00:00")
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("https://telegram.org/**", lambda route: route.fulfill(content_type="application/javascript",body="window.Telegram={WebApp:{ready(){},expand(){},initData:'synthetic',showConfirm(m,cb){cb(true)}}};"))

            def handler(route):
                path = route.request.url.removeprefix(ORIGIN)
                calls.append(path)
                if path == "/":
                    route.fulfill(content_type="text/html; charset=utf-8",body=HTML)
                    return
                if path == "/api/client-requests/status":
                    request_item["status"] = route.request.post_data_json["status"]
                    route.fulfill(content_type="application/json",body='{"ok":true}')
                    return
                if path == "/api/client-requests/convert":
                    assert route.request.post_data_json["offer_id"] == 1
                    request_item.update(status="converted",lead_id=100)
                    route.fulfill(content_type="application/json",body='{"created":true,"lead":{"id":100}}')
                    return
                if path == "/api/storefront/analytics?days=7":
                    route.fulfill(content_type="application/json",body=json.dumps({**ANALYTICS,"days":7},ensure_ascii=False))
                    return
                values = {"/api/client-requests":{"ready":True,"items":[request_item]}, "/api/leads":[], "/api/notes":[], "/api/offers":OFFERS,
                          "/api/storefront":CARDS, "/api/storefront/analytics":ANALYTICS,
                          "/api/rko/drafts":[], "/api/storefront/1/suggest":{"public_title":"Расчётный счёт","description":"Описание","notice":"Проверьте условия","recommended_mode":"assisted"}}
                route.fulfill(status=200 if path in values else 404,content_type="application/json",
                              body=json.dumps(values.get(path,{"error":"Unknown test route"}),ensure_ascii=False))
            page.route(ORIGIN+"/**",handler)
            page.goto(ORIGIN+"/")
            page.locator('[data-tab="offers"]').click()
            expect(page.locator("#crmOffers")).to_be_visible()
            expect(page.locator("#cardsPane")).to_be_hidden()
            expect(page.locator("#trafficPane")).to_be_hidden()
            expect(page.locator("#rkoQuery")).to_be_hidden()
            expect(page.locator("#crmOffers .ocard")).to_have_count(24)
            page.locator("#oq").fill("оффер 12")
            expect(page.locator("#crmOffers .ocard")).to_have_count(1)
            expect(page.locator("#oq")).to_be_focused()
            page.locator('[data-pane="traffic"]').click()
            expect(page.locator("#storefrontStats")).to_contain_text("Threads")
            expect(page.locator("#storefrontStats")).to_contain_text("100,0%")
            expect(page.locator("#storefrontStats")).to_contain_text("Тестовый продукт")
            page.get_by_label("Период аналитики").select_option("7")
            expect(page.locator("#storefrontStats")).to_contain_text("Последние 7 дней")
            expect(page.locator("#crmOffers")).to_be_hidden()
            expect(page.locator("#cardsPane")).to_be_hidden()
            assert calls.count("/api/storefront/analytics")==1
            page.locator('[data-pane="cards"]').click()
            expect(page.locator("#storefrontList")).to_contain_text("Черновики: 24")
            expect(page.locator("#trafficPane")).to_be_hidden()
            assert calls.count("/api/storefront")==1
            edit=page.get_by_role("button",name="Настроить карточку").first
            for _ in range(3):
                edit.click()
                expect(page.get_by_role("dialog")).to_be_visible()
                expect(page.locator("#sx")).to_be_focused()
                assert page.locator("#view").evaluate("(el)=>el.inert")
                page.locator("#publicTitle").fill("Новая карточка")
                expect(page.locator("#previewTitle")).to_have_text("Новая карточка")
                page.locator("#publicDescription").fill("<script>not executable</script>")
                expect(page.locator("#previewDescription")).to_have_text("<script>not executable</script>")
                page.locator("#publicBenefits").fill("Первое преимущество\nВторое преимущество")
                expect(page.locator("#previewBenefits li")).to_have_count(2)
                page.locator('[data-group="publicMode"] [data-pk="По ссылке"]').click()
                expect(page.locator("#previewAction")).to_contain_text("Узнать условия")
                expect(page.locator("#publicReadiness")).to_contain_text("HTTPS-ссылка")

                page.keyboard.press("Escape")
                expect(page.get_by_role("dialog")).to_be_hidden()
                expect(edit).to_be_focused()
                assert not page.locator("#view").evaluate("(el)=>el.inert")
            page.locator('[data-pane="rko"]').click()
            expect(page.locator("#rkoQuery")).to_be_visible()
            expect(page.locator("#cardsPane")).to_be_hidden()
            page.locator("#rkoDrafts").click()
            expect(page.locator("#rkoResults")).to_contain_text("Черновиков пока нет")
            page.locator('[data-pane="crm"]').click()
            expect(page.locator("#oq")).to_have_value("оффер 12")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.locator('[data-tab="leads"]').click()
            expect(page.locator("#title")).to_have_text("Лиды")
            page.locator('[data-tab="offers"]').click()
            expect(page.locator("#crmOffers")).to_be_visible()
            page.locator('[data-tab="cabinet"]').click()
            page.locator("#clientRequestsBtn").click()
            expect(page.locator("#sheet")).to_contain_text("Test Client")
            page.locator('[data-req-status="contacted"]').click()
            expect(page.locator('[data-req-row] .tag')).to_have_text("На связи")
            page.locator('[data-req-filter="new"]').click()
            expect(page.locator("#sheet")).to_contain_text("В этом разделе пока нет обращений")
            page.locator('[data-req-filter="all"]').click()
            page.locator("[data-req-convert]").click()
            expect(page.locator("[data-req-lead]")).to_contain_text("Открыть лид #100")
            assert not errors, errors
            print(f"PASS Mini App {width}px")
            page.close()
        browser.close()


if __name__=="__main__":
    main()
