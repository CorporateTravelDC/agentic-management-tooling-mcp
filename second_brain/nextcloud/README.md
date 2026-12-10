# Nextcloud as the notebook's home

The vault is plain Markdown files. Nextcloud keeps those files, syncs them to
every device, and runs as its own container, so the notebook is not tied to
any one editor or app.

## Start it

```sh
cp compose.example.yml compose.yml
# replace every CHANGE_ME (better: move them into a private .env file)
docker compose -f compose.yml up -d        # podman compose works the same way
```

Open http://localhost:8080, sign in with the admin account you set, create an
ordinary user for yourself, and make a folder called `vault` with the eight
PARA folders inside it (`00-Inbox` ... `99-Archive`, see `../README.md`).

The example binds the web UI to localhost only. To reach it from your phone or
laptop, put it behind a reverse proxy with TLS or on a private network you
already trust, and add that name to `NEXTCLOUD_TRUSTED_DOMAINS`.

## Open the vault in Obsidian

1. Install the Nextcloud desktop client and sync the `vault` folder to your
   computer.
2. In Obsidian choose "Open folder as vault" and pick that synced folder.
3. That's it: Obsidian edits the files, Nextcloud syncs them, and the scripts
   in `second_brain/` read and write the same folder.

Keep Obsidian's own `.obsidian/` settings folder out of sync if you use
different plugins on different devices (Nextcloud client: "Edit ignored files").

## Getting the files on every device

Nextcloud speaks standard protocols, so you have choices on every platform:

| Platform | Options |
|---|---|
| Windows, macOS, Linux | Nextcloud desktop client (two-way sync), or mount over WebDAV |
| iOS, iPadOS | Nextcloud app (Files integration), Obsidian with the synced folder via the Files app |
| Android | Nextcloud app, or any WebDAV-capable sync app pointing at the same folder |
| Anything else | WebDAV at `https://<your-host>/remote.php/dav/files/<user>/vault/` |

Use an app password (Settings, Security) for each device and each script, not
your main password, so you can revoke one without touching the others.

## Back it up as a journal

The app, its database and its files back up as one unit. Dated copies double
as a journal of what the notebook looked like on any given day.

```sh
# 1. pause writes
docker compose -f compose.yml exec -u www-data app php occ maintenance:mode --on

# 2. dump the database and archive the volumes, one dated folder per day
day=$(date -u +%F); mkdir -p backups/$day
docker compose -f compose.yml exec -T db pg_dump -U nextcloud nextcloud > backups/$day/db.sql
for vol in nextcloud_html nextcloud_data; do
  docker run --rm -v "$(basename "$PWD")_${vol}:/src:ro" -v "$PWD/backups/$day:/dst" \
    docker.io/library/alpine:3 tar czf "/dst/${vol}.tar.gz" -C /src .
done

# 3. resume, then record a hash for every file in the copy
docker compose -f compose.yml exec -u www-data app php occ maintenance:mode --off
(cd backups/$day && sha256sum * > SHA256SUMS)
```

Check a copy later with `sha256sum -c SHA256SUMS`. Keep at least one copy on a
different disk or machine. Restoring on a new host is the same steps in
reverse: create the volumes, untar into them, load `db.sql`, start the stack.

## One container, one job

You don't have to run the whole second brain to get value from this. A single
Nextcloud container works well as a single-purpose notebook:

* **Writing.** A vault for drafts and research only. Your agent reads it and
  files new notes with `remember.py`; you edit in Obsidian.
* **A scheduler fed by a voice recorder.** Point the recorder app's exports
  (transcripts, summaries) at `vault/00-Inbox/`, jot quick notes from your
  phone into the same folder, and let `reconcile.py` roll up what is due each
  evening. It works with or without a model.

Each job gets its own container and its own volumes, so they back up, move and
retire independently.
