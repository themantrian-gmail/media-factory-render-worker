# Media Factory render worker

Free scheduled render agent for the Media Factory cloud studio. It does not
contain any secret and it never needs the Worker source.

## Required repository settings (one time)

1. Settings → Secrets and variables → **Actions** → **Variables** → New variable:
   - `MF_ORIGIN` = `https://media-factory-cloud-hsksc8-preview.freebuff.site`
2. Same page → **Secrets** → New repository secret:
   - `RENDER_WORKER_TOKEN` = the exact value stored in the Sites deployment
     secret of the same name (Sites → Media Factory Cloud → Secrets).

Never commit the token. The workflow reads it from the repository secret.

## What runs

- `.github/workflows/render-worker.yml` runs every 5 minutes and on manual
  dispatch. `concurrency` prevents overlapping claims.
- The agent registers, claims one job with the 120-second lease, heartbeats
every 25 seconds (even while FFmpeg blocks), downloads the approved scene
  assets, renders 1080x1920 H.264/AAC with burned-in captions, and uploads the
  MP4, SRT/VTT, thumbnail and frame audit into R2.

## Honest limits

- GitHub scheduled workflows are not always-on: the shortest reliable interval
  is about 5 minutes, and GitHub disables schedules after 60 days of inactivity.
- A queued job waits until the next run. Use the portal's **Render now** button
  after setting `GITHUB_REPO` / `GITHUB_DISPATCH_TOKEN` in the site deployment
  secrets for an immediate dispatch.
