# manager/

This directory vendors the core of
[`colby-campbell/bedrock-server-manager`](https://github.com/colby-campbell/bedrock-server-manager)
(GPL-3.0, license in `LICENSE`) and adds a headless CI entrypoint.

- `core/server_runner.py` — starts/stops BDS, owns stdin/stdout.
- `core/server_automation.py` — online backups via `save hold` / `save query` /
  `save resume`, offline backups, crash recovery.
- `core/server_config.py` — reads `settings.toml` from the repository root.
- `utils/` — logger, broadcaster, platform and formatting helpers.
- `runner.py` — our wrapper: session timer, periodic backups, repackaging, and
  uploads to the `world-backup` release in `BACKUP_REPO`.

Not vendored: the upstream Discord bot and CLI. Discord control lives in the
separate `mine-bot` repository, which calls the GitHub API.

Run it from the repository root:

```bash
pip install -r manager/requirements.txt
SESSION_MINUTES=320 \
BACKUP_REPO=Musafir02/mine-bot \
BACKUP_PAT=... \
python manager/runner.py
```

The `server/` folder must already contain Bedrock Dedicated Server (the
workflow extracts the pinned 1.26.66.1 release before starting the manager).
`auto_update` is off so the pinned version is never replaced.