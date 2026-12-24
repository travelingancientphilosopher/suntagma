# Suntagma on a server

This guide puts the web version of Suntagma on a server of your own, so that you and the people you invite can use it in
a browser. You need to be able to copy commands into a terminal; you do not need to be a system administrator.

The app comes as a Docker image: one download with everything in it, Pandoc, LaTeX and the fonts included. Docker is the
program that runs it.

- [Before you start](#before-you-start)
- [Set it up on a server of its own](#set-it-up-on-a-server-of-its-own)
- [Set it up next to Nginx Proxy Manager](#set-it-up-next-to-nginx-proxy-manager)
- [People](#people)
- [Update](#update), [go back a version](#go-back-a-version), [back up and restore](#back-up-and-restore)
- [When something does not work](#when-something-does-not-work)
- [For the technically curious](#for-the-technically-curious)

## Before you start

**Invite only people you trust.** A project can bring its own build scripts and filters. They run on your server, and they
can read everything the app has there: everyone's projects, and the passwords for Codeberg or GitHub that people have
saved. Give an account only to someone you would trust with that. The scripts cannot reach the rest of the server.

**The server is not where projects are kept.** It holds a temporary copy while someone works. The lasting copy is in each
person's own storage: Codeberg or GitHub (through Sync), or a .zip file they download. A copy that is saved elsewhere is
deleted after 7 days without use, and any copy after 30.

**You need:**

- a server with 2 GB of memory and 10 GB of free disk space, running Linux (Ubuntu or Debian is the usual choice);
- a web address for the app, such as `suntagma.example.org`. Where you manage your domain, add an "A record" for it that
  points at the server's IP address;
- a way to type commands on the server: `ssh root@` followed by its IP address in your computer's terminal, or the
  console on the hosting company's website;
- Docker on the server. `docker compose version` says whether it is there. If not, `curl -fsSL https://get.docker.com | sh`
  installs it.

If a command answers "permission denied", put `sudo ` in front of it.

**If Docker is there but `docker compose` is not** (it answers "unknown flag" or "is not a docker command"), add that part
by itself. This leaves Docker and whatever already runs in it alone:

```bash
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -fsSL "https://github.com/docker/compose/releases/download/v2.40.3/docker-compose-linux-$(uname -m)" \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
docker compose version
```

## Set it up on a server of its own

For a server on which no other website runs. If yours has Nginx Proxy Manager, go to
[the next section](#set-it-up-next-to-nginx-proxy-manager).

**1. Make a folder and download three small files into it.**

```bash
mkdir -p ~/suntagma && cd ~/suntagma
BASE=https://raw.githubusercontent.com/travelingancientphilosopher/suntagma/main/deploy
curl -fsSL $BASE/docker-compose.yml -o docker-compose.yml
curl -fsSL $BASE/Caddyfile -o Caddyfile
curl -fsSL $BASE/.env.example -o .env
```

**2. Fill in the settings.** Open the file with `nano .env`. Put your web address after `VE_DOMAIN=`. After
`SUNTAGMA_VERSION=`, put the newest version number from the
[Releases page](https://github.com/travelingancientphilosopher/suntagma/releases), without the v. Save with Ctrl+O and
Enter, and leave with Ctrl+X.

**3. Make your own account.** The first time, this downloads the app, which takes a few minutes. Then it asks for a
password of at least 10 characters. Nothing shows while you type it.

```bash
docker compose run --rm app adduser yourname --admin --name "Your Name"
```

**4. Start it.**

```bash
docker compose up -d
```

Open your web address and sign in. The first visit can take a minute, while the certificate for https is fetched.

## Set it up next to Nginx Proxy Manager

For a server on which Nginx Proxy Manager already runs in Docker and looks after your other websites.

**1. Make a folder and download two small files into it.**

```bash
mkdir -p ~/suntagma && cd ~/suntagma
BASE=https://raw.githubusercontent.com/travelingancientphilosopher/suntagma/main/deploy
curl -fsSL $BASE/docker-compose.npm.yml -o docker-compose.yml
curl -fsSL $BASE/.env.example -o .env
```

**2. Find the network Nginx Proxy Manager is in.** This lists the running containers with their networks:

```bash
docker ps --format '{{.Names}}: {{.Networks}}'
```

Look for the line of Nginx Proxy Manager. In `npm-app-1: npm_default`, the network is `npm_default`. If it says `bridge` or
`host`, see [below](#when-something-does-not-work).

**3. Fill in the settings.** Open the file with `nano .env`. Put your web address after `VE_DOMAIN=`. After
`SUNTAGMA_VERSION=`, put the newest version number from the
[Releases page](https://github.com/travelingancientphilosopher/suntagma/releases), without the v. Remove the `#` in front
of `PROXY_NETWORK=` and put the network's name after it. Save with Ctrl+O and Enter, and leave with Ctrl+X.

**4. Make your own account.** The first time, this downloads the app, which takes a few minutes. Then it asks for a
password of at least 10 characters. Nothing shows while you type it.

```bash
docker compose run --rm app adduser yourname --admin --name "Your Name"
```

**5. Start it.**

```bash
docker compose up -d
```

**6. Tell Nginx Proxy Manager about it.** In its web page, choose Hosts, then Proxy Hosts, then Add Proxy Host.

| Tab | Field | What to put |
|---|---|---|
| Details | Domain Names | your web address |
| | Scheme | `http` |
| | Forward Hostname / IP | `suntagma` |
| | Forward Port | `8765` |
| | Cache Assets, Websockets Support | off |
| | Block Common Exploits | off (it can refuse ordinary requests of the app) |
| SSL | SSL Certificate | Request a new SSL Certificate |
| | Force SSL | on |
| Advanced | Custom Nginx Configuration | the two lines below |

```
client_max_body_size 310m;
proxy_read_timeout 300s;
```

The Advanced tab may be a cog wheel in your version. The two lines allow large uploads and builds that take a while.

Open your web address and sign in.

## People

Click the person icon at the top, then **Accounts**. There you can invite someone: you get a link to send them, and they
choose their own user name and password. The link works once. On the same page you can make a link for a new password,
make someone an admin, or remove an account together with that person's copies on the server.

Everyone sees only their own projects. To work on one project together, each person opens it from the same Codeberg or
GitHub address, and Sync brings the others' changes.

If you have forgotten your own password, run the `adduser` command again with your user name; it sets a new one.

## Update

Type these on the server, in the app's folder (`cd ~/suntagma`). [Back up](#back-up-and-restore) first. Then put the new
version number in `.env` (`nano .env`), and:

```bash
docker compose pull
docker compose up -d
```

The app is away for a few seconds. Accounts, settings and projects stay. People should not be typing at that moment.

Each version is a download of about 550 MB and takes about 2 GB of disk space. `docker image prune -a` removes the versions that are not in use. It does so
for every program in Docker on the server, not only for this one, and anything removed is downloaded again when it is needed.

If the release notes say that the server's files changed, download `docker-compose.yml` again as in step 1.

## Go back a version

Put the earlier number in `.env`, and run the two commands of [Update](#update) again. If the earlier version does not work
with what the newer one saved, restore the backup you made before the update.

## Back up and restore

A backup holds the accounts, settings and temporary copies of projects. It also holds people's saved Codeberg and GitHub
passwords, so keep it as safe as a password.

To make one, in the app's folder (the app stops for a moment):

```bash
docker compose stop app
docker run --rm -v suntagma_data:/data:ro -v "$PWD":/backup alpine sh -c "umask 077; tar czf /backup/suntagma-$(date +%F).tgz -C /data ."
docker compose start app
```

This writes a file such as `suntagma-2026-12-24.tgz` into the folder. Copy it to another computer: a backup on the same
server is lost together with the server. On your own computer, `scp root@IP-ADDRESS:suntagma/suntagma-2026-12-24.tgz .`
fetches it.

To put a backup back, with its name in the second command. **This replaces everything the app has on the server now**,
also what people did since the backup:

```bash
docker compose stop app
docker run --rm -v suntagma_data:/data -v "$PWD":/backup alpine sh -c 'tar tzf /backup/suntagma-2026-12-24.tgz >/dev/null && find /data -mindepth 1 -delete && tar xzf /backup/suntagma-2026-12-24.tgz -C /data'
docker compose start app
```

The same steps move the app to another server: set it up there without making an account, run
`docker compose up --no-start`, and restore the backup.

## When something does not work

Two commands say most of what there is to know, in the app's folder:

```bash
docker compose ps              # is it running?
docker compose logs --tail 50 app
```

| What you see | What to do |
|---|---|
| A command answers "unknown flag: --rm" or "unknown shorthand flag: 'd'" | `docker compose` is missing: see [Before you start](#before-you-start) |
| The log says "No accounts yet" | Make your account (the `adduser` step), then `docker compose up -d` |
| "forbidden" in the browser | `VE_DOMAIN` in `.env` is not exactly the address in the browser. Correct it, then `docker compose up -d` |
| "502 Bad Gateway" | The app is not running, or is not in the proxy's network. Check `docker compose ps`, and `PROXY_NETWORK` in `.env` |
| "network … declared as external, but could not be found" | `PROXY_NETWORK` in `.env` is not a network's name: see step 2 of the setup |
| "denied" or "unauthorized" while downloading | The version number in `.env` does not exist, or the image is not public |
| No certificate | The web address does not point at the server yet, or ports 80 and 443 are closed in the server's firewall |
| A large upload fails | The two lines on the Advanced tab of Nginx Proxy Manager are missing |
| Builds stop without a reason | The server ran out of memory. Close other programs, or raise `mem_limit` in `docker-compose.yml` on a larger server |

**Nginx Proxy Manager is in the network `bridge` or `host`.** The app needs a network that both are in. For `bridge`, make
one with `docker network create proxy`, add Nginx Proxy Manager with `docker network connect proxy` followed by its
container's name, and use `PROXY_NETWORK=proxy`. Put the network into Nginx Proxy Manager's own compose file as well;
otherwise the connection is lost when its container is replaced. For `host`, use the plain `docker-compose.yml` instead,
start only the app with `docker compose up -d app`, and forward to `127.0.0.1`, port `8765`.

## For the technically curious

**What is different from the desktop app**

| On the desktop | In the web version |
|---|---|
| Projects are folders on your computer | Temporary copies on the server; Sync or "Download .zip" saves them to your own storage |
| "Show in Finder", "Open" | "Download"; "Open" shows a PDF in a new tab |
| The Open dialog (templates, a reference .docx) | An upload into the project's `uploads/` folder |
| A draft in Mail with the files attached | Not offered: download the files and attach them yourself |
| Quit, updates, installing tools | Off: the image has its tools, and you update it on the server |

**Fonts.** Calibri and Menlo are not on the server. PDFs use Libertinus. Word files still name Calibri, and Word on the
reader's computer shows it. Apple's .pages files cannot be imported.

**Another web server.** For nginx installed without Docker, use `docker-compose.yml`, start only the app with
`docker compose up -d app`, and see [nginx-site.conf](nginx-site.conf).

**Try it on your own computer** (with Docker Desktop, OrbStack or Colima). It is then at http://localhost:8765/:

```bash
docker run --rm -it -v suntagma-try:/data ghcr.io/travelingancientphilosopher/suntagma adduser me --admin
docker run --rm -p 127.0.0.1:8765:8765 -v suntagma-try:/data ghcr.io/travelingancientphilosopher/suntagma
```

**Build the image yourself**, for instance after changing the code, or to add LibreOffice (about 600 MB), with which
returned .doc, .odt and .rtf files keep their tracked changes. In a clone of the repository, in `deploy/`, with your `.env`
there: `docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build`. A 2 GB server can run the app, but
building is easier on a larger computer.

**Check an image.** `python3 deploy/check_image.py IMAGE` uses it as people would: accounts, projects, PDF and Word files, a
replaced container. The release workflow does the same before it publishes one.

**Publish a release.** Put the version in the file `VERSION`, commit, and push the tag `v` + that version. The workflow
[server-image.yml](../.github/workflows/server-image.yml) builds, checks and publishes the image for Intel/AMD and ARM. After
the very first release, look at the package's settings on GitHub: if it is private, make it public, or nobody can download it.

**Commands.** `docker compose exec app python3 /app/webmode.py` followed by `adduser NAME`, `deluser NAME`,
`invite --name "Full Name"` or `check` (lists what the builds find).

**Settings** beyond those in `.env.example`: `VE_ACCESS_LOG=0` turns the access log off. `VE_ADMIN_USER` and
`VE_ADMIN_PASSWORD` make the first account at the first start, for automatic setups; remove the password afterwards.

**Licenses.** The image contains programs under the GPL and AGPL. `/app/licenses/SOURCES.txt` in the image, also attached to
each release, lists every one with its version and where its source is. If you change Suntagma and let others use it on your
server, its license (AGPL) asks you to offer them your changed source code.
