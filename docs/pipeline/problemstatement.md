# App Review Analyst Agent

## Overview / Problem Statement

Turn raw mobile-store feedback (**App Store** and **Play Store**) into a **weekly pulse** that a team can scan in minutes: what users care about, what they actually said, and what to do next. Reviews are already public; the job is to **aggregate, theme, summarize, and deliver** that insight through familiar surfaces — **Google Docs** for the written pulse and **Gmail** for a draft you can send yourself — without hand-rolling credentials or REST wiring.

## End-to-End Flow (definition of "done")

1. **Pull** recent App Store and Play Store reviews for the product (within the constraints below).
2. **Cluster** them into a small set of themes and distill a one-page weekly note.
3. **Publish** that note where stakeholders can read it (Google Docs).
4. **Draft** an email to yourself (or an alias) that contains or links to that pulse (Gmail).

## Goals / Deliverables

- A **weekly one-page pulse** that must include:
  - **Top themes** — what people are talking about most.
  - **Real user quotes** — verbatim snippets from reviews, no invented wording.
  - **Three action ideas** — concrete next steps grounded in the themes.
- **Send yourself a draft email** containing this weekly note (or a clear pointer to it).

## Scope / What Must Be Built

- **Import reviews** from roughly the **last 8–12 weeks**, using whatever fields the export provides (e.g. rating, title, text, date).
- **Group reviews into at most 5 themes** (examples: onboarding, KYC, payments, statements, withdrawals — pick what fits the product).
- **Generate a weekly one-page note** containing:
  - **Top 3 themes** (a subset of the up-to-5 themes, as appropriate).
  - **3 user quotes**.
  - **3 action ideas**.
- **Draft an email** with the note to yourself or an alias.

## Integrations: Google Docs & Gmail via MCP

- Use **MCP (Model Context Protocol) servers** for Google Docs and Gmail — for example, creating/updating the pulse document and creating the draft message.
- **MCP-first, not manual Google API calls**: avoid a bespoke OAuth client plus REST client code as the primary integration path. MCP servers expose tools the agent/app can call, keeping Docs and Gmail consistent with course tooling and avoiding duplicated auth and HTTP plumbing.
- Choose whichever MCP servers or connectors the environment provides for Docs and Gmail.

## Users / Stakeholders

- **Product / Growth** — prioritize fixes and improvements from real signals.
- **Support** — align messaging with what users are actually saying.
- **Leadership** — a one-page health check without drowning in raw reviews.

## Constraints

- **Reviews**: Use **public review exports only** — no scraping behind store logins or ToS-violating automation.
- **Themes**: Maximum **5 themes** for clustering; the written pulse highlights the **top 3**.
- **Length**: Keep the note scannable and **≤250 words** where applicable.
- **Privacy**: **No PII** — no usernames, emails, device IDs, or other identifiable reviewer data in any artifact; quotes must be anonymous / stripped as needed.
