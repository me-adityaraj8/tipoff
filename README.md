# Tipoff

An AI agent that watches the prices of products, flights, hotels and events, and speaks up only when a deal is real.

![Tipoff's page: headphones and a flight within the shopper's price, each compared with other shops or past prices](docs/page.png)

*The prices and shops in this picture are made up.*

Ask a normal price tracker for an iPhone 17 Pro under ₹1,00,000 and it can send you phone cases, first instalments and second-hand phones. They all cost less than ₹1,00,000, so it did its job.
Tipoff reads each cheap listing first, like a careful friend would, and says why it turned the others down.

- **Start it your way.** Say it ("iPhone 17 256GB, black, under 85k, only big shops"), paste a link, or fill in a form. It shows how it understood you before you start.
- **It checks before it speaks.** Is it the exact model, size and colour? New? In stock? Does the shop's own page ask the same price? How old is the shop's web address? What do big shops ask?
- **It shows its work.** Every deal lists the checks it passed. Everything it turned down is there too, with the reason.
- **It works while you're away.** Checks run in the background, with no page open. Alerts go to the page, Telegram or email.
- **Manage it by chatting,** once the AI is on. "Make that 90k." "Why didn't you tell me about the cheaper one?"

On its first run with my own watch, it took back a deal that an earlier version had recommended: the shop's web address was 9 months old, and it asked far less than any big shop.

It never buys anything. It sends you the link.

| It watches | You give it | It tells you about | It needs |
|---|---|---|---|
| **Products** | A name, or a shop's link | A price within yours, for the exact version you want | Nothing |
| **Flights** | Two cities and a day, or a search link from MakeMyTrip, Skyscanner or Kayak | A fare within yours, unless that flight takes far longer than the others | A free key |
| **Hotels** | A city or a hotel and your nights, or a Booking.com link | A price per night within yours, and how guests rate the hotel | A free key |
| **Events** | A name and a city, or a link from District, BookMyShow or AllEvents | Tickets that go on sale or get cheaper | A free key. Links work without it |

## Run it

You need [Docker](https://docs.docker.com/get-started/get-docker/).

```bash
docker compose up -d --wait
```

Open http://127.0.0.1:8321 and choose **Watch the practice shop**, a pretend product page. Then lower its price and press **Check now** to get your first alert.

That starts three containers: the page, a worker that does the checks, and the database. The worker doesn't need the page.

Tipoff keeps running after you close the terminal. It also comes back after a restart, if Docker opens when you log in.
`docker compose down` stops it and keeps your watches. If it won't start, `docker compose logs` says why.

### Turn on the AI

Without Claude, simple rules judge the deals and the chat is off. To turn it on, copy [.env.example](.env.example) to `.env`, put an API key from the [Claude Console](https://platform.claude.com) in it, and run the command above again.

This costs money on your own Claude account. Tipoff stops asking the AI once a day has cost $0.50.
The same file changes that limit, the model, and where alerts go.

### Turn on flights, hotels and events

These searches go through [SerpApi](https://serpapi.com), which reads Google's results. Make an account there, put its key in the same `.env` file as `TIPOFF_SERPAPI_KEY`, and run `docker compose up -d --wait` again.

The [free plan](https://serpapi.com/pricing) has 250 searches a month. Tipoff looks once a day for each trip, so that's enough for eight at a time.

### Put it on the internet

Either you use it alone, behind one password, or people [sign up](#let-people-sign-up). On a server or a host that runs containers, set these two:

| | |
|---|---|
| `TIPOFF_ADDRESS` | Where people reach it, such as `https://tipoff.example.com`. It has to be https |
| `TIPOFF_PASSWORD` | At least 12 characters |

Visitors see a page about Tipoff. Everything else is behind the password.

With an address but neither a password nor accounts, it refuses to start. A host with one container can run both parts in it: `tipoff all`. One without a database next to it also needs `TIPOFF_DATABASE_URL`.

#### For free

The page runs on [Render](https://render.com), the database on [Neon](https://neon.com), and GitHub does the checks every two hours. Render's free plan sleeps after 15 quiet minutes, so the first visit takes about a minute. The checks don't need it.

1. **Neon:** make a project, near Singapore if you can, and copy its connection string. It's a password, so don't share it.
2. **GitHub:** save it for the scheduled checks. This asks for it without showing it:

   ```bash
   gh secret set TIPOFF_DATABASE_URL
   ```

3. **Render:** choose New, then Blueprint, and pick this repository. [render.yaml](render.yaml) has the rest. Paste the same connection string, and think of a password.
4. **Start the first round** instead of waiting for it:

   ```bash
   gh workflow run checks.yml
   ```

Keys for the AI, SerpApi and Telegram go in both places: as secrets on GitHub, and under Environment on Render. In a public repository, GitHub stops the schedule after 60 days without a change.

#### Let people sign up

Everyone signs up with their email address and a password, and gets watches, alerts and a chat that nobody else can see. Tipoff emails them a link to choose the password, so it needs a way to send email. Free hosts often block mail servers, so this uses [Brevo](https://www.brevo.com), whose free plan sends 300 emails a day.

1. **Brevo:** make an account, add the address your emails should come from as a sender, and create an API key.
2. **Render:** under Environment, add these four. `TIPOFF_PASSWORD` no longer does anything.

   | | |
   |---|---|
   | `TIPOFF_ACCOUNTS` | `true` |
   | `TIPOFF_BREVO_KEY` | The key |
   | `TIPOFF_EMAIL_FROM` | The sender's address |
   | `TIPOFF_OWNER_EMAIL` | Your own address. When you sign up with it, the watches from before become yours |

3. **GitHub:** the checks send the alerts, so they need the same things:

   ```bash
   gh secret set TIPOFF_BREVO_KEY
   ```

   ```bash
   gh secret set TIPOFF_EMAIL_FROM
   ```

   ```bash
   gh variable set TIPOFF_ADDRESS
   ```

   ```bash
   gh variable set TIPOFF_ACCOUNTS --body true
   ```

There's room for 100 people with 10 watches each. `TIPOFF_MOST_PEOPLE` changes the first number. Limits on the AI and on SerpApi count for everyone together. The page at `/privacy` names the services above, so change it if you use others.

### Work on the code

You also need [uv](https://docs.astral.sh/uv/getting-started/installation/). This keeps the database in Docker and runs Tipoff straight from the code. If Tipoff is running in the background, stop it first with `docker compose stop page worker`.

```bash
docker compose up -d --wait db
```

```bash
uv run tipoff
```

Started this way, it can also use a browser sign-in instead of a key:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

`docker compose up -d --build --wait` puts your changes into the background version.

## How it works

```
You ──► a sentence, a link or a form ──► a watch, saved in Postgres
                                            │
              ┌─────────────────────────────┘   every few hours, or once a day for a trip
              ▼
   SEARCH     Shopify's catalog and 7 big shops, or Google for trips
              ▼
   COMPARE    drop what's over your limit, sold out, or already judged
              ▼                                 plain code up to here. Most checks end now
   VERIFY     exact version, the shop's own page, the age of its address, what others ask
              ▼
   JUDGE      Claude reads what's left and decides. Without a key, simple rules do
              ▼
   an alert with its evidence, or the reason why not
```

Code decides what can be decided exactly: prices, limits, dates, stock. Claude decides what has to be read. It can't overrule a price or a limit.
Most checks never reach it, so they cost nothing. The judge can only read: it can't change a watch, send a message or spend money, whatever a listing tells it to do.

[docs/design.md](docs/design.md) has the reasons behind each choice, and what happens when something breaks.

| In `src/tipoff/` | |
|---|---|
| `understand.py` | Turns a sentence into exact criteria, without AI |
| `checks.py` | One check from start to end, and the jobs that repeat in the background |
| `finder.py`, `sources/` | Where it looks: Shopify's catalog, big shops, Google, and single pages |
| `matching.py`, `evidence.py`, `investigate.py` | The checks on one listing, and what each of them found |
| `drops.py` | Price history: what's usual, what's a real drop, and what's news |
| `agent.py`, `judge.py`, `chat.py` | The agent loop, and the two agents that use it: the judge and the chat |
| `rules.py`, `trip_rules.py` | The simple rules that the judge has to beat |
| `store.py` | The database, which is also the job queue |
| `web.py`, `login.py`, `static/` | The page. Plain HTML, CSS and JavaScript, with no build step |

## Does the AI help?

[evals/](evals/) has 36 made-up listings, all within the shopper's price: 13 real deals and 23 traps. All of them are products. Flights, hotels and events have tests, but no score yet.

| | Wrong alerts | Missed deals | Right |
|---|---|---|---|
| Comparing prices | 23 | 0 | 13 of 36 |
| Simple rules | 8 | 0 | 28 of 36 |
| The agent | not measured yet | | |

The first two are free to repeat:

```bash
uv run evals/score.py
```

This also scores the agent. It costs money, and stops at $3:

```bash
uv run evals/score.py --ai
```

## Tests

```bash
uv run pytest
```

They use a real Postgres, and stand-ins for Claude, Google, the shops, Telegram and email. So they cost nothing and need no internet.

[tests/test_end_to_end.py](tests/test_end_to_end.py) runs everything together: a sentence goes in at one end, and a real email arrives at the other. It also restarts Tipoff, closes the page, breaks the shops, and lets two workers compete.

## What it can't do yet

- **Promise that live searches for trips work.** They're tested with answers in the form that SerpApi documents, but nobody has run them with a real key yet.
- **Be flexible about days.** A flight or a hotel needs exact ones.
- **Read Google Flights' own links.** They don't show the cities, so Tipoff asks you for them.
- **Prove that a shop is honest.** An old web address and a matching price are good signs, not a promise. Look for reviews before you pay a shop you don't know.
- **Always know what a ticket costs.** Google's event results don't say, so Tipoff opens the ticket page, and tells you when it can't read a price there. On 25 December 2026, pages from District and AllEvents worked. BookMyShow let Tipoff read some pages, but at times refused one for a big festival.
- **Read every shop.** It searches Shopify's catalog and seven big shops: Apple, Vijay Sales, Poorvika, Reliance Digital, Decathlon, Nike and MD Computers. A link works if its page states the price in the standard way. Amazon.in, Flipkart, Croma and IKEA didn't on 24 December 2026.
- **See every offer.** Shopify's search returns its 20 best matches.
- **Chart prices from small shops.** Shopify's rules don't allow keeping them. Big shops, pasted links, flights and named hotels get a chart.
- **Check while your computer is asleep.** It catches up when it wakes. On a server, it never sleeps.
- **Serve a crowd.** It searches with Shopify's example profile, which is meant for trying things out, so ask Shopify first. The free plans it runs on are small, too.
