# XEROSHARC: AI product-card preparation

The storefront uses a separate, server-side XEROSHARC adapter. The existing
CRM assistant and TOKENFAST settings are unchanged because the CRM assistant
handles private customer context. Do not copy its context into the public-card
adapter.

## Activation on Railway

1. Open project rko, environment production, service rko, Variables.
2. Create the secret variable XEROSHARC_API_KEY with the key issued by the
   provider. Do not paste the key into a chat, a GitHub file, or browser JS.
3. Deploy the variable change.
4. Open an offer in the Mini App, use "Пересобрать карточку" or paste its RKO
   URL. The editor reports whether the AI selection was validated or fallback
   extraction was used. Selected source facts are visible in advanced settings.

Default model: gpt-6.1-sol (listed on the provider's public website; availability
depends on the key). Override XEROSHARC_MODEL only with an exact model ID
available to that key. The fixed origin is https://xerosharc.site/v1.
XEROSHARC_PROTOCOL defaults to chat_completions. If the provider confirms that
this model requires the Responses API, use responses instead. No extra-high
reasoning is used; the gateway explicitly requests low for GPT models. A real
request with the user's key is required to verify compatibility and balance.

## Data boundary and cost

- Firecrawl and the exact RKO offer matching remain the research stage.
- The model receives verified public page excerpts/reviewed public references,
  and only generic feature types for locally extracted RKO marketing facts.
  The original RKO fact and its numbers remain on the application server.
- No customer records, partner payout or target-action text, tracking markers,
  referral links or credentials are provided to the model.
- The model selects known candidate IDs. The server validates the selection,
  writes short source-backed labels and preserves qualifiers in conditions.
  The AI does not change eligibility, referrals, lead status, or payout.
- No automatic publication. One owner review is retained.
- Only card preparation/rebuild uses this paid adapter, not public visitor
  requests, startup bulk enrichment, or every CRM page load.
- At most two requests concurrently, bounded time and response size, no paid
  automatic retry, six-hour in-process selection cache (up to 128 entries).
- Missing key, insufficient evidence, unsupported model/protocol, rejected
  response, rate limits and connection errors leave the deterministic draft
  available. Do not present fallback or missing data as a successful AI result.

The third-party gateway may process or retain submitted public facts according
to its own policies. It is not OpenAI's official API endpoint. Verify the
provider's terms and model access independently.
