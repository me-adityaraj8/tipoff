# Put Tipoff on the internet

Either you use it alone, behind one password, or people [sign up](#let-people-sign-up). On a server or a host that runs containers, set these two:

| | |
|---|---|
| `TIPOFF_ADDRESS` | Where people reach it, such as `https://tipoff.example.com`. It has to be https |
| `TIPOFF_PASSWORD` | At least 12 characters |

Visitors see a page about Tipoff. Everything else is behind the password.

With an address but neither a password nor accounts, it refuses to start. A host with one container can run both parts in it: `tipoff all`. One without a database next to it also needs `TIPOFF_DATABASE_URL`.

## For free

The page runs on [Render](https://render.com), the database on [Neon](https://neon.com), and GitHub does the checks every two hours. Render's free plan sleeps after 15 quiet minutes, so the first visit takes about a minute. The checks don't need it.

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
