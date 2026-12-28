<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img src="docs/logo-light.svg" alt="Tipoff logo: a price line stepping down to a green dot" width="88">
</picture>

# Tipoff

**An AI agent that monitors prices and sends an alert only when a deal is real**

<a href="https://github.com/me-adityaraj8/tipoff/actions/workflows/tests.yml"><img src="https://github.com/me-adityaraj8/tipoff/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests" width="150"></a> [![Python 3.12+](docs/badges/python.svg)](https://www.python.org) [![LangGraph](docs/badges/langgraph.svg)](https://docs.langchain.com/oss/python/langgraph/overview) [![LangChain](docs/badges/langchain.svg)](https://docs.langchain.com) [![MCP](docs/badges/mcp.svg)](https://modelcontextprotocol.io) [![Langfuse](docs/badges/langfuse.svg)](https://langfuse.com)<br>
[![FastAPI](docs/badges/fastapi.svg)](https://fastapi.tiangolo.com) [![Pydantic](docs/badges/pydantic.svg)](https://docs.pydantic.dev) [![PostgreSQL 17](docs/badges/postgresql.svg)](https://www.postgresql.org) [![Docker](docs/badges/docker.svg)](https://www.docker.com) [![pytest](docs/badges/pytest.svg)](https://docs.pytest.org) [![GitHub Actions](docs/badges/github-actions.svg)](https://github.com/features/actions)

[**Live demo**](https://me-adityaraj8.github.io/tipoff/) &nbsp;•&nbsp; [Architecture](#architecture) &nbsp;•&nbsp; [AI engineering](#ai-engineering) &nbsp;•&nbsp; [Evaluation](#evaluation) &nbsp;•&nbsp; [Getting started](#getting-started) &nbsp;•&nbsp; [Design notes](docs/design.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/tipoff/static/app-dark.webp">
  <img src="src/tipoff/static/app-light.webp" alt="Tipoff's main page: a chat box above two deals. The first, a pair of headphones, is ₹510 under the user's limit and is compared with the prices of two other shops" width="860">
</picture>

<sub>The main page, shown with fictional shops and prices</sub>

</div>

## Overview

Tipoff is a personal AI agent that monitors the prices of products, flights, hotels and events. It runs in the background, examines every listing within the user's limit, and sends an alert only when the listing is what it claims to be. Each alert includes its evidence, and each rejected listing is recorded with the reason.

Ordinary code makes every decision that can be made exactly, such as price, stock, dates and product version. AI agents handle what has to be read, such as the conditions in a product description. Code verifies the facts behind every approval before an alert is sent.

| Evaluation accuracy | False alerts | Automated tests | Running cost |
|:-:|:-:|:-:|:-:|
| **36 of 36** listings | **0**, against 23 by price alone | **More than 1,200** | **₹0** per month |

Accuracy was measured once, on made-up listings. The [evaluation](#evaluation) section describes the method and its limits.

## The problem

A low price does not always mean a good deal. For an iPhone 17 Pro 256GB under ₹1,00,000, a conventional price tracker would send an alert for each of these listings:

| Listing | Price | Finding | Decision |
|---|--:|---|---|
| iPhone 17 Pro 256GB, Deep Blue | ₹98,900 | New and sealed, with a one-year warranty | **Alert** |
| iPhone 17 Pro 256GB | ₹4,299 | First instalment of a ₹1,19,900 total | Rejected by rules |
| iPhone 17 256GB, Black | ₹79,900 | Different model | Rejected by rules |
| iPhone 17 Pro 256GB, Orange | ₹89,900 | Price requires a trade-in | Rejected by AI |

These listings come from the [evaluation set](evals/listings.toml). The last one passes every fixed rule. Only the AI judge, which reads the description, rejects it.

## Features

- **Flexible input.** A watch starts from a sentence such as "iPhone 17 256GB, black, under 85k, only big shops", from a pasted link or from a form.
- **Alerts with evidence.** Each alert shows the checks behind it: the exact version, the shop's own page, the age of its web address and the prices at other shops.
- **Explained rejections.** Every rejected listing is recorded with the reason.
- **Background monitoring.** Checks continue while the page is closed. Alerts arrive on the page, by email or on Telegram.
- **Chat agent.** It starts, changes and explains watches, and asks for approval before it pauses or stops one.
- **No purchases.** Tipoff links to the shop and never buys anything.

Searches for flights, hotels and events need a free SerpApi key. The live demo has none, so it covers products only.

## Architecture

<p align="center">
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="docs/architecture-phone-dark.svg">
  <source media="(max-width: 767px)" srcset="docs/architecture-phone-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <img src="docs/architecture-light.svg" alt="Architecture diagram. A web app and a background worker share one PostgreSQL database. Browsers use the web app, other AI applications read the database over MCP, and the worker sends alerts by email and Telegram. Both parts use open language models on Groq, Langfuse, and the shops and Google.">
</picture>
</p>

The web app and the background worker run separately and share one PostgreSQL database. Both use the external services shown.

Each check passes through five stages, and most checks end before the AI is involved.

| Stage | Action | Decided by |
|---|---|---|
| **Search** | Query Shopify Catalog and seven retailers in parallel, or Google for flights, hotels and events | Code |
| **Compare** | Drop listings that exceed the limit, are out of stock or were judged before | Code |
| **Verify** | Check the exact version, the shop's own page, the age of its web address and the prices at other shops, and record the evidence | Code |
| **Judge** | Read the description together with the evidence | AI, or fixed rules without a key |
| **Alert** | Save the decision, its evidence and the alert in one transaction, then deliver the alert | Code |

## Technology stack

| Layer | Technologies |
|---|---|
| Agent orchestration | [![LangGraph](docs/badges/langgraph.svg)](https://docs.langchain.com/oss/python/langgraph/overview) [![LangChain](docs/badges/langchain.svg)](https://docs.langchain.com) |
| Language models | <a href="https://groq.com"><img src="docs/badges/groq.svg" alt="Groq" align="absmiddle"></a> gpt-oss-120b, gpt-oss-20b and Qwen3.8 27B |
| Access for other AI applications | [![MCP](docs/badges/mcp.svg)](https://modelcontextprotocol.io) |
| Tracing | [![Langfuse](docs/badges/langfuse.svg)](https://langfuse.com) |
| Web app and worker | [![Python 3.12+](docs/badges/python.svg)](https://www.python.org) [![FastAPI](docs/badges/fastapi.svg)](https://fastapi.tiangolo.com) [![Pydantic](docs/badges/pydantic.svg)](https://docs.pydantic.dev) |
| Database and job queue | [![PostgreSQL 17](docs/badges/postgresql.svg)](https://www.postgresql.org) [![Neon](docs/badges/neon.svg)](https://neon.com) |
| Frontend, without a build step | [![HTML, CSS, JS](docs/badges/html-css-js.svg)](https://developer.mozilla.org/en-US/docs/Web) |
| Alerts | [![Telegram](docs/badges/telegram.svg)](https://core.telegram.org/bots) [![Brevo](docs/badges/brevo.svg)](https://www.brevo.com) |
| Tests | [![pytest](docs/badges/pytest.svg)](https://docs.pytest.org) [![GitHub Actions](docs/badges/github-actions.svg)](https://github.com/features/actions) |
| Hosting | [![Docker](docs/badges/docker.svg)](https://www.docker.com) [![Render](docs/badges/render.svg)](https://render.com) |

## AI engineering

### Agent loop

The judge runs on an agent loop written for this project in fewer than 400 lines ([`agent.py`](src/tipoff/agent.py)), and the chat agent reuses its parts. Tool schemas are generated from Pydantic models, and final answers are structured. A malformed tool call gets one chance to be corrected. Every run is limited to eight steps, and every model to a daily number of tokens.

### Multi-agent judge

An alternative judge, built with LangGraph and LangChain, divides the work between specialised agents ([`team.py`](src/tipoff/team.py)). A planner decides what to look up, researchers work in parallel, a judge decides, and a critic can send an approval back once. The setting `TIPOFF_JUDGE=team` selects it. In the evaluation it used more than five times as many tokens as the single agent without a better result, so the single agent is the default.

### Human approval

A watch that is paused or stopped by mistake would miss deals without anyone noticing. The chat agent therefore needs the user's approval for both actions.

<p align="center">
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="docs/approval-phone-dark.svg">
  <source media="(max-width: 767px)" srcset="docs/approval-phone-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/approval-dark.svg">
  <img src="docs/approval-light.svg" alt="Diagram of the chat graph. The model thinks and either answers or calls a tool. Each tool call is checked. If approval is required, the graph saves a checkpoint in PostgreSQL and waits up to seven days for the user's decision before it acts.">
</picture>
</p>

The chat is a LangGraph graph ([`chat_graph.py`](src/tipoff/chat_graph.py)) that stops with `interrupt()` and saves a checkpoint in PostgreSQL. The question survives a closed page and a restarted server for up to seven days. An approval counts once, and only for exactly what was shown. The user's decision never passes through the model, so a listing that manipulates the model can cause a question to be asked, but not a watch to be paused.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/chat-dark.webp">
  <img src="docs/chat-light.webp" alt="The chat starts a watch for a Kindle Paperwhite. Asked to pause two watches, it lists them and waits, with the buttons 'Yes, pause' and 'No, leave it'" width="620">
</picture>
<br>
<sub>The chat agent waiting for approval</sub>
</p>

### Grounded explanations

When a user asks why a listing was or was not reported, the chat agent has to look up the recorded reason before it answers. Code recognises the question, requires the lookup and finds the listing by the price or the shop that the user named. If no such listing was recorded, the agent is told so. Instructions alone were not sufficient: in tests, models skipped the lookup or gave a plausible reason for a listing that Tipoff had never seen.

### Model fallback

The free limits on [Groq](https://groq.com) apply to each model separately. When gpt-oss-120b reaches its limit or is unavailable, gpt-oss-20b and then Qwen3.8 27B continue the same conversation. The main model returns as soon as the provider allows it. The multi-agent judge does not use the backup models.

### Observability

[Langfuse](https://langfuse.com) records the steps, duration, token count and failures of every AI run ([`tracing.py`](src/tipoff/tracing.py)). Only fields on an allow-list are exported, so Langfuse never receives the messages, watches or listings of a live run. Evaluation runs use made-up data and are recorded in full.

### MCP server

Other AI applications, such as Cursor, can query Tipoff over the [Model Context Protocol](https://modelcontextprotocol.io) ([`mcp_server.py`](src/tipoff/mcp_server.py)). Four read-only tools report what is being watched, what was found and why a listing was rejected. The database connection is read-only as well, so PostgreSQL itself refuses any change.

### Protection against prompt injection

Listings are written by strangers and are treated as untrusted input. The judge's tools can only read, and they accept the number of a listing instead of an address. Listings above the user's limit never reach the judge. Its answer contains only a verdict and a reason for each listing, so it cannot change a price or a link.

## Evaluation

The [evaluation set](evals/listings.toml) contains 36 made-up listings: 13 real deals and 23 traps, all within the shopper's limit.

| Method | False alerts | Missed deals | Correct |
|---|:-:|:-:|:-:|
| Price comparison only | 23 | 0 | 13 of 36 |
| Tipoff's checks and fixed rules, without AI | 8 | 0 | 28 of 36 |
| **Single AI judge, gpt-oss-120b (default)** | **0** | **0** | **36 of 36** |
| Multi-agent judge, gpt-oss-120b | 0 | 1 | 35 of 36 |
| Single AI judge, gpt-oss-20b (first backup) | 0 | 1 | 35 of 36 |
| Single AI judge, Qwen3.8 27B (second backup) | 0 | 0 | 36 of 36 |

- **Method.** Each AI judge was scored once, on 27 December 2026. Results can vary slightly between runs.
- **Cost.** The multi-agent judge used 88,551 tokens and the single judge 16,343. The one deal that the multi-agent judge missed is too little evidence to call it less accurate.
- **Scope.** The listings were written by the project's author together with the agent's instructions. They show how Tipoff handles known traps, not how it performs on every real listing.
- **Chat agent.** It handled 13 of 15 made-up messages correctly in its only full run, which predates the approval step. The cause of both failures has since been fixed, and the two messages pass when run on their own, one of them on a backup model. Six further messages ask why something was not reported. On 28 December 2026, gpt-oss-120b answered all six correctly in one run. These messages had guided the development of the lookup.

The rule-based part is free and needs no key. With `--ai` and a free key, the script also scores the AI judges and the chat agent. Both commands need the [development setup](#development).

```bash
uv run evals/score.py
uv run evals/score.py --ai
```

## Reliability and security

| Area | Approach |
|---|---|
| **Job queue** | Workers claim due checks from PostgreSQL with `FOR UPDATE SKIP LOCKED` and a lock that expires. If a worker crashes, another repeats the check. The results of a worker that has lost its lock are discarded |
| **Consistency** | Decisions, evidence, the alert and the time of the next check are saved in one transaction |
| **Alert delivery** | Each channel retries independently with exponential backoff, so a Telegram outage neither delays nor repeats an email |
| **Data isolation** | All access to personal data goes through `store.of(person)`, which finds only that person's rows |
| **Sign-in** | Passwords are hashed with scrypt, and session cookies and email links are stored only as hashes. After ten wrong passwords, an account accepts no further attempts for 15 minutes |
| **Web requests** | Every address must be public, is checked again after each redirect, and is the exact address that Tipoff connects to. This prevents server-side request forgery. Tipoff also follows `robots.txt` |
| **Browser** | A strict Content-Security-Policy allows only Tipoff's own scripts |
| **Data retention** | Prices from Shopify Catalog are deleted after 10 minutes and titles after 24 hours, as Shopify's rules require |

The [design notes](docs/design.md) explain the reasons for these decisions, their costs and what happens when each part fails.

## Getting started

### Run Tipoff with Docker

Git and [Docker](https://docs.docker.com/get-started/get-docker/) are the only requirements. No keys or accounts are needed.

```bash
git clone https://github.com/me-adityaraj8/tipoff.git && cd tipoff
docker compose up -d --wait
```

A fictional product page, the practice shop, demonstrates an alert in about a minute:

1. Open http://127.0.0.1:8321, choose **Watch the practice shop** and then **Start watching**.
2. Open http://127.0.0.1:8321/practice/lamp, lower the price and choose **Change the page**.
3. Return to the watch and choose **Check now**. The alert appears under **Deals**.

`docker compose down` stops Tipoff and keeps the watches. If it does not start, `docker compose logs` shows the cause.

### Turn on the AI and other features

All settings are optional. Copy [.env.example](.env.example) to `.env`, fill in the settings for the features needed, and run the start command again.

| Feature | Settings | Cost |
|---|---|---|
| AI judge and chat | `TIPOFF_AI_KEY` from [Groq](https://console.groq.com/keys) | [Free, with daily limits](https://console.groq.com/docs/rate-limits) |
| Tracing | `TIPOFF_LANGFUSE_PUBLIC_KEY` and `TIPOFF_LANGFUSE_SECRET_KEY` from [Langfuse](https://cloud.langfuse.com) | [Free for 50,000 steps a month](https://langfuse.com/pricing) |
| Flights, hotels and events | `TIPOFF_SERPAPI_KEY` from [SerpApi](https://serpapi.com) | [Free for 250 searches a month](https://serpapi.com/pricing) |
| Telegram alerts | `TIPOFF_TELEGRAM_TOKEN` and `TIPOFF_TELEGRAM_CHAT_ID` | Free |
| Email alerts | The `TIPOFF_SMTP_` settings and `TIPOFF_EMAIL_TO` | Depends on the email provider |

### Connect an AI application

Any application that supports the Model Context Protocol can answer questions from Tipoff's data. It needs [uv](https://docs.astral.sh/uv/getting-started/installation/) and a running Tipoff database. Most applications accept this entry in their MCP settings, with the path to the cloned repository:

```json
{
  "mcpServers": {
    "tipoff": {
      "command": "uv",
      "args": ["--directory", "/path/to/tipoff", "run", "tipoff", "mcp"]
    }
  }
}
```

The server runs locally, opens no port and cannot change anything. The connected application's AI can read the watches and what was found. The hosting guide explains how to [connect to a hosted copy](docs/hosting.md#connect-an-ai-application-to-a-hosted-copy).

## Deployment

The live demo runs entirely on free plans.

| Service | Role |
|---|---|
| [Render](https://render.com) | Runs the web app and the background checks, and deploys `main` once the tests pass |
| [Neon](https://neon.com) | Hosts the PostgreSQL database |
| [GitHub Pages](https://docs.github.com/en/pages) | Serves a front page that is always available and wakes the app, which sleeps when idle |
| [GitHub Actions](https://github.com/features/actions) | Runs the tests and additional rounds of checks |
| [cron-job.org](https://cron-job.org) | Visits the app every two hours, so that due checks run |

The [hosting guide](docs/hosting.md) covers a private copy behind a password and a public one with sign-up.

## Development

Development also requires [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
docker compose stop page worker  # if Tipoff is already running in Docker
docker compose up -d --wait db   # start only the database
uv run tipoff                    # run Tipoff from the source code
uv run pytest                    # run all tests
```

The tests use a real PostgreSQL database and stand-ins for every external service, so they need no keys and no internet connection. The [end-to-end test](tests/test_end_to_end.py) restarts Tipoff, breaks the shops and lets two workers compete. On every push to `main`, GitHub Actions runs all tests. It also starts the complete Docker setup and confirms that the worker finds a deal by itself.

<details>
<summary><b>Project structure</b></summary>

| File in `src/tipoff/` | Responsibility |
|---|---|
| `understand.py` | Turns a sentence into exact criteria, without AI |
| `checks.py` | Runs one check from start to end, and the recurring background jobs |
| `finder.py`, `sources/` | Search Shopify Catalog, the retailers, Google and single pages |
| `matching.py`, `evidence.py`, `investigate.py` | Verify a listing and record the evidence |
| `drops.py` | Interprets price history: the usual price, real drops and what counts as news |
| `agent.py`, `judge.py`, `chat.py` | The agent loop, the judge and the chat agent |
| `chat_graph.py` | The chat as a LangGraph graph that waits for approval |
| `team.py` | The multi-agent judge, built with LangGraph and LangChain |
| `tracing.py` | Decides what Langfuse receives from an AI run |
| `mcp_server.py` | The tools for other AI applications |
| `rules.py`, `trip_rules.py` | The fixed rules used without AI |
| `store.py` | The database and the job queue |
| `web.py`, `accounts.py`, `static/` | The web app, sign-in and the page |

</details>

## Limitations

- **Shared free limits.** Each of the three models accepts 100 requests and 200,000 tokens a day. This allows roughly 100 chat messages a day for all users together, and the judge shares the same limits. When they are used up, the chat pauses and listings that need the AI judge wait for a later check.
- **No accuracy figure for real shops.** Shopify's rules limit the use of its data for testing AI, so the evaluation uses made-up listings.
- **Trip searches.** Searches for flights, hotels and events have been tested only with responses in the format that SerpApi documents, not with the live service.
- **Shop coverage.** Tipoff searches Shopify Catalog and seven retailers: Apple, Vijay Sales, Poorvika, Reliance Digital, Decathlon, Nike and MD Computers. A pasted link works if the page publishes its price as structured data. On 24 December 2026, Amazon.in, Flipkart, Croma and IKEA did not.
- **Scale.** Tipoff is designed for a small group. It uses Shopify's example profile, which is intended for trials, so wider use requires Shopify's agreement.

<details>
<summary><b>Further limitations</b></summary>

- **Dates.** Flights and hotels need exact dates.
- **Google Flights links.** They do not contain the cities, so Tipoff asks for them.
- **Trustworthiness of shops.** An old web address and a plausible price are good signs, not proof. Reviews of an unfamiliar shop should be read before paying.
- **Event prices.** Google's event results contain no prices, so Tipoff opens the ticket page and reports when it cannot read one. On 25 December 2026, pages from District and AllEvents could be read. BookMyShow allowed some pages, but at times refused one for a large festival.
- **Search results.** Shopify's search returns its 20 best matches.
- **Price history.** Shopify's rules do not allow prices from Shopify Catalog to be kept, so small shops have no chart. Retailers, pasted links, flights and named hotels do.
- **Timing on free hosting.** A check can be up to two hours late.
- **Personal computers.** Checks stop while the computer sleeps and catch up when it wakes.

</details>

## Documentation

- [Design notes](docs/design.md): decisions, their costs and failure handling
- [Hosting guide](docs/hosting.md): private and public deployment on free plans
- [Settings](.env.example): the available options, with explanations
- [Evaluation set](evals/listings.toml): the listings, the correct decisions and the reasons
