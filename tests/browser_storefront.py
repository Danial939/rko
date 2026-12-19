"""Exercise storefront in Chromium against synthetic fixtures, never live CRM data."""
import base64
import json
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "app/miniapp/storefront.html").read_text(encoding="utf-8")
FONT = (ROOT / "app/miniapp/fonts/manrope-variable.ttf").read_bytes()
FAVICON = (ROOT / "app/miniapp/storefront-icon.svg").read_text(encoding="utf-8")
ORIGIN = "https://storefront.test"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aFGsAAAAASUVORK5CYII=")
OFFERS = [
    dict(id=1, name="Дебетовая карта", provider="Тестовый банк", category="Карты",
         description="Демонстрационная карточка для тестов.", benefits=["Условия на сайте банка", "Преимущество 2", "Преимущество 3", "Преимущество 4", "Длинное преимущество номер пять, которое должно полностью переноситься на следующую строку"],
         conditions="Проверьте тариф перед оформлением.", logo_url="/public/offers/1/logo",
         mode="direct", url="https://partner.test/card"),
    dict(id=2, name="Расчётный счёт для малого бизнеса с длинным названием",
         provider="Тестовый поставщик", category="РКО", description="Тестовое предложение.",
         benefits=[], conditions="", logo_url="", mode="assisted",
         url="https://t.me/clientrkobot?start=offer_2"),
    dict(id=3, name="Регистрация бизнеса", provider="Тест", category="Регистрация бизнеса",
         description="<script>window.injected=true</script>", benefits=[], conditions="",
         logo_url="", mode="assisted", url="https://t.me/clientrkobot?start=offer_3"),
    dict(id=4, name="Недопустимая ссылка", category="Карты", description="Не показывать.",
         mode="direct", url="javascript:alert(1)"),
]


def check_no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (
        "Horizontal overflow", page.viewport_size
    )


def check_card_alignment(page):
    # Compare rendered geometry, not just CSS declarations.
    rows = page.locator(".offer").evaluate_all("""cards => cards.map(card => {
        const rect=card.getBoundingClientRect(), cta=card.querySelector(".cta").getBoundingClientRect();
        return {top:rect.top,height:rect.height,width:rect.width,bottom:cta.bottom,buttonHeight:cta.height};
    })""")
    for i, a in enumerate(rows):
        assert a["buttonHeight"] >= 44, ("Small CTA",a)
        for b in rows[i+1:]:
            assert abs(a["height"]-b["height"]) < 2, ("Unequal card height",a,b)
            if abs(a["top"]-b["top"]) < 2:
                assert abs(a["width"]-b["width"]) < 2, ("Unequal card width",a,b)
                assert abs(a["bottom"]-b["bottom"]) < 2, ("CTA baseline",a,b)

def main():
    out = ROOT / "browser-checks"
    out.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for theme in ("light", "dark"):
            for width in (320, 390, 768, 1024, 1440):
                page = browser.new_page(viewport={"width": width, "height": 900},
                                        color_scheme=theme, reduced_motion="reduce")
                errors = []
                state = {"fail": False, "offers": OFFERS, "events": []}

                def route_handler(route):
                    path = route.request.url.removeprefix(ORIGIN)
                    if path.startswith("/storefront?") or path == "/storefront":
                        route.fulfill(content_type="text/html; charset=utf-8", body=HTML)
                    elif path == "/storefront-font/manrope.ttf":
                        route.fulfill(content_type="font/ttf", body=FONT)
                    elif path == "/storefront-icon.svg":
                        route.fulfill(content_type="image/svg+xml", body=FAVICON)
                    elif path == "/public/contact":
                        route.fulfill(content_type="application/json", body='{"consultation_available":true}')
                    elif path == "/public/analytics":
                        state["events"].append(route.request.post_data_json)
                        route.fulfill(status=204)
                    elif path == "/public/offers":
                        if state["fail"]:
                            route.fulfill(status=503, body="Unavailable")
                        else:
                            route.fulfill(content_type="application/json", body=json.dumps(state["offers"], ensure_ascii=False))
                    elif path == "/public/offers/1/logo":
                        route.fulfill(content_type="image/png", body=PNG)
                    else:
                        route.abort()

                page.route(ORIGIN + "/**", route_handler)
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(ORIGIN + "/storefront")
                expect(page.locator(".offer")).to_have_count(3)
                expect(page.locator("[data-kind=loan]")).to_be_visible()
                expect(page.locator("#count")).to_have_text("Предложений: 3")
                check_card_alignment(page)
                expect(page.locator("h1")).to_contain_text("Ваши финансы.")
                expect(page.locator(".bank-model")).to_have_count(3)
                for selector, name in ((".bank-sber","СБЕР"),(".bank-alfa","Альфа-Банк"),(".bank-t","PLATINUM")):
                    expect(page.locator(selector)).to_be_visible()
                    expect(page.locator(selector)).to_contain_text(name)
                    assert page.locator(selector).evaluate("(el) => getComputedStyle(el).transformStyle === 'preserve-3d'")
                expect(page.locator(".hero-note")).to_contain_text("Иллюстрации банковских карт")
                assert page.locator(".bank-scene").evaluate("(el) => getComputedStyle(el).transform === 'none'")

                for selector in ("#process", "#faq", "#about", ".footer", ".catalog-meta"):
                    copy = page.locator(selector).text_content().lower()
                    assert "партнёр" not in copy and "партнер" not in copy
                    assert "вознагражден" not in copy and "rko group" not in copy
                expect(page.locator("#faq")).to_contain_text("Где узнать окончательные тарифы?")
                expect(page.locator("#faq")).to_contain_text("Изучите условия в карточке и на сайте поставщика перед оформлением.")
                expect(page.locator(".footer")).to_contain_text("Некоторые предложения носят рекламный характер.")

                assert page.evaluate("async () => { const faces = await document.fonts.load('700 20px Manrope', 'Ваши финансы'); return faces.some(f => f.status === 'loaded'); }")
                for selector in ("body", "h1", "#query", "#theme", ".offer h3", ".faq-list summary", ".footer"):
                    assert page.locator(selector).first.evaluate("(el) => getComputedStyle(el).fontFamily.startsWith('Manrope')"), selector
                assert page.evaluate("!window.injected")
                expect(page.locator("#process li")).to_have_count(3)
                expect(page.locator("#faq details")).to_have_count(5)
                if width <= 760:
                    menu = page.locator("#menuToggle")
                    expect(menu).to_be_visible()
                    menu.click()
                    expect(menu).to_have_attribute("aria-expanded", "true")
                    expect(page.locator("#mobileMenu")).to_be_visible()
                    page.keyboard.press("Escape")
                    expect(page.locator("#mobileMenu")).to_be_hidden()
                    expect(menu).to_be_focused()
                    menu.click()
                    page.locator("#mobileMenu a[href='#faq']").click()
                    expect(page.locator("#mobileMenu")).to_be_hidden()
                else:
                    expect(page.locator("#menuToggle")).to_be_hidden()
                    expect(page.locator(".nav-links a[href='#faq']")).to_be_visible()
                question = page.locator("#faq details").first
                question.locator("summary").click()
                expect(question.locator("p")).to_be_visible()
                question.locator("summary").click()
                expect(question.locator("p")).to_be_hidden()
                page.evaluate("scrollTo(0,0)")
                check_no_overflow(page)
                assert page.locator("#theme").bounding_box()["width"] >= 44
                assert page.locator("#searchButton").bounding_box()["height"] >= 44
                page.locator("#searchButton").click()
                expect(page.locator("#query")).to_be_focused()
                page.locator("#query").fill("Тестовый банк")
                expect(page.locator(".offer")).to_have_count(1)
                page.locator(".offer .cta").click()
                expect(page.locator("#offerDialog")).to_be_visible()
                expect(page.locator("#offerDialog")).to_contain_text("Проверьте тариф перед оформлением.")
                expect(page.locator(".dialog-cta")).to_have_attribute("aria-disabled","true")
                page.locator(".offer-confirmations input").check()
                expect(page.locator(".dialog-cta")).to_have_attribute("href","https://partner.test/card")
                page.keyboard.press("Escape")
                expect(page.locator("#offerDialog")).to_have_count(0)
                page.locator("#query").fill("неизвестный продукт")
                expect(page.locator(".empty")).to_contain_text("Ничего не найдено")
                page.get_by_role("button", name="Показать все").click()
                expect(page.locator(".offer")).to_have_count(3)
                page.locator('[data-kind="rko"]').click()
                expect(page.locator(".offer")).to_have_count(1)
                page.locator(".offer .cta").click()
                page.locator(".offer-confirmations input").check()
                expect(page.locator(".dialog-cta")).to_have_attribute("href", "https://t.me/clientrkobot?start=offer_2")
                page.keyboard.press("Escape")
                page.locator("#filters").get_by_role("button", name="Все", exact=True).click()
                expect(page.locator(".offer")).to_have_count(3)
                expect(page.locator("#filters").get_by_role("button", name="Все", exact=True)).to_be_focused()
                page.locator(".offer").first.scroll_into_view_if_needed()
                expect(page.locator(".offer-icon img").first).to_have_class("is-loaded")
                check_no_overflow(page)
                page.evaluate("scrollTo(0,0)")
                if width in (390, 1440):
                    page.screenshot(path=str(out / f"{theme}-{width}.png"), full_page=True)
                check_card_alignment(page)
                page.locator("#theme").click()
                other = "dark" if theme == "light" else "light"
                expect(page.locator("html")).to_have_attribute("data-theme", other)
                page.reload()
                expect(page.locator("html")).to_have_attribute("data-theme", other)
                expect(page.locator(".offer")).to_have_count(3)
                check_no_overflow(page)
                check_card_alignment(page)
                # Reproduce real two-MFO layout with different text lengths.
                state["offers"] = [
                    dict(id=5,name="Boostra",provider="Boostra",category="МФО",description="Онлайн-заявка.",benefits=["Заявка онлайн","На карту после одобрения"],mode="direct",url="https://partner.test/loan",loan_check={"new_customer":"required","min_amount":4000,"min_days":5}),
                    dict(id=6,name="MoneyMan",provider="MoneyMan",category="МФО",description="Потребительский заём. Сумма, срок и стоимость зависят от индивидуальных условий договора.",benefits=["Заявка онлайн","Поддержка 24/7","На карту после одобрения"],mode="direct",url="https://partner.test/loan2",loan_check={"new_customer":"required","min_amount":4000,"min_days":5})
                ]
                page.goto(ORIGIN + "/storefront")
                expect(page.locator(".offer")).to_have_count(2)
                check_card_alignment(page)
                check_no_overflow(page)
                page.locator(".offer .cta").first.click()
                expect(page.locator("#offerDialog")).not_to_contain_text("Сумма и срок выше относятся")
                expect(page.locator("#offerDialog")).to_contain_text("Заём от")
                expect(page.locator("#offerDialog")).to_contain_text("Срок займа от")
                expect(page.locator("#offerDialog")).not_to_contain_text("Для участия")
                expect(page.locator("#offerDialog")).to_contain_text("Оценивайте свои финансовые возможности и риски.")
                page.keyboard.press("Escape")
                if width in (390,1440):
                    page.locator("#catalogue").screenshot(path=str(out / f"aligned-catalogue-{other}-{width}.png"))
                state["offers"] = OFFERS
                page.goto(ORIGIN + "/storefront")
                expect(page.locator(".offer")).to_have_count(3)
                if width == 390:
                    state["fail"] = True
                    page.reload()
                    expect(page.locator(".empty")).to_contain_text("Каталог временно недоступен")
                    state["fail"] = False
                    state["offers"] = []
                    page.get_by_role("button", name="Повторить").click()
                    expect(page.locator(".empty")).to_contain_text("Новые предложения скоро появятся")
                    expect(page.locator(".empty a")).to_have_attribute("href", "https://t.me/clientrkobot?start=storefront")
                    expect(page.locator("#consultationLink")).to_be_visible()
                state["offers"] = []
                page.goto(ORIGIN + "/storefront")
                cta = page.locator(".empty .consultation-action")
                expect(cta).to_be_visible()
                expect(cta).to_have_attribute("href", "https://t.me/clientrkobot?start=storefront")
                assert cta.evaluate("""el => {
                    const card=el.parentElement.getBoundingClientRect();
                    const body=el.previousElementSibling.getBoundingClientRect();
                    const button=el.getBoundingClientRect();
                    return button.top >= body.bottom+16 &&
                           Math.abs((button.left+button.right-card.left-card.right)/2)<2 &&
                           button.height>=44 && button.width<=card.width;
                }"""), ("consultation spacing and centering",width,other)
                check_no_overflow(page)
                if width in (390,1440):
                    page.locator(".empty").screenshot(path=str(out / f"consultation-{other}-{width}.png"))
                if width == 390:
                    assert any(e.get("event") == "view" and e.get("source") == "storefront" for e in state["events"]), state["events"]
                    state["offers"] = OFFERS + [dict(id=5,name="Тестовый заём",category="МФО",description="Тест",mode="direct",url="https://partner.test/loan",loan_check={"new_customer":"required","min_amount":3000,"min_days":7,"borrower":"Возраст от 18 лет"})]
                    page.goto(ORIGIN + "/storefront")
                    expect(page.locator(".offer")).to_have_count(4)
                    page.locator("[data-kind=loan]").click()
                    expect(page.locator(".offer .risk-note")).to_have_text("Оценивайте свои финансовые возможности и риски.")
                    expect(page.locator(".offer .risk-note")).to_be_visible()
                    expect(page.locator(".offer")).to_contain_text("Новый клиент")
                    expect(page.locator(".offer")).to_contain_text("3 000")
                    expect(page.locator(".offer")).to_contain_text("7 дней")
                    expect(page.locator(".offer input")).to_have_count(0)
                    assert page.locator(".offer").bounding_box()["height"] < 480
                    page.locator(".offer .cta").click()
                    expect(page.locator("#offerDialog")).to_contain_text("Возраст от 18 лет")
                    expect(page.locator(".dialog-cta")).to_have_attribute("aria-disabled","true")
                    checks=page.locator(".offer-confirmations input")
                    expect(checks).to_have_count(2)
                    checks.nth(0).check()
                    assert page.locator(".dialog-cta").get_attribute("href") is None
                    checks.nth(1).check()
                    expect(page.locator(".dialog-cta")).to_have_attribute("href","https://partner.test/loan")
                    checks.nth(0).uncheck()
                    assert page.locator(".dialog-cta").get_attribute("href") is None
                    assert page.locator("#offerDialog").bounding_box()["height"] <= 900
                    assert page.locator("#offerDialog").evaluate("(el)=>getComputedStyle(el).fontFamily.startsWith('Manrope')")
                    page.screenshot(path=str(out / f"loan-dialog-{other}-{width}.png"))
                    page.keyboard.press("Escape")
                    expect(page.locator(".offer .cta")).to_be_focused()
                    check_no_overflow(page)
                    page.locator(".offer").screenshot(path=str(out / f"loan-card-{other}-{width}.png"))
                    state["offers"] = [dict(OFFERS[0],is_loan=False,loan_check={"new_customer":"unknown","account_rule":"no_active_account","offer_notes":"Первая покупка по карте."})]
                    page.goto(ORIGIN + "/storefront")
                    expect(page.locator(".offer")).to_contain_text("Нет действующего счёта")
                    page.locator(".offer .cta").click()
                    expect(page.locator("#offerDialog")).to_contain_text("Первая покупка по карте.")
                    expect(page.locator("#offerDialog")).not_to_contain_text("условиями займа")
                    checks=page.locator(".offer-confirmations input")
                    expect(checks).to_have_count(2)
                    for i in range(2): checks.nth(i).check()
                    expect(page.locator(".dialog-cta")).to_have_attribute("href","https://partner.test/card")
                    page.keyboard.press("Escape")
                    state["offers"] = OFFERS
                    page.goto(ORIGIN + "/storefront?utm_source=threads")
                    expect(page.locator(".offer")).to_have_count(3)
                    page.locator(".offer").nth(1).locator(".cta").click()
                    page.locator(".offer-confirmations input").check()
                    expect(page.locator(".dialog-cta")).to_have_attribute("href","https://t.me/clientrkobot?start=offer_2_threads")
                    page.keyboard.press("Escape")
                    page.locator(".offer").first.locator(".cta").click()
                    page.locator(".offer-confirmations input").check()
                    expect(page.locator(".dialog-cta")).to_have_attribute("href","https://partner.test/card")
                    page.keyboard.press("Escape")
                    state["offers"]=[dict(OFFERS[0],contact_available=True)]
                    page.goto(ORIGIN+"/storefront?utm_source=tiktok")
                    page.locator(".offer .cta").click()
                    expect(page.locator(".dialog-cta")).to_have_attribute("aria-disabled","true")
                    expect(page.locator(".dialog-contact")).to_have_attribute("aria-disabled","true")
                    page.locator(".offer-confirmations input").check()
                    expect(page.locator(".dialog-cta")).to_have_attribute("href","https://t.me/clientrkobot?start=offer_1_tiktok")
                    expect(page.locator(".dialog-contact")).to_have_attribute("href","https://partner.test/card")
                    page.keyboard.press("Escape")
                assert not errors, errors
                page.close()
                print(f"PASS {theme} {width}px")
        browser.close()


if __name__ == "__main__":
    main()
