# Setting up the dispatch Worker

The Worker (`workers/dispatch/`) runs on Cloudflare's cron and asks GitHub to start the Collect and Health workflows, because GitHub's own scheduler fires only a few percent of them (ADR-007). It has no public URL and does nothing else.

**You do all of this on your own Mac. Never paste the token into the Claude chat.** Menu names move around, so match them loosely. Nothing below needs anything beyond the free Cloudflare plan.

## 1. Create the GitHub token

1. GitHub -> your avatar -> **Settings** -> **Developer settings** -> **Personal access tokens** -> **Fine-grained tokens** -> **Generate new token**.
2. **Token name:** `parkwatch-dispatch`.
3. **Expiration:** the longest GitHub offers. **Put the expiry date in your calendar now**, with a reminder two weeks before. When it expires the Worker's calls start failing and only GitHub's unreliable cron is left.
4. **Repository access:** *Only select repositories*, then `ZeeJaz/ParkWatch`. Nothing else.
5. **Permissions -> Repository permissions:** set **Actions** to **Read and write**. Leave everything else at *No access* (GitHub adds Metadata: read automatically, which is fine).
6. **Generate token** and copy it. GitHub shows it once. Keep the page open until step 3 below is done.

A leaked token with this scope can only start workflows in this one repo. It can't read code, secrets or data.

## 2. Install nothing, log in to Cloudflare

You need Node (you have it; `node --version` should print v20 or later). Wrangler is Cloudflare's command-line tool, and `npx` fetches it when needed. It isn't added to the project.

```bash
cd ~/Desktop/Projects/Themed/workers/dispatch
npx wrangler login
```

A browser window opens. Approve it with the Cloudflare account that has your `parkwatch.app` domain and R2.

## 3. Store the token as a Worker secret

```bash
npx wrangler secret put GITHUB_TOKEN
```

At the prompt, paste the token. It won't echo. Wrangler may ask whether to create the Worker first. Say yes.

## 4. Deploy

```bash
npx wrangler deploy
```

The output should list the three cron triggers:

- `7,22,37,52 * * * *` (Collect, every 15 minutes around the clock)
- `17 8 * * *` (Health)
- `47 5 * * *` (Schedules)

and say there's no public URL. If it prints a `*.workers.dev` URL, stop and tell me.

## 5. Check it works

Cloudflare says cron changes can take **up to 15 minutes** to propagate, and invocations can be missed until then. Wait for the next :07, :22, :37 or :52 plus a few minutes, then:

1. GitHub -> **Actions** -> **Collect**. Look for a run with event **workflow_dispatch** that you didn't start yourself.
2. Open it. The Collect step should end with `17 parks OK, 0 failed`, or fewer parks if the rest are outside their local window.
3. Cloudflare dashboard -> **Workers & Pages** -> `parkwatch-dispatch` -> **Metrics** (and the cron events view): invocations should be succeeding, and CPU time per invocation should stay under 10 ms.

Then tell me, and I'll count the runs from GitHub's public API.

### If it doesn't work

| What you see | Likely cause |
|---|---|
| No `workflow_dispatch` runs after 30 minutes | Cron not propagated yet, or the deploy failed. Check the Worker's cron events in Cloudflare. |
| Cron events show failures with `HTTP 401` | The token is wrong or expired. Repeat step 3. |
| `HTTP 403` or `HTTP 404` | The token lacks **Actions: Read and write** on `ZeeJaz/ParkWatch`, or the repo name in `wrangler.toml` is wrong. |
| `HTTP 422` | The workflow doesn't accept `workflow_dispatch`, or `GITHUB_REF` isn't a branch that has it. |
| Invocations fail with a CPU limit error | The free plan's 10 ms CPU limit. The paid plan is $5 a month. That's your decision, and I'd rather confirm it with the dashboard numbers first. |

The error messages contain only the HTTP status and GitHub's message, never the token, so they're safe to paste into the chat.

## Rotating or removing the token

- **Rotate:** make a new token as in step 1, run `npx wrangler secret put GITHUB_TOKEN` again, then delete the old token on GitHub.
- **Stop the Worker:** `npx wrangler delete` from `workers/dispatch`, and delete the token on GitHub. The GitHub cron lines in the workflows are still there as a backup.

## What to keep an eye on

- The Actions tab for the first week. The Worker has no alert of its own. The daily Health issue is the safety net, and Health is also started by this Worker.
- The token's expiry date.
- Cloudflare's emails, if any, about the Worker.
