# Tipoff: design

Tipoff is a personal agent that watches the prices of products, flights, hotels and events, and tells you only when a deal is real.
You describe what you want, paste a link or fill in a form. It keeps checking while you're away.

It's a college portfolio project. It should run on one laptop, stay cheap, and be small enough to explain in an interview.

**In this version:** products, flights, hotels and events, for one person or a small group with accounts, priced in rupees.
**Later:** Google Shopping and Amazon.in, through the same service that finds the flights.
**Not planned:** buying things for you, or RAG.

## Why it needs an AI

Comparing a price with a target is one line of code. The hard part is knowing whether the price means what it seems to.
On 24 December 2026 I searched Shopify's catalog for "iPhone 17 Pro 256GB", asking for new phones under ₹1,00,000 that ship to India.
The results included:

- phones priced per monthly instalment, not in full
- the wrong model, such as the iPhone 17 and 17e
- a second-hand phone, even though the search asked for new ones

A search for Sony WH-1000XM5 headphones returned listings at ₹500 and ₹900, also marked "new".
A tracker that only compares prices would have sent an alert for those.

Trips have traps of their own. The cheapest flight can take 15 hours when the others take 2, and a cheap hotel can have poor reviews.
On one BookMyShow page, the cheapest ticket cost ₹100, but only for senior citizens.

## How it works

```
   You: chat, paste a link, or fill in a form
        │
   ┌────▼─────────────┐
   │ Web app          │  the chat agent turns your words into a "watch"
   └────┬─────────────┘
   ┌────▼─────────────┐
   │ Postgres         │  watches, price history, decisions, alerts, chat
   └────▲─────────────┘
   ┌────┴─────────────┐
   │ Worker           │  plain code: look up the price, compare, save
   │   └─ Judge agent │  wakes only when something new is under your price
   └────┬─────────────┘
        │
   Browser, Telegram, email
```

One check goes like this:

1. A worker takes the watch that has waited longest and puts a five-minute lock on it.
2. **Search.** Shopify's catalog and the big shops, at the same time. For a trip, one search.
3. **Compare.** Plain code drops anything over your price, out of stock, second-hand when you asked for new, or already judged.
4. **Verify.** Plain code checks the exact version, opens the shop's own page, looks up how old its web address is, and compares the price with other shops. Each check leaves a piece of evidence: yes, no, careful, or unknown. A "no" turns the listing down.
5. **Judge.** The AI reads what's left, with the evidence. It can look further. If it approves a listing whose title looked wrong, the facts are checked once more.
6. The decisions, the evidence, the alert and the time of the next check are saved together, or not at all.
7. A sender delivers the alert to each channel and retries the ones that fail.

Most checks stop at step 3, so the AI isn't asked at all.

Without a key, simple rules do step 5. For trips they look at how long the flight takes, how guests rate the hotel, and whether the ticket site is a reseller.
Once you turn on the AI, it also looks at what the rules had turned down.

A deal can also be taken back. If a later look finds a problem, its card says so.

## Who decides what

| Code decides | The AI decides |
|---|---|
| Price, limit, currency, stock, dates | Whether a listing is really the item, when words alone don't settle it |
| Whether a version fits: 256 GB isn't 128 GB | What a description means, such as "with exchange" |
| When to check, and what you've already heard | What to warn you about |
| Which address may be opened | What you meant in the chat |

## Ways to build it

| Way | Good | Bad |
|---|---|---|
| **The agent wakes on change (chosen)** | Cheap, repeatable, easy to test | Each source needs its own small piece of code |
| An agent runs every check | Less code | About 120 AI runs a month for each watch, and each can go differently |
| Add an agent that browses websites | Reaches more shops | Many shops block bots, and it breaks when pages change |

## Main decisions

| Decision | Solves | Worsens | Change it when |
|---|---|---|---|
| Code checks prices, AI judges them | Few AI requests, and the same input gives the same check | Two parts to understand instead of one | More than 1 in 10 real deals are missed by the price filter |
| Postgres is also the job queue | No extra service to run, and a check and its alert are saved together | Slower than a dedicated queue | Checks run more than 5 minutes late with 10 workers |
| Every chat message starts a fresh agent run, which is told what was said before | Nothing is hidden: you can print exactly what the agent knew. Shop data never piles up in the chat, which Shopify's rules ask for | It may search again for something it just found | Answers often depend on details of an earlier search |
| Our own agent loop, not a hosted one | Everything stays in one database, and you can explain every line | We handle retries and limits ourselves | Agents need to run for more than 5 minutes |
| Shopify's catalog finds small shops; big shops are read directly | Free, no key, and there's a trustworthy price to compare with | Each big shop's list of pages has to be loaded every three days, and can change its form | More than 2 of the 7 big shops can't be read |
| The page and the checks are separate programs that share the database | Checks go on when the page is closed, restarted or broken | Two containers to look at when something is wrong | A host only runs one, then `tipoff all` does both |
| One password and a signed cookie, only when it's online | No accounts to store, and a new password signs everyone out | It's for one person | More people want to use it, then accounts replace it |
| Accounts are our own: an email address, a password and a link by email | No other company knows who signs in. The same link proves the address, sets the password and replaces a forgotten one | We have to get sign-in right ourselves | People ask to sign in with Google |
| `store.of(person)` only finds that person's rows, and every address of the page gets its store that way | Whose data it is gets decided in one place, not in every query's caller | A new query has to include the rule | Several programs read the database, then Postgres's own row rules |
| SerpApi finds flights, hotels and events in Google's results | One free key covers all three | One more company to depend on, and 250 searches a month | You watch more than 8 trips at once |
| A trip is checked once a day | The free searches last all month | You can miss a fare that's gone within hours | You pay for more searches |
| Ticket prices come from the ticket page, not from Google | Google's event results have no prices. Pasted links work without a key | Up to four more pages to open in each check, and some can't be read | Fewer than half of the pages can be read |
| All four kinds share one table of watches | The queue, alerts, chat and page work for each of them, with no copies | Some columns stay empty, such as the route of a phone | A fifth kind needs columns that no other kind uses |
| The page looks deals from Shopify's catalog up again when you open it | You see today's price, or that it's sold out, not what was true hours ago | One more request, and no price while Shopify's search is down | Shopify allows keeping prices for longer |
| Everything runs in containers that restart themselves | It starts with one command, and keeps going after a crash or a restart | Docker has to be installed | It moves to a server |
| On free hosting, a timer wakes the page every 2 hours, and GitHub starts rounds of checks too | Costs nothing, and the page may sleep in between. Only the watches that are due get checked, and two at once can't take the same one | A check can be up to 2 hours late. GitHub alone started 2 rounds in 16 hours, though it was asked for one every 30 minutes | You need checks every hour, then a worker that's always on |
| The AI is an open model on Groq's free plan, asked through the form of API that most providers share | Nothing to pay, and by default Groq doesn't keep what it's sent. Another provider is a change of settings | Small limits per minute and per day, so it can be slow | The free plan ends, or its limits are too small |
| Langfuse records AI runs, but on the live site only their shape: steps, time, tokens and failures | You can see where a run went wrong or got slow, and no other company gets people's messages | You can't read what was said in a live run. To see that, repeat it with made-up listings | People agree to share their runs |
| The filter for that is ours, right before sending, and lists what may leave | Langfuse's own filter can't change the text of an error, which can repeat an answer | A new field from Langfuse stays out until it's added | Langfuse's filter covers errors too |
| The chat asks before it pauses or stops a watch, and before nothing else | That's the mistake you wouldn't notice: the deals just never come. A new watch or price is there to see | One more click | People delete things, or spend money, from the chat. Then that needs a yes too |
| A chat that waits for a yes is saved with LangGraph's checkpoints, in Tipoff's own database | A free host falls asleep, so the answer often comes to another process. Only the last state is saved, without what the shops said, which Shopify's rules ask for | LangGraph has tables of its own, which know nothing about people. A trigger empties them along with Tipoff's row | Many chats wait at once, and the tables grow |
| The MCP server runs on your own computer and only reads. Its database connection refuses changes | Other AI apps can answer questions about your watches. No address to protect, and a trick in a listing can't change anything | You can't start a watch from there, and the app needs the code and the database's address | People without the code want it, then it goes online with a sign-in |
| When a model's free limit is used up, the next one answers | Groq counts its limits per model, so three models last three times as long. The first gets its turn back when Groq says so | A smaller model may answer less well. The team of agents doesn't switch, because it asks through LangChain | A backup judges clearly worse than the first model |
| A daily limit on AI use | A bug can't use up everyone's share | Judging waits until tomorrow once it's reached | The limit is hit on more than 2 days a week |

## Rules that come with the data

Shopify lets apps keep catalog prices for 10 minutes and titles for 24 hours
([usage guidelines](https://shopify.dev/docs/agents/catalog)). So for items found there, Tipoff:

- keeps no price history
- stores a one-way fingerprint of each listing and price, which is enough to avoid judging it twice
- wipes the saved price after 10 minutes and the title after 24 hours
- compares prices in percentages, and never saves what other shops ask
- shows photos unchanged, next to their own listing only, and doesn't save them

The rules also ban bulk collection. A few small searches a day for one shopper is how I read normal use.
Ask Shopify before running this for many people.

For big shops and links you paste, Tipoff reads the shop's own page, follows its `robots.txt`, and does keep a price history.
It can't read every shop. Amazon, for example, doesn't publish prices in a form it can use.
One shop's page said two different things: a price in its data for machines, and "discontinued" in its text for people. So even a shop's own page is a claim to check.

Ticket pages are read the same way. District, BookMyShow and AllEvents publish their prices in that form.
BookMyShow puts a bot check in front of some of its big shows. Tipoff doesn't try to get past it. The watch says that the page is blocked, and tries again later.

For flights and hotels, I found nothing in [SerpApi's terms](https://serpapi.com/legal) against keeping prices, as of 25 December 2026. So flights and named hotels get a chart.
Opening Tipoff's page never uses up a SerpApi search. A trip shows the price from its last check, and says when that was.

## What the AI is allowed to do

Listings are written by strangers, and some may try to trick the AI. So:

- The judge can only read. It has no way to change a watch, send a message or spend money.
- Code checks its answer. It can't approve something over your price, or change a price or a link.
- The chat agent can start and change watches. Pausing or stopping one needs a click from the person, which never passes through the AI. So a listing that talks the AI into it only gets a question asked. Stopping keeps the watch, so a mistake can be undone.

## When something breaks

| What happens | What Tipoff does |
|---|---|
| The page is closed, or crashes | Nothing. The worker doesn't need it |
| No worker is running | The page says that nothing is checking |
| Someone guesses the password | After 10 wrong tries in a minute, everyone has to wait. With accounts, only that account waits, for 15 minutes, and a link by email still gets its owner in |
| Someone tries out which addresses have an account | The page says the same either way. Only the email tells |
| The database leaks | It has scrambled passwords, and no links or cookies that work |
| The email service is down | Signing up says so, and the link doesn't count. Alerts are tried again |
| A worker crashes during a check | The lock runs out and another worker repeats the check |
| A slow worker finishes after losing its lock | Its results are thrown away |
| A shop or the AI is down | It waits longer after each failure, and the page shows what's wrong |
| Shopify's search is down while you look at a deal | The deal stays, and says that today's price couldn't be checked |
| The month's searches are used up | Trips wait, and the page says why. Products and pasted links carry on |
| Google's results change their form | The check says it can't read them, so it never looks like "nothing found" |
| The day of a flight, a hotel stay or an event passes | The watch stops by itself |
| Telegram or email is down | That channel is retried without repeating the others |
| The database stops | The page says how to start it, and checks carry on by themselves once it's back |
| Tipoff itself crashes | Docker starts it again, and overdue checks run |
| The computer restarts | The same, as long as Docker opens when you log in |
| The laptop sleeps | Overdue checks run when it wakes |
| The app crashes right after Telegram accepts a message | That message could be sent twice, because Telegram has no way to detect a repeat |

## How it's measured

`evals/listings.toml` has 36 made-up products: 13 real deals and 23 traps like the ones above. All of them are within the shopper's price.
`uv run evals/score.py` judges them without AI, and with `--ai` also with it, and counts the two kinds of mistake apart, because a wrong alert is annoying but a missed deal is invisible.

| | Wrong alerts | Missed deals | Right |
|---|---|---|---|
| Comparing prices | 23 | 0 | 13 of 36 |
| Simple rules | 8 | 0 | 28 of 36 |
| One agent, with gpt-oss-120b | 0 | 0 | 36 of 36 |
| A team of agents, with gpt-oss-120b | 0 | 1 | 35 of 36 |
| One agent, with the backup gpt-oss-20b | 0 | 1 | 35 of 36 |
| One agent, with the backup Qwen3.8 27B | 0 | 0 | 36 of 36 |

Each AI judge was scored once, on 27 December 2026, so another run can come out slightly different. The team was scored one shopper at a time over the day, to fit the free limit, with the same code and listings throughout.

The team used 88,551 tokens and one agent 16,343, for a result that's no better. One agent already gets these listings right, so the planner, researchers and critic have nothing left to fix. That's why one agent is the default.

The eight traps that fool the rules have to be read, not matched: a price that needs a trade-in, a size that's sold out, a "new" phone with 91% battery health.
Checking the exact version, and comparing with other shops, took the rules from 24 right to 28, and from 3 missed deals to none. The rest needs reading.

`evals/requests.toml` has 15 messages, each with the watches that should exist afterwards. Only the agent can do those.

Flights, hotels and events aren't scored yet. Tests cover their rules, with answers in the form that SerpApi documents.

The listings are invented because Shopify's rules limit using its data to test or improve AI. They were written together with the agent's instructions, so a good score shows that it handles the traps we know about, not every trap there is.

## Weakest point

The data. A source can close or change its rules, so each one sits behind the same small interface and can be swapped.

Flights and hotels are the most exposed, because they depend on SerpApi alone. Google sued SerpApi for scraping its results. It [dropped the case](https://seroundtable.com/google-drops-lawsuit-against-serpapi-42792.html) on 17 December 2026, but may file it again.
There's no free replacement that I know of. Amadeus had one, and [closed it](https://www.phocuswire.com/amadeus-shut-down-self-service-apis-portal-developers) in July 2026.

Next would be Amazon.in and Google Shopping, which the same SerpApi key covers.
