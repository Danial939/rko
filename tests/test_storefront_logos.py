import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from app import storefront_logos as logos

class LogoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        logos._cache.clear()

    def test_match(self):
        self.assertEqual(logos.match_brand("Boostra — онлайн-заём"),("domain","boostra.ru"))
        self.assertEqual(logos.match_brand("Дебетовая карта Т-Банк Black"),("bank","tbank"))
        self.assertEqual(logos.match_brand("Умные Наличные"),("domain","smartcash.ru"))
        self.assertEqual(logos.match_brand("Оффер 1",advertiser="MoneyMan"),("domain","moneyman.ru"))
        self.assertIsNone(logos.match_brand("Открытие расчётного счета"))
        self.assertIsNone(logos.match_brand("Boostra и Займер"))
        self.assertIsNone(logos.match_brand("Boostra","tbank"))
        self.assertIsNone(logos.match_brand("https://127.0.0.1/"))
        self.assertEqual(logos.logo_urls(("domain","127.0.0.1")),[])

    async def test_source_order_and_cache(self):
        offer=SimpleNamespace(name="Т-Банк Black",logo_slug="")
        with patch.object(logos,"fetch_png",AsyncMock(side_effect=["","data:image/png;base64,test"])) as fetch:
            self.assertEqual(await logos.suggest_logo(offer),"data:image/png;base64,test")
            self.assertEqual(await logos.suggest_logo(offer),"data:image/png;base64,test")
            self.assertEqual(fetch.await_count,2)
            self.assertTrue(fetch.await_args_list[0].args[0].startswith("https://raw.githubusercontent.com/"))
            self.assertEqual(fetch.await_args_list[1].args[0],"https://logoapi.sh/tbank.ru.png?size=128")

    async def test_unknown_does_not_fetch(self):
        with patch.object(logos,"fetch_png",AsyncMock()) as fetch:
            self.assertEqual(await logos.suggest_logo(SimpleNamespace(name="Unknown",logo_slug="")),"")
            fetch.assert_not_awaited()
