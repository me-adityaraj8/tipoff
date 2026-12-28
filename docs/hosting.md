# Put Tipoff on the internet

Either you use it alone, behind one password, or people [sign up](#let-people-sign-up). On a server or a host that runs containers, set these two:

| | |
|---|---|
| `TIPOFF_ADDRESS` | Where people reach it, such as `https://tipoff.example.com`. It has to be https |
| `TIPOFF_PASSWORD` | At least 12 characters |

Visitors see a page about Tipoff. Everything else is behind the password.

With an address but neither a password nor accounts, it refuses to start. A host with one container can run both parts in it: `tipoff all`. One without a database next to it also needs `TIPOFF_DATABASE_URL`.

## For free

The page runs on [Render](https://render.com), the database on [Neon](https://neon.com), and GitHub does the checks. It's asked to start a round every 30 minutes, but skips most of them, so checks can be many hours late. [A free timer](#check-on-time) fixes that. Render's free plan sleeps after 15 quiet minutes, and the next visitor can get a 502 error while it wakes up. The [front page](#a-front-page-that-never-sleeps) hides that. The checks don't need Render.

1. **Neon:** make a project, near Singapore if you can, and copy its connection string. It's a password, so don't share it.
2. **GitHub:** save it for the scheduled checks. This asks for it without showing it:

   ```bash
   gh secret set TIPOFF_DATABASE_URL
   ```

3. **Render:** choose New, then Blueprint, and pick this repository. [render.yaml](../render.yaml) has the rest. Paste the same connection string, and think of a password.
4. **Start the first round** instead of waiting for it:

   ```bash
   gh workflow run checks.yml
   ```

Keys for the AI, SerpApi and Telegram go in both places: as secrets on GitHub, and under Environment on Render. In a public repository, GitHub stops the schedule after 60 days without a change.

## Turn on the AI, and a record of what it does

Both are free and optional. The page answers the chat and GitHub judges the deals, so each key goes in both places.

1. **The AI:** make a key at [Groq](https://console.groq.com/keys). In Render, add it under Environment as `TIPOFF_AI_KEY`. For GitHub:

   ```bash
   gh secret set TIPOFF_AI_KEY
   ```

2. **The record:** make a project at [Langfuse](https://cloud.langfuse.com), in the EU region, and copy its two keys. In Render, add them as `TIPOFF_LANGFUSE_PUBLIC_KEY` and `TIPOFF_LANGFUSE_SECRET_KEY`. For GitHub:

   ```bash
   gh secret set TIPOFF_LANGFUSE_PUBLIC_KEY
   ```

   ```bash
   gh secret set TIPOFF_LANGFUSE_SECRET_KEY
   ```

Langfuse gets the steps, times and tokens of each run, but nothing that people write.

## Ask a hosted Tipoff from another AI app

The README shows how to connect an app over MCP. To let it read the hosted data, put these two in a file called `.env.live`, next to `.env`. Git ignores it, because the address contains a password.

```
TIPOFF_DATABASE_URL=
TIPOFF_OWNER_EMAIL=
```

The first is the connection string from Neon. The second is the address you sign in with, so that only your own watches are shown. Then tell the app to use that file:

```json
"args": ["--directory", "/path/to/tipoff", "run", "--env-file", ".env.live", "tipoff", "mcp"]
```

Don't put these in `.env`. The copy of Tipoff on your computer would then check prices for the hosted one too.

## A front page that never sleeps

GitHub Pages can show the landing page, even while Render sleeps. The page wakes Tipoff in the background, and a click on "Get started" waits until it's up. Share this page's address, not Render's. Opening Render's own address can still show the error.

```bash
gh variable set TIPOFF_ADDRESS
```

Then, on GitHub, open Settings, Pages, and choose "GitHub Actions" as the source. [front.yml](../.github/workflows/front.yml) builds the page from the same files whenever they change. To start it by hand:

```bash
gh workflow run front.yml
```

## Check on time

Whenever the page is awake, it also does the checks that are due. So a timer that visits it does what GitHub's schedule doesn't do reliably. [cron-job.org](https://cron-job.org) is free:

1. Make an account there, and a cronjob with the address of your page on Render.
2. Choose a custom schedule: every 2nd hour, at minutes 11 and 14. As a crontab, that's `11,14 */2 * * *`.

It takes two visits because Render needs about a minute to wake up, and the timer gives up after 30 seconds. The first visit wakes the page and usually fails. The second gets an answer. That matters because the timer switches itself off after more than 25 failures in a row.

Don't visit much more often. Each time, Tipoff keeps the database awake for about 23 minutes, which comes to about 35 of Neon's 100 free hours a month. Every hour would take about 70, and a page that never sleeps more than there are. When they're used up, Tipoff stops until the next month.

## Let people sign up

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
