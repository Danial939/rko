"""Firecrawl API and one-time runtime check; no real credits used by CI."""
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
import httpx
from sqlalchemy.ext.asyncio import create_async_engine
from app import storefront, storefront_sources as sources


class FirecrawlTests(unittest.IsolatedAsyncioTestCase):
    async def test_response_and_payload(self):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.return_value = httpx.Response(200, json={"success":True,"data":{"web":[{"url":"https://example.test/terms","title":"Test","description":"Terms"},{"url":"https://example.test:bad/","title":"Invalid"}]}}, request=httpx.Request("POST","https://api.firecrawl.dev/v2/search"))
        with patch.dict("os.environ",{"FIRECRAWL_API_KEY":"synthetic"}), patch.object(sources.httpx,"AsyncClient",return_value=client):
            results,status=await sources.firecrawl_search("Test")
            self.assertEqual(status,"found")
            self.assertEqual(len(results),1)
            self.assertEqual(client.post.call_args.kwargs["json"]["sources"],["web"])
            self.assertEqual(client.post.call_args.kwargs["json"]["country"],"RU")
            for code,expected in [(401,"unauthorized"),(402,"quota"),(429,"rate_limited")]:
                client.post.return_value=httpx.Response(code)
                self.assertEqual(await sources.firecrawl_search("Test"),([],expected))

    async def test_probe_runs_once_without_crm_data(self):
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            with patch.dict("os.environ",{"FIRECRAWL_API_KEY":"synthetic"}),patch.object(storefront.db,"engine",engine),patch.object(sources,"firecrawl_search",AsyncMock(return_value=([{"url":"https://docs.firecrawl.dev/"}],"found"))) as query:
                await storefront.probe_firecrawl_once()
                await storefront.probe_firecrawl_once()
                query.assert_awaited_once_with("site:docs.firecrawl.dev Firecrawl search API",limit=1,country="US")
        finally:
            await engine.dispose()
