# Musafir SMP — Java + Bedrock Crossplay on GitHub Actions

Ek hi Minecraft world, do editions:

```
PC / Java 26.3        ──TCP 25565──────────┐
                                           ├── Fabric server (world/)
Android / Bedrock 1.26.66.1 ──UDP 19132── Geyser-Fabric
                                           │
                                    Floodgate (online mode)
```

PC wale normal Java address se aate hain, phone wale Bedrock address se. Dono
ek hi server, same world, same chat. Server GitHub Actions ke **public repo**
runner pe chalta hai (4 vCPU / 16 GB / 14 GB SSD).

> **Purana BDS world yahan direct nahi khulega.** `worlds/Bedrock level` Java
> ke `world/` format me nahi hai. Fresh world se start karo. Purana progress
> chahiye to Amulet/Chunker se convert kar sakte ho, par conversion lossy hai.

## Stack

| Part | Kya use ho raha hai |
|---|---|
| Minecraft | Java Edition **26.3** (Fabric) |
| Loader | Fabric Loader **0.20.1** |
| Bridge | **Geyser-Fabric 2.12.2-b1333** |
| Auth bridge | **Floodgate-Fabric 2.2.7-b69** |
| Performance | Lithium, Krypton, FerriteCore |
| Host | GitHub Actions `ubuntu-latest`, Java 25 |
| Tunnel | playit.gg — Java TCP 25565 + Bedrock UDP 19132 |
| Backups | Private `mine-bot` releases, tag `java-world-backup` |
| Control | Discord bot in `mine-bot` (Render free) |

## Repos

```
projects/mine/
  mine-server/   # ye repo — workflow, Fabric server, Geyser, tunnel, backups
  mine-bot/      # private — Discord bot, status + world backups
```

## One-time setup

### 1. playit tunnels (do chahiye)

`PLAYIT_SECRET` repo secret pehle se hai. Workflow missing tunnels auto-create
karne ki koshish karta hai, lekin playit ka agent secret **read-only** hota hai,
isliye tunnels ek baar dashboard se banane padte hain:

1. [playit.gg](https://playit.gg) dashboard → agent → **Add tunnel**:
   - **Minecraft Java** → local port **25565** (TCP)
   - **Minecraft Bedrock** → local port **19132** (UDP)
2. Bedrock ke liye plain **Minecraft Bedrock** type lo, **"Minecraft Bedrock
   Dedicated Server" (NetherNet)** nahi. Geyser tunnel ke through RakNet use
   karta hai.
3. Purana **nethernet tunnel** (jo pehle BDS ke liye tha) dashboard se delete
   kar do. Woh `19132` use karta hai aur naye resolver se ignore hota hai, par
   agent pe pada rehne se confusion aur tunnel limit waste hota hai.
4. Tunnels create hone ke baad keep-alive workflow band ho sakta hai; server
   workflow wahi agent khud start karta hai.

Agar aapke paas writable agent key ho to `PLAYIT_AUTO_CREATE=true` rakhne se
workflow khud tunnels bana lega. Tunnel names default se alag hain to repo
**Variables** me `PLAYIT_JAVA_TUNNEL` aur `PLAYIT_BEDROCK_TUNNEL` set karo.
Warna workflow local port (25565 / 19132) se match karta hai.

### 2. Backup PAT

Fine-grained PAT banao:

- `Musafir02/mine-bot` — **Contents: Read and write** (world backups, status,
  control)
- `Musafir02/mine-server` — **Actions: Read and write** (bot dispatch ke liye)

`mine-server` → repo secret **`BACKUP_PAT`**. Wahi token `mine-bot` Render
service me **`GITHUB_TOKEN`** ke roop me lagta hai.

### 3. Auth mode

Workflow input `auth_mode`:

| Mode | Kiske liye | Server |
|---|---|---|
| `offline` (default) | Cracked/offline Java + Bedrock clients | `online-mode=false`, Geyser `auth-type=offline` |
| `online` | Legit Microsoft/Xbox accounts | `online-mode=true`, Geyser `auth-type=floodgate` |

Tumhare purane BDS setup me cracked clients allowed the, isliye default
**offline** hai. Legit accounts pe shift karna ho to `online` se run karo —
Bedrock players ko Xbox sign-in karna hoga, aur unhe Java account ki zaroorat
nahi hogi (Floodgate).

Offline mode me username spoof ho sakta hai. Sirf friends ke private server ke
liye theek hai.

## Server start

1. Repo → **Actions** → **Minecraft Server (Java + Bedrock)** → Run workflow.
2. `session_minutes` default **320** (max 330). Job timeout 355 min.
3. Run summary / log me dono addresses dikhte hain:
   - `Java join address: host:port`
   - `Bedrock join address: host:port`
4. PC: Minecraft Java **26.3** → Multiplayer → Add Server.
5. Phone: Minecraft → Play → Servers → Add Server → Bedrock address + port.

`!start` bhi wahi workflow dispatch karta hai. 6h handoff: bot 300 min pe next
run queue karta hai; `concurrency: minecraft-server` naya run tab start karta
hai jab purana save karke exit kare. Downtime ~3-5 min.

### Version lock

- Server: **26.3**
- PC clients: **26.3** (Modrinth instance)
- Android Bedrock: **1.26.66.1** — Geyser ke supported range (26.40–26.70) me
  hai

Geyser ka naya build aaye to `GEYSER_URL` + version update karo. BDS ki tarah
phone auto-update hone pe server ko same Bedrock protocol support karna chahiye.

## Backups

- Har **15 min** online backup: `save-off` → `save-all flush` → zip →
  `save-on`.
- Session end pe final backup, phir graceful `stop`.
- Har backup me: `world/`, `world_nether/`, `world_the_end/`, aur
  **`config/floodgate/`**.
- Upload: private `mine-bot` repo, release tag **`java-world-backup`**
  - `world-latest.zip` (restore ke liye)
  - `world-YYYYMMDD-HHMMSS.zip` (last 5 snapshots)
- Restore: workflow input `restore_backup` (default `world-latest.zip`) ya bot
  ka `!switch <backup>`.
- Fresh world: `restore_backup=none`.

**Floodgate key kabhi delete mat karo.** `config/floodgate/key.pem` Bedrock
players ki UUID banata hai; key badli to unka inventory/player data naya UUID
pe chala jayega. Backup usi liye key ko bhi include karta hai.

Agar manager crash ho jaye aur clean backup na bane, workflow ek
`world-crash-*.zip` fallback upload karta hai. `world-latest.zip` ko crash zip
se overwrite nahi karta.

## Mods

Server-side only, PC clients vanilla 26.3 se join kar sakte hain:

- Fabric API
- Geyser-Fabric + Floodgate-Fabric
- Lithium (game logic)
- Krypton (networking)
- FerriteCore (memory)

Content mods (custom blocks/items/entities) abhi mat daalo — Bedrock clients pe
render/behaviour galat aata hai. Voice chat mods bhi Bedrock pe nahi chalenge.

`view-distance=8`, `simulation-distance=6`, `max-players=12`. 4-core public
runner pe 10 players + Geyser realistic hai.

## Geyser config

Workflow env overrides use karta hai, isliye koi `config.yml` commit nahi:

| Env | Value |
|---|---|
| `GEYSER_BEDROCK_PORT` | `19132` |
| `GEYSER_BEDROCK_TRANSPORT` | `both` |
| `GEYSER_BEDROCK_WEBRTC_PORT` | `19133` |
| `GEYSER_JAVA_AUTH_TYPE` | `offline` ya `floodgate` |
| `GEYSER_MOTD_*`, `GEYSER_GAMEPLAY_SERVER_NAME` | branding |

Geyser apni config `server/config/Geyser-Fabric/config.yml` me generate karta
hai (env overrides file me nahi likhe jaate). Floodgate:
`server/config/floodgate/`.

`transport: both` RakNet + NetherNet dono enable karta hai. playit UDP tunnel
RakNet carry karta hai, isliye Bedrock clients connect kar paate hain.

## Files

```
.github/workflows/server.yml        # Fabric + mods + tunnel + manager
.github/workflows/playit-agent.yml  # tunnel setup / inspection
config/server.properties            # Java server settings
manager/runner.py                   # process, backups, status, control
scripts/resolve_tunnels.py          # playit -> JAVA_ADDRESS/BEDROCK_ADDRESS
docs/join.html                      # join page (PC + phone)
```

## Limits / warnings

- **6h job limit.** 320-min session + 355-min timeout + 300-min handoff.
- **Public runner:** 4 vCPU / 16 GB / 14 GB disk. `-Xmx6G`.
- **GitHub Releases:** 2 GB per asset. World isse bada hua to snapshots kam
  karo ya S3/R2 pe shift karo.
- **playit free:** tunnels shared infra pe hain; heavy load pe performance
  gir sakti hai.
- **GitHub ToS:** Actions game server hosting ke liye nahi bana; account
  suspension risk hai. Isko sirf friends ke chhote server ke liye use karo.
- **Backups private hain**, par `mine-server` public hai — tokens kabhi commit
  mat karo.

## Troubleshooting

**Phone "Unable to connect"**
1. Bedrock address/port sahi hai? (Java address phone me mat daalo.)
2. playit Bedrock tunnel plain **UDP 19132** pe hai? Purana nethernet tunnel
   delete karo — resolver use ignore karta hai.
3. `server/logs/latest.log` me Geyser line dekho — `Started Geyser on 0.0.0.0:19132`.
4. Bedrock version Geyser ke supported range me hai?

**"Floodgate key not found"**
- `online` mode me pehli baar Floodgate key generate karta hai. Ek run complete
  hone do; key backup me chali jayegi. Key missing ho to `config/floodgate/`
  restore karo, delete mat karo.

**Java players join nahi kar pa rahe**
- PC client 26.3 hai?
- `offline` mode me koi bhi username chalega; `online` mode me legit Microsoft
  account chahiye.
- Java address `host:port` dono ke saath add karo.

**Server start pe mod crash**
- `logs/manager.log` aur `server/logs/latest.log` dekho.
- Mods pinned hain; 26.3 ke liye hi hain. Geyser/Floodgate update karte waqt
  version match rakho.

## Security

- `PLAYIT_SECRET`, `BACKUP_PAT`, Discord token sirf repo secrets / Render env
  me.
- `BACKUP_PAT` ko sirf `mine-bot` Contents R/W aur `mine-server` Actions R/W
  tak limit karo.
- Public repo me world backups kabhi commit nahi hote.
