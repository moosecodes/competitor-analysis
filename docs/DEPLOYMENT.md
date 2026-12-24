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
                               api (FastAPI) ──┐ (also on outbound)
                                               │ backend network (internal, no internet)
                               worker (arq) ───┼──▶ redis (AOF in shared/data/redis)
                       signals-worker (arq) ───┘
                                 │ outbound network
                                 ▼
                       OpenAI, Tavily, Google sign-in, Stripe, Resend,
                       Slack, DuckDuckGo icons, Wikidata/Wikipedia, Spaces (backups)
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
    └── data/
        ├── redis/            # Redis AOF (uid 999)
        └── archive/          # the SQLite report archive (api and worker; eval cases exported here too)
                              # and signals.sqlite3 (api and signals-worker; app/signals/store.py)
                              # and visitors.sqlite3 (api and worker; app/visitors.py)
/opt/caddy-sites/compete.caddy
```

## Deploying

Deploys ship a `git archive` of a commit over SSH, because the repo is private
and the droplet has no GitHub credentials. Uncommitted changes are never
deployed.

```bash
deploy/deploy.sh v0.2.0                      # deploy a tag (or any ref; default HEAD)
deploy/deploy.sh v0.2.0 --env ~/compete.env  # also install or replace the secrets file
deploy/deploy.sh HEAD --build                # a ref GitHub Actions hasn't built: build it here
```

`deploy` isn't in the docker group and sudo needs a password, so you're asked
for it once. [`deploy/deploy.sh`](../deploy/deploy.sh) uploads the archive to
`~/compete-uploads` and runs [`deploy/remote-deploy.sh`](../deploy/remote-deploy.sh)
with sudo, which:

1. **Stops before changing anything** if `edge-caddy-1` isn't running or
   `/opt/caddy-sites` is missing.
2. Creates the layout above and, with `--env`, installs the secrets file
   (root, 600) and shreds the uploaded copy.
3. Unpacks the release, **pulls its images** from `ghcr.io/moosecodes`
   (`compete-api` and `compete-web`, tagged with the release name, built by the Deploy
   workflow), tags them with the names the compose file uses, and starts the stack without
   building anything. If an image can't be pulled (GitHub Actions hasn't built that ref, or
   the package isn't public), it stops before touching the running containers. With
   `--build`, it builds the images on the droplet instead: only for a ref GitHub Actions
   hasn't built, since the build shares the live site's memory (one took the droplet down,
   v0.1.152).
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
change secrets, including `ADMIN_EMAILS` (who gets the admin panel) and the Google and
email sign-in settings (see [accounts](DEVELOPMENT.md#accounts-and-the-admin-panel); with
neither Google nor email set up, the app is open to everyone). Accounts live in Redis, so
they survive deploys.

## Rolling back

**Automatic:** a release that fails its health check never becomes `current`,
and the previous release is restarted.

**Redeploy an older tag** (its images are pulled from the registry, as built then):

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

## CI/CD (GitHub Actions)

| Workflow | Runs on | Does |
|---|---|---|
| [`ci.yml`](../.github/workflows/ci.yml) | every push to `main` and every pull request | Backend: ruff, mypy, pytest. Frontend: types, lint, tests, build. Deploy scripts: shellcheck and both test harnesses. Caddy files validated, both Docker images built. |
| [`deploy.yml`](../.github/workflows/deploy.yml) | pushing a `vX.Y.Z` tag, or **Run workflow** with a tag | Runs CI on the tagged commit, refuses tags that aren't on `main`, builds both images and pushes them to `ghcr.io/moosecodes` (checking the droplet can pull them), deploys, then checks that `/api/meta` reports the new release. |

Releasing is the same as before, minus the password prompt:

```bash
git tag v0.1.5 && git push origin main v0.1.5
```

The images are public packages (`ghcr.io/moosecodes/compete-api` and `compete-web`): the
code is public anyway, and the droplet pulls them without credentials. The web build
uploads source maps to Sentry when the repo has a `SENTRY_AUTH_TOKEN` Actions secret
(Settings > Secrets and variables > Actions); without it the build works and the site's
stack traces are minified.

To roll back, open **Actions > Deploy > Run workflow** and enter an older tag. Only one
deploy runs at a time, and none is ever cancelled halfway. `deploy/deploy.sh` still
works for manual deploys and is the only way to change the secrets file (`--env`):
CI never sends or touches it.

### How CI gets in without your sudo password

A dedicated SSH key that can do exactly one thing:

- **`~deploy/.ssh/authorized_keys`**: the key has a forced command and `restrict` (no
  shell, no forwarding, no PTY). Whatever CI asks to run, sshd runs
  `sudo -n /usr/local/sbin/compete-ci-deploy "<what CI sent>"`.
- **`/usr/local/sbin/compete-ci-deploy`** ([source](../deploy/ci/compete-ci-deploy),
  root-owned): accepts only a release name like `v1.2.3-abc1234` and the release archive
  (up to 50 MB) on stdin, takes a lock, and runs that release's
  `deploy/remote-deploy.sh`, the same script a manual deploy runs. It works in a
  root-owned temp dir and is installed outside `/opt/compete`, which the deploy user owns.
- **`/etc/sudoers.d/compete-ci`**: `deploy` may run that one wrapper as root without a
  password. Every other `sudo` still asks for one.

The trust boundary doesn't change: whoever can push a tag to `main` can deploy code
that runs as root via Docker, exactly as with manual deploys. Protect `main` (and use
required reviews) if anyone else gets write access.
[`deploy/tests/ci-deploy.test.sh`](../deploy/tests/ci-deploy.test.sh) checks all of this
with real `sudo` in a container, including injection attempts.

### One-time setup

Run once (one sudo password prompt; needs `gh` logged in):

```bash
deploy/ci/install-ci-access.sh
```

It creates the key in a temp dir (it never stays on your Mac), installs the wrapper,
sudoers rule and key on the droplet, and stores these repository secrets:

| Secret | Value |
|---|---|
| `DEPLOY_SSH_KEY` | the CI private key |
| `DEPLOY_KNOWN_HOSTS` | the droplet's pinned host key (checked against your existing connection) |
| `DEPLOY_HOST`, `DEPLOY_USER` | `107.170.64.16`, `deploy` (resolved from the `yesterbox` alias) |

It finishes by checking that the key reaches the wrapper and can't run anything else.
Run it again to rotate the key. To revoke CI access entirely:

```bash
ssh -t yesterbox 'sudo rm /etc/sudoers.d/compete-ci /usr/local/sbin/compete-ci-deploy && \
  sed -i "/ compete-github-actions$/d" ~/.ssh/authorized_keys'
gh secret delete DEPLOY_SSH_KEY
```

## Operating

```bash
ssh -t yesterbox
cd /opt/compete/current
sudo docker compose -f deploy/compose.production.yaml ps
sudo docker compose -f deploy/compose.production.yaml logs -f --tail 100 worker
sudo docker compose -f deploy/compose.production.yaml restart api
```

Most routine operations don't need SSH: **Admin → Performance** shows run times, failures by
step and service, eval results and the live quality checks, and **Admin → Server tasks** backs
up, lists backups, summarises the archive, clears the PDF cache, runs the evals and exports
eval cases, with a progress bar and a log (each card shows the `docker exec` command it's the
same as). See [DEVELOPMENT.md](DEVELOPMENT.md#admin-performance-and-server-tasks).

Redis data survives restarts and redeploys (`shared/data/redis`). It holds the report
cache and also the accounts, plans, teams, keys and activity log, so don't `FLUSHDB`. To
clear only the cached reports (the archive in `shared/data/archive` keeps every version):

```bash
sudo docker compose -f deploy/compose.production.yaml exec redis sh -c \
  "redis-cli --scan --pattern 'compete:report:*' | xargs -r redis-cli del"
```

## Testing the deploy scripts

```bash
deploy/tests/remote-deploy.test.sh   # the deploy itself (40 checks)
deploy/tests/ci-deploy.test.sh       # the CI access path, with real sudo (35 checks)
```

Both run in CI on every push.

Runs `remote-deploy.sh` as root in a throwaway Debian container with fake
`docker` and `curl` commands. It covers the edge being down, a missing secrets
file, a first deploy, an unchanged site file, a failed health check with
rollback, a site file that fails validation or reload (with and without a
previous file), and release pruning. It needs Docker locally and touches
nothing outside the container.
