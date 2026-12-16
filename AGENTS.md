# Project guidance

Read DESIGN.md before storefront and Mini App interface work. Use relevant available skills, not every skill indiscriminately: Taste for visual direction, Impeccable for audit/polish, Awesome DESIGN.md for named references, Frontend UI Engineering for accessible implementation. Read the actual skill instructions before applying them. Respect the approved BF identity and Apple-inspired minimalism; use 21st.dev as a reference without implying third-party components were installed.

GitHub is the source of truth; test changes before merging to main. Railway production uses the persistent volume at /app/data. Never commit CRM databases, tokens, customer data or private partner conditions. No unnecessary stack migration or additional agents. Work on the storefront first; FCN is deferred. Do not publish unverified offers or financial claims. Clearly distinguish source review, automated tests, live HTTP checks and actual rendered visual validation.

When Napkin is available, curate the local `.claude/napkin.md` at session start. Record only reusable engineering rules, keep notes short, never put customer data, credentials, private commercial terms or identifying details into the runbook. Do not commit the local runbook. Use the existing tests and deploy verification rather than relying on remembered success.

## Required visual release check

For every storefront UI change, apply the Impeccable audit/layout guidance and inspect the rendered page, not just syntax. Run the existing full-page browser suite at 320, 390, 768, 1024 and 1440 px in both themes. Verify card sizes and CTA baselines against unequal real-world text lengths, mobile overflow, sticky navigation, filters, keyboard focus, dialogs and empty/error states. Inspect responsive screenshots when accessible. After deployment verify the public rendered site; report any checks that could not be performed. Do not mark visual work complete solely on unit or syntax test success.
