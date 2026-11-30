# Media Factory render worker

Free scheduled render agent for the Media Factory cloud studio. It contains no
secret.

The workflow downloads the exact agent served by the deployment at
`/render-agent.py`, so the runner always executes the same code as the portal.

## Required repository settings (one time)

1. Settings → Secrets and variables → **Actions** → **Variables** → New variable:
   - `MF_ORIGIN` = `https://media-factory-cloud-hsksc8-preview.freebuff.site`
2. Same page → **Secrets** → New repository secret:
   - `RENDER_WORKER_TOKEN` = the exact value stored in the Sites deployment
     secret of the same name (Sites → Media Factory Cloud → Secrets).

Never commit the token. The workflow reads it from the repository secret.

## What runs

- Every 5 minutes and on manual dispatch. `concurrency` prevents overlap.
- The agent registers, claims one job with a 120-second lease, heartbeats every
  25 seconds (even while FFmpeg blocks), downloads the approved scene assets,
  renders 1080x1920 H.264/AAC with burned-in captions, and uploads the MP4,
  SRT/VTT, thumbnail and frame audit into R2.

## Honest limits

- GitHub schedules are not always-on: the shortest reliable interval is about
  5 minutes, and GitHub disables schedules after 60 days of inactivity.
- A queued job waits for the next run. The portal's **Render now** button
  dispatches immediately once the site has `GITHUB_REPO` and
  `GITHUB_DISPATCH_TOKEN` deployment secrets.
