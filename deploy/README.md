# Suntagma as a web app

The same app as on the Mac, served by a server (a DigitalOcean droplet) and used in any browser. The Mac app's
Python server is unchanged. `webmode.py` (top folder) wraps it with what a server on the internet needs, and this
folder packs it into Docker with pandoc, Typst, XeLaTeX, Git and the fonts.

## What you get

| On the Mac | In the web version |
|---|---|
| Projects in folders on the Mac | Projects stay in each person's own storage (Codeberg/GitHub, or a .zip on their computer or in Dropbox). The server holds a temporary working copy while it is used: Sync, or "Download .zip", saves it back. A copy that is saved is deleted after 7 days unused (`VE_KEEP_DAYS`), any copy after 30 (`VE_KEEP_MAX_DAYS`) |
| Drag a returned Word file onto the window | The same drop zone, or "choose a file": the file is uploaded |
| "Show in Finder" / "Open" a built PDF or .docx | "Download" (the label changes); "Open" shows a PDF in a new tab |
| The Mac's Open dialog (templates, reference .docx) | A browser upload into the project's `uploads/` folder, which syncs with the project |
| Open a folder | "Your projects" (`/webmode/projects`): copy one in from a Git address, or open a .zip |
| Draft in Mail with the files attached | Not offered: download the files and attach them yourself |
| Quit, app updates, tool installs | Off: the container runs all the time and is updated by rebuilding it |
| Anyone on the Mac can use it | A sign-in page behind HTTPS. Admins invite people with a one-time link (`/webmode/accounts`); each person sees only their own projects |

## Resources

- **Idle:** about 100 to 200 MB of RAM, next to no CPU.
- **Builds:** pandoc and XeLaTeX use one core fully for a few seconds per chapter PDF, about half a minute for a whole volume.
- **Disk:** the image is about 2 to 2.5 GB (most of it TeX Live), 3 GB with LibreOffice. Projects add little.
- **Droplet:** 2 GB RAM / 1 CPU (about $12 a month) is enough for you and a few co-editors. On 1 GB, add 2 GB of swap.

## Try it on your Mac first (needs Docker Desktop, OrbStack or Colima)

```bash
cd ~/Code/volume-editor
docker build -f deploy/Dockerfile -t suntagma .
docker run --rm -p 127.0.0.1:8765:8765 -e VE_ADMIN_USER=me -e VE_ADMIN_PASSWORD=choose-a-long-one -v ve-data:/data suntagma
```

Then open http://localhost:8765/ and sign in. `docker run --rm suntagma check` lists what the builds will find.

## On the droplet

1. Point a DNS name at the droplet (an A record such as `volumes.yourdomain.org`).
2. Install Docker: `curl -fsSL https://get.docker.com | sh`.
3. Copy the app to the droplet (`git clone` from wherever you keep it, or `rsync -a --exclude .git ~/Code/volume-editor droplet:`).
4. In `deploy/`: `cp .env.example .env` and fill in the domain, the first account and the Git name/e-mail.
5. `docker compose up -d --build`. Caddy fetches the HTTPS certificate by itself.
6. Delete `VE_ADMIN_PASSWORD` from `.env` once you have signed in.

If the droplet already serves your site with nginx on ports 80/443, start only the app (`docker compose up -d --build app`)
and give nginx the server block in `nginx-site.conf` (then `sudo certbot --nginx -d volumes.yourdomain.org`).

### Behind Nginx Proxy Manager (or another proxy in Docker)

Use `docker-compose.npm.yml`, which starts only the app and joins it to the proxy's network:
`PROXY_NETWORK=<network> docker compose -f docker-compose.npm.yml up -d --build`
(`docker inspect <proxy container> --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}'` names the network).
In Nginx Proxy Manager add a Proxy Host: your subdomain, scheme http, host `suntagma`, port 8765, "Websockets"
off, and on the SSL tab a new Let's Encrypt certificate with "Force SSL". On the Advanced tab:
`client_max_body_size 310m; proxy_read_timeout 300s;`

**Accounts:** the first account (`VE_ADMIN_USER` in `.env`) is an admin. After that, everything is on the Accounts page
(the name at the bottom left → Accounts): invite someone (you get a link to send them; they choose a user name and
password), a new-password link, make or unmake admin, remove. On the command line, if ever needed:
`docker compose exec app python3 /app/webmode.py adduser NAME --admin`, `deluser NAME`, `invite --name "Full Name"`.
Accounts are in `/data/accounts.json` (hashes only).
**Git:** each person gives their own Codeberg/GitHub token when they copy in a private project; it is kept for their
account only (`/data/.config/volume-editor/people/NAME/.git-credentials`).
**Updates:** pull the new app code on the droplet, then `docker compose up -d --build` again. Projects and accounts stay in the `data` volume.
**Backups:** the projects are on Codeberg/GitHub after every Sync; `docker run --rm -v deploy_data:/data -v $PWD:/b alpine tar czf /b/data.tgz /data` saves the rest.

## Good to know

- **Each person sees only their own projects.** Working together on one project goes through its Git storage: each
  person copies it in, and Sync brings the others' changes. A project's `style/` filters are code that runs on the
  server, so give accounts only to people you trust with it. The container runs as an ordinary user and has no access
  to the droplet beyond its `data` volume.
- **A copy on the server is not a backup.** The small bar at the bottom left says whether the copy you are in is saved in
  your storage, and offers "Download .zip". Copies are deleted when unused (see above); one with unsaved work only after 30 days.
- **A saved version carries the name of the person who saved it** (their App settings, or the account name).
- **Fonts:** Calibri and Menlo are not on the server. The PDF uses Libertinus (as on the Mac when it is installed); the
  Word files name Calibri as before, and Word on the reader's computer shows it.
- **Pages (Apple) files** cannot be imported: there is no Pages on Linux. Word, LibreOffice, RTF, Markdown and LaTeX work
  (with `WITH_LIBREOFFICE=1`, .doc/.odt/.rtf keep their tracked changes).

## Later, if the web version sticks

- Dropbox, Google Drive or OneDrive as a project's storage (signing in there once).
- In Chrome and Edge, editing a folder on the person's own computer directly.
- Working offline in the browser on the text, with builds when back online.
- Sign-up with an admin's approval, or open sign-up for an email domain.
- "Download all" as a .zip on the Send panel, in place of the Mail draft.
