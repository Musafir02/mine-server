# Musafir SMP — Bedrock Server on GitHub Actions

Bedrock-only Minecraft server (Android **1.26.66.1**) jo GitHub Actions pe chalta hai aur **Bedrock Node Tunnel** se public hota hai. Discord bot control Phase 3–4 me aayega.

> Phase 1: server manually start hota hai (workflow dispatch). World GitHub Actions cache me persist karta hai.
>
> **No WaterdogPE, no playit.** Bedrock Node Tunnel raw TCP + UDP forward karta hai, isliye BDS apna NetherNet signaling khud chalata hai. Xbox auth, XUID, whitelist aur inventory sab vanilla BDS handle karta hai — proxy identity reset ka issue hi nahi aata.

## Stack

| Part | Kya use ho raha hai |
|---|---|
| Server | Bedrock Dedicated Server **1.26.66.1**, `transport=nethernet` |
| Host | GitHub Actions (`ubuntu-latest`) |
| Tunnel | **Bedrock Node Tunnel** v1.4.1, 1× TCP + 4× UDP NetherNet block |
| World storage | GitHub Actions cache (temporary — Phase 2 me R2) |
| Control | Manual workflow dispatch (Phase 1) |

## Playit se kyun hata diya

Playit ka `nethernet-with-signaling` tunnel sirf UDP/WebRTC forward karta hai. BDS ko signaling ke liye TCP chahiye, isliye playit ke saath WaterdogPE proxy compulsory tha. WaterdogPE offline-mode BDS pe XUID blank bhejta hai → player ko har join pe naya samajhta hai → inventory/position reset. Uske liye unmerged PR #475 ka patch bhi lagana pad raha tha.

Bedrock Node seedha **TCP 19132 + UDP block** forward karta hai. BDS 19132 pe hi rehta hai, `online-mode=true` rehta hai, aur player identity bilkul normal rehti hai. Proxy ki zaroorat khatam.

## Setup (one-time)

### 1. Bedrock Node free account + token

1. [bedrocknode.net](https://bedrocknode.net) → **Create Free Tunnel Account**.
2. Region: **Asia-Pacific (Singapore Hub)** — India se playit ke Poland re-route se kaafi better ping.
3. Server type: **🧱 Vanilla Bedrock Server (1 TCP + 4 UDP Ports)**.
4. Username + password (min 6 chars). Email ki zaroorat nahi.
5. Login karke dashboard me **🔑 Token File** button dabao — `bedrocknode-token.txt` download hoga. Us file ka poora content copy karo.
6. GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**:
   - Name: `BEDROCKNODE_TOKEN`
   - Value: token file ka content

Agar tunnel kisi doosre hub pe banaya hai, to repo **Variable** banao:
- Name: `BEDROCKNODE_NODE`
- Value: `US`, `TX`, `UK`, `BR`, `ASIA`, ya `OC`

Default `ASIA` hai.

### 2. Server start

1. Repo → **Actions** → **Bedrock Server** → **Run workflow**.
2. `session_minutes` default `320` hai (max 330). GitHub ka hard limit 360 min hai.
3. Run hone do. Pehli baar BDS download + start me 2–4 min lagte hain.
4. Run summary me **Server ready** ke neeche **Join address** dikhega (`IP:port`). Wahi phone me daalna hai.

### 3. Phone se connect

Minecraft (Android) → **Play → Servers → Add Server**:

- Address: run summary/log me dikha IP (e.g. `45.32.121.108`)
- Port: wahi TCP port (e.g. `20341`)

Pehli baar NetherNet trust prompt aa sakta hai — **Trust** / **Allow** dabao.

> Purana playit hostname (`dismissed-both.tun.ply.gg`) ab kaam nahi karega. Har run ka naya address summary se lo.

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
- **Free tunnel = 4 UDP ports.** BDS inhe share karta hai, isliye 10 players tak chal sakte hain, par zyada load pe performance gir sakti hai. Premium ($2/mo) me zyada ports/tunnels milte hain — zaroorat pade tab dekhenge.
- **Port recycle:** free tier me inactivity pe public port badal sakta hai. Workflow har run pe handshake se naya address leta hai, isliye join address har run ke summary se lena.
- **Naya project:** Bedrock Node Nov 2026 me shuru hua, abhi ~7 GitHub stars. Client open-source Go hai aur SHA256 verify hota hai, par service ek small team chalati hai. Down ho jaye toh playit + Waterdog wapas lagana padega.
- **Public repo:** logs aur artifacts public hain. Secrets print mat karo; join address public artifact me aa sakta hai.
- **GitHub ToS:** Actions game server hosting ke liye nahi bana hai. Account suspension ka risk hai — apna risk hai.

## Agar 24/7 reliability chahiye (Oracle alternative)

GitHub Actions ka 6-hour limit aur tunnel dependency hamesha rahegi. Agar card verification kar sakte ho, **Oracle Cloud Always Free** ARM VM (2026 me 2 OCPU / 12 GB, 200 GB storage, 10 TB egress) pe BDS direct public IP ke saath chala sakte ho — Mumbai region, no tunnel, no 6h limit, no 4-player port cap. Caveats: card chahiye, ARM capacity milna luck hai, aur 7 din idle rehne pe instance reclaim ho sakta hai. Ye Phase 2 ke baad ka cleanest upgrade hai.

## Files

```
.github/workflows/server.yml   # BDS download, Bedrock Node tunnel, world cache, logs
scripts/run-server.sh          # graceful stop + session timer + tunnel probe
config/server.properties       # server settings
config/allowlist.json          # whitelist (XUID)
config/permissions.json        # ops
```

## Roadmap

- [x] Phase 1: BDS + Bedrock Node tunnel + manual run
- [ ] Phase 2: R2 world backups (periodic + stop pe)
- [ ] Phase 3: Discord bot on Render (`/status`)
- [ ] Phase 4: `/start`, `/stop`, concurrency lock
- [ ] Phase 5: `/whitelist add/remove`
- [ ] Phase 6: 6h handoff, alerts, backup retention

## Security

- Kabhi bhi token/secret commit mat karo. `BEDROCKNODE_TOKEN` sirf repo secret me rakho.
- Bot token Render ke environment variables me rahega, repo me nahi.
- `PLAYIT_SECRET` ab use nahi ho raha; GitHub se delete kar dena chahiye.
