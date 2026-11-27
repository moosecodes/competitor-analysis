# Deployment

The app runs at **https://compete.moosecodes.net** on the DigitalOcean droplet
(SSH alias `yesterbox`, user `deploy`). It shares the droplet with other apps
but shares no Docker network, port or config file with any of them.

## How it fits on the droplet

```
Internet ──443──▶ edge-caddy-1 (/opt/edge, host network, TLS for every site)
                    │  imports /opt/caddy-sites/*.caddy
                    │  compete.caddy: reverse_proxy 127.0.0.1:8110
                    ▼
            127.0.0.1:8110 ──▶ web (Caddy: React build + /api proxy)
                                 │ frontend network
                                 ▼
                               api (FastAPI) ──┐
                                               │ backend network (internal, no internet)
                               worker (arq) ───┼──▶ redis (AOF in shared/data/redis)
                                 │ outbound network
                                 ▼
                             OpenAI, Tavily
```

| Thing | Value |
|---|---|
| Edge | Standalone Caddy app in `/opt/edge`, container `edge-caddy-1`, host network, owns :80/:443, gets TLS certificates automatically |
| Site block | [`deploy/compete.caddy`](../deploy/compete.caddy), installed as `/opt/caddy-sites/compete.caddy` |
| Port | `127.0.0.1:8110` (others in use: 8080 Yesterbox, 8090 RAG chatbot, 8100 Talent Match) |
| Compose project | `compete` ([`deploy/compose.production.yaml`](../deploy/compose.production.yaml)) |
| Web container config | [`deploy/Caddyfile`](../deploy/Caddyfile) |
| DNS | `compete.moosecodes.net` A record → `107.170.64.16` (GoDaddy) |

Only `web` publishes a port, and only on 127.0.0.1. The app's three Docker
networks are its own, with no fixed subnets and nothing external. Redis is on
an internal network and can't reach the internet. Every container is
read-only, drops all Linux capabilities and has a memory limit.

**Client IPs (rate limiting).** The edge doesn't trust visitors, so it discards
any `X-Forwarded-For` they send and sets the real client IP. The web container
trusts the edge (it arrives from a private Docker gateway address) and passes
the header on, and uvicorn reads it. This is only safe because port 8110 is
bound to 127.0.0.1: nothing but the edge can reach the web container.

**Health check.** `/api/health` returns 200 only when Redis answers *and* the
worker's heartbeat (refreshed every 10 s) is present, so a release whose
worker crashes on startup (a bad key in `compete.env`, say) fails its deploy.

### Layout on the droplet

```
/opt/compete/
├── releases/<tag>-<sha>/     # one unpacked `git archive` per deploy (newest 5 kept)
├── current -> releases/...   # the release that last passed its health check
└── shared/                   # root, 700
    ├── compete.env           # secrets (root, 600)
    └── data/redis/           # Redis AOF (uid 999)
/opt/caddy-sites/compete.caddy
```

## Deploying

Deploys ship a `git archive` of a commit over SSH, because the repo is private
and the droplet has no GitHub credentials. Uncommitted changes are never
deployed.

```bash
deploy/deploy.sh v0.2.0                      # deploy a tag (or any ref; default HEAD)
deploy/deploy.sh v0.2.0 --env ~/compete.env  # also install or replace the secrets file
```

`deploy` isn't in the docker group and sudo needs a password, so you're asked
for it once. [`deploy/deploy.sh`](../deploy/deploy.sh) uploads the archive to
`~/compete-uploads` and runs [`deploy/remote-deploy.sh`](../deploy/remote-deploy.sh)
with sudo, which:

1. **Stops before changing anything** if `edge-caddy-1` isn't running or
   `/opt/caddy-sites` is missing.
2. Creates the layout above and, with `--env`, installs the secrets file
   (root, 600) and shreds the uploaded copy.
3. Unpacks the release, builds the images (tagged with the release name) and
   starts the stack.
4. Waits up to 90 s for `http://127.0.0.1:8110/api/health` (Redis reachable and the worker
   sending heartbeats). If that fails, it
   prints the logs and **restarts the previous release**; `current` is not
   moved.
5. On success, points `current` at the release and prunes old releases and
   their images.
6. **Only if `deploy/compete.caddy` changed**, installs it as
   `/opt/caddy-sites/compete.caddy`, then runs

   ```bash
   docker exec edge-caddy-1 caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
   docker exec edge-caddy-1 caddy reload   --config /etc/caddy/Caddyfile --adapter caddyfile
   ```

   If either fails, it puts the previous site file back (or removes the new
   one) and exits non-zero. The new app release stays live in that case,
   because it already passed its health check, and Caddy keeps serving its
   previous config.

The script never touches `/opt/edge` or any other app's files.

## First deploy

1. **Create the secrets file locally, outside the repo:**

   ```bash
   cp deploy/compete.env.example ~/compete.env
   chmod 600 ~/compete.env
   $EDITOR ~/compete.env    # OPENAI_API_KEY, TAVILY_API_KEY, model settings
   ```

   `*.env` is gitignored, but keeping it outside the repo makes it impossible
   to commit by accident.

2. **Check the edge is up:**

   ```bash
   ssh yesterbox 'sudo docker ps --filter name=edge-caddy-1 --format "{{.Names}} {{.Status}}"'
   ```

3. **Tag and deploy:**

   ```bash
   git tag v0.1.0
   deploy/deploy.sh v0.1.0 --env ~/compete.env
   ```

4. **Verify:**

   ```bash
   curl -fsS https://compete.moosecodes.net/api/health
   ssh yesterbox 'cd /opt/compete/current && sudo docker compose -f deploy/compose.production.yaml ps'
   ```

After this, `deploy/deploy.sh <tag>` is enough. Use `--env` again only to
change secrets.

## Rolling back

**Automatic:** a release that fails its health check never becomes `current`,
and the previous release is restarted.

**Redeploy an older tag** (rebuilds it):

```bash
deploy/deploy.sh v0.1.0
```

**Switch to a kept release without rebuilding** (its images are still on the
droplet; the compose defaults are the droplet's real paths):

```bash
ssh -t yesterbox
ls -1t /opt/compete/releases                 # pick one, e.g. v0.1.0-abc1234
cd /opt/compete/releases/v0.1.0-abc1234
sudo COMPETE_VERSION=v0.1.0-abc1234 docker compose -f deploy/compose.production.yaml up -d --remove-orphans
curl -fsS http://127.0.0.1:8110/api/health && sudo ln -sfn "$PWD" /opt/compete/current
```

**Site block:** redeploying an older tag reinstalls its `compete.caddy`. To
take the site off the edge entirely:

```bash
ssh -t yesterbox 'sudo rm /opt/caddy-sites/compete.caddy && \
  sudo docker exec edge-caddy-1 caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && \
  sudo docker exec edge-caddy-1 caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile'
```

## Operating

```bash
ssh -t yesterbox
cd /opt/compete/current
sudo docker compose -f deploy/compose.production.yaml ps
sudo docker compose -f deploy/compose.production.yaml logs -f --tail 100 worker
sudo docker compose -f deploy/compose.production.yaml restart api
```

Redis data survives restarts and redeploys (`shared/data/redis`). To clear the
report cache: `sudo docker compose -f deploy/compose.production.yaml exec redis redis-cli FLUSHDB`.

## Testing the deploy scripts

```bash
deploy/tests/remote-deploy.test.sh
```

Runs `remote-deploy.sh` as root in a throwaway Debian container with fake
`docker` and `curl` commands. It covers the edge being down, a missing secrets
file, a first deploy, an unchanged site file, a failed health check with
rollback, a site file that fails validation or reload (with and without a
previous file), and release pruning. It needs Docker locally and touches
nothing outside the container.
