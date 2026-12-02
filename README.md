# Musafir SMP — Bedrock Server on GitHub Actions

Bedrock-only Minecraft server (Android **1.26.66.1**) jo GitHub Actions pe chalta hai aur playit.gg **NetherNet** tunnel se public hota hai. Discord bot control Phase 3–4 me aayega.

> Phase 1: server manually start hota hai (workflow dispatch). World GitHub Actions cache me persist karta hai.
>
> **No WaterdogPE.** playit ka `nethernet-with-signaling` tunnel BDS se direct baat karta hai, isliye Xbox auth, XUID aur player inventory BDS hi handle karta hai. WaterdogPE lagane se BDS 1.26.66.1 pe XUID blank ho jata hai aur inventory reset hota hai.

## Stack

| Part | Kya use ho raha hai |
|---|---|
| Server | Bedrock Dedicated Server **1.26.66.1**, `transport=nethernet` |
| Host | GitHub Actions (`ubuntu-latest`) |
| Tunnel | playit.gg **Minecraft Bedrock (NetherNet)** tunnel |
| World storage | GitHub Actions cache (temporary — Phase 2 me R2) |
| Control | Manual workflow dispatch (Phase 1) |

## Setup (one-time)

### 1. playit.gg account + agent secret

1. [playit.gg](https://playit.gg) pe account banao.
2. Dashboard → **Agents** → new agent → secret key copy karo.
3. GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `PLAYIT_SECRET`
   - Value: playit agent secret

### 2. playit NetherNet tunnel

1. playit dashboard → **Tunnels** → new tunnel.
2. Type: **Minecraft Bedrock (NetherNet)**. (Purana "Minecraft Bedrock (UDP)" tunnel kaam nahi karega.)
3. Local address: `127.0.0.1`, local port: `19132`.
4. Tunnel ko apne GitHub Actions wale agent (`fsfs`) pe assign rakho.
5. Save karo. playit public hostname + random public port dega (e.g. `dismissed-both.tun.ply.gg:31377`). Port 19132 fix nahi hota.

Workflow har run pe playit API se tunnel ka public IP/port khud padhta hai aur `server.properties` me `server-udp-ports=<public-ip>:<public-port>:19132` set karta hai. Tumhe manually port mapping likhne ki zaroorat nahi.

### 3. Server start

1. Repo → **Actions** → **Bedrock Server** → **Run workflow**.
2. `session_minutes` default `320` hai (max 330). GitHub ka hard limit 360 min hai.
3. Run hone do. Pehli baar BDS download + start me 2–4 min lagte hain.
4. Run log me **Player join address** notice dekho. Wahi address phone me daalna hai.

### 4. Phone se connect

Minecraft (Android) → **Play → Servers → Add Server**:

- Address: run log me dikha playit hostname (e.g. `dismissed-both.tun.ply.gg`)
- Port: wahi public port jo log me hai (e.g. `31377`)

Pehli baar NetherNet trust prompt aa sakta hai — **Trust** / **Allow** dabao.

## Error code "Guardian" (join nahi ho raha)

Ye server/tunnel ka error nahi hai. Client ka Microsoft/Xbox sign-in fail ho raha hai. 1.26.66 pe kuch accounts ke liye ye Mojang bug bhi hai (`MCPE-244692`: "You need to authenticate with Microsoft services", Android).

Phone pe try karo:

1. Minecraft → **Settings → Profile → Sign out**, phir wapas Microsoft account se sign in.
2. Android Settings → Apps → Minecraft → **Storage → Clear cache** (pehle cache; data clear karne se worlds delete ho sakte hain).
3. Date/time **automatic** rakho; VPN, DNS ad-blocker, ya private DNS off karke mobile data/hotspot pe test karo.
4. Xbox privacy settings me multiplayer allow hona chahiye. Child account ho toh `account.microsoft.com/family` pe guardian approval do — "You can join multiplayer games" aur "You can play with people outside Xbox Live" = **Allow**.
5. Kisi doosre public Bedrock server pe join karke dekho. Wahan bhi Guardian aaye toh problem account/client side hai, hamare server me nahi.
6. Phir bhi na ho toh account galat birthdate se child mark ho sakta hai; Microsoft account family settings check karo. Mojang ke `MCPE-244692` fix ka wait karna pad sakta hai.

Server side se `online-mode=false` karke Guardian bypass **nahi** karna — usse XUID/whitelist/inventory sab tootega.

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
- **NetherNet ports:** NetherNet signaling TCP hai aur gameplay UDP. playit ka public port random hota hai; workflow use har run pe API se set karta hai. Isliye purane run ka port agle run me kaam nahi kar sakta — har run ka join address log se lo.
- **Public IP mapping:** BDS ko playit edge ka public IP chahiye (`server-udp-ports`). Workflow ye `/v1/tunnels/list` API se leta hai. Agar tunnel delete/recreate karo toh naya allocation automatically aa jayega.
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
