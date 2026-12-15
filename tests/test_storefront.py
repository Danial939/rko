"""Smoke tests for the public boundary using synthetic records only."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import storefront


class StorefrontTests(unittest.IsolatedAsyncioTestCase):
    def test_https_links(self):
        for value in ("javascript:alert(1)", "http://example.test", "https://user:pass@example.test", "//example.test", ""):
            self.assertEqual(storefront.safe_url(value), "")
        self.assertEqual(storefront.safe_url("https://example.test/offer"), "https://example.test/offer")

    async def test_only_published_direct_offers_and_public_fields(self):
        def offer(i, url="https://example.test/offer"):
            return SimpleNamespace(id=i, name=f"Test {i}", lead_type="Test",
                referral_url=url, partner_reward=999, client_payout=123, owner_id=101)
        offers = [offer(1), offer(2), offer(3), offer(4, "javascript:alert(1)")]
        saved = {
            1: {"published": True, "mode": "direct", "description": "Public text"},
            2: {"published": False, "mode": "direct", "description": "Hidden"},
            3: {"published": True, "mode": "assisted", "description": "Not ready"},
            4: {"published": True, "mode": "direct", "description": "Invalid link"},
        }
        with patch.object(storefront.settings, "owner_telegram_id", 101), \
             patch.object(storefront, "rows", AsyncMock(return_value=saved)), \
             patch.object(storefront.db, "list_offers", AsyncMock(return_value=offers)):
            response = await storefront.public_offers(None)
        data = json.loads(response.text)
        self.assertEqual([x["id"] for x in data], [1])
        self.assertEqual(set(data[0]), {"id", "name", "category", "description", "mode", "url"})
        self.assertEqual(response.headers["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()
