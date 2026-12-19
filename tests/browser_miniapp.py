"""Mini App interaction checks against synthetic API responses, not production."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "app/miniapp/index.html").read_text(encoding="utf-8")
ORIGIN = "https://miniapp.test"
OFFERS = [dict(id=i, name=f"Тестовый оффер {i}", lead_type="РКО", platform="RKO Group", active=True,
               requires=[], logo="", partner_reward=1000, client_payout=0) for i in range(1, 25)]
CARDS = [dict(id=o["id"], name=o["name"], platform="RKO Group", category="РКО", mode="assisted", description="Тест",
              published=False, has_card=True, direct_available=False, assisted_available=True,
              logo_available=False, benefits=[], conditions="") for o in OFFERS]
ANALYTICS = {"sources":[dict(source=s, views=1, clicks=0, requests=0) for s in ("threads","tiktok","instagram","telegram","vk","direct")]}


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in (320,390,1440):
            page = browser.new_page(viewport={"width":width,"height":800}, has_touch=width<500)
            errors = []
            calls = []
            tracking_attempts = []
            cards = [dict(x, public_title="Заём", provider="Тестовый банк", source_url="https://example.test/terms") for x in CARDS]
            cards[11].update(benefits=["Тестовое преимущество"],loan_check={"reviewed":True,"new_customer":"unknown","min_amount":0,"min_days":0,"borrower":"","offer_notes":"","account_rule":""})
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
                if path == "/api/storefront/1/tracking":
                    card=cards[0]
                    assert card["mode"]=="direct" and not card["published"]
                    assert card["client_url"]=="https://example.test/customer"
                    assert card["rko_url"].startswith("https://rko-group.ru/lk/offer/")
                    assert route.request.post_data_json["landing_uuid"]=="11111111-2222-4333-8444-555555555555"
                    tracking_attempts.append(True)
                    if len(tracking_attempts)==1:
                        route.fulfill(status=400,content_type="application/json",body=json.dumps({"error":"RKO не подтвердил метку click_id"}))
                    else:
                        route.fulfill(content_type="application/json",body='{"enabled":true}')
                    return
                if path == "/api/storefront/review-rko":
                    route.fulfill(content_type="application/json",body='{"items":[{"id":1,"status":"inactive"}],"complete":true,"scanned":2}')
                    return
                if path.startswith("/api/storefront/") and path.rsplit("/",1)[-1].isdigit():
                    oid = int(path.rsplit("/",1)[-1])
                    card = next(x for x in cards if x["id"] == oid)
                    if route.request.method == "PUT":
                        card.update(route.request.post_data_json)
                        route.fulfill(content_type="application/json",body='{"ok":true}')
                    else:
                        route.fulfill(content_type="application/json",body=json.dumps(card,ensure_ascii=False))
                    return
                values = {"/api/client-requests":{"ready":True,"items":[request_item]}, "/api/leads":[], "/api/notes":[], "/api/offers":OFFERS,
                          "/api/storefront/ai-health":{"status":"ok","model":"test-model"}, "/api/storefront":cards, "/api/storefront/analytics":ANALYTICS,
                          "/api/storefront/from-link":{"id":1,"rko_url":"https://rko-group.ru/lk/offer/42257f58-a38d-4219-9bd6-efc8bee5e80a"},
                          "/api/storefront/1/preview-logo":{"suggested":True,"data":"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="},
                          "/api/rko/drafts":[], "/api/storefront/1/suggest":{"public_title":"Расчётный счёт","description":"Описание из RKO","benefits":["Подача заявки онлайн"],"notice":"Проверьте условия","recommended_mode":"assisted","rko_url":"https://rko-group.ru/lk/offer/42257f58-a38d-4219-9bd6-efc8bee5e80a","rko_title":"Тестовый оффер 1","rko_evidence":{"short_description":"Описание из RKO","description":"Преимущества"},"web_status":"not_configured","ai_status":"used","customer_copy":{"description":"Короткое описание","benefits":["Заявка онлайн"],"conditions":"Проверьте тариф","evidence":[{"source":"public","text":"Подача заявки онлайн"}]}}}
                route.fulfill(status=200 if path in values else 404,content_type="application/json",
                              body=json.dumps(values.get(path,{"error":"Unknown test route"}),ensure_ascii=False))
            page.route(ORIGIN+"/**",handler)
            page.goto(ORIGIN+"/")
            page.locator('[data-tab="offers"]').click()
            expect(page.locator("#crmOffers")).to_be_visible()
            expect(page.locator('[data-pane="cards"]')).to_have_count(0)
            expect(page.locator("#trafficPane")).to_be_hidden()
            expect(page.locator("#rkoQuery")).to_be_hidden()
            expect(page.locator(".studio-stat").first).to_contain_text("24")
            expect(page.locator(".studio-card")).to_have_count(12)
            expect(page.locator(".studio-card").first).to_contain_text("Тестовый оффер 1")
            expect(page.locator(".studio-card").first).not_to_contain_text("Заём")
            page.locator(".studio-pagination").get_by_role("button",name="Далее").click()
            expect(page.locator(".studio-card").first).to_contain_text("Тестовый оффер 13")
            page.locator(".studio-pagination").get_by_role("button",name="Назад").click()
            page.locator("#oq").fill("оффер 12")
            expect(page.locator(".studio-card")).to_have_count(1)
            expect(page.locator("#oq")).to_be_focused()
            page.locator('[data-pane="traffic"]').click()
            expect(page.locator("#storefrontStats")).to_contain_text("Threads")
            expect(page.locator("#crmOffers")).to_be_hidden()
            assert calls.count("/api/storefront/analytics")==1
            page.locator('[data-pane="crm"]').click()
            expect(page.locator("#oq")).to_have_value("оффер 12")
            page.locator("#oq").fill("")
            page.locator("#uiTheme").click()
            expect(page.locator("html")).to_have_attribute("data-ui-theme","light")
            page.locator("#uiTheme").click()
            expect(page.locator("html")).to_have_attribute("data-ui-theme","dark")
            assert calls.count("/api/storefront")==1
            page.get_by_text("Дополнительные действия",exact=True).click()
            page.get_by_role("button",name="Проверить актуальность RKO").click()
            expect(page.locator("#storefrontList")).to_contain_text("Активны в RKO: 0 из 1")
            page.get_by_label("Статус на витрине").select_option("rko_review")
            expect(page.locator("#storefrontList")).to_contain_text("Закрыт в RKO")
            expect(page.get_by_role("button",name="Добавить на витрину")).to_have_count(1)
            page.get_by_label("Статус на витрине").select_option("all")
            edit=page.get_by_role("button",name="Добавить на витрину").first
            for _ in range(3):
                edit.click()
                expect(page.get_by_role("dialog")).to_be_visible()
                expect(page.locator("#sx")).to_be_focused()
                expect(page.locator("#sheetTitle")).to_contain_text("Тестовый оффер 1")
                expect(page.locator("#publicSuggestNotice")).to_contain_text("Карточка подготовлена автоматически")
                expect(page.locator("#publicTitle")).to_have_value("Расчётный счёт")
                expect(page.locator("#previewDescription")).to_have_text("Короткое описание")
                assert "/api/storefront/1/suggest" in calls
                expect(page.locator("#publicLogoStatus")).to_contain_text("Логотип найден автоматически")
                expect(page.locator("#publicLogo")).to_be_checked()
                expect(page.locator("#previewIcon img")).to_have_count(1)
                expect(page.locator("#publicClientUrl")).to_be_hidden()
                page.locator("#publicAdvanced summary").first.click()
                expect(page.locator("#publicClientUrl")).to_be_visible()
                expect(page.locator("#previewAction")).to_contain_text("Подробнее")
                page.locator("#publicClientUrl").fill("https://example.test/initial")
                page.locator("#publicClientUrl").press("Tab")
                expect(page.locator("#previewAction")).to_contain_text("Подробнее")
                page.locator("#publicClientUrl").fill("")
                page.locator('[data-group="publicMode"] [data-pk="Через менеджера"]').click()
                expect(page.locator("#publicClientUrl")).to_be_visible()

                page.locator("#publicRkoUrl").fill("https://rko-group.ru/lk/offer/42257f58-a38d-4219-9bd6-efc8bee5e80a")
                expect(page.locator("#publicSuggestNotice")).to_contain_text("Карточка подготовлена автоматически")
                expect(page.locator("#publicSourceEvidence")).to_contain_text("Данные RKO")
                expect(page.locator("#publicSuggestNotice")).to_contain_text("ИИ отобрал существенные преимущества")
                page.locator("#publicAiCheck").click()
                expect(page.locator("#publicAiStatus")).to_contain_text("API работает")
                expect(page.locator("#publicSourceEvidence")).to_contain_text("Факты, выбранные ИИ")
                expect(page.locator("#publicDescription")).to_have_value("Короткое описание")
                expect(page.locator("#previewDescription")).to_have_text("Короткое описание")
                previous=calls.count("/api/storefront/1/suggest")
                page.locator("#publicSuggest").click()
                expect(page.locator("#publicSuggest")).to_be_enabled()
                expect(page.locator("#publicSuggest")).to_have_text("Сгенерировать карточку с ИИ")
                assert calls.count("/api/storefront/1/suggest")==previous+1
                expect(page.locator("#previewDescription")).to_have_text("Короткое описание")
                expect(page.locator("#previewBenefits")).to_contain_text("Заявка онлайн")
                expect(page.locator("#publicConditions")).to_have_value("Проверьте тариф")
                page.locator("#reuseOfferTitle").click()
                expect(page.locator("#previewTitle")).to_have_text("Тестовый оффер 1")
                assert page.locator("#view").evaluate("(el)=>el.inert")
                page.locator("#publicTitle").fill("Новая карточка")
                expect(page.locator("#previewTitle")).to_have_text("Новая карточка")
                page.locator("#previewTheme").click()
                expect(page.locator("#publicPreview")).to_have_attribute("data-preview-theme","light")
                page.locator("#previewTheme").click()
                page.locator("#publicDescription").fill("<script>not executable</script>")
                expect(page.locator("#previewDescription")).to_have_text("<script>not executable</script>")
                page.locator("#publicBenefits").fill("Первое преимущество\nВторое преимущество")
                expect(page.locator("#previewBenefits li")).to_have_count(2)
                page.locator('[data-group="publicMode"] [data-pk="По ссылке"]').click()
                expect(page.locator("#previewAction")).to_contain_text("Подробнее")
                expect(page.locator("#publicReadiness")).to_contain_text("HTTPS-ссылка")
                page.locator("#publicClientUrl").fill("https://example.test/customer")
                expect(page.locator("#clientLinkHelp")).to_contain_text("example.test")
                expect(page.locator("#publicReadiness")).not_to_contain_text("HTTPS-ссылка")

                if width==390 and _==0:
                    page.locator("#trackingLanding").fill("11111111-2222-4333-8444-555555555555")
                    page.locator("#enableTracking").click()
                    expect(page.locator("#trackingNotice")).to_contain_text("RKO не подтвердил метку click_id")
                    expect(page.get_by_role("dialog")).to_be_visible()
                    page.locator("#enableTracking").click()
                    expect(page.locator("#trackingNotice")).to_contain_text("Статусы RKO подключены")
                    assert len(tracking_attempts)==2
                    assert cards[0]["published"] is False
                    cards[0].update(CARDS[0],public_title="Заём",provider="Тестовый банк",source_url="https://example.test/terms",client_url="",rko_url="")
                if width in (390,1440) and _==0:
                    directory=ROOT/"browser-checks"
                    directory.mkdir(exist_ok=True)
                    page.screenshot(path=str(directory/f"studio-editor-{width}.png"))
                page.keyboard.press("Escape")
                expect(page.get_by_role("dialog")).to_be_hidden()
                expect(edit).to_be_focused()
                assert not page.locator("#view").evaluate("(el)=>el.inert")
            page.locator("#quickRkoUrl").fill("https://example.test/private/offer")
            page.locator("#quickRkoPrepare").click()
            expect(page.locator("#partner_url")).to_have_value("https://example.test/private/offer")
            expect(page.locator("#referral_url")).to_have_value("")
            expect(page.locator('[data-group="platform"] [data-pk="Альфа-Банк"]')).to_be_visible()
            page.keyboard.press("Escape")
            page.locator("#quickRkoUrl").fill("https://rko-group.ru/lk/offer/42257f58-a38d-4219-9bd6-efc8bee5e80a")
            expect(page.locator("#previewDescription")).to_have_text("Короткое описание")
            expect(page.locator("#publicAdvanced")).not_to_have_attribute("open","")
            expect(page.locator("#publicClientUrl")).to_be_hidden()
            assert "/api/storefront/from-link" in calls
            page.keyboard.press("Escape")
            expect(page.get_by_role("dialog")).to_be_hidden()
            if width in (390,1440):
                directory=ROOT/"browser-checks"
                directory.mkdir(exist_ok=True)
                page.screenshot(path=str(directory/f"studio-catalog-{width}.png"),full_page=True)
            page.locator('[data-pane="rko"]').click()
            expect(page.locator("#rkoQuery")).to_be_visible()
            expect(page.locator("#crmOffers")).to_be_hidden()
            page.locator("#rkoDrafts").click()
            expect(page.locator("#rkoResults")).to_contain_text("Черновиков пока нет")
            page.locator('[data-pane="crm"]').click()
            expect(page.locator("#oq")).to_have_value("")
            page.locator("#oq").fill("оффер 12")
            publish=page.get_by_role("button",name="Добавить на витрину")
            publish.click()
            expect(page.locator("#sheetTitle")).to_contain_text("Тестовый оффер 12")
            page.locator("#publicAdvanced summary").first.click()
            page.locator("#publicTitle").fill("Клиентское название")
            page.locator("#publicSource").fill("")
            page.locator("#publicBenefits").fill("Первый\nВторой\nТретий\nЧетвёртый\nПятый")
            expect(page.locator("#previewBenefits li")).to_have_count(5)
            page.locator('[data-group="publicMode"] [data-pk="По ссылке"]').click()
            page.locator("#publicClientUrl").fill("https://example.test/customer12")
            page.locator("#publicPublish").click()
            expect(page.get_by_role("dialog")).to_be_hidden()
            expect(page.get_by_role("button",name="На витрине · изменить")).to_be_visible()
            assert cards[11]["published"] is True and cards[11]["public_title"] == "Клиентское название"
            assert cards[0]["published"] is False
            assert cards[11]["client_url"] == "https://example.test/customer12"
            assert cards[11]["conditions_confirmed"] is True
            assert len(cards[11]["benefits"]) == 5
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.locator('[data-tab="leads"]').click()
            expect(page.locator("#title")).to_have_text("Лиды")
            page.locator('[data-tab="offers"]').click()
            expect(page.locator("#crmOffers")).to_be_visible()
            page.locator('[data-tab="stats"]').click()
            expect(page.locator("#view")).to_contain_text("Результаты по партнёркам")
            page.locator('[data-tab="assistant"]').click()
            expect(page.locator("#view")).to_contain_text("AI-помощник")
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
