# Musafir SMP — Bedrock Server on GitHub Actions

Bedrock-only Minecraft server (Android **1.26.66.1**) jo GitHub Actions pe chalta hai. Server lifecycle aur online world backups **colby-campbell/bedrock-server-manager** ke core se chalte hain; tunnel **Bedrock Node** ka hai; Discord control alag private repo **`mine-bot`** se hota hai.

> **No WaterdogPE, no playit.** Bedrock Node raw TCP + UDP forward karta hai, isliye BDS apna NetherNet signaling khud chalata hai. Xbox auth, XUID, whitelist aur inventory sab vanilla BDS handle karta hai.

## Stack

| Part | Kya use ho raha hai |
|---|---|
| Server | Bedrock Dedicated Server **1.26.66.1**, `transport=nethernet` |
| Host | GitHub Actions (`ubuntu-latest`) |
| Manager | `manager/` — colby-campbell/bedrock-server-manager core (GPL-3.0) |
| Tunnel | **Bedrock Node Tunnel** v1.4.1, 1× TCP + 4× UDP NetherNet block |
| World backups | `mine-bot` private GitHub Releases (`world-backup` tag) |
| Control | Discord bot in `mine-bot`, running on Render free |

## Repos

```
projects/mine/
  mine-server/   # ye repo — BDS, manager, tunnel, Actions workflow
  mine-bot/      # private — Discord bot, world backups, status release
```

## Setup (one-time)

### 1. Bedrock Node token

1. [bedrocknode.net](https://bedrocknode.net) → **Create Free Tunnel Account**.
2. Region: **Asia-Pacific (Singapore Hub)**; type: **Vanilla Bedrock (1 TCP + 4 UDP)**.
3. Dashboard → **🔑 Token File** → token copy karo.
4. `mine-server` repo → **Settings → Secrets and variables → Actions → New repository secret**:
   - `BEDROCKNODE_TOKEN` = token

Optional variable `BEDROCKNODE_NODE` (default `ASIA`).

### 2. Backup PAT

Ek fine-grained PAT banao:

- `Musafir02/mine-server` — **Actions: Read and write**
- `Musafir02/mine-bot` — **Contents: Read and write**

Isko do jagah lagao:

- `mine-server` → repo secret **`BACKUP_PAT`** (workflow backups/status ke liye)
- `mine-bot` Render service → env **`GITHUB_TOKEN`** (bot dispatch + backups ke liye)

### 3. Discord bot

`mine-bot/README.md` follow karo: Discord token, Render free web service, UptimeRobot keep-alive. Bot commands: `!start`, `!stop`, `!restart`, `!switch`, `!status`, `!address`, `!backups`.

## Server start

1. Repo → **Actions** → **Bedrock Server** → **Run workflow**.
2. `session_minutes` default `320` (max 330). Job timeout 355 min.
3. Run summary me **Join address** (`IP:port`) dikhega.
4. Phone: Minecraft → Play → Servers → Add Server → wahi IP/port.

`!start` bhi wahi workflow dispatch karta hai. 6h handoff: bot 300 min pe next run queue karta hai; workflow ka `concurrency: bedrock-server` group naya run tab start karta hai jab purana save karke exit kare.

## World backups

- Session ke dauraan har **30 min** online backup (`save hold` / `save query` / `save resume`).
- Session end pe final online + offline backup.
- Har backup `mine-bot` ke **`world-backup`** release me upload hota hai:
  - `world-latest.zip` (latest, restore ke liye)
  - `world-YYYYMMDD-HHMMSS.zip` (last 5 snapshots)
- Restore: bot ka `!switch <backup>` ya workflow input `restore_backup`.
- Backup zip ka layout `worlds/<level-name>/...` hai, isliye direct `server/` me unzip hota hai.

`settings.toml` me `auto_update=false` hai — BDS version pinned rehta hai. Manager ka scheduled-restart thread start nahi hota; session timer `manager/runner.py` chalata hai.

## Error code "Guardian" (join nahi ho raha)

Ye server/tunnel ka error nahi hai. Client ka Microsoft/Xbox sign-in fail ho raha hai. 1.26.66 pe kuch accounts ke liye Mojang bug bhi hai (`MCPE-244692`).

Phone pe try karo:

1. Minecraft → Settings → Profile → **Sign out**, phir wapas sign in.
2. Android Settings → Apps → Minecraft → **Clear cache** (data clear mat karo).
3. Date/time automatic; VPN, private DNS, ad-blocker off; mobile data pe test karo.
4. Xbox privacy: "You can join multiplayer games" aur "You can play with people outside Xbox Live" = **Allow**.
5. Kisi doosre public Bedrock server pe test karo. Wahan bhi Guardian aaye to client/account side issue hai.

Server side se `online-mode=false` karke bypass mat karo — XUID/whitelist/inventory toot jayega.

## Whitelist

Abhi `allow-list=false` hai. Enable karne ke liye:

1. Server chalao, join karo, `logs/` ya run artifact me `Player connected: <Name>, xuid: <number>` dekho.
2. `config/allowlist.json` me entry add karo:

```json
[
  {
    "name": "TumharaNaam",
    "xuid": "2535XXXXXXXXXXXX",
    "ignoresPlayerLimit": false
  }
]
```

3. `config/server.properties` me `allow-list=true` karo.
4. Commit karo; next run se sirf whitelisted players join kar payenge.

Ops: `config/permissions.json` me `{"permission":"operator","xuid":"..."}`.

## Important limits

- **Session max ~5.5 ghante.** Bot 6h handoff queue karta hai; downtime ~3-5 min.
- **Backups private hain**, par GitHub Releases 2GB/asset tak. Bada world ho to snapshots kam kar denge.
- **Version lock:** phone aur BDS same version. Phone update hua to naya BDS release asset + `BDS_VERSION`/`BDS_URL` update karo.
- **Free tunnel = 4 UDP ports shared.** 10 players tak theek, heavy load pe performance gir sakti hai. Port inactivity pe recycle ho sakta hai; har run ka address summary se lo.
- **Bedrock Node naya project hai** (Nov 2026). Client open-source + SHA-verified, par service small team chalati hai. Down ho to tunnel badalna padega.
- **GitHub ToS:** Actions game server hosting ke liye nahi bana; account suspension risk hai.

## Files

```
.github/workflows/server.yml   # BDS download, tunnel, manager, cache, logs
manager/                       # colby core (ServerRunner, ServerAutomation) + runner.py
settings.toml                  # manager config
config/server.properties       # BDS settings
config/allowlist.json          # whitelist
config/permissions.json        # ops
```

## Attribution

`manager/core` aur `manager/utils` from
[`colby-campbell/bedrock-server-manager`](https://github.com/colby-campbell/bedrock-server-manager),
GPL-3.0 (see `manager/LICENSE`). `manager/runner.py` is the GitHub Actions
wrapper added here.

## Security

- `BEDROCKNODE_TOKEN`, `BACKUP_PAT`, Discord token kabhi commit mat karo.
- `BACKUP_PAT` sirf `mine-server` (Actions R/W) aur `mine-bot` (Contents R/W) tak limited rakho.
- Bot token sirf Render env me.