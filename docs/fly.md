# Use it on your phone, with your Mac off (Fly.io)

The app runs on a small Fly.io server (about US$6 a month: one always-on 1 GB machine and a 1 GB disk).
Your phone opens it in the browser and adds it to the home screen, where it opens full-screen like an app.
Friends can use the same server: each gets an invite, their own account and their own private workspace.

## What works there

You can find and save jobs, review skill matches and gaps, generate tailored résumés and cover letters,
and use the experience bank and application tracker. Employer portal filling and Gmail connection setup
use the app running locally on your computer (`JOB_AGENT_AUTO_APPLY=off` on the server).

There is no local AI on the server: each person adds their own Claude or OpenAI key under
**Profile → AI provider**, so their generations are billed to them.

## First setup (once)

```bash
curl -L https://fly.io/install.sh | sh          # installs flyctl in ~/.fly/bin
fly auth login                                   # sign in or create a Fly.io account (adds a card)
fly launch --copy-config --no-deploy --name <a-unique-name>   # uses fly.toml; say No to databases
fly volumes create job_agent_data --size 1 --region yyz --yes
fly secrets set JOB_AGENT_ADMINS=<your username in the app>
fly deploy --ha=false                            # one machine: the database lives on its disk
fly ssh console -C "python -m app.accounts invite me"   # your first invite code
```

Open `https://<name>.fly.dev/login?invite=<code>`, create your account (with the username you set as admin),
then add your Claude key under Profile → AI provider.

To bring your existing data from your Mac, stop the app and copy `data/accounts.db` and the workspace
databases at `data/users/*/job_agent.db` into the same paths under `/app/data` on the server. Sign in
with your usual username and password. Keep your Gmail credential and connection JSON files on the Mac.

## On your phone

* **iPhone:** open the link in Safari → Share → **Add to Home Screen**.
* **Android:** open it in Chrome → ⋮ → **Install app** (or Add to Home screen).

## Inviting a friend

Profile → **Invite friends** → Create invite → Copy link, and send it to them. Each invite works once; unused
ones can be cancelled. You are the admin because your username is in `JOB_AGENT_ADMINS`.

## Updating

```bash
fly deploy --ha=false
```

Data on the disk is kept. Everyone stays signed in.

## Backups

* Every day the app copies every database to `data/backups/<date>/` on the server (the last 14 days).
* Fly.io also snapshots the disk daily (`snapshot_retention = 14` in fly.toml): `fly volumes snapshots list`.
* `scripts/fly_backup.sh` downloads everything to `fly-backups/` on your Mac (git-ignored; keep it private).

## Privacy

Your friends' résumés and API keys are on this server. Passwords are stored only as scrypt hashes, but API
keys must be stored readable so the app can use them: keep your Fly.io account secure (use two-factor sign-in)
and tell your friends. The sign-in cookie is HTTPS-only (`JOB_AGENT_SECURE_COOKIES=on`), and new accounts need
an invite (`JOB_AGENT_SIGNUP=invite`).
