# Gearbox · PHP Version Manager

> Product name **Gearbox**; technical IDs / CLI / package filenames remain `phpvm` (e.g. `phpvm.bat`, `~/.phpvm`, `.phpvm.json`).

[简体中文](README.md) · [繁體中文](README.zh-TW.md) · **English** · [日本語](README.ja.md) · [한국어](README.ko.md)

A cross-platform (Windows / macOS / Linux) desktop tool that keeps your local PHP development
environment in one place: **multiple PHP versions, Nginx, Redis, MySQL, SQLite, sites and HTTPS**.
Each PHP version is started and stopped precisely by port, so versions never interfere
(no more `taskkill /IM php-cgi.exe` killing every version like the old `start_phpXX.bat` scripts).

- Local use only, no login; pure Python standard library (tkinter), core has **no third-party dependencies** (only SSH management optionally uses `paramiko`)
- GUI and CLI (`cli.py`) share the same `core/*` services
- 5 built-in languages (Simplified / Traditional Chinese, English, Japanese, Korean) plus downloadable language packs (Español / Português (Brasil) / Deutsch / Français); light / dark / Aurora / follow-system themes
- Environment root: `C:\wnrp` on Windows, `~/wnrp` elsewhere (override with `WNRP_ROOT`)

> This document describes **implemented** features only. See [ROADMAP.md](ROADMAP.md) for the roadmap,
> [docs/](docs/README.md) for architecture and flows, and [AGENTS.md](AGENTS.md) for the CLI contract used by AI / scripts.

## Key Features

**Diagnostics & observability**

- **One-click health check / 502 diagnosis**: per-site checks for Nginx running, include, hosts, port mapping, PHP running, docroot, certificate and error log, with readable conclusions
- **Overview dashboard**: health banner + clickable service cards + site alerts + recent crashes / run logs, plus start-all / stop-all; `Cmd/Ctrl+R` refreshes the current page, `Cmd/Ctrl+1/2/3` jumps to Overview / PHP / Sites
- **Log page**: Nginx / PHP / site logs in a single view (incremental follow, coloring, filtering); plus phpvm's own "Run Log", searchable and exportable
- **System RAM in the status bar**: a slot at the bottom of the main window shows whole-machine memory usage and "used / total" (refreshed every 8s; Windows / Linux / macOS). Shows "RAM —" when unavailable. Unlike the overview page, which only tracks phpvm-managed processes

**Sites**

- **Site mapping matrix**: domains / config file / port / PHP version / docroot / hosts status at a glance, with anomalous entries highlighted and explained
- **New-site wizard**: 15 templates (Laravel / WordPress / ThinkPHP / Symfony / CodeIgniter / Yii / Drupal / Hyperf / Slim / plain PHP / static / SPA / Typecho / Z-BlogPHP / emlog); automatic include, `nginx -t`, hosts write and graceful reload, with one-click rollback on failure
- **One-click HTTPS**: enable / disable for both new and **existing** sites (mkcert preferred, openssl self-signed fallback; backed up first, rolled back if validation fails)
- **Disk quota probe (P2a, read-only)**: `site quota-disk-probe` reports whether a docroot filesystem supports project quota. It does not write fstab, chattr or setquota. Unsupported filesystems are reported with the reason (ADR 32). Actual quota setting (P2b) is not implemented
- **cgroup hard limits (optional, off by default)**: set CPU / memory caps on a site unit the operator already created. Gearbox does not ship units or run as root; `sudo -n` calls the narrow helper `tools/phpvm_quota_helper.py` (ADR 31)
- **Linux systemd backend**: when distro nginx / php-fpm / redis / mysql units exist, start / stop / status go through `systemctl`. No units are packaged and the app does not sudo (ADR 30 / 53)
- **Linux distro site layout + system PHP-FPM**: Debian `sites-enabled` or RHEL `conf.d`; distro php-fpm uses a `unix:` socket. The distro `nginx.conf` is left unchanged. Not a control-panel clone (ADR 43 / 53 / 54)
- **Per-site FPM pool + hosted cert renew**: with `settings.fpm_pool_backend=file`, write a site `pool.d` file and unix socket without creating a systemd unit. `certs renew` only renews local certs in the managed SSL directory (ADR 44)
- **Site resource quotas (soft limits)**: bandwidth, request rate, connections, upload size, PHP memory and timeout, injected into the vhost with backup → `nginx -t` → rollback. This is HTTP-side limiting, not CPU / memory / disk isolation (ADR 29)
- **Search & context actions**: live filtering; right-click to switch PHP, enable / disable a site, open a terminal, copy domain / URL, diagnose the site, clean hosts, apply project config
- **Project config `.phpvm.json`**: declare PHP version / domains / services at the project root; `project apply` aligns everything at once (fastcgi_pass, hosts, services)

**Services**

- **PHP**: auto-discovery (including Homebrew), start / stop / restart by port, edit port with one-click vhost sync, ini form editing and recommended settings, extension management and online install, download new versions (before downloading, view the official upgrade changelog: cumulative changes from the installed version to the latest, with a count of CVE / GHSA security fixes; CLI `php changelog`, read-only network access), version self-check, Composer detection, switch the terminal `php`, **one-click Xdebug toggle**, **per-version launch at login** (toggle the "Launch at login" column; combined with the "per PHP" policy in settings), **multi-worker concurrency on macOS / Linux** (`settings.php_workers`, 4 php-cgi workers on the same port by default; Windows php-cgi cannot fork, so it stays single-process)
- **Nginx**: start / graceful reload / config check / recommended settings
- **Redis**: multi-instance discovery and control, command execution (confirmation for dangerous commands), DB keyspace chart
- **MySQL**: instance discovery and control (Windows service first; besides the env-root `mysql*` it also probes services / PATH / common install locations, configurable via `settings.mysql_dirs`), config and error log
- **SQLite**: read-only browsing of schema and queries
- **Database connections / browse and guarded writes**: manage MySQL / SQLite connections (credentials in `db_connections.json`, mode 0600); list databases / tables / columns, filtered pagination, guarded read-only SQL, audit browse (ADR 28). Connections start **read-only**; a connection can be switched to read-write. In that mode you can edit or delete the selected row and run a single INSERT / UPDATE / DELETE. Every write is audited first; a whole-table change without WHERE needs a second confirmation. DDL is not supported (ADR 47). CLI `db` group (`write sql`, `row update/delete`) + Database panel (toggleable module)

**Data & operations**

- **Environment backup & migration**: export config.json / vhost / nginx.conf / php.ini to a zip and restore in one click (backed up first, full rollback if `nginx -t` fails; database data excluded)
- **Adminer database GUI**: download the single file and host it at `adminer.test` (zero driver dependencies, local development only)
- **Mail capture**: PHP `mail()` messages are written as `.eml` and viewable on the "Mail" page — a `sendmail_path` shim on Unix (no external dependencies), an internal SMTP sink on Windows (`127.0.0.1:1025`, running with phpvm; see the "Mail" page)
- **Crash detection & self-healing**: detect php-cgi crashes and alert; optional standalone watchdog to restart automatically (debounce + rate limit); the watch list is trimmed to the launch-at-login scope across restarts, so versions not started last run are never resurrected; manual / stop-all also clears the watch list, so stopped versions are never pulled back up
- **Auto-update** (installer builds), **launch at login**, **system tray** (Windows)

**Plugins**

- **Built-in plugin framework**: plugins ship with the app and are toggled in Settings → Modules; disabling one removes its tab, stops loading its code and prevents its background worker from starting. **New installs disable every built-in plugin by default**; turn them back on in Settings. Upgrades that already have `disabled_modules` in `config.json` keep the existing switches
- **Keyboard stats** (Windows / macOS): a standalone background process records key presses and timestamps, with today / week / month / year / all summaries — big-number cards (total & daily average presses, typing speed with peak / mean), a Top 10 key ranking, a 24-hour activity chart, pause / resume, report view, CSV export, clear data and launch-at-login. Only *which key* was pressed is stored: no typed text, window titles or clipboard content. Recording continues after the main window is closed. macOS needs Input Monitoring permission
- **Project launcher**: collects local projects (www subdirectories + site roots, de-duplicated) and derives their URLs from the `server_name` in the vhost configs. Select a project and click "Open in browser", double-click the row, or use the right-click menu to pick a specific domain / copy the URL. It also suggests common commands from marker files (composer.json / artisan / package.json); one click opens a terminal in the project with the matching PHP version prepended to PATH. Commands come only from a built-in whitelist or entries you add yourself; nothing runs automatically, `.phpvm.json` is never used as a command source, and its domains never become URLs. Custom commands can be scoped to a single project. Projects without a vhost only offer folder / terminal actions, with the browser button disabled
- **Access log insights**: read-only parsing of nginx access logs (including rotated `.log.N` files) with status code distribution, top paths / IPs / user agents, an hourly histogram and the latest 4xx/5xx requests, plus an "errors only" view for quick triage. Logs can only be picked from the candidate list — no project files are read, nothing is stored or uploaded (ADR 17)
- **Site health**: builds probe targets only from the `server_name` entries in nginx vhosts and sends a single `GET /` per site, reporting status code, response time, body size and certificate days remaining (self-signed sites are retried without verification and flagged). Auto-refresh is throttled to 60 seconds. Targets come only from vhosts, redirects are not followed, no cookies are sent, the system proxy is bypassed and nothing is stored (ADR 20)
- **Port occupancy**: read-only list of local TCP listen ports, process names and PIDs. It never kills a process. CLI: `ports list` (ADR 25)
- **PHP error log**: read-only aggregation of version `error_log` files and site log tails. It never deletes logs. CLI: `errors report` (ADR 26)
- **Certificate expiry**: read-only parse of each vhost `ssl_certificate` and remaining days. No network, no renewal. CLI: `certs list` (ADR 27)
- **Site guard**: scans site directories for suspicious scripts and inspects access logs for attack signatures. Quarantine and IP blocks need confirmation; nginx validation failure rolls back (ADR 49)
- **Weak-network simulation**: site mode forwards a local port to nginx with bandwidth, delay and loss approximation, without changing the system network. System mode limits the whole machine after confirmation and restores itself when the timer ends. CLI: `netsim` (ADR 48)
- **Git workspaces**: one screen of branch, dirty files, ahead / behind and last commit. Repositories come from the launcher scan plus the environment root. Only `git status` / `git log` run: no fetch, pull, commit or index writes. Auto-refresh is throttled to 60 seconds (ADR 22)
- **Frontend mode**: reports whether a site is on Vite HMR, built assets, a leftover `public/hot`, or missing frontend output, and whether the project depends on Livewire. Reads `hot`, the build manifest and loopback ports only; it does not start npm or Vite. CLI: `front report` (ADR 55)
- **PWA readiness**: checks manifest and Service Worker files that already exist in the docroot, then GETs those paths on the vhost domain for secure context and cache headers. Redirects are not followed, the system proxy is unused, and nginx is not rewritten. CLI: `pwa report` (ADR 55)
- **Laravel workers**: lists `queue:work` / `schedule:work` / `horizon` processes and maps them to sites that have `artisan`. It does not start or stop processes and does not read `.env`. CLI: `workers list` (ADR 55)
- **SPA API pairing**: finds static frontends with no PHP and reports whether they pair with a Laravel backend and whether the vhost proxies `/api`. Report only; vhosts stay unchanged. CLI: `spa report` (ADR 55)
- **SSH management**: host list (name / address / port / user / password or key + passphrase / tags / notes) and a snippet library (shared or bound to multiple hosts, filterable by host and tag, copyable). "Test connection" performs a real handshake and reports latency, server identification and fingerprint — **the first connection must be confirmed manually** before it is trusted, never silently. "Open terminal" launches a system terminal session; passwords are entered inside the terminal window. A selected snippet runs remotely with stdout / stderr and exit code echoed (30s timeout, 256 KB per stream with truncation marked). Credentials live separately in `ssh_hosts.json` (POSIX 0600, never in `config.json` or backup exports); snippets live in settings and travel with backups. Snippets **never execute automatically**. **Saving is independent of reachability**: a host is saved as soon as the form is confirmed, even if it is unreachable or credentials are missing — details then show "credentials not configured" until you edit it later. With key auth and no file chosen, the form pre-fills an existing key from `~/.ssh` in the order `id_ed25519` → `id_ecdsa` → `id_rsa` → `id_dsa` (just a visible, editable default; ssh-agent is not enabled). 20 read-only probe snippets ship on first open (load / memory / disk / ports / Nginx / PHP-FPM / Redis / MySQL / Docker; host-agnostic), editable and deletable — deleted ones do not come back (ADR 23 / 24). Selecting a host fetches a read-only system overview on demand (uptime / load / memory / swap / per-partition disk / cumulative network) with no agent and no history stored; click "Refresh status" for the latest (ADR 23 / 24 ⑦). The SSH panel's Notebook has a "Remote Files" page (pick host → browse / preview / download / upload / mkdir / remove, overwrite and delete confirmed); the CLI mirror is `ssh file ls|stat|cat|get|put|mkdir|rm` (ADR 45)
- **Signal RSS (讯脉 · RSS)**: a local-first, event-driven RSS / Atom reader under "Other → Signal RSS". Subscribe by feed URL, site homepage (automatic `link rel="alternate"` discovery) or OPML; public HTTP(S) only, 4 MiB cap per feed, no account, no cloud, no daemon. Cross-source reports are grouped into events with a user-confirmed "known" baseline, incremental changes, conditional watches (stable release, version threshold, official confirmation, article revision, reminder) and time-budgeted "Today's picks" with explainable reasons and local PHP / project-dependency context. Includes FTS5 / substring search, feedback, bookmarks, mute rules, topics and shared topic bundles, full JSON archive / merge import, scheduled refresh by due minutes, panel feed discovery, and the `rss` CLI group. Optional OpenAI-compatible AI is off by default (API key read only from `PHPVM_RSS_AI_KEY`); cached articles stay readable without `feedparser`

## Getting Started

**Installer (recommended)**

- macOS: download `phpvm-<version>-macos.dmg` and drag `phpvm.app` into Applications (right-click → Open if Gatekeeper warns). The same disk image covers Apple Silicon and Intel
- Windows: download `phpvm-<version>-windows-setup.exe` and run the installer
- Installer builds check for updates silently on launch and can upgrade from the Settings page

**From source / portable**

```bash
python3 main.py                # macOS / Linux (or double-click phpvm.command)
phpvm.bat                      # Windows (runs via pythonw, no console window)
python3 main.py --start-all    # start all services headlessly (for login scripts)
```

Requires Python 3.10+ with tkinter (on macOS: `brew install python-tk@3.13`); no third-party packages needed for the core.
Optional dependencies are `paramiko` for SSH management and `feedparser` for refreshing RSS feeds: run `pip install -r requirements.txt` from source; installer builds bundle `vendor/` (macOS also includes `vendor-arm64` and `vendor-x86_64`).
When they are missing, the SSH tab / `ssh` CLI group and RSS refresh show an installation hint; cached RSS articles remain readable and everything else works normally.

## CLI (`cli.py`)

Besides the GUI, phpvm ships a **headless, fully non-interactive** CLI for AI tools and ops scripts
(it does not import tkinter, so it runs over SSH / in CI):

```bash
python3 cli.py env --json       # environment and all-service snapshot
python3 cli.py schema --json    # self-describing contract for every command / argument / default
```

- Add `--json` to any command: stdout carries a single `{"ok", "command", "data", "warnings"}` document (English field names, stable contract)
- Exit codes: `0` success / `1` business failure (see `data.error`) / `2` usage error
- Safe defaults: write operations support `--dry-run`; deletion requires `--yes`; dangerous Redis commands require `--force`; files are backed up (`.bak`) before changes
- Groups cover PHP / Nginx / sites / hosts / Redis / MySQL / SQLite / database connections (`db`) / service orchestration / diagnostics / logs / backup / project config / Adminer / plugins (`plugin`) / keyboard stats (`keymouse`) / project launcher (`launcher`) / access log insights (`insights`) / site health (`health`) / Git workspaces (`repos`) / port usage (`ports`) / PHP error log (`errors`) / certificates (`certs`) / weak-network simulation (`netsim`) / intrusion detection (`guard`) / frontend mode (`front`) / PWA readiness (`pwa`) / Laravel workers (`workers`) / SPA pairing (`spa`) / SSH management (`ssh`) / language packs (`langpack`) / Signal RSS (`rss`)

SSH management quick reference (passwords are read from stdin only and never placed on the command line):

```bash
python3 cli.py ssh host add --name demo --host 10.0.0.8 --user deploy \
    --auth key --key-path ~/.ssh/id_ed25519 --tags prod --dry-run --json
python3 cli.py ssh host test demo --json              # first attempt is rejected by fingerprint verification
python3 cli.py ssh host test demo --trust-host --json # trust after verifying the fingerprint
python3 cli.py ssh host connect demo --dry-run --json # only shows the ssh command that would run
python3 cli.py ssh snippet add --name "Disk usage" --command-text "df -h" --host demo
python3 cli.py ssh snippet run snip-xxxx --host demo --dry-run --json
python3 cli.py ssh snippet run snip-xxxx --host demo --yes --json
python3 cli.py ssh file ls --host demo /var/www --json
python3 cli.py ssh file cat --host demo /etc/hosts --json
python3 cli.py ssh file get --host demo /etc/hosts ./hosts.copy --dry-run --json
python3 cli.py ssh file rm --host demo /tmp/old --yes --dry-run --json
```

Full command reference: [docs/CLI.md](docs/CLI.md) (generated from `cli.py`, so it never drifts).

### AI clients (MCP)

```bash
python3 cli.py mcp serve      # stdio + JSON-RPC 2.0
```

Exposes read-only capabilities (environment snapshot / site list and details / 502 diagnosis / site health probes / access-log aggregation / config reads) to MCP-capable clients such as Claude Desktop or Cursor. Creating, deleting, starting/stopping and writing configuration are **not** exposed over MCP; they still require an explicit CLI call.

## Default Port Mapping

| Version dir | Default port | Note |
|---|---|---|
| php | 9001 | Compatible with `fund.conf` / `type_test.conf` |
| php56 | 9056 | |
| php72 | 9072 | |
| php73 | 9073 | |
| php74 | 9074 | |
| php8 | 9080 | |
| php81 | 9081 | |
| php82 | 9000 | Main version, default vhost target |
| php85 | 9085 | |
| php83 / php84 | — | New versions installed online derive the port as `9000 + version` and persist it to `config.json` |

`fastcgi_pass 127.0.0.1:<port>` in a vhost decides which PHP version serves the site; after changing a port, use "one-click sync" to update vhosts and reload gracefully.

## Config & Data Directory

- **config.json** stores port mappings and settings (self-healing switch, language, theme, autostart scope, ...). It lives in the program directory when that is writable; under read-only install locations (`.app` / `Program Files`) it moves to `~/.phpvm`, so upgrading program files **never loses your config**. `PHPVM_HOME` forces a custom data directory
- If the file is corrupt or invalid JSON, built-in defaults are restored and re-saved
- **Plugin settings & data**: every plugin keeps its settings under `settings.plugin_settings.<plugin key>` — `retention_days` for keyboard stats, `project_launcher.custom_commands` for custom launcher commands; keyboard stats data lives in `<data dir>/plugins/keymouse/` (`stats.db` as SQLite / WAL plus `daemon.lock` / `daemon.heartbeat` / `daemon.stop` / `paused` / `daemon.log`). All are runtime files: not committed, never uploaded
- The CLI can read / write it too: `cli.py config get settings.theme` / `cli.py config set settings.theme dark`
- **Language packs**: 5 built-in languages ship with the installer; es / pt_BR / de / fr are downloadable packs. Install from "Download language packs…" in Settings or `cli.py langpack install <code>` (SHA-256 verified, stored under `<data dir>/langpacks/installed/`); switching takes effect after restarting Gearbox

## Documentation

| Document | Contents |
|---|---|
| [AGENTS.md](AGENTS.md) | CLI contract for AI / automation (single entry point `cli.py`) |
| [docs/CLI.md](docs/CLI.md) | Full command reference (generated) |
| [docs/MODULES.md](docs/MODULES.md) | Capability → UI entry → core location map |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Layering, concurrency, data locations, write rules |
| [docs/FLOWS.md](docs/FLOWS.md) | Startup / site creation / port sync / autostart / self-healing / update flows |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Key trade-off records |
| [docs/GOVERNANCE.md](docs/GOVERNANCE.md) | Architecture governance ledger: baseline mapping, batch progress, closed items and any remaining product decisions |
| [ROADMAP.md](ROADMAP.md) | Gap analysis and development roadmap |

## FAQ

- **Site returns 502 / 404 after changing a port**: run the "one-click sync" dialog to replace and reload Nginx, or check the highlighted entries on the Sites page
- **php-cgi keeps crashing (502)**: a status-bar alert opens the event details (faulting module / exception code / offset); `0xc0000005` is often opcache JIT, which can be turned off in "PHP Versions → Edit config"
- **Which ini does FastCGI use**: always the `php.ini` inside the version directory; **CLI and FastCGI share the same file**
- **Port already in use**: the UI reports the owning process (name + PID); stop it or pick another port and sync the vhost

## macOS / Linux Support

- Environment root defaults to `~/wnrp`; PHP scans Homebrew kegs (`/opt/homebrew` on Apple Silicon, `/usr/local` on Intel), Nginx / Redis detect brew installs, and terminal `php` switching maintains the managed block in `~/.zshrc` and `~/.bash_profile`
- hosts writes request system authorization via `osascript`; crash detection parses `php-cgi-*.ips` under `~/Library/Logs/DiagnosticReports`
- Packaging: `python3 packaging/build.py macos` produces a `.dmg` that carries SSH wheels for both Mac CPUs; user data lives in `~/.phpvm`, so upgrades keep your config
- Not yet supported: macOS menu-bar tray; online PHP / extension installs fall back to brew / pecl guidance on mac

## License

Released under the [MIT License](LICENSE): free to use, modify and redistribute, including in closed-source commercial products; the only requirement is to keep the copyright and permission notice. See [ADR 50](docs/DECISIONS.md) for the rationale.
