# Hosting guide

This guide describes how to make a copy of Tipoff available on the internet, using only free plans. For use on a single computer, the [Docker setup in the README](../README.md#run-tipoff-with-docker) is sufficient.

A hosted copy is either private or public:

| | Private copy | Public copy |
|---|---|---|
| **Access** | One password | Sign-up with an email address and a password |
| **Users** | One person, with up to 25 watches | Up to 100 people, with up to 10 watches each |
| **Alerts** | On the page, on Telegram or by email | On the page or by email |
| **Setup** | [Deploy on free plans](#deploy-on-free-plans) | The same, followed by [Enable sign-up](#enable-sign-up) |

Visitors who have not signed in see only the public pages, such as the introduction. With a public address but neither a password nor accounts, Tipoff refuses to start.

## Deploy on free plans

| Service | Role |
|---|---|
| [Render](https://render.com) | Runs the web app, which also checks prices while it is awake |
| [Neon](https://neon.com) | Hosts the PostgreSQL database |
| [GitHub Actions](https://github.com/features/actions) | Runs additional rounds of checks, even while the web app sleeps |

### Prerequisites

- Accounts at GitHub, Render and Neon.
- A fork of this repository, with workflows enabled on its **Actions** tab. GitHub disables scheduled workflows in a fork, so **Check prices** has to be enabled separately.
- A local clone of the fork and the [GitHub CLI](https://cli.github.com), signed in. All commands in this guide are run inside the clone. The first one selects the fork:

  ```bash
  gh repo set-default
  ```

### Steps

1. **Create the database.** Create a project on Neon in the region closest to Singapore, where the web app will run, and copy its connection string. The string contains a password and must be kept secret.
2. **Connect GitHub to the database.** The command asks for the connection string without displaying it:

   ```bash
   gh secret set TIPOFF_DATABASE_URL
   ```

3. **Create the web app.** On Render, choose **New**, then **Blueprint**, and select the fork. Enter the same connection string and a password of at least 12 characters. [`render.yaml`](../render.yaml) contains all other settings.
4. **Start the first round of checks:**

   ```bash
   gh workflow run checks.yml
   ```

Render displays the address of the web app. The following sections are optional.

Both the web app and GitHub Actions check prices. Every additional key, such as those for SerpApi and Telegram, is therefore needed in two places: under **Environment** on Render and as a secret on GitHub.

### Limits of the free plans

| Service | Limit | Effect |
|---|---|---|
| Render | The web app sleeps after 15 minutes without traffic and needs about a minute to start | The next visitor can receive a 502 error. A [front page](#add-a-front-page-that-is-always-available) avoids this |
| GitHub Actions | Scheduled rounds are often skipped. In a public repository, the schedule stops after 60 days without activity | Checks can be many hours late. A [timer](#keep-checks-on-schedule) avoids this |
| Neon | 100 compute hours (CU-hours) a month | Once they are used up, Tipoff stops until the next month |

## Keep checks on schedule

While the web app is awake, it runs all checks that are due. A timer that opens it regularly is therefore more reliable than GitHub's schedule. [cron-job.org](https://cron-job.org) provides one free of charge:

1. Create an account and a cron job with the address of the web app on Render.
2. Choose a custom schedule: every second hour, at minutes 11 and 14. The crontab expression is `11,14 */2 * * *`.

Two visits are necessary because Render can need about a minute to start, while the timer waits for only 30 seconds. The first visit wakes the web app and may fail. The second receives an answer, which keeps the timer running: cron-job.org disables a job after more than 25 consecutive failures.

A shorter interval is not recommended. Each pair of visits keeps the database active for about 23 minutes, which adds up to about 35 of Neon's 100 free CU-hours a month. Visits every hour would use about 70, and a web app that never sleeps would exceed the limit.

## Turn on the AI and tracing

Both features are free. The web app answers the chat, and GitHub Actions also judges listings, so each key is needed in both places.

1. **AI.** Create a key at [Groq](https://console.groq.com/keys). On Render, add it under **Environment** as `TIPOFF_AI_KEY`. On GitHub, save it as a secret:

   ```bash
   gh secret set TIPOFF_AI_KEY
   ```

2. **Tracing.** Create a project at [Langfuse](https://cloud.langfuse.com) in the EU region and copy its two keys. On Render, add them as `TIPOFF_LANGFUSE_PUBLIC_KEY` and `TIPOFF_LANGFUSE_SECRET_KEY`. On GitHub, save them as secrets:

   ```bash
   gh secret set TIPOFF_LANGFUSE_PUBLIC_KEY
   ```

   ```bash
   gh secret set TIPOFF_LANGFUSE_SECRET_KEY
   ```

Langfuse receives the steps, duration, tokens and failures of each AI run, but none of the text.

## Add a front page that is always available

GitHub Pages can serve Tipoff's introduction even while the web app sleeps. This front page wakes the web app in the background, and a click on **Get started** or **Sign in** waits until it is ready.

1. Save the address of the web app on Render as a variable:

   ```bash
   gh variable set TIPOFF_ADDRESS
   ```

2. On GitHub, open **Settings**, then **Pages**, and choose **GitHub Actions** as the source.
3. Build the page:

   ```bash
   gh workflow run front.yml
   ```

The address of the front page is the one to share, because the address on Render can still show an error while the web app starts. [`front.yml`](../.github/workflows/front.yml) rebuilds the page whenever its files change.

## Enable sign-up

With accounts, each user has watches, alerts and a chat that nobody else can see. Tipoff sends every new user a link to choose a password, so it needs a way to send email. Free hosts often block mail servers. This setup therefore uses [Brevo](https://www.brevo.com), whose free plan sends 300 emails a day.

1. **Brevo.** Create an account, add the address that emails should come from as a sender, and create an API key. The option to block unknown IP addresses has to remain off, because the addresses of Render and GitHub change. A key that is not used for 90 days expires.
2. **Render.** Under **Environment**, add four settings. `TIPOFF_PASSWORD` then has no effect.

   | Setting | Value |
   |---|---|
   | `TIPOFF_ACCOUNTS` | `true` |
   | `TIPOFF_BREVO_KEY` | The API key |
   | `TIPOFF_EMAIL_FROM` | The address of the sender |
   | `TIPOFF_OWNER_EMAIL` | The operator's own email address. The account with this address receives the watches that existed before |

3. **GitHub.** Scheduled checks also send alerts, so they need the same information:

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

`TIPOFF_MOST_PEOPLE` changes the limit of 100 people. The limits of the AI and of SerpApi apply to all users together. The page at `/privacy` names the services in this guide and has to be adapted if others are used.

## Connect an AI application to a hosted copy

The README explains how to [connect an AI application](../README.md#connect-an-ai-application) over MCP. To read the data of a hosted copy instead, create a file named `.env.live` next to `.env` with two settings:

```
TIPOFF_DATABASE_URL=
TIPOFF_OWNER_EMAIL=
```

The first is the connection string from Neon. The second is the email address used to sign in, which limits the answers to the watches of that account. On a private copy, it stays empty. Git ignores the file, because the connection string contains a password.

The application's MCP settings then have to name the file:

```json
"args": ["--directory", "/path/to/tipoff", "run", "--env-file", ".env.live", "tipoff", "mcp"]
```

These settings do not belong in `.env`. The local copy of Tipoff would otherwise run the checks of the hosted one as well.

## Use another host

Tipoff runs on any host for containers. The [`Dockerfile`](../Dockerfile) starts the web app and the worker together in one container. The commands `page` and `worker` run them separately.

| Setting | Value |
|---|---|
| `TIPOFF_ADDRESS` | The public address, such as `https://tipoff.example.com`. It must use HTTPS |
| `TIPOFF_PASSWORD` | At least 12 characters, unless sign-up is enabled |
| `TIPOFF_DATABASE_URL` | The connection string of a PostgreSQL database |
| `TIPOFF_HOST` | `0.0.0.0`, so that the web app can be reached from outside its container |

The web app listens on port 8321. On a server with Docker, [`compose.yaml`](../compose.yaml) includes the database, so that only the first two settings are needed in `.env`. The web app then accepts connections only from the server itself. A reverse proxy with HTTPS has to forward requests to it and keep the original `Host` header, because Tipoff only answers requests for its own address.
