# Design notes

These notes describe how Tipoff works, which alternatives were considered, what each decision costs and how the system behaves when a part of it fails. The [README](../README.md) introduces the features and explains the setup.

## Scope

Tipoff is a portfolio project. It is designed to run on a single laptop, to cost nothing to operate and to remain small enough to explain in full.

- **Included.** Products, flights, hotels and events, for one person or a small group with accounts, with prices in rupees.
- **Possible extensions.** Google Shopping and Amazon.in, through the service that already finds flights.
- **Excluded.** Purchases on the user's behalf, and retrieval-augmented generation (RAG).

## Why a language model is needed

Comparing a price with a limit takes one line of code. The difficulty lies in establishing whether the price means what it appears to mean.

On 24 December 2026, a search of Shopify Catalog for a new "iPhone 17 Pro 256GB" under ₹1,00,000 with shipping to India returned, among others:

- listings priced per monthly instalment instead of in full
- different models, such as the iPhone 17 and the iPhone 17e
- a second-hand phone, although the search was limited to new ones

A search for Sony WH-1000XM5 headphones returned listings at ₹500 and ₹900 that were also marked as new. A tracker that only compares prices would have sent an alert for each of these listings.

Trips have traps of their own. The cheapest flight can take 15 hours when others take two, and an inexpensive hotel can have poor reviews. On one BookMyShow page, the cheapest ticket cost ₹100 but was available only to senior citizens.

## Architecture

<p align="center">
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="architecture-phone-dark.svg">
  <source media="(max-width: 767px)" srcset="architecture-phone-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-dark.svg">
  <img src="architecture-light.svg" alt="Architecture diagram. A web app and a background worker share one PostgreSQL database. Browsers use the web app, other AI applications read the database over MCP, and the worker sends alerts by email and Telegram. Both parts use open language models on Groq, Langfuse, and the shops and Google.">
</picture>
</p>

The web app turns a request into a watch, which records the item, the price limit and any other wishes. The background worker checks every watch at regular intervals, by default every six hours for products and once a day for trips. The two parts share the database but do not depend on each other.

### Steps of a check

1. **Claim.** A worker claims the watch that has waited longest and locks it for five minutes. Every further step renews the lock.
2. **Search.** Shopify Catalog and the retailers are queried in parallel. A trip takes one search on Google.
3. **Compare.** Code removes listings that exceed the limit, are out of stock, are second-hand when a new item is required or have already been judged at the same price.
4. **Verify.** For products, code checks the exact version, opens the shop's own page, looks up the age of its web address and compares the price with other shops. Each test adds a piece of evidence with the verdict yes, no, careful or unknown. A "no" rejects the listing.
5. **Judge.** The AI reads the remaining listings together with the evidence and can investigate further. It also reviews up to five listings that were rejected only because of their title. If it approves one of them, code verifies the facts again.
6. **Save.** The decisions, the evidence, the alert and the time of the next check are saved in one transaction.
7. **Deliver.** The alert is sent to each channel, and channels that fail are retried.

Most checks end after the third step, so the AI is not involved at all.

Without a key, fixed rules replace the AI in the fifth step. For trips, they consider the duration of a flight, the guest rating of a hotel and whether a ticket site is a reseller. Once the AI is switched on, it also reviews what the rules had rejected.

An approval can be withdrawn. If a later check finds a problem with a deal, the page shows the reason next to it.

## Division of responsibility

| Decided by code | Decided by the AI |
|---|---|
| Price, limit, currency, stock and dates | Whether a listing is the requested item when its wording alone is not conclusive |
| Whether a version matches, such as 256 GB against 128 GB | What a description means, such as "with exchange" |
| When to check, and which deals have already been reported | Which caveats an alert should mention |
| Which web addresses may be opened | What the user means in the chat |

## Alternatives considered

| Approach | Advantages | Disadvantages |
|---|---|---|
| **The agent runs only when something changes (chosen)** | Inexpensive, repeatable and easy to test | Each source requires a small piece of code of its own |
| An agent runs every check | Less code | About 120 AI runs a month for each watch, and each run can take a different course |
| An additional agent browses websites | Access to more shops | Many shops block automated visitors, and the agent fails when a page changes |

## Design decisions

The tables state what each decision achieves, what it costs and when it should be reconsidered.

### Checks and storage

| Decision | Benefit | Cost | Reconsider when |
|---|---|---|---|
| Code compares prices, and the AI judges listings | Few AI requests are needed, and the part done by code is repeatable | Two parts have to be understood instead of one | The price filter misses more than one in ten real deals |
| PostgreSQL also serves as the job queue | No additional service is required, and a check and its alert are saved together | Throughput is lower than with a dedicated queue | Checks run more than five minutes late with ten workers |
| The web app and the worker are separate programs that share the database | Checks continue while the web app is closed, restarting or broken | Two containers have to be inspected when something fails | A host runs only one container. The command `tipoff all` then combines both parts |
| Every rejection is kept with its reason until the same listing is judged again | The page and the chat can explain a decision days later | The table grows by one row for each rejected listing and price | The table approaches the storage limit of the free database |
| All four kinds of watch share one table | The queue, alerts, chat and page support every kind without duplicated code | Some columns stay empty, such as the route of a phone | A fifth kind needs columns that no other kind uses |

### Data sources

| Decision | Benefit | Cost | Reconsider when |
|---|---|---|---|
| Shopify Catalog covers small shops, and seven retailers are read directly | Both are free and need no key, and the retailers provide trustworthy prices for comparison | Each retailer's list of product pages is reloaded every three days and can change its format | More than two of the seven retailers can no longer be read |
| SerpApi finds flights, hotels and events in Google's results | One free key covers all three | Tipoff depends on one more company and is limited to 250 searches a month | More than eight trips are watched at once |
| Trips are checked once a day by default | The free searches last for the whole month | A fare that is gone within hours can be missed | More searches are available each month |
| Ticket prices come from the ticket page instead of Google | Google's event results contain no prices, and pasted links work without a key | Each check opens up to four more pages, and some of them cannot be read | Fewer than half of the pages can be read |
| Deals from Shopify Catalog are looked up again when the page is opened | The page shows today's price, or that the item has sold out | One more request is needed, and no price is available while Shopify's search is down | Shopify allows prices to be kept for longer |

### AI models and tracing

| Decision | Benefit | Cost | Reconsider when |
|---|---|---|---|
| The AI is an open model on Groq's free plan, addressed through an API format that most providers share | It costs nothing, and another provider only requires new settings. By default, Groq does not retain requests, except temporarily to investigate errors or abuse | The low limits per minute and per day can delay answers | The free plan ends or its limits become too low |
| When a model reaches its free limit, the next model answers | Groq counts its limits per model, so three models provide three times the capacity. The main model returns as soon as Groq allows it | A smaller model may answer less accurately. The multi-agent judge does not switch, because it sends its requests through LangChain | A backup model judges clearly worse than the main one |
| The judge runs on an agent loop written for this project, not on a hosted agent service | All data stays in one database, and every line can be explained | Retries and limits have to be handled in the project | Agents need to run for more than five minutes |
| Each model has a daily token limit | A programming error cannot consume an unlimited number of tokens | Judging and the chat pause once all models have reached it | The chat or the judge pauses on more than two days a week |
| Langfuse records the structure of each AI run: steps, duration, tokens and failures | Slow and failed runs can be investigated, and only the AI provider receives the users' messages | The content of a live run cannot be read. An investigation has to repeat it with made-up listings | Users agree to share their runs |
| A filter written for this project decides what Langfuse receives, based on an allow-list | Langfuse's own filter cannot change the text of an error, which may repeat an answer | A new field from Langfuse is withheld until it is added to the list | Langfuse's filter covers errors as well |

### Chat and human approval

| Decision | Benefit | Cost | Reconsider when |
|---|---|---|---|
| Each chat message starts a new agent run that receives the earlier conversation | Nothing is hidden, because the complete input of a run can be printed. Shop data does not accumulate in the chat, as Shopify's rules require | The agent may repeat a search | Answers often depend on details of an earlier search |
| The chat asks for approval before it pauses or stops a watch, and in no other case | A watch that was paused by mistake would go unnoticed, because missing alerts are invisible. A new watch or limit is visible on the page | One more click is required | The chat gains actions that delete data or spend money. These would need approval as well |
| A chat that waits for approval is saved as a LangGraph checkpoint in Tipoff's own database | A free host goes to sleep, so the answer often reaches another process. Only the final state is saved, without shop results, as Shopify's rules require | LangGraph's tables are separate and contain no information about users. A database trigger empties them together with Tipoff's own row | Many chats wait at once and the tables grow |
| A question that asks why is answered from a lookup. Code recognises the question, requires the lookup and finds the listing by the price or the shop that the user named | The answer rests on the recorded reason or states that there is none. Models that had to find the listing themselves gave plausible reasons for one that Tipoff had never seen | Code recognises only a few words, such as "why" and "how come". Other wordings still depend on the instruction | Users ask for reasons in words that the code does not recognise |

### Accounts and access

| Decision | Benefit | Cost | Reconsider when |
|---|---|---|---|
| A private copy uses one password and a signed cookie | No accounts have to be stored, and a new password signs out every device | It is suitable for one person only | Several people use the copy. Accounts then replace the password |
| Accounts are part of the project: an email address, a password and a link sent by email | No identity provider learns who signs in. The same link confirms the address, sets the password and replaces a forgotten one | The security of the sign-in is the project's own responsibility | Users ask to sign in with Google |
| `store.of(person)` returns only the data of that person, and every request uses it | Ownership is enforced in one place instead of by every caller | Each new query has to include the rule | Several programs read the database. Row-level security in PostgreSQL would then be the better place |
| The MCP server runs on the user's own computer, and its database connection is read-only | Other AI applications can answer questions about the watches. No address has to be protected, and a manipulated listing cannot change anything | It cannot start a watch, and the application needs the code and the address of the database | People without the code ask for access. The server would then have to be hosted behind a sign-in |

### Operation

| Decision | Benefit | Cost | Reconsider when |
|---|---|---|---|
| All parts run in containers that restart automatically | One command starts everything, and Tipoff recovers from a crash or a reboot | Docker has to be installed | Tipoff moves to a server |
| On free hosting, a timer opens the page every two hours, and GitHub Actions adds further rounds of checks | This costs nothing, and the page may sleep in between. Only watches that are due are checked, and two rounds cannot claim the same watch | A check can be up to two hours late. GitHub Actions alone was not sufficient: it started two rounds in 16 hours, although one was scheduled every 30 minutes | Checks are needed every hour. This requires a worker that is always on |

## Data usage rules

Shopify allows applications to keep catalog prices for 10 minutes and titles for 24 hours ([usage guidelines](https://shopify.dev/docs/agents/catalog)). For listings found there, Tipoff therefore:

- keeps no price history
- stores a one-way fingerprint of each listing and its price, which is sufficient to avoid judging it twice
- deletes the saved price after 10 minutes and the title after 24 hours
- compares prices in percentages and never saves the prices of other shops
- shows photos only next to their own listing and never saves them

One gap remains: a chat answer that quotes a price is kept as text until the user clears the chat.

The guidelines also prohibit bulk collection. Tipoff sends a few small searches a day for each watch, which this project considers normal use. Shopify should be asked before Tipoff is run for many people.

For retailers and pasted links, Tipoff reads the shop's own page, follows its `robots.txt` and keeps a price history. Not every shop can be read. Amazon, for example, does not publish its prices in a form that Tipoff can use. Even a shop's own page is a claim that has to be checked: one page stated a price in its structured data, while its visible text said that the product was discontinued.

Ticket pages are read in the same way. District, BookMyShow and AllEvents publish their prices in this form. BookMyShow protects some of its large shows with a bot check, which Tipoff does not attempt to bypass. The watch reports that the page is blocked and tries again later.

A review of [SerpApi's terms](https://serpapi.com/legal) on 25 December 2026 found no rule against keeping prices. Flights and named hotels therefore have a price chart. Opening Tipoff's page never uses a SerpApi search. A trip shows the price from its last check and the time of that check.

## Limits on the AI

Listings are written by strangers, and some may attempt to manipulate the AI. Three rules limit what such a listing can achieve:

- **The judge can only read.** It has no means of changing a watch, sending a message or spending money.
- **Code restricts its answer.** Listings above the limit never reach the judge. Its answer consists of a verdict, a reason and an optional caveat for each listing, so it cannot change a price or a link. Web addresses are removed from its text.
- **The chat agent needs approval.** It can start and change watches, but it cannot pause or stop one without the user's approval, which never passes through the model. A manipulated model can therefore cause a question to be asked, but not a watch to be stopped. A stopped watch is kept and can be restarted.

## Failure handling

### Checks and alerts

| Event | Behaviour |
|---|---|
| The web app is closed or crashes | Checks continue, because the worker does not depend on it |
| No worker is running | The page reports that nothing is checking. With accounts, it reports a delay once checks are five hours late |
| A worker crashes during a check | Its lock expires, and another worker repeats the check |
| A slow worker finishes after losing its lock | Its results are discarded |
| A shop or the AI is unavailable | If several shops are searched, the others still count. A check that fails is repeated after increasing delays, and the page shows the cause |
| Telegram or the email service is unavailable | That channel is retried up to eight times over about two hours, without repeating the others |
| Tipoff crashes immediately after Telegram has accepted a message | The message can be sent twice, because Telegram offers no way to detect a repetition |

### External data

| Event | Behaviour |
|---|---|
| Shopify's search is unavailable while a deal is displayed | The deal remains visible, with a note that today's price could not be checked |
| The SerpApi searches of the month are used up | Trips wait, and the page states the reason. Products and pasted links are not affected |
| Google's results change their format | The check reports that it cannot read them, so the change is never mistaken for an empty result |
| The day of a flight, a hotel stay or an event passes | The watch stops automatically |

### Access and security

| Event | Behaviour |
|---|---|
| Someone guesses passwords | On a private copy, ten wrong passwords within a minute make everyone wait until the minute has passed. With accounts, ten wrong passwords block only that account for 15 minutes, and its owner can still sign in through a link sent by email |
| Someone tests which addresses have an account | The page gives the same answer in both cases. Only the email reveals the difference |
| The database is leaked | Passwords are stored as scrypt hashes, and links and cookies only as hashes, so none of them can be used to sign in. Email addresses, watches and chat messages would be exposed |
| The email service is unavailable during sign-up | The page reports the problem, and the link that was not sent does not count towards the limit of three an hour |

### Infrastructure

| Event | Behaviour |
|---|---|
| The database stops | The page explains how to start it, and checks resume automatically once it is available |
| Tipoff crashes | Docker restarts it, and overdue checks run |
| The computer restarts | The same applies, provided that Docker starts at login |
| The laptop sleeps | Overdue checks run when it wakes |

## Evaluation

The README reports the [results](../README.md#evaluation). They come from [`evals/score.py`](../evals/score.py), which counts false alerts and missed deals separately, because a false alert is annoying while a missed deal is invisible.

- **Fixed rules.** Checking the exact version and comparing prices with other shops raised the rules from 24 correct decisions to 28 of 36 and reduced the missed deals from three to none. The eight remaining false alerts can be avoided only by reading, for example when a price requires a trade-in, a size has sold out or a "new" phone has a battery at 91%.
- **Single agent or team.** The multi-agent judge was scored one shopper at a time over the course of a day, to stay within the free limit, with the same code and listings throughout. The single agent already decides these listings correctly, so the planner, the researchers and the critic have nothing left to improve. Because the team also uses more than five times as many tokens, the single agent is the default.
- **Chat agent.** [`evals/requests.toml`](../evals/requests.toml) contains 21 messages, each with the watches that should exist afterwards. Six of them ask why something was not reported. Their answers must also give the recorded reason, admit when a listing was never seen or can no longer be identified, and cover every watch if the question names none. The fixed rules cannot process messages.
- **Not covered.** Flights, hotels and events are not scored yet. Tests cover their rules with responses in the format that SerpApi documents.
- **Made-up data.** The listings are fictional, because Shopify's rules restrict the use of its data for testing or improving AI. They were written together with the agent's instructions. A good score therefore shows that Tipoff handles the known traps, not every possible one.

## Main risk

The greatest risk lies in the data sources, because each of them can close or change its rules. Every source therefore delivers its listings in the same form, so that it can be replaced.

Flights and hotels are the most exposed, because they depend on SerpApi alone. Google sued SerpApi for scraping its search results. It [withdrew the case](https://seroundtable.com/google-drops-lawsuit-against-serpapi-42792.html) on 17 December 2026 but can file it again. This project knows of no free replacement. Amadeus offered one and [closed it](https://www.phocuswire.com/amadeus-shut-down-self-service-apis-portal-developers) in July 2026.
