---
name: Bondarev Finance
description: Personal financial-product storefront with a restrained, trust-first Apple-inspired visual language.
colors:
  canvas: "#ffffff"
  surface: "#f5f5f7"
  ink: "#1d1d1f"
  muted: "#626268"
  line: "#dedee3"
  action: "#0066cc"
  button: "#0071e3"
  dark-canvas: "#101012"
  dark-surface: "#1b1b1e"
  dark-card: "#202023"
  dark-ink: "#f5f5f7"
  dark-muted: "#aaaab1"
  dark-line: "#353539"
  dark-action: "#80bfff"
typography:
  body:
    fontFamily: "Manrope, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "16px"
    lineHeight: 1.5
  card-title:
    fontSize: "25px"
    lineHeight: 1.15
  caption:
    fontSize: "14px"
rounded:
  mark: "9px"
  control: "14px"
  card: "24px"
  hero: "30px"
  pill: "99px"
spacing:
  card: "26px"
  grid: "16px"
  section: "76px"
components:
  primary-action:
    backgroundColor: "{colors.button}"
    textColor: "{colors.canvas}"
    rounded: "{rounded.pill}"
    padding: "13px 23px"
  product-card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.card}"
    padding: "26px"
---

# Bondarev Finance — design system

## Overview
Personal financial-product catalogue, not a bank or a generic SaaS landing page. Preserve the approved BF monogram, name, light/dark themes and product-led layout. The visual north star is Apple's restrained consumer storefront, adapted to a Russian-speaking financial audience. The bundled Awesome DESIGN.md Apple analysis is a static reference, not a claim of affiliation or a copy of Apple's site. Reference 21st.dev for suitable interaction patterns; adapt to our own brand and native HTML/CSS/JS.

## Colors
Neutral white, pearl-grey and near-black surfaces. One action blue for links and primary calls to action. Bank marks retain their authorized original colors; no additional decorative accent palette. Every new component supports system theme and explicit user selection. Check text contrast in both modes.

## Typography

- Public storefront font: Manrope variable (200–800), self-hosted with SIL OFL 1.1; system sans-serif fallback only. Use Manrope for all public-facing text and controls.
Use Manrope across all storefront headings, body copy, navigation and controls; use the system-native stack only as a fallback. Use a single strong page headline, compact headings for product cards and readable condition text. Keep hierarchy through scale and weight rather than decorations. Improve tight tracking where necessary; avoid clipping Russian text or long bank names.

## Layout
Source: app/miniapp/storefront.html. Current desktop width is 1180px, with 64px combined side gutter; breakpoints 850px and 580px. Product cards use three, two or one columns. Cards have equal height across the visible catalogue at all breakpoints and aligned primary actions within each row. Saved benefits wrap without clipping. One or two desktop cards are centered, with a maximum width of 440px each. Keep existing brand and visual identity during refinement. Prioritize a fast route to the catalogue, clear search and category filters. Test widths 320, 390, 768, 1024 and 1440px; ensure keyboard navigation and 44px touch targets. Do not add gratuitous sections.

## Elevation & Depth
Keep the product illustration as the visual focal point. Reduce UI chrome shadows rather than adding nested decorative containers. Motion is brief and purposeful, with reduced-motion support. No continuous ambient animation.

## Shapes
Preserve the rounded BF mark, compact pill actions, and the current soft hero and product tiles. Do not wrap every fragment in another card.

## Components
- Navigation: BF identity, concise section links, icon-only search and theme controls with accessible names.
- Product card: provider, optional approved raster bank logo, public name, factual description, verified benefits, compact offer-specific requirements and a clearly labeled action. Full conditions and confirmation are in a separate dialog.
- Catalogue: search, pressed-state category filters, loading/error/empty states, real published records only.
- Private Mini App: task-first, compact editor and inquiry list. Do not apply a marketing layout to CRM forms.
- Public cards must never expose partner reward, private notes, customer data or unapproved claims.

## Do's and Don'ts
- Apply Taste / Design Taste Frontend for visual direction; Frontend UI Engineering for implementation; Impeccable for critique, audit and polish; Awesome DESIGN.md for reference tokens. Use High-End Visual Design and Minimalist UI selectively where compatible with the approved style.
- Before a visual edit, inspect existing code and preserve accepted identity. Check mobile, desktop, both themes, keyboard focus, loading/empty/error states, and real long product names. Record what was actually tested; do not claim a visual audit from syntax checks alone.
- Keep existing aiohttp and native HTML stack unless a concrete requirement justifies a migration. Avoid gratuitous libraries, fake bank logos, stock filler, decorative gradients and generic dashboard-like marketing.
- Use GitHub review and CI before publication; Railway for deployment status and bounded logs. Protect the persistent volume and never commit real CRM databases.

## Mini App workspace redesign
- Use the existing BF neutral palette, one blue action accent, compact typography and shared controls throughout all five sections. The desktop workspace uses a left navigation rail; mobile retains thumb-friendly bottom navigation. Both themes are supported.
- Offer studio: private CRM names are primary for recognition; public titles remain visibly separate. Show summary counts, text search, category/status filters and 12 cards per page. Never put internal titles or partner economics into public previews automatically.
- Editor: live customer-look card, actual selected logo when available, independent light/dark preview, separate source evidence, explicit draft/publish actions. The preview must not navigate away or create a lead.
- Source enrichment: match exact product identity and RKO UUID/full catalog title, retain official-source URL and reference check date privately, and leave unverifiable claims blank. Automatic enrichment touches only unchanged generated drafts. Publishing requires explicit owner confirmation of verified conditions and permission; an official source link is recommended but optional for manually reviewed offers; never treat an active campaign as permission to advertise.
- Public catalogue motion is brief viewport-entry motion, with no delayed visibility, no infinite animation and a reduced-motion fallback.

- Unified offers workspace: no duplicate storefront list. Start from the existing CRM offer name, with publication status and two clear actions (edit CRM offer, add/change website card). Keep filters and pagination stable on returning from the editor. Put infrequent batch operations behind a disclosure. Public settings reuse the saved CRM relationship and link rather than asking for the same data again.
