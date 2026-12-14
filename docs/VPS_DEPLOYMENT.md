# Deploy Pure Bullion AI on a VPS (git pull + Docker Compose build)

The VPS keeps a Git checkout of this repo. Deploying is: **pull the code, let Docker Compose rebuild
the image from that code, restart the containers.** No Docker Hub and no image registry are involved.

The stack (`docker-compose.yml`):

| Service | What it does |
|---|---|
| `postgres` | PostgreSQL 16 + pgvector (volume `pgdata`) |
| `redis` | Redis 7 (volume `redisdata`) |
| `migrate` | Runs `alembic upgrade head`, then exits with code `0` |
| `api` | FastAPI on container port `8004`, published on `127.0.0.1:8004` only. **Builds the image** `purebullion-ai:local` from the checkout |
| `worker` | Celery worker (same image) |
| `beat` | Celery beat scheduler (same image) |

All published ports bind to `127.0.0.1`, so nothing is reachable from the internet. NestJS runs
separately and calls the AI service over a private connection (step 6).

Commands target **Ubuntu 22.04 / 24.04** with SSH access and `sudo`.

---

## 0. On your PC: push the code you want to deploy

The VPS deploys whatever is on GitHub, so commit and push first.

```bash
git status --short --branch
git push origin main
```

Never commit `.env`. This should print nothing:

```bash
git ls-files .env .env.local .env.production
```

Then log in to the VPS:

```bash
ssh ubuntu@YOUR_VPS_IP
```

Everything below runs **on the VPS** in Bash.

---

## 1. Install Docker, Compose and Git (once)

Skip this if `docker compose version` already works on the server.
[Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git openssl nano
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

. /etc/os-release
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

Let your user run `docker` without `sudo` (the `docker` group is root-equivalent; only add trusted users):

```bash
sudo usermod -aG docker "$USER"
exit
```

SSH back in, then check:

```bash
docker version
docker compose version
git --version
```

---

## 2. Give the VPS read access to the GitHub repo (once)

The repo is `FSDTeam-SAA/purebullion_ai`. Use a read-only **deploy key** so the VPS can pull
without your personal GitHub credentials.

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/purebullion_deploy -N '' -C 'purebullion-vps-deploy'

cat >> ~/.ssh/config <<'EOF'
Host github-purebullion
  HostName github.com
  User git
  IdentityFile ~/.ssh/purebullion_deploy
  IdentitiesOnly yes
EOF
chmod 600 ~/.ssh/config

cat ~/.ssh/purebullion_deploy.pub
```

Copy the printed `ssh-ed25519 ...` line. On GitHub open the repo →
**Settings → Deploy keys → Add deploy key**, paste it, leave **Allow write access** unchecked, save.

Trust GitHub's host key and test the connection:

```bash
ssh-keyscan -t ed25519 github.com >> ~/.ssh/known_hosts
ssh-keygen -lf ~/.ssh/known_hosts | grep github.com
ssh -T github-purebullion
```

The fingerprint must be `SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU`
([GitHub's published fingerprints](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)).
The test prints `You've successfully authenticated ... but GitHub does not provide shell access.` — that is success.

---

## 3. Clone the code (once)

```bash
git clone git@github-purebullion:FSDTeam-SAA/purebullion_ai.git ~/purebullion_ai
cd ~/purebullion_ai
git log --oneline -1
```

All later commands run from `~/purebullion_ai`.

---

## 4. Create `.env` (once)

`.env` lives only on the VPS. It is git-ignored, so `git pull` never touches it, and it is excluded
from the Docker image by `.dockerignore`.

For a **new** database, this generates the service token and the PostgreSQL password and pins the
Compose project name (which fixes the volume names to `purebullion-ai_pgdata` / `purebullion-ai_redisdata`).
It does nothing if `.env` already exists.

```bash
cd ~/purebullion_ai
umask 077
if [ ! -e .env ]; then
  cp .env.example .env
  sed -i \
    -e 's/^APP_ENV=local$/APP_ENV=production/' \
    -e "s/^SERVICE_TOKEN=$/SERVICE_TOKEN=$(openssl rand -hex 32)/" \
    -e "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 32)/" \
    -e 's/^# COMPOSE_PROJECT_NAME=.*/COMPOSE_PROJECT_NAME=purebullion-ai/' \
    .env
fi
chmod 600 .env
nano .env
```

Set or check these values:

| Setting | Value |
|---|---|
| `APP_ENV` | `production` |
| `SERVICE_TOKEN` | Generated above. Put the **same** value in NestJS as `PB_AI_SERVICE_TOKEN`. |
| `BACKEND_API_TOKEN` | Same value as NestJS `AI_SERVICE_TOKEN`. |
| `BACKEND_API_BASE_URL` | NestJS internal AI URL as seen **from inside a container** — see step 6. `localhost` does not work from a container. |
| `LLM_PROVIDER` / `OPENAI_API_KEY` | `openai` and a valid OpenAI API key. |
| `TIER_LIMITS_JSON` | Your approved tiers and limits. Tiers not listed get no assistant access. |
| `BRIEFING_SCHEDULE_ENABLED` | `false` for the first deployment. |
| `COMPOSE_PROJECT_NAME` | `purebullion-ai`. If you are moving an existing deployment, use its old project name (step 10). |
| `PB_AI_API_PORT` | Host port for the API, default `8004`. Change it if `8004` is taken. |
| `PB_AI_POSTGRES_PORT` / `PB_AI_REDIS_PORT` | Loopback host ports, default `5432` / `6379`. Change them if the VPS already runs PostgreSQL or Redis. |

`DATABASE_URL` and `REDIS_URL` in `.env` are ignored by the containers — Compose sets them to the
internal `postgres` and `redis` services. Keep `POSTGRES_PASSWORD` unchanged once the database volume exists.

Check that Compose can read everything:

```bash
docker compose config --quiet && echo "compose OK"
```

---

## 5. First build and start

```bash
cd ~/purebullion_ai
docker compose pull postgres redis
docker compose up -d --build --wait --wait-timeout 180
```

What happens: Compose builds `purebullion-ai:local` from the `Dockerfile` in the checkout, starts
PostgreSQL and Redis, runs `migrate` (must exit `0`), then starts `api`, `worker` and `beat`.

Check it:

```bash
docker compose ps --all
docker compose logs --tail=50 migrate
curl --fail --silent --show-error http://127.0.0.1:8004/health/ready; echo
```

`/health/ready` reports PostgreSQL and Redis. Use your `PB_AI_API_PORT` if you changed it.

---

## 6. Connect NestJS

Both sides need matching tokens: AI `SERVICE_TOKEN` = NestJS `PB_AI_SERVICE_TOKEN`, and AI
`BACKEND_API_TOKEN` = NestJS `AI_SERVICE_TOKEN`. Start with `PB_AI_TIMEOUT_MS=120000` in NestJS.
[Backend integration contract](BACKEND_AI_INTEGRATION.md#2-config-and-credentials)

After changing the AI `.env`, apply it with `docker compose up -d --wait`.

### A. NestJS runs directly on the VPS (not in Docker)

- NestJS: `PB_AI_BASE_URL=http://127.0.0.1:8004`
- AI `.env`: `BACKEND_API_BASE_URL=http://host.docker.internal:5000/api/v1/internal/ai` (use the real NestJS port)

The compose file maps `host.docker.internal` to the host. NestJS must listen on an address the
containers can reach (`0.0.0.0` or the Docker bridge gateway), not only `127.0.0.1`. The gateway address is:

```bash
docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'
```

If you listen on `0.0.0.0`, block that port from the internet with your firewall.

### B. NestJS runs in Docker on the same VPS

Create a shared network and attach the NestJS container to it with the alias `backend`:

```bash
docker network inspect purebullion-backend >/dev/null 2>&1 || docker network create purebullion-backend
docker ps --format '{{.Names}}'
backend_container='your-nestjs-container'
docker network connect --alias backend purebullion-backend "$backend_container"
```

Also add that network and alias to the NestJS compose file so they survive a NestJS redeploy.

Attach the AI `api` and `worker` to the same network with a local override file. Compose loads
`docker-compose.override.yml` automatically, and it is git-ignored, so `git pull` keeps it.

```bash
cd ~/purebullion_ai
cat > docker-compose.override.yml <<'YAML'
services:
  api:
    networks:
      default: {}
      backend:
        aliases: [purebullion-ai]
  worker:
    networks: [default, backend]

networks:
  backend:
    external: true
    name: purebullion-backend
YAML
docker compose config --quiet && docker compose up -d --wait
```

- NestJS: `PB_AI_BASE_URL=http://purebullion-ai:8004`
- AI `.env`: `BACKEND_API_BASE_URL=http://backend:5000/api/v1/internal/ai` (use the NestJS container's port)

### C. NestJS runs on another host (e.g. Render)

Set `BACKEND_API_BASE_URL` to the backend's reachable internal AI URL. Expose the AI API to NestJS
only through a protected private route (VPN/tunnel, or an HTTPS reverse proxy with restricted
access) to `127.0.0.1:8004`. For a proxy, keep `/v1/chat` streaming (no response buffering) and
allow long timeouts. Never open port `8004` to the public internet.

---

## 7. Verify the backend and the LLM

Backend routing and token, from inside the AI container (prints the status only, never the token).
Expect HTTP `200`:

```bash
cd ~/purebullion_ai
docker compose exec -T api python - <<'PY'
import asyncio

import httpx

from pb_ai.config import get_settings
from pb_ai.providers.backend_client import create_http_client


async def main() -> None:
    async with create_http_client(get_settings()) as client:
        try:
            result = await client.get("/market-overview")
        except httpx.RequestError as exc:
            raise SystemExit(f"NestJS connection failed ({type(exc).__name__})") from None
        print(f"NestJS market overview HTTP {result.status_code}")
        if not result.is_success:
            raise SystemExit(1)


asyncio.run(main())
PY
```

End-to-end chat (SSE). Enter the AI `SERVICE_TOKEN` at the hidden prompt and a tier listed in
`TIER_LIMITS_JSON`. This uses one message of that tier and stores a conversation. Look for
`event: done`.

```bash
read -rsp 'AI SERVICE_TOKEN: ' ai_token; printf '\n'
read -rp 'Allowed AI tier: ' ai_tier
curl --fail-with-body --silent --show-error --no-buffer --max-time 120 \
  --header @- \
  --header 'Content-Type: application/json' \
  --header 'X-User-Id: vps-smoke-test' \
  --header "X-User-Tier: $ai_tier" \
  --data '{"message":"What is the latest AAPL quote?"}' \
  http://127.0.0.1:8004/v1/chat \
  <<< "Authorization: Bearer $ai_token"
unset ai_token ai_tier
```

---

## 8. Deploy an update (every release)

On your PC: commit and `git push origin main`. Then on the VPS:

```bash
cd ~/purebullion_ai
git pull --ff-only
docker compose pull postgres redis
docker compose up -d --build --wait --wait-timeout 180
docker compose ps --all
curl --fail --silent --show-error http://127.0.0.1:8004/health/ready; echo
docker image prune -f
```

`--build` rebuilds the image from the pulled code (unchanged layers come from the build cache, so
it is fast), `migrate` applies any new migrations, and only containers whose image or config
changed are recreated. `docker image prune -f` removes the previous, now-untagged image.

To pick up a newer Python base image as well (e.g. monthly security updates):

```bash
docker compose build --pull api && docker compose up -d --wait
```

### Optional: one-command deploy script

Kept outside the checkout so it never conflicts with `git pull`. It backs up the database first.

```bash
cat > ~/deploy-purebullion.sh <<'BASH'
#!/usr/bin/env bash
set -euo pipefail
cd ~/purebullion_ai

echo "==> Backing up database"
umask 077
mkdir -p ~/purebullion-backups
backup=~/purebullion-backups/purebullion-$(date -u +%Y%m%dT%H%M%SZ).dump
if docker compose ps --status running --services | grep -qx postgres; then
  docker compose exec -T postgres pg_dump -U purebullion -d purebullion -Fc > "$backup"
  echo "    saved $backup"
fi

echo "==> Pulling code"
before=$(git rev-parse --short HEAD)
git pull --ff-only
after=$(git rev-parse --short HEAD)
echo "    $before -> $after"

echo "==> Building and starting"
docker compose pull postgres redis
docker compose up -d --build --wait --wait-timeout 180

echo "==> Health"
api_port=$(docker compose port api 8004 | awk -F: '{print $NF}')
curl --fail --silent --show-error "http://127.0.0.1:${api_port}/health/ready"; echo
docker compose ps --all
docker image prune -f >/dev/null
echo "==> Deployed $after"
BASH
chmod 700 ~/deploy-purebullion.sh
```

Then every deploy is:

```bash
~/deploy-purebullion.sh
```

---

## 9. Operate: logs, restart, rollback, backups

Logs:

```bash
cd ~/purebullion_ai
docker compose logs -f --tail=100 api
docker compose logs --tail=100 migrate worker beat postgres redis
```

Restart / stop / start (volumes and data are kept):

```bash
docker compose restart api worker beat
docker compose stop
docker compose up -d --wait
```

Never run `docker compose down -v` — `-v` deletes the database and Redis volumes.

Roll back to an earlier commit (migrations are **not** reverted automatically; restore a backup if
a migration must be undone):

```bash
cd ~/purebullion_ai
git log --oneline -10
git checkout <commit-sha>
docker compose up -d --build --wait
# return to normal later:
git checkout main && git pull --ff-only && docker compose up -d --build --wait
```

Manual backup and restore check:

```bash
umask 077
mkdir -p ~/purebullion-backups
backup=~/purebullion-backups/purebullion-$(date -u +%Y%m%dT%H%M%SZ).dump
docker compose exec -T postgres pg_dump -U purebullion -d purebullion -Fc > "$backup" &&
  docker compose exec -T postgres pg_restore --list < "$backup" >/dev/null &&
  echo "Backup OK: $backup"
```

Restore a backup into the running database (overwrites current data):

```bash
docker compose stop api worker beat
docker compose exec -T postgres pg_restore -U purebullion -d purebullion --clean --if-exists < ~/purebullion-backups/FILE.dump
docker compose up -d --wait
```

Free disk space from old builds:

```bash
docker image prune -f
docker builder prune -f --filter until=168h
df -h /
```

Troubleshooting:

| Symptom | Check |
|---|---|
| `up --wait` fails | `docker compose ps --all` and `docker compose logs --tail=100 migrate api` |
| `migrate` exited non-zero | `POSTGRES_PASSWORD` must match the one the volume was created with |
| `port is already allocated` | Set `PB_AI_API_PORT` / `PB_AI_POSTGRES_PORT` / `PB_AI_REDIS_PORT` in `.env` |
| `git pull` refuses (local changes) | `git status` — don't edit tracked files on the VPS; put VPS-only settings in `.env` or `docker-compose.override.yml` |
| Backend test gives `401`/`403` | `BACKEND_API_TOKEN` vs NestJS `AI_SERVICE_TOKEN` |
| Backend test gives `ConnectError` | `BACKEND_API_BASE_URL` (step 6) and the NestJS listen address |
| NestJS gets `401` from the AI | `SERVICE_TOKEN` vs NestJS `PB_AI_SERVICE_TOKEN` |

---

## 10. Moving an existing deployment to this setup (once)

Earlier deployments used a Docker Hub image, or an uploaded archive with `compose-vps` and
`compose.vps.yml`. Reuse the same Compose project name so the new stack keeps the existing
database and Redis volumes.

Find the old project name and volumes:

```bash
docker compose ls --all
docker volume ls | grep -E 'pgdata|redisdata'
```

Back up the old database first, using the old stack's command (`./compose-vps` in the old folder,
or `docker compose` where its compose file is):

```bash
umask 077; mkdir -p ~/purebullion-backups
cd ~/purebullion-ai          # old deployment folder
./compose-vps exec -T postgres pg_dump -U purebullion -d purebullion -Fc \
  > ~/purebullion-backups/pre-migration.dump
```

Do steps 2 and 3 (clone into `~/purebullion_ai`), then reuse the old `.env` and set the old project
name in it:

```bash
install -m 600 ~/purebullion-ai/.env ~/purebullion_ai/.env
nano ~/purebullion_ai/.env     # COMPOSE_PROJECT_NAME=<NAME column from "docker compose ls">
```

Stop the old stack **without** `-v`, then start the new one:

```bash
cd ~/purebullion-ai && ./compose-vps down
cd ~/purebullion_ai && docker compose pull postgres redis && docker compose up -d --build --wait --wait-timeout 180
docker compose ps --all
```

If the old setup used the `purebullion-backend` network for NestJS, create
`docker-compose.override.yml` as in step 6B. Once the new stack is verified, the old
`~/purebullion-ai` folder and the `tauhidhasansaa/purebullion-ai` image are no longer needed.
