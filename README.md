# Musafir SMP — Bedrock Server on GitHub Actions

Bedrock-only Minecraft server (Android **1.26.66.1**) jo GitHub Actions pe chalta hai aur playit.gg tunnel se public hota hai. Discord bot control Phase 3–4 me aayega.

> Phase 1: server manually start hota hai (workflow dispatch). World GitHub Actions cache me persist karta hai.

## Stack

| Part | Kya use ho raha hai |
|---|---|
| Server | Bedrock Dedicated Server **1.26.66.1** |
| Host | GitHub Actions (`ubuntu-latest`) |
| Tunnel | playit.gg (UDP 19132) |
| World storage | GitHub Actions cache (temporary — Phase 2 me R2) |
| Control | Manual workflow dispatch (Phase 1) |

## Setup (one-time)

### 1. playit.gg account + agent secret

1. [playit.gg](https://playit.gg) pe account banao.
2. Dashboard → **Agents** → new agent → secret key copy karo.
3. GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `PLAYIT_SECRET`
   - Value: playit agent secret

### 2. playit tunnel (Bedrock UDP)

1. playit dashboard → **Tunnels** → new tunnel.
2. Type: **Minecraft Bedrock (UDP)** (ya custom UDP).
3. Local address: `127.0.0.1`, local port: `19132`.
4. Save karo. Dashboard tumhe public address + port dega (e.g. `something.playit.gg` + `12345`).

### 3. Server start

1. Repo → **Actions** → **Bedrock Server** → **Run workflow**.
2. `session_minutes` default `320` hai (max 330). GitHub ka hard limit 360 min hai.
3. Run hone do. Pehli baar BDS download + start me 2–4 min lagte hain.

### 4. Phone se connect

Minecraft (Android) → **Play → Servers → Add Server**:

- Address: playit ka public address
- Port: playit ka port

## Whitelist (zaroori)

Abhi `config/server.properties` me `allow-list=false` hai — pehle test ke liye. Iska matlab address jiske paas hai wo join kar sakta hai. Enable karne ka tarika:

1. Ek baar server chalao aur join karo.
2. GitHub run page → **Artifacts** → `console-<run_id>` download karo.
3. `console.log` me search karo: `Player connected: <Name>, xuid: <number>`.
4. `config/allowlist.json` me entry add karo:

```json
[
  {
    "name": "TumharaNaam",
    "xuid": "2535XXXXXXXXXXXX",
    "ignoresPlayerLimit": false
  }
]
```

5. `config/server.properties` me `allow-list=true` karo.
6. Commit karo, next run se sirf whitelisted players join kar payenge.

Ops ke liye `config/permissions.json`:

```json
[
  {
    "permission": "operator",
    "xuid": "2535XXXXXXXXXXXX"
  }
]
```

## Important limits

- **Session max ~5.5 ghante.** Har run ke baad naya run start karna padega. Discord bot Phase 4 me `/start` `/stop` karega.
- **World cache me hai.** 7 din tak server na chalao toh cache evict ho sakta hai. Phase 2 me R2 backup aayega.
- **Version lock:** phone aur BDS ka version same hona chahiye. Phone update hua toh naya BDS release asset upload karke `.github/workflows/server.yml` me `BDS_VERSION` + `BDS_URL` update karo. Preview/beta client stable BDS se connect nahi hoga.
- **BDS source:** server zip repo ke GitHub Release (`bds-1.26.66.1`) me mirror hai, kyunki minecraft.net se runner download reliable nahi tha. Workflow us zip ko Actions cache bhi karta hai, taaki har run pe download na ho.
- **Public repo:** logs aur artifacts public hain. Secrets print mat karo. playit address bhi public artifact me aa sakta hai.
- **GitHub ToS:** Actions game server hosting ke liye nahi bana hai. Account suspension ka risk hai — apna risk hai.

## Files

```
.github/workflows/server.yml   # BDS download, playit, world cache, logs
scripts/run-server.sh          # graceful stop + session timer
config/server.properties       # server settings
config/allowlist.json          # whitelist (XUID)
config/permissions.json        # ops
```

## Roadmap

- [x] Phase 1: BDS + playit + manual run
- [ ] Phase 2: R2 world backups (periodic + stop pe)
- [ ] Phase 3: Discord bot on Render (`/status`)
- [ ] Phase 4: `/start`, `/stop`, concurrency lock
- [ ] Phase 5: `/whitelist add/remove`
- [ ] Phase 6: 6h handoff, alerts, backup retention

## Security

- Kabhi bhi token/secret commit mat karo. `PLAYIT_SECRET` sirf repo secret me rakho.
- Bot token Render ke environment variables me rahega, repo me nahi.
