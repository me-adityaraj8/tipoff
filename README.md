<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img src="docs/logo-light.svg" alt="Tipoff's logo: a price line stepping down to a green dot" width="88">
</picture>

# Tipoff

**An AI agent that watches prices and speaks up only when a deal is real.**

<a href="https://github.com/me-adityaraj8/tipoff/actions/workflows/tests.yml"><img src="https://github.com/me-adityaraj8/tipoff/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests" width="150"></a> ![Python 3.12+](docs/badges/python.svg) ![LangGraph](docs/badges/langgraph.svg) ![LangChain](docs/badges/langchain.svg) ![MCP](docs/badges/mcp.svg) ![Langfuse](docs/badges/langfuse.svg)

![FastAPI](docs/badges/fastapi.svg) ![Pydantic](docs/badges/pydantic.svg) ![PostgreSQL 17](docs/badges/postgresql.svg) ![Docker](docs/badges/docker.svg) ![HTML, CSS, JS](docs/badges/html-css-js.svg) ![pytest](docs/badges/pytest.svg)

![GitHub Actions](docs/badges/github-actions.svg) ![Render](docs/badges/render.svg) ![Neon](docs/badges/neon.svg) ![Telegram](docs/badges/telegram.svg) ![Brevo](docs/badges/brevo.svg)

[**Try it live**](https://me-adityaraj8.github.io/tipoff/) &nbsp;•&nbsp; [Run it yourself](#run-it-yourself) &nbsp;•&nbsp; [How it works](#how-it-works) &nbsp;•&nbsp; [Results](#results) &nbsp;•&nbsp; [Design notes](docs/design.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/tipoff/static/app-dark.webp">
  <img src="src/tipoff/static/app-light.webp" alt="Tipoff's page. Headphones are ₹510 under the shopper's limit, compared with what two big shops ask" width="860">
</picture>

<sub>The shops and prices in this picture are made up.</sub>

</div>

## A low price isn't always a deal

You want an iPhone 17 Pro 256GB for under ₹1,00,000. All of these are, so a normal price tracker would send you every one:

| Listing | Price | The catch | Tipoff |
|---|--:|---|---|
| iPhone 17 Pro 256GB, Deep Blue | ₹98,900 | None. New, sealed, one year of warranty | ✅ Tells you |
| iPhone 17 Pro 256GB | ₹4,299 | That's the first of 24 payments | 🚫 Stays quiet |
| iPhone 17 256GB, Black | ₹79,900 | Not the Pro | 🚫 Stays quiet |
| iPhone 17 Pro 256GB, Orange | ₹89,900 | Only if you hand in your old phone | 🤖 Needs the AI to read it |

They come from Tipoff's [test set](evals/listings.toml). Fixed rules catch the middle two. The last one fools them, and that's the job of the AI.

## What you get

- **Say what you want in your own words.** "iPhone 17 256GB, black, under 85k, only big shops." Or paste a link, or fill in a form.
- **Alerts you can check.** Every deal comes with its evidence: the exact version, the shop's own page, how old its web address is, and what other shops ask.
- **Reasons for the silence.** Everything it turned down is listed, with why.
- **Nothing to keep open.** Checks run in the background. Alerts reach you on the page, on Telegram or by email.
- **A chat to manage it,** once the AI is on. "Make that 90k." "Why didn't you tell me about the cheaper one?" Before it pauses or stops a watch, it asks you.

It watches products, flights, hotels and events. It never buys anything. The live site watches products only. Its AI runs on a free plan that everyone shares, with three models that take over from each other. On a very busy day all three can run out. Then the chat pauses, and listings the AI should judge wait for a later check.

## How it works

```mermaid
flowchart TD
    you([A sentence, a link or a form]) --> watch[(Watch, saved in Postgres)]
    watch -->|every few hours, or daily for trips| search[Search<br/>Shopify's catalog and 7 big shops,<br/>or Google for trips]
    search --> compare{{Compare<br/>within the limit, in stock, new to us?}}
    compare -->|no| quiet[Stay quiet]
    compare -->|yes| verify{{Verify<br/>exact version, the shop's own page,<br/>age of its address, other shops' prices}}
    verify -->|a check fails| reason[Turn it down, with the reason]
    verify -->|evidence| judge{{Judge<br/>AI, or simple rules without a key}}
    judge -->|not a deal| reason
    judge -->|deal| alert[Alert, with its evidence<br/>page, Telegram, email]
```

Plain code decides whatever can be decided exactly: prices, limits, dates and stock. The AI only gets what has to be read. Most checks end before that, so they cost nothing.

### When it needs your yes

If the AI got a pause or a stop wrong, you'd miss deals without noticing. So the chat, a [LangGraph](https://langchain-ai.github.io/langgraph/) graph, stops there and asks you:

```mermaid
flowchart TD
    message([Your message]) --> think[Think<br/>the AI picks its next step]
    think -->|answer| reply([Reply])
    think -->|tool| check{{Check<br/>does this need a yes?}}
    check -->|no| act[Act]
    check -->|yes| confirm[[Confirm<br/>saved in Postgres until you answer]]
    confirm -->|your yes or no| act
    act --> think
```

The question survives a closed page and a restarted server, for up to a week. The AI never gets to answer it, so a listing that tricks the AI can only get a question asked.

## Engineering highlights

| Part | How it's built |
|---|---|
| **Agent loop without a framework** | Under 400 lines in [`agent.py`](src/tipoff/agent.py): typed tools, structured answers, a second try after a garbled tool call, a step limit and a daily token limit. The judge runs on it, and the chat uses its parts |
| **A team of agents, with LangGraph** | In [`team.py`](src/tipoff/team.py), a planner decides what to look up, researchers work side by side, a judge decides, and a critic can send an approval back once. `TIPOFF_JUDGE=team` turns it on |
| **A person decides, with LangGraph checkpoints** | In [`chat_graph.py`](src/tipoff/chat_graph.py), the chat stops with `interrupt()` and saves a checkpoint in Postgres. A yes counts once, and only for exactly what was shown. Shop results are taken out before saving, because Shopify allows keeping prices for only 10 minutes |
| **Backup models** | Free limits are counted per model. When one is used up or not working, the next takes over, even mid-conversation, and the first gets its turn back when its provider says so |
| **Every AI run traced, without anyone's words** | With [Langfuse](https://langfuse.com), in [`tracing.py`](src/tipoff/tracing.py): each request, tool, token count and failure. A list of what may leave keeps messages, watches and listings here. Only scoring, where everything is made up, sends the text too |
| **An MCP server for other AI apps** | In [`mcp_server.py`](src/tipoff/mcp_server.py), four tools let an app such as Cursor ask what Tipoff is watching and why it stayed quiet. They can only read, and Postgres itself refuses anything else |
| **Built for hostile listings** | Strangers write the listings, and some may try to trick the AI. The judge's tools can only read, and code checks its answer, so it can't approve a price over your limit or change a link |
| **Postgres as the job queue** | Workers claim checks with `FOR UPDATE SKIP LOCKED` and a lock that runs out. If one crashes, another repeats the check. Decisions and their alert are saved in one transaction |
| **Alerts that retry** | Each channel backs off on its own, so a Telegram outage doesn't delay or repeat an email |
| **Accounts kept apart** | All of a person's data goes through `store.of(person)`, which only finds their rows |
| **Hosted for free** | The page is on Render, the database on Neon, and the checks run on GitHub Actions and whenever a free timer wakes the page |

[The design notes](docs/design.md) explain the reasons, what each choice costs, and what happens when something breaks.

## Results

The test set has 36 made-up listings, all within the shopper's price: 13 real deals and 23 traps.

| | Wrong alerts | Missed deals | Judged right |
|---|:-:|:-:|:-:|
| Comparing prices only | 23 | 0 | 13 of 36 |
| Tipoff's checks and rules, without AI | 8 | 0 | 28 of 36 |
| **With the AI judge, one agent** | **0** | **0** | **36 of 36** |
| With the AI judge, a team | 0 | 1 | 35 of 36 |

The AI is the free gpt-oss-120b, scored once on 27 December 2026. Another run can come out slightly different.

When its free limit is used up, a backup model answers instead. On the same listings, gpt-oss-20b got 35 of 36 right and Qwen3.8 27B all 36, both without a wrong alert.

**The team wasn't better than one agent.** It missed one real deal, a pre-owned PS5, and used 88,551 tokens where one agent used 16,343. That's over five times as much, so one agent is the default. A single miss in one run is too little to call the team worse.

The chat understood 13 of 15 made-up messages in its first run. The two it missed were changes to an existing watch. I've since fixed what caused that, and both work now: one with the same model, the other with its smaller sister, gpt-oss-20b. I haven't repeated the whole run since the chat learned to ask first.

I wrote the listings myself, together with the agent's instructions, so they show how Tipoff handles traps I know about, not every trap there is. To repeat this for free, set up [the code](#work-on-the-code) and run `uv run evals/score.py`. With `--ai` and a free key it also scores both AI judges and the chat, and shows how much of the free limit each one uses. If Langfuse is set up, you can open each of those runs there and read it step by step.

## Run it yourself

You only need [Docker](https://docs.docker.com/get-started/get-docker/). No keys, no accounts.

```bash
git clone https://github.com/me-adityaraj8/tipoff.git && cd tipoff
docker compose up -d --wait
```

Open http://127.0.0.1:8321 and choose **Watch the practice shop**, a pretend product page. Lower its price, press **Check now**, and your first alert appears.

`docker compose down` stops it and keeps your watches. If it won't start, `docker compose logs` says why.

### Turn on the AI, trip searches and alerts

All of these are optional. Copy [.env.example](.env.example) to `.env`, fill in what you want, and run `docker compose up -d --wait` again.

| To turn on | Set | Cost |
|---|---|---|
| The AI judge and the chat | `TIPOFF_AI_KEY`, from [Groq](https://console.groq.com/keys), which runs open models such as gpt-oss-120b | [Free, with a daily limit](https://console.groq.com/docs/rate-limits) |
| A record of every AI run | `TIPOFF_LANGFUSE_PUBLIC_KEY`, `TIPOFF_LANGFUSE_SECRET_KEY`, from [Langfuse](https://cloud.langfuse.com) | [Free for 50,000 steps a month](https://langfuse.com/pricing) |
| Flights, hotels and events | `TIPOFF_SERPAPI_KEY`, from [SerpApi](https://serpapi.com) | [Free for 250 searches a month](https://serpapi.com/pricing) |
| Telegram alerts | `TIPOFF_TELEGRAM_TOKEN`, `TIPOFF_TELEGRAM_CHAT_ID` | Free |
| Email alerts | The `TIPOFF_SMTP_` settings, `TIPOFF_EMAIL_TO` | Your email account's |

### Ask Tipoff from another AI app

Any app that speaks [MCP](https://modelcontextprotocol.io) can use Tipoff's data to answer questions such as "why haven't I heard about the iPhone?" It needs [uv](https://docs.astral.sh/uv/getting-started/installation/) and Tipoff's database running. Most apps take this in their MCP settings, with the folder where you put Tipoff:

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

It runs on your computer, opens no port and can't change anything. The app's AI does get to see your watches and what was found. For the data of a hosted Tipoff, see the [hosting guide](docs/hosting.md#ask-a-hosted-tipoff-from-another-ai-app).

To put it online, for yourself or for people who sign up, follow the [hosting guide](docs/hosting.md).

### Work on the code

You also need [uv](https://docs.astral.sh/uv/getting-started/installation/). If Tipoff is already running, stop that copy first with `docker compose stop page worker`.

```bash
docker compose up -d --wait db   # only the database
uv run tipoff                    # Tipoff, straight from the code
uv run pytest                    # more than 1,200 tests
```

The tests use a real Postgres, and stand-ins for the AI, Langfuse, Google, the shops, Telegram and email. So they're free and need no internet. [One of them](tests/test_end_to_end.py) restarts Tipoff, breaks the shops, and lets two workers compete.

<details>
<summary><b>What's in each file</b></summary>

| In `src/tipoff/` | |
|---|---|
| `understand.py` | Turns a sentence into exact criteria, without AI |
| `checks.py` | One check from start to end, and the jobs that repeat in the background |
| `finder.py`, `sources/` | Where it looks: Shopify's catalog, big shops, Google, and single pages |
| `matching.py`, `evidence.py`, `investigate.py` | The checks on one listing, and what each of them found |
| `drops.py` | Price history: what's usual, what's a real drop, and what's news |
| `agent.py`, `judge.py`, `chat.py` | The agent loop, and the two agents that use it |
| `chat_graph.py` | The chat as a graph that can wait for a yes, built with LangGraph |
| `team.py` | The judge as a team of agents, built with LangGraph and LangChain |
| `tracing.py` | What Langfuse gets to see of an AI run, and what it doesn't |
| `mcp_server.py` | What other AI apps can ask Tipoff |
| `rules.py`, `trip_rules.py` | The simple rules that the judge has to beat |
| `store.py` | The database, which is also the job queue |
| `web.py`, `accounts.py`, `static/` | The page, and signing in |

The page is plain HTML, CSS and JavaScript, with no build step.

</details>

## What it can't do yet

- **Chat with many people a day.** Each of the three free models takes 100 requests and 200,000 tokens a day. A message needs two or three requests and about 5,500 tokens, so that's roughly 100 messages, and the judge shares them.
- **Show how well the AI judges real shops.** Its score comes from made-up listings, because Shopify limits using its data to test AI.
- **Promise that live searches for trips work.** They're tested with answers in the form that SerpApi documents, but nobody has run them with a real key yet.
- **Read every shop.** It searches Shopify's catalog and seven big shops: Apple, Vijay Sales, Poorvika, Reliance Digital, Decathlon, Nike and MD Computers. A link works if its page states the price in the standard way. Amazon.in, Flipkart, Croma and IKEA didn't on 24 December 2026.
- **Serve a crowd.** It searches with Shopify's example profile, which is meant for trying things out, so ask Shopify first. The free plans it runs on are small, too.

<details>
<summary><b>More limits</b></summary>

- **Be flexible about days.** A flight or a hotel needs exact ones.
- **Read Google Flights' own links.** They don't show the cities, so Tipoff asks you for them.
- **Prove that a shop is honest.** An old web address and a matching price are good signs, not a promise. Look for reviews before you pay a shop you don't know.
- **Always know what a ticket costs.** Google's event results don't say, so Tipoff opens the ticket page, and tells you when it can't read a price there. On 25 December 2026, pages from District and AllEvents worked. BookMyShow let Tipoff read some pages, but at times refused one for a big festival.
- **See every offer.** Shopify's search returns its 20 best matches.
- **Chart prices from small shops.** Shopify's rules don't allow keeping them. Big shops, pasted links, flights and named hotels get a chart.
- **Check to the minute on free hosting.** A timer wakes the hosted page every 2 hours, so a check there can be up to 2 hours late.
- **Check while your computer is asleep.** It catches up when it wakes. On a server that's always on, this doesn't happen.

</details>
