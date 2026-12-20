# AGENTS.md — working on TintaView

Technical notes for anyone (human or agent) changing this repo. [README.md](README.md) is the
user-facing documentation, [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) the user-facing
diagnostics and [CHANGELOG.md](CHANGELOG.md) the per-release notes (see
[CI and release](#ci-and-release)); neither is a substitute for the constraints below. Everything here is a decision
that has already been made and paid for — some of it measured on real hardware — so treat it as
a constraint, not a suggestion, and update this file if a decision genuinely changes.

## Dev commands

```sh
python -m pip install -e ".[dev,ui]"
ruff check .                           # line-length 100, E/F/W/I/UP/B/C4/SIM
mypy                                   # core/ + engines/ only — see [tool.mypy]
pytest -q                              # DeprecationWarning is an error
python scripts/build_assets.py --check # generated assets must be committed and current (Linux only — see below)
QT_QPA_PLATFORM=offscreen pytest -q    # required for the Qt tests without a display server
```

CI (`ci.yml`) runs `pytest` on ubuntu / windows / macOS × Python 3.12, 3.13 and 3.14, and `ruff`,
`mypy` and the asset check once, in a separate ubuntu `lint` job (all three are
platform-independent — nine copies of them bought nothing). `mypy` covers `core/` and `engines/`
only: they are the stdlib-only packages, and their sharpest invariant — every PySide6/openrgb
import staying optional at runtime — is exactly what a checker can hold and a refactor can break.
Qt-typed `ui/` is deliberately out of scope. Two `smoke-install` jobs (ubuntu+macOS via
`install.sh`, windows via `install.ps1` and a wheel built from the commit) run a real
install end to end — install, `hooks install`, start the daemon, `doctor --json` (asserted
by `scripts/check_doctor_report.py`), uninstall — because `tests/test_packaging.py` can
only check what the installers *say*, and install is this project's biggest source of pain. The asset check compares a fresh build byte-for-byte with the
committed files, which only holds on Linux: Pillow's PNG/ICO encoders and resampling do not
reproduce the same bytes on Windows or macOS (both files came out STALE on those runners), so
regenerate assets on Linux and expect `tests/test_assets.py`'s byte test to skip elsewhere. Pushes to `main` and pull requests trigger it, with in-progress
runs on the same ref cancelled, a 15-minute job timeout and a pip cache. The UI tests
construct real `QWidget`s and never `.show()` them, so `offscreen` is enough — never add a
test that needs a real display.

**Never commit.** Prepare changes in the working tree and stop there — no `git commit`, no
`git add`, no branch, no push, no tag. Committing is the maintainer's call every time, and an
agent-made commit has to be unpicked before the work can be reviewed. This holds even when the
change is finished, tested and obviously correct, and even when a task description sounds like it
implies a commit; if you think one is warranted, say so and leave it to the maintainer.

**Every supported OS gets everything — Windows, Linux and macOS.** Whatever exists on one
platform exists on all of them, unless it is inherently tied to one (the G HUB DLL, the
`pythonw` sidecar, the WSL split). That covers the installers (`install.ps1` ↔ `install.sh`
step for step: venv repair, menu shortcut / app entry, setup wizard at the end, starting the
tray, a usable command afterwards), every `sys.platform` branch in the app (a `win32` branch
with no Linux/macOS answer is a bug, not a gap to list), and the tests and CI jobs that run
the real path on each OS. Implement and verify all platforms in the same change; never ship
one and report the rest as "remaining gaps". This rule is written down because it was
broken: Ubuntu users got a pip-less venv, no applications-menu entry, no wizard,
`tintaview: command not found`, a Settings→wizard button that only worked on Windows and a
usage panel GNOME could not open — and uninstalled.

**Never add a feature that wasn't asked for.** Not a menu item, not a checkbox, not a config
key, not a CLI flag — nothing that changes what the user sees or can switch on. If a change
seems worth making, say so and stop; adding it is the maintainer's call, exactly like
committing is.

This rule is written down because it was broken. `c26b34b` ("Add diagnostics support, improve
fallback pricing for unrecognized Claude models, and update translations") also shipped a
"Pause lighting" menu item, an "Open logs folder" menu item and an "Include pre-release (beta)
versions" settings checkbox — none of them requested, none of them named in the commit message,
all of them inside a 1464-line commit across 24 files where they were invisible on review. The
beta checkbox survived a week before the maintainer noticed it and asked what it was.

Two habits follow from that. Keep unrelated work out of one commit, so a reviewer can actually
see what a change contains. And when the description doesn't mention something the change adds,
that is the bug — not a detail to leave out for brevity.

At the end of implementing anything — a feature, an update, a bug fix, a one-line change — give a
short commit-style description of the change (what changed, in one or two sentences). That
description is what the maintainer commits with, and is the reason it reads like a commit message
despite the rule above. **Really short** — one line naming what changed. Not why, not how; that
belongs in the comments and in this file. It is the last thing in the reply, after the
verified/not-verified line the next section asks for.

## Definition of done

Every rule here exists because a change was reported as working when it was not. They are cheap
to follow and each one has already caught something.

**Run it.** A change that touches the tray, the flyout or the settings dialog is not finished
until the app has actually been launched and the change observed there — see the `run` skill.
A green test, an `QT_QPA_PLATFORM=offscreen` render and a config round-trip are all *proxies*,
and every one of them can pass while the feature does nothing. `stats.show_estimate` shipped as
a tick box that saved correctly to `config.toml` and changed nothing in the running tray,
behind a passing test and a rendered screenshot of the dialog.

**Say what was verified and what wasn't.** One line at the end of the change. Writing "verified:
the value reaches `config.toml`; not verified: that the running tray picks it up" is usually
enough to see the hole before the maintainer does. Never describe a proxy as if it were the
thing — an offscreen render is not "I saw it work", and neither is a passing test.

**Never fabricate what can be fetched.** A screenshot, a number or an example that stands in for
real data must say so in the same breath. A flyout render in this session hand-built a Cursor
section rather than calling the provider; it happened to match reality, which is luck, not
verification.

**Derive tests from the source of truth, never from a hand-written list.** A test whose name
claims to check "every" field must enumerate them — `dataclasses.fields`, the registry dict, the
catalogue keys — or it silently checks only what someone remembered to add.
`test_apply_settings_mirrors_every_field_it_can_write` was green for exactly the field it was
missing. Don't trust a test by its name; open it.

**A clean answer to a nearby question is not an answer.** Checking whether the console wizard
also needed the new field returned "no, it never touches `stats.*`" — true, and it felt like it
had settled "where else does this field have to appear". It hadn't: the answer was
`TrayApp._apply_settings`, a third site nobody had asked about. When a check comes back clean,
ask what it did *not* cover.

**A green suite on your own machine is not a green suite.** Before a change is handed over,
run the tests the way CI does: a clean environment with only what `pip install -e ".[dev,ui]"`
installs (a `python:3.x-slim` container does it), on each supported Python. A 61-file change
was handed over as "1241 tests pass" and turned every test job red, because one new test did
`import yaml` — installed on the developer's machine, not declared by the project — and
several others faked a tool lookup in a way a real Windows machine sees through.
`test_tests_import_nothing_the_project_does_not_declare` now catches the first kind. For the
second: a test that fakes a lookup fakes *the project's own function* (`system_tool`), never
`shutil.which`, and a test never asserts on `threading.active_count()` — other tests' threads
are still winding down. What cannot be run locally (macOS, a Windows runner) is said to be
unverified, in those words, until CI has run it.

**Keep unrelated work out of one change.** Three unrequested features hid inside `c26b34b` —
1464 lines across 24 files — for a week. At 200 lines they would have been obvious.

## Layout

```
tintaview/
  cli.py  __main__.py
  core/      config.py  state.py  server.py  events.py  stalldetect.py  controller.py  log.py
             request.py  proc.py  keepawake.py
             fsutil.py                                   # the one atomic write, owner-only modes
             net.py                                      # token requests that don't follow redirects
             usercmd.py                                  # the user's three shell commands, Qt-free
             netinfo.py                                  # public IP + country/city, panel-open only
             mcp.py                                      # the notify_user MCP server
  engines/   base.py  chroma.py  ghub.py  ghub_env.py  steelseries.py  openrgb.py  null.py  factory.py
             ghub_sidecar.py  ghub_worker.py             # python.exe painter for pythonw trays
  agents/    base.py  claude.py  codex.py  copilot.py  cursor.py  junie.py   # hook manifest + paths per agent
  stats/     providers/{claude,codex,cursor,jetbrains,copilot}.py
             cache.py  model.py  service.py  format.py   # format.py = shared row wording
             _scan.py                                    # shared transcript walk + memo
             trend.py                                    # burn-rate samples + projection
  i18n/      __init__.py  locales/{en,es,it,de,pl,ru,be,uk}.json
  ui/        tray.py  workers.py  dialogs.py  flyout.py  badges.py  wizard.py  icons.py  settings_dialog.py
             notify_log.py  sound.py
             update_flow.py                              # update check, prompt and balloons
             console_setup.py                            # opens the wizard in a terminal window
             tray_backend.py                             # GNOME: X11 vs D-Bus icon, decided pre-Qt
  install/   detect.py  hooks.py  hookscript.py  codex_flag.py  autostart.py  wsl.py
             components.py  doctor.py  update.py  restart.py
             mcp.py                                      # registers core/mcp.py per agent
             win_console.py  win_identity.py             # Windows-only tray startup bits
  hooks/     tv-hook.sh  tv-hook.cmd                     # shipped as package data
  assets/generated/  logo_full.png  tintaview.ico          # built by scripts/build_assets.py;
                                                         # exactly these two — the tray mark is drawn
packaging/   install.ps1  install.sh
tests/       one module per subsystem, fixtures under tests/fixtures/
```

The core (broker + hooks + engines) is **stdlib-only apart from `tomlkit`** — it has to run on
a bare WSL distro with no compiler toolchain, and it is what a `--headless` install gets.
PySide6 and `openrgb-python` are extras (`[ui]`, `[openrgb]`) and every import of them must be
optional at runtime.

## Locked decisions

| Decision | Choice and why |
| --- | --- |
| Process model | **One process**: tray UI + status broker in-process (`tintaview run [--headless]`). A background service plus a separate tray process means two autostart entries, two logs and two update paths — the biggest source of install pain. |
| Packaging | **A pure-Python wheel installed into a private venv, on every platform.** No compiled bundle, no `.exe` installer. This is a hard requirement of Windows Smart App Control, not a preference — see [Packaging](#packaging-no-compiled-bundle-ever). On Windows the tray launches as **`pythonw.exe -m tintaview`**. G HUB's LED SDK silently no-ops under pythonw (measured); `GHubEngine` then paints via a short-lived **`python.exe` sidecar** (`engines/ghub_sidecar.py`). Chroma/GameSense/OpenRGB stay in-process. |
| Autostart | **One per-user entry per platform, never a Scheduled Task**: HKCU `…\CurrentVersion\Run` value on Windows (*not* a Startup-folder shortcut — Windows 11 blocks those), a systemd `--user` unit plus an XDG autostart entry on Linux, a launchd agent on macOS. No admin rights, ever. |
| Hook install | **Auto-merge with a per-agent before/after diff and explicit confirmation.** A copy-paste snippet stays available as a fallback for locked-down environments. |
| Engines | **Chroma, G HUB, SteelSeries GameSense and OpenRGB, Chroma default when reachable.** Auto-detect order `chroma → ghub → steelseries → openrgb → status-only`. GameSense is the only engine that works on macOS (plain local HTTP, no SDK), which is why it sits ahead of OpenRGB's catch-all. |
| Tray icon | **A single whole-icon state.** No per-agent ray splitting or zone splitting: a user watches one agent at a time, and a gradient icon among solid ones reads as a different icon rather than a fourth state. |
| Cursor stats | Local session token from `state.vscdb` → Cursor's own Connect RPC. No login UI of our own. |
| Translations | **JSON catalogues read by a stdlib `t()`, not `QTranslator`, and only for the tray, its settings dialog and the usage panel.** See [Interface language](#interface-language-i18n). |
| Stack | Python 3.12+, PySide6 (Qt) tray, stdlib HTTP server. |

Non-goals: lighting effects beyond solid/blink, per-agent colours or device zoning, multi-machine
or remote status, team dashboards, code signing / notarization, and distribution via PyPI,
winget, the Windows Store or Homebrew.

### Two config UIs — touch both

TintaView has **two** places a user changes settings, and they overlap on purpose:

- `ui/wizard.py` — the console wizard (`tintaview setup`). Covers agent hook
  install/diff, autostart, WSL split, platform detection, interface language, and
  every engine's device-level knobs (OpenRGB host/port, G HUB `dll_path`, per-engine
  device-type lists). It does not edit `stats.*`, `escalation.*`, `notify.*`, the
  sound settings, `ui.clocks` or `ui.network_info` — those live in the popup only.
- `ui/settings_dialog.py` — the in-process Qt popup opened from the tray's
  "Settings…" menu item (`TrayApp._open_settings` in `ui/tray.py`). Covers the
  knobs worth reaching often without a terminal, one tab each: General (enabled
  agents/providers + their drag-reorderable order, interface language, usage-poll
  interval, `stats.show_estimate`, `ui.network_info`, update-check), Alerts (escalation and
  `notify.command`), Sound, Clocks, and Lighting (engine mode and the three status
  colours, with a reset-to-defaults button). It hands
  off to the console wizard via its "Open Full Setup Wizard (Terminal)…" button, and by
  raising `launch_wizard` when a newly ticked agent has no hooks installed.

**Whenever a `Config` field either UI exposes gets added, renamed, or its choices
change, update both.** What can drift is now deliberately narrowed to the fields
themselves — everything the two UIs *label* comes from one table each:

| Shared | Lives in | Read by |
| --- | --- | --- |
| engine keys, order, per-platform gating | `engines.factory.ENGINE_MODES` / `ENGINE_DISPLAY` / `engine_supported()` | both UIs |
| engine labels *as shown in the popup* | `i18n` key `engine.mode.<mode>`, falling back to `ENGINE_DISPLAY` | settings dialog |
| agent + stats-only provider keys and display names | `agents.base.STATS_ONLY_AGENTS` / `display_name()` | both UIs, usage flyout |
| supported interface languages | `i18n.LANGUAGES` | both UIs |

Add a stats-only provider by adding a row to `agents.base.STATS_ONLY_AGENTS`, a detect
callable to `ui.wizard._STATS_ONLY_DETECT` and a provider to
`stats.service.DEFAULT_PROVIDERS` — no display name is written twice.

Two things the popup **cannot** do, because they're side effects the wizard attaches to
a field rather than the field itself, and each one silently produced a config that looks
right and never works:

- **Hooks.** Ticking an agent sets `enabled_agents` but installs nothing. The dialog
  therefore checks `install.hooks.status()` for newly ticked agents and offers the
  wizard; the diff-and-confirm install flow stays in the terminal.
- **Per-agent defaults.** The wizard seeds `confirm_detection` from the adapter (Cursor
  needs `stall`, not the `event` default) and fills a WSL-split UNC `home`. The dialog
  seeds `confirm_detection` (`_seed_new_agent_defaults`); the UNC `home` still needs the
  wizard, which is part of why the hook prompt points there.

Related invariant, in `core/config.py`: `dumps()` writes an `[agents.X]` table for every
*configured* agent, not just the enabled ones. Unticking an agent in the popup is one
click with no diff, and that table holds values the user can't re-derive (a WSL-split
UNC `home`, a hand-picked `state_db`/`quota_path`).

**No window of the tray is application-modal.** Settings and About are shown with `show()`,
never `exec()`: a modal dialog blocks every other window of the process, so with Settings open
the usage panel, About and the diagnostics report could not be opened. Settings applies its
result from its `finished` signal (`TrayApp._on_settings_closed`); a second click brings the
open window forward. The small yes/no prompts (`QMessageBox.question`) stay modal — they are
questions, answered in a second.

## Core contracts

These are **on-disk / on-the-wire contracts**. They appear in URLs baked into every already
installed agent hook config, so they can be extended but never renamed or repurposed.

**Event vocabulary** (`core/events.py`): `session-start, session-end, working, idle, confirm,
tool-start, tool-end`.

**HTTP API** on `127.0.0.1:8777`:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/v1/event/{event}?agent=&sid=&tool=` | Hook ingress |
| `POST` | `/v1/event/{event}?agent=` | Hook ingress with the agent's whole payload as the body — what the shims send for `confirm` (see below). The session id comes from the body; a query `sid` is only a fallback |
| `GET` | `/{session-start,session-end,working,idle,confirm}` | Agent-less aliases defaulting to `agent=claude`, so a hand-written one-line `curl` hook keeps working |
| `POST` | `/v1/notify?agent=` | `{"message", "cwd"}` from the MCP server's `notify_user` call; answers `{"notified": bool}` — see [Notify tool](#notify-tool-mcp) |
| `GET` | `/state` | Read-only status for the tray and `doctor` |
| `GET` | `/healthz` | Liveness for `doctor` |
| `GET` | `/show` | A second launch asks the running instance to surface its usage panel |
| `GET` | `/quit` | Graceful shutdown: `install/restart.py` and the tray's own Quit ask the running instance to stop, so the engine is closed and the devices handed back. Answers `quitting: false` when nothing registered `on_quit` |

**The broker refuses browsers, and that is its only access control.** There is no
authentication — a hook is a one-line `curl`, and its URL is baked into every agent's config —
so a web page open in the user's browser could make it send `GET /quit`, post a `notify_user`
message (which runs `notify.command` with the page's text) or raise a confirm.
`server.foreign_request_reason` runs before any route and answers 403 for the three marks a
browser leaves and no real client does: an `Origin` header (every cross-site POST and `fetch`),
`Sec-Fetch-Site` other than `none`/`same-origin` (the requests with no `Origin`: an `<img>`, a
link, a redirect), and a `Host` that is a DNS name other than `localhost` or `server.host` (DNS
rebinding, which would otherwise let a page *read* `/state`). Any IP-literal `Host` is accepted —
rebinding needs a name, and a hook reaches a `0.0.0.0` bind by whichever address it has — as is a
request with no `Host` at all — except `0.0.0.0` and `::` when they are not the configured
host: on Linux and macOS those connect to a loopback listener, and a browser may attach no
`Sec-Fetch-Site` to them. A browser's `User-Agent` with no `Sec-Fetch-Site` is refused too
(a browser too old to send Fetch Metadata); it is matched on engine tokens (`Gecko/`,
`AppleWebKit/`, …), never on `Mozilla/`, because PowerShell's `Invoke-WebRequest` says
`Mozilla/5.0` and hooks, the installer and CI all use it. `POST /v1/notify` additionally requires
`Content-Type: application/json`, which a page cannot send cross-site without a preflight.
Never add a route above that check, and never answer `Access-Control-Allow-*`.
`server.host` off loopback is logged at startup and is a `doctor` WARN: the same routes are then
open to the network.

Both ingress paths read `agent`, `sid`, `tool` and `aid` through `server._ingress_ids`: made
printable, one line and bounded (not rejected — a hand-written hook may name its session
anything). `StateStore` keeps at most `MAX_SESSIONS`, dropping the longest-silent one. A
connection that sends nothing is closed after `REQUEST_TIMEOUT_S`, any request is cut off at
`REQUEST_DEADLINE_S` however slowly it trickles, and at most `MAX_CONNECTIONS` are handled at
once (the rest are closed, not queued). A request path goes into the log only through
`_printable_path`, and a request line `urlparse` cannot read is a 400, not a traceback.

**`GET /state` is the public view.** `state_payload(public=True)` drops
`PRIVATE_STATE_KEYS` — the question, the command (`detail`), the tool and the working directory
of whatever an agent is asking — because loopback is readable by every local account and a
pending command can hold a token. The tray reads the full payload in-process
(`state_payload()`); nothing over HTTP needs those fields. Tests that want them read
`server.state_payload()`.

**`POST /v1/notify` follows `agents.enabled` and has an allowance** (`NOTIFY_BURST`, refilled
every `NOTIFY_REFILL_S`): each accepted message is a balloon and one run of the user's notify
command. A disabled agent gets `notified: false`; an exhausted allowance gets a 429, which the
MCP server reports to the agent as a refusal — never as delivered.

**Every JSON parse of something an agent sent catches `RecursionError` as well as
`ValueError`.** A tool call's arguments can nest deeper than `json.loads` will go; the confirm
was acknowledged and then dropped, so the session never turned red.

Two invariants in the ingress path:

- **Acknowledge before any lighting I/O — but after the store update.** A slow Chroma or
  OpenRGB call must never be able to stall an agent. On the GET hook path the handler updates
  the store (in memory: a lock and a dict), acks, and hands the resulting status to a
  **single-slot applier thread** (`_StatusApplier` in `core/server.py`), the only caller of
  `controller.apply()`. It keeps just the newest wanted status, so a status superseded while a
  slow SDK call was in flight is dropped rather than replayed onto the device afterwards; the
  watchdog, the stall detector and the tray's `StatusServer.apply_status()` route through it too.
  The store update comes *before* the ack because every request has its own thread and an
  agent sends its next event the moment one is acked: acked first, a late `session-start` or
  `working` could land after the `confirm` it preceded and wipe the question (seen on a macOS
  runner; `test_a_hooks_ack_means_its_event_is_already_in_the_state` forces the race). The
  POST `confirm` path still acks before *parsing* its up-to-1 MiB body — nothing an agent
  sends after a confirm comes before the user has answered it.
- **`/state` must never touch a session's last-seen stamp.** Polling it would otherwise keep the
  watchdog from ever expiring anything and defeat the crash-safety release. Related:
  `LightController.engine_status()` is a **lock-free** snapshot kept current by the methods that
  change it. The GUI thread polls `/state` every 1.5 s while the controller lock is held across
  `set_color()`/`open()`, so reading it under that lock froze the tray on a slow SDK.

`/quit` is what lets the process exit *cleanly* from outside: `tintaview run` also installs
SIGTERM/SIGINT handlers (headless parks on an `Event`; the tray quits the `QApplication`), so a
`systemctl --user stop`, a logout or the wizard's restart no longer leaves OpenRGB on our last
colour or G HUB without its `LogiLedShutdown`.

`/show` exists because a second `tintaview` launch used to print "already running" to a console
that a Start-menu shortcut doesn't have, so it looked like nothing happened. The tray registers
`StatusServer.on_show`; headless registers nothing and the endpoint answers `shown: false`, which
is what makes the second process fall back to the message instead of claiming a window appeared.
It runs on an HTTP worker thread, so a GUI callback **must** marshal to its own thread (the tray
uses a Qt signal).

**State model.** Sessions are keyed by `(agent, sid)`, not `sid` alone. Colour priority is global
and unchanged: `confirm > working > idle > none`. `/state` also reports a per-agent breakdown,
which the usage flyout renders as a status dot per agent. `StateStore`'s mutators return the new
effective status (`None` when it did not change), computed under the store's own lock — never
re-read `effective()` afterwards to decide what to paint, or two events on two worker threads
apply each other's stale fold.

**A Claude subagent reports under its parent's session id.** Its hook payloads add an
`agent_id` the main thread's never carry (measured on 2.1.284), which the shims forward as
`aid=` — scraped only from the flat header before `"hook_event_name"`, so an `agent_id` key in
a main-thread tool's *input* (SendMessage, TaskStop) doesn't count. `StateStore.set(actor=)`
then refuses to let a subagent move a session off a `confirm` someone else raised: a
background subagent still running Bash used to turn the main thread's open question back into
`working` before it was ever escalated. The main thread may always clear a confirm, so a
subagent's denied or abandoned prompt can't stay red for the rest of the session. The fix
reaches an install only once `tv-hook` is recopied (`tintaview setup` / `hooks install`).

**Every session carries its own last-seen stamp, and the watchdog expires sessions individually**
(`StateStore.expired` / `end_many`). A single store-wide clock — which is what this was — is wrong
in both directions once more than one agent is running: a chatty session vouches for every stale
one (so a crashed agent's colour never gets released, defeating the only thing the watchdog is
for), and when the timeout finally fires it clears *everything* (so one quiet-but-alive session
takes every other session's lighting down with it). Don't collapse it back to one timestamp.

**`tool=` is display-only.** `tool-start` records the tool name on its session and `tool-end`
clears it; `/state` reports one `tool` per agent, picked from a session that is actually
`working`, and the flyout draws it beside the agent's name. It must never influence the effective
status or the lighting — a plain `working` ping carries no tool name and so deliberately leaves
the last one alone (`StateStore.set(tool=None)` means "unchanged", `tool=""` means "cleared"). The tray tooltip deliberately
does **not** use it: Shell_NotifyIcon's `szTip` is a fixed `WCHAR[128]`, so the tooltip is
the aggregate session count and nothing else — no per-agent lines, no engine note. A
lighting-engine problem is announced by a tray balloon instead.

**The live `Config` is shared across threads, so it is changed by replacement only.** The tray,
`StatusServer`, `LightController`, `StatsService` and the flyout all hold the same object; HTTP
worker threads read `enabled_agents` and `agents` on every hook. `TrayApp._apply_settings`
therefore assigns whole new values (`cfg.enabled_agents = list(…)`, `cfg.agents = …`) and never
appends to, inserts into or removes from a container in place, and `config.dumps()` reads
through `agent_config()` so that saving does not insert agent tables into the config it is
serialising (it used to, on the GUI thread, on every save). Hot paths use `agent_config()`, never
`agent()`. An immutable-snapshot design was considered and not built: with those two rules
there is no writer left that a reader can observe half-done. Both rules are held by tests:
`test_apply_settings_replaces_shared_containers_and_never_edits_them` walks every list and dict
in the live config, and `test_only_code_that_owns_its_config_uses_the_inserting_lookup` walks the
package for `.agent(`.

**Config.** One file for daemon, tray, wizard and `doctor`: `~/.tintaview/config.toml`, or
`%LOCALAPPDATA%\TintaView\config.toml` on Windows. Every key is documented in the README's
Configuration table — keep that table in sync when adding one.

## Lighting engines

`LightingEngine` (`engines/base.py`): `probe() → bool`, `open() → bool`, `set_color(r, g, b)`,
`close()`, `heartbeat()`, `active` property. `BaseEngine` carries the shared failure cooldown.

- **Chroma** is the default. POST to open, PUT `/heartbeat` every 4 s, PUT per device with **BGR**
 packing, DELETE to close. Release is automatic — Synapse takes back over on DELETE. Three
 consecutive failed writes, or **any 4xx on the session URI**, retire the session so the next
 status change opens a fresh one — a restarted Synapse used to leave `active` True forever.
- **G HUB** (`engines/ghub.py`) loads `sdk_legacy_led_x64.dll` with `ctypes` — no new
  dependency, no bundled binary, Windows-only. Current G HUB ships it under
  `LGHUB\sdks\`; older installs keep it in the `LGHUB` root. Things about the legacy LED
  Illumination SDK that must keep being handled:
  1. **Colour is 0-100 percent, not 0-255** — every `set_color` call converts.
  2. **`LogiLedShutdown` on every `close()` — measured.** `RestoreLighting` (and
     per-zone restore) leave the mouse on our last colour; only `Shutdown` returns
     G HUB's profile. `LightController` opens/closes per session, so `close()` must
     Shutdown and the next `open()` re-`InitWithName` (with settle + retries) on the
     same SDK thread. Do not "simplify" back to restore-only until atexit — that
     stuck devices until the tray quit. `close()` also stops the pump thread
     (`_CallPump.stop()`); the next `open()` starts a fresh one, since it has to
     re-`InitWithName` anyway. The sidecar reuses its engine across `open` calls with an
     unchanged config payload and reads replies on one persistent thread, not one per RPC.
  3. **The SDK initialises per calling thread**, so every call — from hook handler
     threads, the blink thread, the heartbeat thread — is funnelled through one
     dedicated worker thread owned by the engine, never called ad hoc from whichever
     thread happens to be handling a request.
  4. **`LogiLedInitWithName("TintaView")`**, not bare `LogiLedInit`. Without a name G HUB
     registers the process as `python.exe` and typically leaves lighting disabled for it,
     so init succeeds and every later `SetLighting` is a silent no-op.
  5. **Mice are zoned, and G HUB is one colour behind.** `SetLighting` covers keyboards;
     mouse zones 0–1 are painted too. G HUB shows colour N-1 until a *later lighting
     call on a later turn of the SDK thread* — `SetTargetDevice` in the same burst and a
     sleep after `set_color` returns do not commit it. `set_color` therefore paints, then
     on a second pump job pumps Win32 messages and paints a 1% nudge so `pct` becomes N-1.
     Colour jobs share a coalesce key on the pump; the commit is posted (not waited on)
     so a blink storm drops stale colours instead of queuing them.
  6. **`probe()` must not call `LogiLedInit`.** Reachability is "DLL on disk and G HUB
     not known-stopped" (`engines/ghub_env.py`); init happens only in `open()`. Probing
     used to register TintaView in Integrations even when `auto` then picked Chroma.
     Environmental facts (process list, Dynamic Lighting registry, read-only
     `settings.db`) live in `ghub_env.py` so `doctor`/wizard can print measured blockers
     without loading the SDK. The Integrations toggle field name is unconfirmed — report
     `"unknown"`/`"absent"`, never guess `"on"`/`"off"`.
  7. **Under `pythonw.exe` the SDK is a silent no-op** (returns success, mouse stays on
     G HUB's profile — measured on G102 Lightsync). The tray **always** runs as
     `pythonw`; only this engine paints through a `python.exe` sidecar
     (`engines/ghub_sidecar.py` / `ghub_worker`). The RPC is one request per reply on a
     shared pipe, so **any** failed request must discard the worker (`_discard`) rather
     than raise and leave it running — a reader left parked in `readline()` answers the
     *next* request with the wrong id, permanently. `GHubEngine.active` therefore has to
     track the worker's liveness too, or `LightController._ensure_open_locked` never
     reopens and the lights stay dead. Never switch the whole tray/autostart
     to `python.exe` for this. In-process LED calls are used only inside the worker,
     under console `python.exe` tools (`doctor --paint`, smoke scripts), or with an
     injected DLL in tests.
  Unlike OpenRGB, G HUB does not need to be closed — it is designed to be driven while
  it runs — and the capability bitmask (`engine.ghub.device_types`) still has no
  mouse-vs-keyboard instance targeting, so a solid colour lands on every matching
  device at once.
- **OpenRGB** is **RGB, not BGR**, and has no session concept, so it must do by hand three things
 Chroma gets for free:
  1. **Snapshot & restore** — record each target device's active mode and per-LED colours on
     `open()`, restore them on `close()`. Without this the rig stays green after the agent exits.
  2. **Direct mode only** — skip devices with no Direct mode. Blinking a non-Direct device writes
     to flash.
  3. **Peripherals only by default** (mouse, keyboard, headset). Motherboard/RAM/GPU/case lighting
     is ambient decoration; driving it makes the whole room flash amber on every tool call.
     `engine.openrgb.device_types = []` opts back in to everything.
  OpenRGB retires its connection the same way Chroma does: three writes that reached no
  device drop the client so `active` goes False and the controller reconnects.
- **Null** is status-only, drives nothing, and is always available. `auto` mode probes
  `engine.order` and falls back to it — and, when that fallback was the result, re-probes on a
  later `apply()` every `AUTO_REDETECT_SECONDS` (30 s), so a tray that autostarted before
  Synapse/G HUB/the OpenRGB server came up is not status-only for the rest of the session. A
  pinned engine mode is never re-probed.

OpenRGB and Synapse / G HUB fight over the same devices; the wizard says so in plain language and
`doctor` detects both running. Pin to SDK v5 behaviour, feature-detect, fail soft to status-only.

## Agents and the hook layer

| | Config TintaView writes | Session start/end | Working | "Waiting for you" |
| --- | --- | --- | --- | --- |
| Claude Code | `~/.claude/settings.json` | `SessionStart` / `SessionEnd` | `UserPromptSubmit`, `PreToolUse`, `PostToolUse` | `PermissionRequest`, plus `Notification` + matcher `permission_prompt` |
| Codex CLI | `~/.codex/hooks.json` (never their `config.toml`, except the feature flag and the notify tool's `[mcp_servers.tintaview]`) | `SessionStart` / `SessionEnd` | same | `PermissionRequest` (first-class) |
| Cursor | `~/.cursor/hooks.json` (`{"version": 1, …}`) | `sessionStart` / `sessionEnd` | `beforeSubmitPrompt`, `preToolUse`/`postToolUse`, `beforeShellExecution`/`afterShellExecution` | none → stall heuristic |
| GitHub Copilot CLI | `~/.copilot/hooks/tintaview.json` — a file of our own (`{"version": 1, …}`), never the user's | `SessionStart` / `SessionEnd` | `UserPromptSubmit`, `PreToolUse`, `PostToolUse` | `Notification` + matchers `permission_prompt` and `elicitation_dialog` |
| Junie CLI | `~/.junie/config.json` (Claude-shaped nested hooks; the rest of the file is untouched) | `SessionStart` / `SessionEnd` | `UserPromptSubmit`, `PreToolUse` on every tool *but* the question (→ `working`, no tool-end exists) | `PreToolUse` matched `AskUserQuestion` → `confirm`; `PermissionRequest` is **never bound** (see below); `Stop`/`StopFailure` → idle |

A summary, not the contract: each adapter's `bindings()` is the source of truth, and two details
don't fit the columns. Cursor binds **both** the generic tool pair *and* the shell-execution pair
to `tool-start`/`tool-end` — the shell one is what arms the stall detector for a command sitting on
an approval prompt, which is the case the heuristic exists for. Claude binds `Notification` twice,
on **two matchers**: `permission_prompt` → `confirm` and `idle_prompt` → `idle`.

Claude's two confirm bindings are **not** redundant, and neither may go. Measured on 2.1.281:
`PermissionRequest` fires the moment a dialog opens, with the whole `tool_input`, and is the
**only** event for `AskUserQuestion` — a question left open 17 s produced no `Notification` at
all. `Notification`/`permission_prompt` comes from a 6-second timer, reads only "Claude needs
your permission", and is what an older build without `PermissionRequest` sends. Codex's
`PermissionRequest` covers its commands (0.147.0: `tool_input.command` plus a `description`
sentence), but its Plan-mode `request_user_input` fires **only** `PreToolUse`, so Codex
questions are not detected — binding them needs a second `PreToolUse` entry with a matcher, which
is unverified against Codex's `hooks.json`.

Copilot's events are spelled in **PascalCase on purpose**: Copilot sends a different payload
by spelling — camelCase gets `sessionId`/`toolName`, PascalCase gets Claude's
`session_id`/`tool_name`/`tool_input`, which `tv-hook` and `core/request.py` already read.
Each entry is keyed by the shell that runs it (`bash`, or `powershell` with `& ` in front of
`tv-hook.cmd`) and may carry a `matcher`. Measured against real sessions on 1.0.94 (Windows)
and 1.0.95 (WSL): the payload arrives on stdin for both shells; a question (`AskUserQuestion`)
fires `Notification`/`elicitation_dialog` and a permission prompt
`Notification`/`permission_prompt`, each with a readable `message`; matchers are honoured, so
`agent_idle`/`shell_completed` notifications never reach the confirm path. One exception to the
snake_case rule: `Notification` still names its session `sessionId`, so `core/request.py` reads
that field too — without it the confirm landed on a `default` session nothing ever cleared.
**`PermissionRequest` must not be bound** — it fires before Copilot's own rules run, so it
arrived for every auto-approved tool call. `SessionEnd` fired on `/exit` on 1.0.95, but after
*every turn* (`reason: complete`) on the 1.0.94 Windows build; the next prompt reopens the
session, so the only cost is a moment with no Copilot dot in the panel. A non-zero exit from a
`preToolUse` hook *denies* the tool in Copilot, one more reason `tv-hook` always exits 0.

**Junie CLI** (`agents/junie.py`), measured on 26.9.22 (batch, with a stdin-dumping hook, then end
to end through the real CLI) and 26.10.20 (interactive — it auto-updates, and only the TUI has
questions and dialogs): every event carries `session_id`/`cwd`/`project_path` (so `tv-hook`
needs nothing Junie-specific); there is **no PostToolUse**, so `PreToolUse` is `working`, not
`tool-start` (a tool name nothing clears would read "busy with Bash" while the model thinks);
`PreToolUse` fires for `submit` too; a `PreToolUse` `matcher` is a **regex**, so Claude's `"*"` is
invalid. **A question is `PreToolUse` with `tool_name: "AskUserQuestion"`** (measured interactively: the hook
fires 22 ms before the question is drawn, its `tool_input` has `questions[].options[].title`, and
**nothing fires when it is answered** — the next `PreToolUse`/`Stop` 5-6 s later is what clears it). It is bound to
`confirm` by a second `PreToolUse` entry; `matcher` is a **full-match regex** (measured: `sub` does
not match `submit`; alternation and `^(?!x$).*` work) and entries run in config order, so the
general `working` entry is `^(?!AskUserQuestion$).*` — a matcher-less one would land on the same
event and undo the question. `core/request.py` reads an option's `title` as well as `label`, and names `project_path`, not `cwd`
(Junie runs its hooks from `~/.junie`, so the Telegram message said "waiting for you in ~/.junie").
**`PermissionRequest` must only ever be bound async** (`HookBinding.run_async` writes
`"async": true`; a test pins it). Junie's docs say a *synchronous* hook that exits 0 without a
blocking decision **auto-approves** the action and skips the dialog, and `tv-hook` always exits 0.
Measured on 26.10.20, same prompt (read `/etc/hostname`), two runs: with a plain capture hook
**no dialog appeared** (the log has no "Requesting human"); with `"async": true` the dialog
appeared and the hook still ran, 28 ms after `PreToolUse`. So the async binding detects an
approval dialog without answering it; like a question, nothing fires when it is answered and the
next `PreToolUse`/`Stop` clears it (~4-5 s). That read's payload was `tool_name: "Edit"`,
`permission_reason: "touch_file"`, an **empty** `tool_input` (Junie logs "Failed to serialize
action for PermissionRequest hook" for that action type), so its message says only "Edit" — a
command or MCP-tool dialog was **not** captured. `echo hi` raises no dialog at all. Junie also
fires two `SessionStart`s at TUI startup (`startup`, then `clear` with a *new* session id) and
ends only the second, so the first lingers until the watchdog. A Junie inside a JetBrains IDE (ACP/server host) fires no hooks yet, per its docs.
`hooks.status` compares each event's entries by matcher and trailing TintaView event (not just
event names, not the path or timeout), so an install made before a binding gained a matcher reads
`partial` and the startup check prompts for a refresh — checked against real installs, where only
Junie's old entry differed. `StopFailure` → `idle` was not triggered when measuring. Junie CLI installs on Windows *and* in the
distro, so it is a Windows-side agent too (below); the Windows-side hook command running a
`tv-hook.cmd` under Junie's Windows shell is **not verified**.

JetBrains AI Assistant is deliberately absent from this table — see
[Statistics](#statistics) for why it is stats-only with no `agents/` adapter.

Per-agent gotchas that must keep being handled:

- **Cursor sends `conversation_id`, not `session_id`** in hook stdin (`session_id_field` on the
  adapter).
- **Codex hooks are version-gated and the flag name moved.** Early builds (~v0.114+) need
  `[features] codex_hooks = true`; newer docs have hooks on by default with `hooks = false` to
  disable. Detect via `codex --version`, write the right flag, and show that TOML edit in the diff.
- **Codex hooks were unavailable on Windows in early builds.** Windows-native Codex falls back to
  the `notify` program, which only fires `agent-turn-complete` → **idle only**. Degraded but
  honest; the wizard says so.

**The hook binary** lives at `~/.tintaview/bin/tv-hook` — **a stable path that never changes across
updates**, so upgrading TintaView never rewrites any agent's config. It fires on every tool call,
so it must stay ~5 ms and be incapable of stalling an agent: POSIX `sh` + `curl` with the session
id pulled out by `sed`, **no Python startup**, `curl -s -m 1`, output discarded, always `exit 0`.
`TINTAVIEW_URL` / `TINTAVIEW_CURL` come from `~/.tintaview/hook.env`, written at install time.
`tv-hook.cmd` is the Windows-native twin.

**The one exception to "session id only": the confirm event.** It fires once per prompt rather
than once per tool call, and it is the one payload with something a person has to read — the
exact command, file or URL, or every question and option of a multiple-choice prompt. So the
shim **posts the whole stdin** (`curl --data-binary @-`) and the daemon reads it with a real JSON
parser (`core/request.py`) into a short `question` (`TINTAVIEW_QUESTION`, and the tail of
`TINTAVIEW_MESSAGE` — **never the tray balloon**, which only says that someone is waiting: a
command or four questions' options on the desktop is noise, and the maintainer asked for it
short) and a one-line `detail` (the
escalation command's `TINTAVIEW_DETAIL`), plus the tool and the working directory. Rules that
keep this from becoming the next hot-path regression, or a hole:

- **Only on `confirm`.** Every other event takes the untouched single-`sed` GET. Posting is one
  process — no `sed`, no `cat` — and it is never paid on a tool call.
- **`-H "Expect:"` on that curl, always.** curl sends `Expect: 100-continue` on a body over 1 MB
  (curl 8.x; older builds from 1 KB) and waits up to a second for a `100 Continue` the HTTP/1.0
  daemon never sends — the whole `-m 1` budget. Measured: a 1.5 MB payload timed out at 1.06 s
  without the header, 0.01 s with it. `tests/test_hookscript.py` pins it, and fails without it.
- **Nothing printed, ever.** A `PermissionRequest` hook's stdout is a decision channel; a shim
  that echoed the daemon's reply would answer the user's prompt for them.
- **Acknowledge, then parse.** `_route_post` reads at most `MAX_BODY_BYTES` (1 MiB; a `Write`
  carries the whole file) and acks before parsing, because Claude runs this hook just before it
  draws the dialog. A body cut at the cap no longer parses; `request._salvage` keeps the flat
  fields every agent writes before `tool_input` (session id, tool name).
- **The payload's session id, checked like the shim's.** `[A-Za-z0-9._-]`, or it isn't used —
  the query `sid`, then `default`, instead. Never a *different* valid id.
- **`detail` is one line.** `cmd` truncates `%VAR%` at a newline, silently. Lines join on
  ` ⏎ `; capped at `MAX_DETAIL_CHARS` (3500) so it fits a Telegram message beside the sentence.
- **On Windows every agent-derived variable has `"` turned into `'`** (`core.usercmd.cmd_safe`). The
  escalation command runs through `cmd`, which pastes `%VAR%` into the line *before* parsing it,
  so a `"` in the agent's command closes the user's quoted argument and what follows runs —
  measured through the tray's own `Popen(shell=True)`: `grep "a" x.txt" & echo INJECTED & "`
  executed the `echo`; with the swap it stayed one literal argument. POSIX shells never re-parse
  `"$VAR"`, so the text is untouched there.
- **It lives only as long as the question does.** `StateStore.set` keeps question, detail, tool
  and cwd only while the status is `confirm`, and clears them on anything else. One addition: a
  confirm with **no** detail doesn't wipe a waiting session's detail — Claude's `Notification`
  arrives six seconds after `PermissionRequest` for the same prompt and must not replace the
  command with "Claude needs your permission". All of it is display-only.

A shim installed before the POST path still sends `GET …/confirm?question=`, read by
`server._clean_question` exactly as before; it gets a question and no detail until
`tintaview setup` reinstalls the hooks. The added Claude binding makes the startup hook check
report `partial` and say so — verified against a real pre-change `settings.json` — and the
reinstall copies the one shared `tv-hook` script every agent calls. Codex's bindings did not
change, so a Codex-only install reports `installed` and is **not** prompted: nothing refreshes
the script on its own (`install_hook_script` runs only from `setup` / `hooks install`). Cursor has no confirm event, so none of this reaches it: its stall
detector confirms with nothing to quote.

**Hook merge** (`install/hooks.py`) rewrites the user's real config files, so its rules are strict:

1. Read JSON, or TOML via `tomlkit` so comments and formatting survive.
2. Merge only TintaView-owned entries, identified **solely** by the `tv-hook` sentinel
   (`HOOK_SENTINEL`) appearing in the command. Everything else in the file is untouched.
3. Show a unified before/after diff and require an explicit OK per agent.
4. Back up to `<file>.tintaview-backup-<timestamp>` (keep the last 5), then write **atomically**
   (temp + rename).
5. Be **idempotent**: re-running produces no diff and no backup.
6. `uninstall` removes exactly the sentinel-marked entries and nothing else.
7. `status` reports `installed / missing / partial / stale-path / unreadable` per agent.
   `unreadable` (file present but unreadable or unparseable — a locked file, a sleeping WSL
   distro's UNC path, corrupt JSON) is deliberately *not* `missing`: `missing` is what routes a
   user into a CREATE, which would overwrite their real config with only our hooks. Every UI
   that offers "install" must key on `missing / partial / stale-path`, never on `!= installed`.
8. **A plan is applied only to the file it was made from.** `apply` re-reads the file and
   raises `PlanStale` when it differs from `plan.before`: an agent rewrites its own config
   constantly (`~/.claude.json` on every prompt), and writing the approved text over a file
   that moved on while the diff was on screen undid whatever changed in between. Callers
   print "not written … run it again".
9. A backup never overwrites an existing backup (two edits to one file in the same second get
   distinct names), an event whose existing value is not a list is refused like unparseable
   JSON, and a symlinked config is written *through* the link (`fsutil.atomic_write`), so a
   `settings.json` kept in a dotfiles repository stays a link.

`install/codex_flag.py` edits Codex's `config.toml` under the same rules — only *not found* is
empty, `PlanStale`, mode-preserving backup and rewrite — and `doctor` prints its change with
no context lines (`diff(plan, context=0)`): the flag lands at the end of the file, where
`[mcp_servers.*.env]` blocks with their tokens usually are, and that report is made to be pasted
into a bug report.

**Drift detection — startup only, WSL-aware, no menu item.** Agents rewrite their config on
upgrade, so the tray runs **one** hook check at startup (`ui/tray.py`'s `HookCheckWorker`, off the
GUI thread) and balloons "Hooks are missing for X — open Settings → Open Full Setup Wizard". No
timer, no tray item: the fix already exists in Settings. The check is `install.wsl.missing_hooks`,
shared with `doctor`, `tintaview hooks status` and the settings dialog's tick-an-agent prompt —
never call `hooks.status()` with `config.hook_bin_path()` and a bare adapter from anywhere. A first
version did exactly that and reported every agent as `stale-path` on the maintainer's working
WSL-split machine (see below); when the distro cannot be reached the shared helper returns None and
every caller reports **nothing**, because unknown is not missing.

**Not done, and deliberately so:** Claude Code and Codex both support plugin-bundled hooks, so a
`tintaview` plugin could collapse install down to one `/plugin install`. It would only ever cover
two of the three agents — Cursor has no plugin equivalent — so the merge-and-diff path above stays
the primary route regardless, and a plugin would be an addition to it, never a replacement.

### Notify tool (MCP)

"Notify me via phone when it's done" works with no instruction to the agent because
TintaView registers an MCP server, `python -m tintaview.core.mcp <agent>`, in each agent's
own MCP config; every session lists its one tool, `notify_user`, and the model picks it by
its description (`core/mcp.TOOL_DESCRIPTION` — that text *is* the feature, edit it with
care). The server forwards a call to `POST /v1/notify`; the tray balloons it and runs
`notify.command` (`TINTAVIEW_STATUS=notify`, `MESSAGE`, `AGENTS`, `CWD`; the question
variables empty). The agent only ever sends text — the command and any token in it stay in
`config.toml`. Rules:

- **Every `python -m …` the app writes or starts carries `-P`** (the MCP launcher, the Run key
  and shortcut, the G HUB sidecar, the wizard's terminal), and every interpreter call in the
  installers carries `-I`. Without it Python puts the working directory first on `sys.path`.
  The notify tool is started by the agent in whatever folder the session is working in, so a
  cloned repository holding a `json.py` had it run as the user the moment a session opened
  there — reproduced, and now a test launches the registered command from a folder full of
  planted modules. Adding `-P` changed the registered arguments, so an install from before it
  reads as needing a refresh (`tintaview setup` / `hooks install`).
- **The launcher is a contract, like the `tv-hook` path.** The module path is baked into
  every registered config, so `tintaview.core.mcp` never moves. The interpreter written is
  `install.mcp.console_python()` — never `pythonw.exe`, which has no stdio. In a WSL split
  it is the **Windows** `python.exe` under its `wslpath -u` path, started by the in-distro
  agent through interop; loopback then reaches the Windows daemon, the same trick as
  `curl.exe`. Measured: Windows Python launched that way gets working stdio and
  `LOCALAPPDATA`, so it reads the Windows-side config for the port.
- **Registration follows the hook merge's rules** (`install/mcp.py`, plans are `HookPlan`s
  and go through `hooks.apply`): diff, one confirmation per agent, backup, atomic write,
  idempotent, and only TintaView's own keys — `mcpServers.tintaview` (Claude's
  `~/.claude.json`, Cursor's `~/.cursor/mcp.json`, Junie's `~/.junie/mcp/mcp.json`),
  `[mcp_servers.tintaview]` (Codex), and
  the one Claude `permissions.allow` rule `mcp__tintaview__notify_user`. Uninstall
  (`tintaview hooks uninstall`) removes exactly those and leaves a file byte-identical to
  before (verified against real `~/.claude.json` and `~/.codex/config.toml`).
- **The tool must not ask permission.** It is called when a long task ends, often to
  someone who walked away, so Claude gets the allow rule and Codex
  `tools.notify_user.approval_mode = "approve"`. Cursor's approval lives in its UI and is
  not touched. Junie CLI asks before an MCP tool unless `~/.junie/allowlist.json` allows it,
  but that file's `mcpTools` rule format (a `prefix` like `"github-server:"`) was never
  verified against a live run, so nothing is written — measured in a batch run, which does not
  stop to ask.
- **Cursor and Junie are registered on both sides of a WSL split** (`mcp.windows_side`, the
  same `wsl.windows_side_applies` gate as their hooks): the distro's file with the `/mnt/c/…`
  interpreter, and this machine's own file with the plain Windows interpreter. `doctor`'s
  NOTIFY TOOL section reports each side. Measured through the real Junie CLI 26.9.22: it loads
  `tintaview` from an `mcp.json`, lists `notify_user`, calls it, and the daemon receives
  `POST /v1/notify?agent=junie`. A launcher that cannot start (a venv without the package) shows
  up in Junie's log only as "Timeout while waiting for client tintaview to start".
  Junie's project `.junie/mcp/mcp.json` **overrides** the user one ("Conflict: using project
  mcp.json — ignoring user mcp.json"). A WSL Junie started with its cwd exactly the Windows
  home (`/mnt/c/Users/<you>`) therefore reads the *Windows* user file as its project file, tries
  to exec `C:\...\python.exe` and fails (`Exec failed, error: 2`), and hides the distro file
  too. Measured on 26.9.22; from any real project directory both sides connect (Windows log:
  `STARTED, 1 tools`, and `tv-hook.cmd junie session-start` exits 0). Not fixable in the file —
  one launcher string cannot run on both OSes — so it is documented, not worked around.
- **`~/.claude.json` is Claude Code's live state file**, beside `~/.claude` rather than in
  it (`claude_state_path`). It is re-serialised exactly as Claude writes it — 2-space,
  `ensure_ascii=False`, no trailing newline — so the diff is only our lines, and
  `hooks.apply` keeps each file's mode on both the backup and the rewrite: it is 0600.
- **Never claim a notification went out.** `/v1/notify` answers `notified: false` when no
  `on_notify` is registered (headless); the tool then returns `isError` with a sentence
  telling the agent to tell the user instead, as it does when the daemon is unreachable.
- **`doctor` has a `NOTIFY TOOL` section** (`_check_notify_tool`), resolved exactly as the
  wizard writes it and silent for an unreachable distro. Not registered is a **WARN** —
  it is optional — and only a registration whose interpreter is gone is a **FAIL**. One
  venv Python answers to `python` and `python3`, so `install.mcp.same_python` matches
  "same directory, same file", not the string. The CI smoke jobs require the section.
- **Hand `wsl.exe` Windows paths with forward slashes.** It passes its arguments through
  a shell that strips backslashes — measured: `wslpath -u C:\Users\…` received
  `C:UsersdmitrAppData…`, which silently skipped the wizard's split registration until a
  real `doctor` run showed no NOTIFY TOOL lines at all.
- **`notify.command` is a Qt-dialog field only**, like the other two commands — the console
  wizard registers the tool but has never edited `escalation.*`/`stats.*` commands.

### Cursor stall heuristic

Cursor has no `Notification`/`PermissionRequest` equivalent: when it stops to ask for approval, no
hook fires at all. The only observable symptom is that `tool-start` fired and nothing followed.
`tool-start` records `(agent, sid, ts, tool)`; if `stall_seconds` elapse with no `tool-end` and no
other event for that session, treat it as **confirm**.

Armed **only** where `confirm_detection = "stall"`. Claude and Codex have a real confirm event and
must never be armed, or a slow tool call would eventually paint them red for no reason. Default 8 s,
tunable, deliberately conservative — a long `pytest` run must not turn the lights red.

## Statistics

One `UsageProvider` per agent, all normalised to the same row model
(`{label, pct, right, show_pct, severity, kind}`) so the flyout renders every agent identically.
Poll on the shared 5-minute cadence (these are rate limits, not urgency), cache the last good
result to `~/.tintaview/usage_cache.json` so the flyout is never blank, and never let a
rate-limited response replace good data with an estimate.

### The local estimate is a second block, never a substitute

`UsageResult.estimate` holds locally reconstructed token/cost rows and is drawn **under**
`rows` — or under the error line — by `Flyout`. Claude and Codex both populate it on every
poll, success or failure.

It was a *fallback*: the transcript numbers replaced the official rows when the endpoint
failed, under a `header` reading "estimate (official % unavailable)". The flyout draws the
agent's display name and has never drawn `result.header`, so that sentence reached nobody and a
local guess was pixel-identical to an official percentage. A user reading their own flyout
took "This week · 1062.47M tokens · ~$300.18" for a feature rather than a symptom.

Three invariants, and all three are load-bearing:

- **Never put it in `rows`.** `UsageResult.ok` is `bool(rows)` and the whole cache policy
  pivots on it. An estimate in `rows` makes a dead login look like a successful poll: the auth
  message never fires and the guess is written to `usage_cache.json` as last-good data.
- **Never persist it.** `to_dict` omits it. It rebuilds from local files in single-digit
  milliseconds (measured: 0.14 s cold, 4 ms warm over 257 transcripts / 187 MB, of which 30
  were inside the week window), so a stored copy could only ever be a staler version of
  something already free.
- **Carry the live one onto a cache substitution.** `_apply_cache_policy` does
  `replace(cached, source="cache", estimate=result.estimate)`. Same reasoning as
  `UsageRow.reset_at` being worded at render time: the official half may be stale, the local
  half never has to be.

Row labels are shared (`usage.estimate.5h` / `usage.estimate.week`), not per-provider — one
flyout must not call the same seven days "This week" under one agent and "Last 7 days" under
the next.

`stats.show_estimate` (default on, tick box in the settings dialog) switches the whole block
off. It reaches the providers as `UsageProvider.fetch(..., with_estimate=...)` rather than being
filtered out of the result afterwards, because the point is to skip the **work**: for Claude
that is a sweep of every transcript touched this week, which over a WSL-split UNC path is a
`stat` per session file on every poll. Providers with no estimate to build accept the keyword
and ignore it. This is a `stats.*` field, so it lives in the Qt settings dialog only — the
console wizard covers language, agents, engine, install path, autostart and hooks, and has never
touched `stats.*` (not even `poll_seconds`).

### A row carries the reset *instant*, never the wording

`UsageRow.reset_at` (epoch seconds) plus a `stats.format.RESET_*` style, and
`format.reset_row_text` words it in `Flyout.paintEvent` — **every repaint**. A provider
must never put a finished reset sentence in `right`. That is the other half of the
Monday-morning incident: `right` held the string `"Resets in 2 hr 59 min"`, so the cache
file counted a 5-hour window down to a moment three days past, and even a healthy row
was up to a full poll interval behind between polls. It also cost the one signal that
would have caught it — a reset instant already gone by is a comparison anyone can make,
a `"Resets 6 Sep"` string is not.

`right` is for text that genuinely isn't a reset time: `"$20.00 included"`,
`"Not used yet"`, `"0.23 / 10.00 used"`, token totals. A row read back from a
`usage_cache.json` written before `reset_at` existed has `reset_at == 0.0` and renders
`right` as before, which is what keeps an old cache file readable.

Four styles, because four APIs word their windows differently and each provider names
its own once: `RESET_RELATIVE` (Claude), `RESET_RELATIVE_WEEK` (Codex — a weekday name
for a monthly budget four weeks out reads as *this* week), `RESET_DATE` (Cursor's
billing cycle), `RESET_DAYS` (Copilot, whose payload carries only a date). JetBrains is
the deliberate exception: its refill date is composed into the translated
`usage.jetbrains.credits_and_date` template alongside a credit figure, so it stays
pre-rendered — it is a bare date on a monthly quota re-read from a local file each poll,
not a countdown that can drift.

### Classify every failure: transient or auth

`UsageResult.error_kind` decides how far `StatsService` may go to hide a failed fetch, and it
is not optional detail — getting it wrong is what put Friday evening's Claude figures on the
maintainer's screen on Monday morning, counting down a 5-hour window that had expired three
days earlier. Both halves have to hold:

- **`transient`** (the default: a network error, an HTTP 429, a state DB Cursor is holding a
  write lock on) — cached rows may stand in for as long as it lasts. Nobody is signed out, the
  next poll will probably work, and this is the case the cache exists for.
- **`auth`** (a 401, an agent with no session token) — no poll will refresh those numbers until
  the user signs in again, so cached rows are only served while they are younger than
  `AUTH_CACHE_GRACE_POLLS` (2) × `stats.poll_seconds`, and otherwise give way to `error`. Two
  intervals rather than one because the poll that failed is itself an interval on from the last
  good one; a one-interval window would only ever be met by an out-of-cadence fetch. A result
  with no `fetched_at` — a cache file written before that field existed — counts as unknown age
  and is never trusted here.

#### How long cached rows may stand in

The **rows decide**, not a per-provider constant, because the windows differ by three orders
of magnitude — Claude's 5-hour row against Cursor's monthly billing cycle (`RESET_DATE` off
`billingCycleEnd`). `_has_closed_window` disqualifies a result the moment any dated row's
`reset_at` has passed: a Claude result holds a 5-hour row and a weekly row together and is
drawn as one section, so a still-valid weekly figure must not license a 5-hour figure from a
window that ended. A result where `_has_open_window` holds — at least one row dating itself
into the future — stands in for **either** kind of failure until a window closes, at any age,
under a staleness notice (for an auth failure: "Signed out — usage from 6d ago. Sign in again
to refresh it."). That is Cursor left closed for a week: its token expires *because* nobody
runs it, which is also why the month's figures haven't moved, and a 48 h cap here left the
card saying only "Not signed in" with twelve days of the cycle to go.

`MAX_CACHE_GRACE_S` (48 h) is the ceiling for rows that **don't** date themselves, on a
transient failure; against an auth failure such rows get only the short grace. Before the
ceiling a transient failure served undated cached rows forever.

**`_has_open_window` is deliberately not the negation of `_has_closed_window`.** Rows carrying
no `reset_at` at all say nothing about their own shelf life, and the rows from the original
incident were exactly those — a frozen `"Resets in 2 hr 59 min"` string and no instant. Reading
"nothing has expired" as "still valid" would hand them a 48-hour licence against a dead login,
which is the bug this whole policy exists to prevent.

`UsageResult.notice` carries the muted line drawn above substituted rows once they are past the
short grace (`_staleness_notice`, worded by `format.cache_age_text`). It is not `error` — the
result has real rows and `ok` is True — and it is never persisted, since it is recomputed from
`fetched_at` on every substitution and a stored one would go on claiming an age that had
stopped being true. Silence inside the short grace is deliberate: a five-minute-old
substitution during a blip is the cache working, not something to act on.

So a **new provider, or a new failure path in an existing one, has to pick a side**: an
unclassified failure silently gets `transient`, which for a dead login is the wrong answer.
Only `claude` and `cursor` have an auth path today; `codex`, `jetbrains` and `copilot` read
local files and have none. Claude's covers HTTP 401 **and 403**, plus every way
`.credentials.json` can fail to yield a token — missing, unparseable, or present with no
`accessToken` — which is why `_read_access_token` raises its own `_NotSignedIn` rather than the
`OSError`/`ValueError` those failures produce naturally. Left as-is they were caught by the
generic transient handler and became a silent estimate, so a signed-out Claude showed token
totals in the same flyout where Cursor said "Sign in again to see it". Cursor's covers no
token, or a second 401 after `_post_with_retry` re-read it.

`fetched_at` is stamped once by `StatsService._fetch_one` (not by each provider — five chances
to forget) and is deliberately **carried through a cache substitution unchanged**: what matters
is the age of the numbers, not of the poll that failed to replace them.

Because an auth failure now reaches the screen, its wording is load-bearing: it must say the
login expired, that current usage cannot be shown, and how to renew it. So the flyout wraps an
errored section's reason over **as many lines as it needs** and sizes the section from that
same list (`_wrap_reason`), rather than eliding it into one.

**Do not cap that by line count.** It was tried, and a line cap is not font-independent: three
lines fitted the English sentence at the maintainer's font metrics and clipped it to "Run
`claude` to si…" on a Windows CI runner whose font fits ~25 characters per 344px where the
development machine fits ~50. What a too-low cap drops is always the tail, and the tail is the
remedy. `REASON_MAX_CHARS` (200) bounds growth at the only input that can run away instead —
the exception repr inside an `…error.unavailable` message — and every catalogue reason is well
under it. `tests/test_ui.py` pins this from both ends: every locale's auth message must render
complete at 7, 14 and 21 px-per-character (`_WideMetrics`, which is why `_wrap_reason` takes
its metrics as an argument), and must stay under `REASON_MAX_CHARS` in the catalogue.

- **Claude** — `GET https://api.anthropic.com/api/oauth/usage` with the OAuth token from
  `~/.claude/.credentials.json`, **plus** an estimate reconstructed from
  `~/.claude/projects/**/*.jsonl` on every poll (see the section above). The two are
  complementary, not alternatives: the endpoint reports percentages and no tokens, the
  transcripts report tokens and no percentages. Two rules for that estimate:
  - **Count each streamed message once.** Claude Code writes one JSONL line *per content
    block* of an assistant message and every line carries the message's `usage`; input and
    cache counts repeat, `output_tokens` grows and the last line is final. Lines are
    collapsed on `(message.id, requestId)` keeping the largest counts — measured on a real
    week, 3592 usage lines were 1737 messages, so the naive sum was ~2x too high.
    `<synthetic>` placeholder messages are skipped.
  - **Price from `PRICING`, which will go stale as models ship.** An unrecognised model is
    charged at `DEFAULT_PRICING` (the flagship rate) and logged once by `_rates_for`, never at
    zero: a model priced at nothing
    produces a plausible-but-quietly-low total that nobody notices, which is exactly how
    `claude-opus-5` contributed $0.00 for a whole release and how `claude-fable-5-1` was
    billed at half its rate for another. Cache reads default to 0.1x input;
    `CACHE_READ_PER_MTOK` holds the flat-rate exceptions (Fable 5.1). `tests/test_stats.py`
    and `tests/test_stats_claude_fallback.py` pin the current models' rates per model.
- **Codex** — entirely local: `token_count` records in `~/.codex/sessions/**/rollout-*.jsonl`.
  `info.total_token_usage` is always present; `rate_limits.primary/secondary` only on
  ChatGPT-plan sessions (`null` on API-key sessions). Official percentages go in `rows` when
  present; the token totals always go in `estimate`. An API-key account therefore has no `rows`
  at all and renders as the estimate block alone — `ok` is False and `error` is None, which is
  correct: nothing failed, there is simply nothing authoritative to report, and the flyout only
  draws a "no usage data" line when a section has neither rows, nor an estimate, nor a reason.
- **Cursor** — **unofficial and credential-sensitive.** No personal usage API exists and Cursor
  transcripts carry no token counts, so the provider reads `cursorAuth/accessToken` from the
  `ItemTable` of Cursor's `state.vscdb` and calls
  `POST https://api2.cursor.sh/aiserver.v1.DashboardService/GetCurrentPeriodUsage`. Rules:
  - The DB is large (~300 MB) and held open by Cursor → open it `file:…?mode=ro`, handle WAL/lock
    errors, and **never copy it**.
  - Read the token fresh on each poll; never log, cache or persist it; mask it in `doctor` output;
    pin requests to `api2.cursor.sh`.
  - On 401/403 re-read from disk (Cursor refreshes it while signed in).
  - **The token may be encrypted at rest** (`cursor.storage.authTokenEncryptionAtRest`):
    `cursor-safe-storage:v1:` + base64 of Electron `safeStorage` output
    (`cursorAuthTokenStorageCodec.js`). `stats/providers/_safe_storage.py` decrypts it on
    Windows — `v10` + nonce + AES-256-GCM, key from `<Cursor>/Local State`
    `os_crypt.encrypted_key` under DPAPI — through `ctypes` (crypt32 + CNG), since stdlib
    has no AES. Linux/macOS are Chromium's POSIX `os_crypt`: AES-128-CBC, IV of 16 spaces,
    key = PBKDF2-SHA1(password, `saltysalt`) — macOS `v10` with the Keychain item
    `Cursor Safe Storage` and 1003 iterations; Linux `v11` with the libsecret/KWallet
    password and 1 iteration, `v10` with `peanuts`. The AES is `stats/providers/_aes.py`
    (pure Python, decrypt-only, pinned by FIPS-197/SP 800-38A vectors and OpenSSL-made
    blobs). Cursor encrypts on Linux only with a libsecret or KWallet backend
    (`nH`/`tH` in its codec); otherwise the token stays plain text. Sending the ciphertext
    earns a 401 that read as "signed out" while Cursor was open; anything that can't be
    decrypted is a *transient* `usage.cursor.error.encrypted`, never `auth` — signing in
    again re-encrypts. Windows verified against a live install; the libsecret/KWallet
    lookup is measured (Linux Cursor 3.27.22 under WSLg: item "Chromium Safe Storage",
    `application = Cursor`, found by `secret-tool`), but that build keeps its token plain
    (`authTokenEncryptionAtRest = false`), so Linux *decryption* of a real token, KWallet
    and macOS are **not** verified.
  - Degrade to "not signed in" / "usage unavailable" — this can break on any Cursor release and
    must never block the tray or affect lighting.
- **JetBrains AI Assistant** — stats-only; no adapter in `agents/` at all, since the IDE plugin
  has no scriptable event API to hook. Reads `quotaInfo`/`nextRefill` JSON embedded in
  `<IDE data dir>/options/AIAssistantQuotaManager2.xml`, the same cache the IDE's own status-bar
  widget reads. Quota is account-wide, but each installed IDE only syncs its own copy on its own
  schedule, so every `<Product><Version>` directory under the JetBrains config root is scanned and
  the most recently modified file wins; `agents.jetbrains.quota_path` overrides this. The tariff
  quota's own percentage (the recurring monthly allowance), not the combined total, drives
  severity — the top-up balance is typically much larger and would make a combined percentage
  look artificially healthy. The raw-units-to-"credits" display scale (`CREDIT_SCALE` in the
  provider) is reverse-engineered from a live widget reading, not documented by JetBrains — see
  the provider's module docstring before changing it.
  **PhpStorm 2026.3 stopped refreshing `AIAssistantQuotaManager2.xml`** (frozen at install day:
  0.13 used and a refill on 15 Oct while the IDE showed 9.36 left and 14 Nov), so the live balance
  is read from `options/other.xml` (`AIHubNotificationManager.lastTariffQuotaAvailable` /
  `lastTopUpQuotaAvailable`, *available* amounts in the same raw units — both matched the widget
  exactly) and whichever file is newer wins. That file has no maximum or date, so those come from
  the newest quota file and a past `nextRefill` is **rolled forward by `tariff.duration`**
  (`_period`; Oct 15 + 30 d is the Nov 14 the IDE showed). Figures written before the current
  period began get `UsageResult.notice`, never passing as current; with no maximum known the row
  says "N left" with no bar. Never hard-code the 10.00.
  **Junie CLI spend is counted in the same figure, not on a line of its own** — the maintainer asked
  for exactly that (it is one account and one credit pool; a second line was built first and
  removed). `stats/junie_usage.py` sums sessions' `summary.json` `modelUsage[].cost` (main agent +
  subagents) whose `settings.json` `model.providerCode` is `jetbrains-ai` (`proxy:…`/BYOK are not
  this account) over every Junie home — the configured one (the distro's UNC path in a split) and
  the adapter default (the Windows profile). `cost` is in the card's credits (measured: PhpStorm
  0.64 used vs 0.53 recorded by Junie, the rest being usage with no local record). Only spend
  **after the source file's mtime** is added (`_with_spend`, taken off the monthly allowance, shown
  with a `~`): the IDE's balance already includes everything synced before it wrote the figure, so
  adding more would double-count. Approximate by construction — a session spanning that moment is
  counted whole, and `other.xml`'s mtime moves for any property, not only a quota refresh, so spend
  can also be undercounted. Never added to stale-period figures; `stats.show_estimate` off gives the
  IDE's pure number. Only sessions from a Junie new enough to write `summary.json` carry a cost. A
  bare `JetBrainsUsageProvider()` reads no Junie at all (tests must not touch the real
  `~/.junie`); `StatsService` wires `session_roots(cfg)`.
- **GitHub Copilot CLI** — a hook-driven agent too (`agents/copilot.py`, see
  [Agents and the hook layer](#agents-and-the-hook-layer)); this provider only covers usage.
  The live "X% used, resets in Nd" figure is read **on Windows only**: the Copilot CLI's OAuth
  token from Windows Credential Manager (target `<uuid>.github-copilot-app`, found with
  `CredEnumerateW`, read with one exact-name `CredReadW`), sent as `Authorization: token …` to
  GitHub's internal `copilot_internal/user` — confirmed against a real response; no
  `copilot_internal/v2/token` exchange is needed to read quota. The token is read fresh per
  poll and never logged, cached or persisted. Anything short of a full, parseable answer —
  another OS, not signed in, a changed payload — falls back, without an error, to
  `<home>/session-store.db`'s `assistant_usage_events` table (confirmed against a live
  database): input/output tokens per model over the last 7 days, informational totals only
  (`show_pct=False`), same shape as Codex's API-key fallback.

In a **WSL split** install the Claude/Codex JSONL files sit behind a UNC path, where every
`stat` and read is a round trip. Both transcript providers therefore go through
`stats/_scan.py`: `recent_files()` walks the tree once, prunes subtrees the caller rules out
(Codex's `YYYY/MM/DD` directories) and keeps only files modified in the last 7 days — a file
untouched for a week cannot hold a line from it — and `FileMemo` caches each file's parsed
records on `(mtime_ns, size)`, so an unchanged file costs one `stat` per poll. Measured
locally: a cold scan 0.65 s → 0.13 s, a warm poll 4 ms. Don't reintroduce a `glob("**")` in
a provider.

### Tokens on the wire, files on disk

- **A request that carries a credential is built with `core.net.token_request`**, which
  attaches it as an *unredirected* header. `urllib` re-sends ordinary headers to wherever a 3xx
  points, another host included; Claude's, Cursor's and Copilot's tokens all went through plain
  `headers=`. `tests/test_hardening.py` checks every provider's request, and bodies are read
  through `read_capped`.
- **Every file TintaView rewrites goes through `core.fsutil.atomic_write`** — a complete temp
  file created *with its final mode*, then a rename. `config.toml`, the usage cache and the
  trend file are 0600 and the config directory 0700 (a notify command is where the README's
  example puts a bot token); a hook merge and its backup keep the agent file's own mode
  (`~/.claude.json` is 0600) without a moment of being readable; `tv-hook` and `hook.env` are
  replaced whole, because an agent may run the script mid-install. Don't `write_text` then
  `chmod`.
- **A user command is never logged**, only its length (`core.usercmd.spawn`).
- **A credential a header cannot carry is refused before `http.client` sees it**
  (`token_request` raises a fixed-text `ValueError`). `http.client`'s own exception quotes the
  whole header value, and provider errors are shown in the panel, logged, and printed by
  `doctor`.
- **Agent-supplied text is never handed to Qt as markup.** A `QLabel` and a `QToolTip` both
  auto-detect rich text; `<img src=…>` in a `notify_user` message or a working directory made
  Qt load the file, and on Windows a UNC `src` is an outbound login. The bell's tooltip is
  `html.escape`d and its labels are `Qt.PlainText`. Anything painted with `QPainter.drawText`
  is plain already.
- **Nothing read from a file or an API is trusted to be well-formed**, because every one of
  these was a crash or a stall: `config.load()` treats a non-table section as absent
  (`_section`); `config.dumps()` quotes agent keys and escapes control characters so that what
  it writes always parses again; `TrendStore` and `UsageCache` skip a malformed entry;
  `format.reset_row_text` returns "" for an instant it cannot word (it runs in `paintEvent`);
  Claude's money exponents are accepted only as small whole numbers (`10 ** exponent` with
  whatever the response said took most of a minute); QTimer intervals are clamped
  (`tray._timer_ms`).
- **A lighting SDK is only ever spoken to on this machine.** Chroma's session URI
  (`chroma._is_local_http`) and GameSense's `coreProps.json` address must be loopback;
  whatever answers on the SDK port, or writes that file, otherwise names where every later
  write goes.
- **Windows system tools are started by full path** (`core.proc.system_tool`): `shutil.which`
  and `CreateProcess` search the working directory before System32, so `tintaview update` run
  from a folder holding a `powershell.exe` ran that one. The G HUB DLL's PATH fallback refuses
  the working directory for the same reason.
- **`restart` signals a pid only after checking it is TintaView**
  (`_is_tintaview_process`). The pid comes from whatever answers `/state` on the port; a
  program answering with the pid of the user's shell had it terminated by the next `setup`.
- **The updater downloads only from `update.RELEASE_DOWNLOAD_PREFIX`** (this repository's
  release downloads): asset URLs come out of a JSON reply, so they are checked, not trusted,
  and a download is capped at `MAX_ASSET_BYTES`. The script is saved one directory *below*
  the private `mkdtemp()` folder, and `install.sh` accepts a checkout only when it sits in a
  `packaging/` folder beside `tintaview/__init__.py`: it used to accept "a `pyproject.toml`
  one level up", which for the updater's copy was the machine's shared temp folder — any
  local user could leave one there and have their package installed instead of the release.

## Interface language (i18n)

`tintaview/i18n/` — one JSON catalogue per language plus a `t(key, **kwargs)` lookup. English
(`ui.language = "en"`) is the default and `en.json` is the source of truth for the key set.
Languages: en, es, it, de, pl, ru, be, uk (`i18n.LANGUAGES`, endonyms included).

The decisions behind it, in the order they get questioned:

- **Not `QTranslator`/`.qm`.** Two of the three things that produce translated text can't
  import PySide6: the usage providers (`stats/providers/*`, which build row labels on a worker
  thread and run in a `--headless` install) and `core.config`. A Qt-only mechanism would need a
  second mechanism beside it, plus compiled `.qm` files committed as generated assets and a
  build step. JSON + `dict` lookups needs neither.
- **Scope is the tray, its settings dialog and the usage panel, and stops there.** The console wizard, `doctor` and
  the CLI stay English: they are read once from a terminal, half their output is a diff of the
  user's own config files, and a partly-translated diff-and-confirm flow is worse than an
  English one. The wizard does still *set* `ui.language` (its first step) — that is the only
  route a first-time install has to it.
- **Nothing an agent's API returns is ever translated** — plan and model names, release notes,
  HTTP error text. Interpolate them into a translated sentence, don't rewrite them.
- **`t()` never raises.** Missing key → English → the key itself; a translation whose
  placeholders don't match the call is skipped in favour of English. It is called from
  `paintEvent` and from stats threads, where an exception is a crash or a blank panel.
- **Named placeholders only** (`{count}`, never `{}`), so a translator can reorder them, and
  a caller may pass *more* than a given language uses: `usage.reset.at_time` gets `hour12`,
  `hour24` and `ampm`, and each catalogue picks the clock its readers expect.
- **Plurals are a table of CLDR forms**, selected by `count=`. Russian, Ukrainian, Belarusian
  and Polish need three (`one/few/many`) — "5 сессий" is not "5 сессия".
- Shared row wording (weekday and month abbreviations, "Resets in …") lives in
  `stats/format.py`, not in each provider. `strftime("%a")`/`%b`/`%p` are the C locale, not
  the user's choice, so they are never used for user-visible text.

Three layout rules exist **only** because a translated string is 30-40% longer than its
English original, and each of them was a visible defect first:

- **Settings dialog** (`ui/settings_dialog.py`): checkboxes and explanatory hints go in
  *spanning* form rows, never in the field column beside a label — a `QCheckBox` clips its
  own text instead of wrapping (German lost a word off the end), and the field column is
  only as wide as the longest label leaves it. Hints are built by `_hint()`, which sets an
  explicit `minimumHeight` from `heightForWidth`: a word-wrapped `QLabel` reports a
  one-line `sizeHint`, so its second line lands on top of the widget below it. `_MIN_WIDTH`
  is sized for the longest language, not for English.
- **Usage flyout** (`ui/flyout.py`): a row's label is drawn into the width the right-hand
  text leaves, elided, with the right half a point smaller. Drawing both into the same
  full-width rect (left- and right-aligned) works only while they are short enough not to
  meet; translated labels and reset times overprinted each other.
- **`stats.format.reset_at_time`** passes the hour twice (12- and 24-hour) and lets each
  catalogue pick. Non-English catalogues use the short noun form ("Сброс через …", "Reset
  in …") rather than a full sentence, because that column is what squeezes the label.

`tests/test_i18n.py` is what keeps this honest: key parity and placeholder parity against
`en.json`, every plural form its language's rule can select, every literal `t("…")` in the
package resolving to a real key, no unused keys, and `pyproject.toml` still declaring
`"tintaview.i18n" = ["locales/*.json"]` as package data (without which the wheel ships no
catalogues and every language silently falls back to English).

Adding a language: a row in `i18n.LANGUAGES`, a `locales/<code>.json` copied from `en.json`
and translated, and a plural rule in `_PLURAL_RULES` if it isn't one/other. Adding a *string*:
a key in `en.json` **and every other catalogue** — the parity tests fail otherwise, which is
the point.

## Packaging: no compiled bundle, ever

One artifact for every platform — a pure-Python wheel installed into a private venv under the
install prefix. Windows runs two *independent* defences against unsigned software, and they need
different answers:

1. **Mark-of-the-Web.** Browsers tag downloads with a `Zone.Identifier` stream; that tag is what
   makes Edge/Chrome block an unsigned installer on reputation and SmartScreen show "Windows
   protected your PC". Nothing PowerShell downloads goes through the Attachment Execution Service,
   so no tag is written and neither check fires. The trap: telling users to download a `.zip` and
   extract it by hand does **not** help — Explorer's extractor propagates the zone into every file.
2. **Smart App Control.** On by default on clean Windows 11 installs, and MOTW is irrelevant to it:
   it refuses to run any executable that is neither signed nor cloud-reputable, however it arrived.
   A PyInstaller bundle loses permanently — every build is byte-unique, so it has no reputation,
   and every release rebuilds it, so it can never accumulate any. **Measured on an enforcing
   machine:** a PyInstaller `TintaView.exe` was blocked (CodeIntegrity event 3118), while
   `python.exe`/`pythonw.exe` (PSF-signed, signature preserved through venv creation), the pip
   console shim and all of PySide6's DLLs ran without complaint — as did the tray itself, serving
   `/state`.

Installing a wheel into a venv satisfies both with no certificate: the only executables involved
are the signed interpreter and widely-mirrored PyPI wheels. This is also why the app is launched as
`python -m tintaview` rather than through a `console_scripts` shim (a small unsigned `.exe` of its
own). On Windows the login/tray entry is **`pythonw.exe -m tintaview`**. G HUB's legacy LED SDK
was measured to return success from `SetLighting` under `pythonw` while leaving the mouse on G HUB's
own profile; the tray therefore keeps `pythonw` and, only for the `ghub` engine, spawns a
`python.exe -m tintaview.engines.ghub_worker` sidecar that owns the DLL. **Do not reintroduce a
frozen bundle or an `.exe` installer without a code-signing certificate to go with it** —
`tests/test_packaging.py` guards this.

Two traps both installers encode (the first is Windows-only):

- **`install.sh --uninstall` removes only what it created**: the venv (and only when its
  `pyvenv.cfg` is there), the icon, and the prefix directory if that left it empty — never
  `rm -rf "$PREFIX"`, which for `--prefix "$HOME"` was the home directory.
- On Windows `config_dir()` **is** the install prefix (`%LOCALAPPDATA%\TintaView`) — `config.toml`,
  `hook.env`, `bin\tv-hook.cmd` and `logs\` are siblings of the venv. So the prefix is never
  deleted recursively; only `<prefix>\venv`, which the installer owns outright, ever is.
- `pip install --upgrade` compares version numbers and does nothing when they match, so the wheel
  is additionally force-reinstalled with `--no-deps` — in `install.ps1` *and* `install.sh`. Without
  that, re-running the installer can't repair a damaged install, and a re-tagged release silently
  keeps the old code while reporting success.
- An existing venv is reused only if `-m pip --version` works there, otherwise it is rebuilt. Debian/Ubuntu ship
  `ensurepip` in a separate `python3.X-venv` package, so `install.sh` checks `import venv, ensurepip`
  (`-m venv --help` passes without it). The old check left a pip-less venv behind, and every
  later run reused it. `actions/setup-python` always has `ensurepip`, so the `smoke-install-*`
  jobs could never see this: `smoke-install-distro-python` runs on Ubuntu's own `python3`.
- **A reinstall restarts the tray, in the desktop session.** `install.sh` stops the running
  instance *before the wizard*, at the same point `install.ps1` calls `Stop-RunningApp`, and
  starts the new one at the end; left alone, the old code stayed on screen and every fix
  looked like it did nothing, and stopped after the wizard it was started twice. Installs
  often run over SSH or a tty (a VM console that can't paste), where a tray `Popen`ed from
  the shell dies at once, so the start — and the wizard's `restart._launch` — go through the
  service autostart registered: `systemctl --user restart tintaview.service` on Linux (when
  `graphical-session.target` is active), `launchctl kickstart -k gui/<uid>/com.tintaview.app`
  on macOS. Windows' autostart is a Run key, not a service, so there is nothing to start
  from outside the session; it keeps the plain launch.
- **An update started from the tray restarts the service in one queued step.** There the
  tray is the systemd unit's own process and `install.sh` is its child — in the same control
  group. Quitting the tray first and then running `systemctl restart` made each wait for the
  other: systemd would not call the unit stopped while the script lived, and the script was
  waiting for the restart. It ended at the 90-second stop timeout, with no tray icon and
  nothing on screen (reproduced with a stand-in unit; the fix restarted it in 50 ms). So when
  no wizard will run and the running tray's pid is the unit's `MainPID`, the early stop is
  skipped — the icon stays up during the install — and the script ends with
  `systemctl --user --no-block restart`. `--no-block` is load-bearing, and so is ignoring that
  command's exit status: systemd ends the script as part of the restart. Every other case
  (a terminal install, a tray started from the menu) keeps stop → wizard → start.
  The updater also starts the installer in its own session (`start_new_session=True`).
- **The first start of a different version says so** ("TintaView was updated to version …",
  `TrayApp._announce_new_version`, from a one-line `last-version` file beside the config). The
  process that showed "Installing the update…" is gone by the time the update is done, so
  without this nothing ever told the user it had finished. No file means a first install:
  silent.
- **The Linux menu icon is a named theme icon** (`~/.local/share/icons/hicolor/256x256/apps/
  tintaview.png`, `Icon=tintaview`). With a file path in `Icon=`, GNOME Shell kept showing its
  cached picture after the path changed — measured on the maintainer's Ubuntu VM.

**Dependencies are installed from the release's lock, and the lock is committed.**
`packaging/requirements-lock.txt` ([ui] + [openrgb]) and
`packaging/requirements-headless-lock.txt` ([openrgb]) are written by
`scripts/build_lock.py` with `pip-compile --generate-hashes`: every dependency pinned, with the
SHA-256 of every file published for that version, so one file made
on Linux installs on all three systems. Both are in `SHA256SUMS.txt`. Each installer downloads
its lock, verifies it like the wheel, and runs `pip install --require-hashes --only-binary :all:
-r <lock>` in place of the unpinned `--upgrade "<wheel>[extras]"`; the wheel itself then goes in
with the existing `--force-reinstall --no-deps`. What this buys is that a dependency release
published *after* a TintaView release — how a compromised package usually arrives — is never
fetched. Three outcomes, and the difference between the last two is deliberate:

- **No lock** (a release from before it, `-WheelPath` with none beside the wheel): install
  unpinned, exactly as before.
- **A checksum mismatch** — pip's log (`--log`, read instead of captured output; redirecting a
  native command's stderr throws under PowerShell's `Stop`) contains `DO NOT MATCH THE HASHES`:
  the install stops. Never retried unpinned.
- **pip says the lock does not fit this machine** — its log contains `require a different
  python version` (a Python newer than the pinned versions support), or `Hashes are required
  in --require-hashes mode` / `all requirements must have their versions pinned` (this system
  needs a package the lock does not list — pip words it either way, depending on whether the
  parent pins it): a warning, then the unpinned install. Only those messages.
- **Anything else** — no connection, an index that does not answer, a pinned file that is
  gone — stops the install with "check your connection and run this again". It used to take
  the unpinned path too, which let whoever could make a download fail choose what was
  installed.

Three more rules around the lock, each of which was a way past it:

- **Whether a release has a lock is read from `SHA256SUMS.txt`.** Listed there, a failed
  download of the lock is fatal; it used to mean "no lock", silently.
- **pip is never upgraded from the index.** Both installers used to run
  `pip install --upgrade pip` first, unpinned, on every install and update — so the newest
  "pip" of the day ran before the lock was consulted.
- **A `venv` folder is only emptied or deleted when it is one** (`pyvenv.cfg` present, or the
  folder empty), in both installers, on install and on uninstall.

**`build.yml` copies the committed locks; it never regenerates them.** It did, for one release:
each release then pinned whatever PySide6 was newest that day, and since the locked install
puts in exactly the pinned versions, an update that should replace one 0.7 MB wheel
re-downloaded about 260 MB of Qt (measured on the 1.1.0 update: every PySide6 package
reinstalled). The old unpinned `--upgrade` left an installed PySide6 alone, and with committed
pins the locked install does too. A pin moves only when someone runs
`python scripts/build_lock.py upgrade` and commits the diff — expect that release's update to
be the large one, and say so in its notes. `build` adds what `pyproject.toml` newly needs and
keeps every existing pin; the `lint` job runs `check`, which fails when the committed locks no
longer fit `pyproject.toml`. A checkout install reads the same files from `packaging/`.

The `smoke-install*` jobs run `build_lock.py verify` against the installed
venv on ubuntu, macOS and Windows. It checks pip's `REQUESTED` marker, not only versions: on the
day a lock is made the unpinned fallback installs the same versions, and only a package named
in the lock file itself carries that marker.

The README's install commands fetch `releases/latest/download/install.{sh,ps1}`, not the `main`
branch: the script piped into a shell is the one published and checksummed with the wheel it
installs, so an installer fix reaches new users with the next release, not the next push.

Both installers download the release **wheel** and verify its SHA-256 against the release's
`SHA256SUMS.txt` before installing, failing closed on a missing or mismatched digest, and are
idempotent — they *are* the update mechanism. `install.sh` no longer falls back to the GitHub
auto-generated tarball (not in the sums file, not reproducible) or to `pip install tintaview`
from PyPI (a name this project does not publish, so anyone could squat it); if the release can't
be resolved it dies with the releases URL. `TINTAVIEW_SOURCE_URL` remains a developer override
that installs an arbitrary source URL with a loud "unverified" warning.

### WSL split install

Daemon and tray on **Windows**, hooks **inside the distro**, and the user never opens a WSL
terminal. The Windows-side wizard enumerates distros via `wsl.exe -l -q`, installs `tv-hook` +
`hook.env` inside the chosen one, patches the in-WSL agent configs over
`wsl.exe -d <distro> -- …`, and writes UNC paths (`\\wsl.localhost\<distro>\home\<user>\.claude`)
into the Windows-side config. It relies on the **`curl.exe` trick**: called from WSL, `curl.exe`
runs in the *Windows* network namespace, so `127.0.0.1:8777` reaches the daemon with no firewall
rule and no mirrored-networking requirement.

**There are always two implementations of every path: native and WSL-split.** Any feature that
reads or checks an install — where the hook script is, which `tv-hook` an installed hook entry
should point at, where an agent's config file lives — has a native answer (`config.hook_bin_path()`,
`adapter.hooks_config_path()`) *and* a split answer (`wsl.remote_hook_bin(split_home)`, the agent's
config behind `\\wsl.localhost\<distro>\...`). Ship only the native one and the feature is wrong on
the maintainer's own machine. The shared resolution is `install.wsl.hook_check()` /
`check_adapter()` / `hook_status()` / `missing_hooks()`; use it, and add a split-mode test next to
the native one for anything new.

**Anything that *inspects* an install has to cross the same boundary the installer does.** On the
Windows half, `Path.home()` is `C:\Users\you` and `config_dir()` is `%LOCALAPPDATA%\TintaView` —
neither has anything to do with where the hooks actually are. Two rules, both learned from
`doctor` reporting five failures on a working machine:

- **Resolve an agent's config against `agents.<key>.home`, never `adapter.default_home()`.** The
  wizard writes the distro's UNC path there for exactly this reason. `install.wsl.RemotePathAdapter`
  wraps an adapter so `hooks_config_path()` answers with it; `install.wsl.configured_adapter` is the
  general form (it also covers a plain hand-edited `home =`).
- **The hook script lives in the distro, at `wsl.remote_hook_bin($HOME)`** — the Windows-side
  `bin\tv-hook.cmd` is *correctly* absent in a split install, and the installed hook entries point
  at the distro's POSIX path, so a staleness comparison against the Windows path marks every agent
  stale. Those relative paths are named once in `install.wsl` (`REMOTE_HOOK_BIN_REL` /
  `REMOTE_HOOK_ENV_REL`); don't spell them out a second time anywhere else.

**Cursor and Junie CLI have a third case: they also live on the Windows half.** Cursor's IDE runs on Windows, the project is in the distro. Measured
(Cursor's own `cursor.hooks` log): it loads `<Windows home>\.cursor\hooks.json` and reports "No
user hooks configuration found" when only the distro's file exists — a split install that wrote
just the distro's hooks never fired once; Junie CLI is installed natively on Windows and in the
distro, each reading its own `~/.junie/config.json`. So `wsl.WINDOWS_SIDE_AGENTS` are installed
and checked on **both** sides — the Windows one only when `wsl.windows_side_applies` (the agent is
installed on Windows, so nobody gets a Windows config file for an agent they only run in WSL): `wsl.hook_sides()` returns the distro file and the Windows-profile
file (`Path.home()` on the Windows half — no username or drive is ever written down) with
`tv-hook.cmd`, `hook_status` reports the most actionable of the sides, the wizard shows a second
diff, `doctor` reports each side and the Windows script, and the startup refresh keeps that
script current. The distro file stays for a CLI run inside the distro. Add an agent to that set
only if it measurably reads the Windows profile.

`mode` is `wsl-split` on **both** sides — gate on `env.is_windows_side` too, since inside the
distro these are all ordinary local files. A distro that can't be reached (stopped, `wsl.exe`
missing) is a normal condition: degrade to the local checks, never report a failure for it.

`agents.enabled` legitimately contains **stats-only** keys (`jetbrains` — see
`agents_base.STATS_ONLY_NAMES`). They have no adapter by design, so anything iterating
`enabled_agents` and calling `agents_base.get()` must treat a `None` adapter for one of those keys
as expected, not as a bad config value.

### Updating

Config and every agent's hook configuration are **never touched by an update** — hooks point at the
stable `tv-hook` path, not at anything version-specific. So `tintaview update` only ever downloads
the release's own install script, **verifies its SHA-256** against the release's checksums asset,
and re-runs it: `install.ps1 -Silent` on Windows (detached, since it stops the interpreter running
out of the venv it is about to replace), `sh install.sh --prefix …` on Linux/macOS. `-Prefix` /
`--prefix` is derived from `sys.prefix` so a non-default install upgrades itself instead of
spawning a second copy.

`/releases/latest` is the only endpoint read, and it already excludes drafts and pre-releases.
There was briefly an `update.channel = "beta"` that read the release *list* to pick up
pre-releases, with a settings checkbox for it; **it was removed** — nothing in this repo has ever
been tagged `-rc`/`-beta`, so it offered a channel with no releases on it, and it was never asked
for (see "Never add a feature that wasn't asked for"). Don't reintroduce it without being asked.

`compare_versions` still **orders** pre-release suffixes (`1.2.0-rc1 < 1.2.0-rc2 < 1.2.0`) rather
than stripping them as it once did. That is about the *installed* side, not the offered one:
treating the suffix as noise pins anyone running an rc build to it forever, because the final
release then compares equal to their rc and never counts as newer.

### CI and release

`build.yml` runs on tag `v*`: the offscreen test suite first (a red suite cannot publish), then
`python -m build` on ubuntu-latest (the wheel is pure Python, so no Windows runner and no matrix), a
smoke test that the wheel installs and `python -m tintaview` works, then it attaches the wheel, the sdist, `install.ps1`, `install.sh` and `SHA256SUMS.txt` to the
GitHub Release. Building on Linux also keeps `install.sh` from being CRLF-mangled on the way into
the release — see `.gitattributes`. Third-party actions are pinned to a commit SHA (with the tag in
a comment) and `.github/dependabot.yml` proposes the bumps; `ci.yml` runs with `contents: read`.
`build.yml` is four jobs, split by what each may touch. `test` runs the suite and the
dependency audit, with all the unpinned tooling that needs, and produces nothing. `build`
builds the wheel in a clean checkout with only the tools in `packaging/build-requirements.txt`
(pinned, hashed, `python -m build --no-isolation`) and writes the checksums. `verify`
installs the built wheel from a downloaded copy. `publish` is the only job with
`contents: write`: it records a build-provenance attestation
(`gh attestation verify <file> --repo GomelHawk/TintaView`) and attaches the files to the
Release. Tests and build used to share one job, so one compromised release of any test
dependency could have changed the wheel or an install script before it was hashed — and the
attestation would have vouched for it. Never install anything else in `build`.
The attestation is the only check that does not come from the Release itself —
`SHA256SUMS.txt` sits beside the files it covers.

**Every release starts with the dependencies: fresh, and free of known vulnerabilities.** The
locks in `packaging/` are committed so that an update does not re-download Qt, which means
nothing refreshes them unless someone does. Pinned must never come to mean stale — an old Qt is
an unpatched Qt — so before a version is prepared:

```sh
python scripts/build_lock.py outdated      # every pin against PyPI's newest release
pip-audit --require-hashes --disable-pip -r packaging/requirements-lock.txt
pip-audit --require-hashes --disable-pip -r packaging/requirements-headless-lock.txt
```

- **A known vulnerability is never shipped.** `ci.yml` and `build.yml` both run the audit and
  fail on one. Bump the pin (`python scripts/build_lock.py upgrade`), run the tests, commit
  the locks — and cut a release for that alone if the fix is not already on its way out.
- **Anything behind its newest release is bumped by default**, the same way. Leaving a pin
  where it is needs a reason (a regression in the new version, a release in the middle of
  something else), and the reason goes to the maintainer with the release notes — it is not a
  silent choice. This rule is written down because it was broken: the locks were committed to
  stop a 260 MB download on every update, and nothing was put in place to keep them current
  until the maintainer asked where the security had gone.
- **A release that moves the Qt pin says so in its notes**: that update downloads Qt again
  (over 100 MB) and takes minutes, not seconds.
- `deps.yml` runs both checks every Monday and fails when either has something to say, so
  a fix published between releases is not waiting for the next one to be noticed.

**Asked for a release, or for release notes?** Write a detailed description of it, derived from
**every commit on `main` after the most recent tag** — not from memory, not from what this session
happens to have worked on, and not from the working tree (uncommitted work is not in the release):

```sh
git fetch --tags                                # local tags go stale; see below
LAST=$(git tag | sort -V | tail -1)             # highest version, e.g. v0.4.12
git log --no-merges --pretty='%h %s' "$LAST..main"
git diff --shortstat "$LAST..main"              # scale, so a thin write-up is visibly wrong
git show --stat <sha>                           # for any commit whose subject doesn't say enough
```

**Find the last tag by version, and fetch first.** Neither shortcut works here.
`git describe --tags --abbrev=0` reported `v0.4.6` while the real latest was `v0.4.12`, because
this checkout's tags were six releases stale — six commits were written up as unreleased when
they had all shipped. `--sort=creatordate` is no better: these are lightweight tags, so it sorts
by *commit* date, which is not release order. `sort -V` over a fetched tag list is what to trust,
and if the maintainer names a different tag, theirs wins — ask before writing anything.

State the range you used (`v0.4.12..main`, N commits) at the top, so the maintainer can check the
notes against the same list you read.

**Read the commits, not just their subjects.** In the v0.4.6..HEAD range alone, `37d36ad` is
"Removed not used functionality" and `49c8e64` is "Messages align fix" — neither says what
changed, and one 1464-line commit (`c26b34b`) once hid three unrequested features behind a subject
that mentioned none of them. A subject is a lead, not a source.

**Write it for the person installing it, and keep it short.** A user reads a list of changes to
decide whether to update and what they can now do — not a changelog of the work. Aim for a
handful of lines per release; if it runs past a screen, it is the wrong document. What earns a
line:

- **What they can now do, or what now behaves differently**, in their words. "Up to four world
  clocks in the usage panel, off by default" — not "adds `ClocksConfig` and a Clocks tab".
- **Anything they have to touch**: a setting to switch on, a config key renamed or removed, a
  re-run of `tintaview setup`, a hook reinstall. A renamed key is the one change that silently
  drops someone's setting, so it is always worth its line.
- **A suggested version number**, one clause of reasoning. The tag is the maintainer's.

What does *not* go in: refactors, test work, CI failures, internal reasoning, per-commit
attribution, anything a user cannot see or act on. Read those commits — that is how you know a
subject understates a user-visible change — then leave them out. Findings the maintainer needs
before tagging (a red suite, an unverified platform, an upgrade risk) belong in a **separate note
to them, outside the notes themselves**, alongside the usual verified/not-verified line.

**Put the notes in `CHANGELOG.md` too, every time a new version is prepared** — asked for a
release, release notes, or a version bump. The file is newest-first, and the release's notes go
in as a section at the top headed with **the version itself**:
`## <version> — <YYYY-MM-DD>` (e.g. `## 0.7.0 — 2026-09-28`, today's date). There is **no
`## Unreleased` section, ever** — the maintainer commits the file and creates the matching tag
by hand, so what they commit has to already say which version it is. Take the version from the
suggested number above; if the maintainer names a different one, theirs wins, and the heading
must match the tag they will create (`v0.7.0` ↔ `## 0.7.0`). The section is the same text
as the GitHub Release body, word for word — one document, two places — so the format and
content rules above apply to it unchanged. If the range turns out to include commits already
described in an existing section (stale tags; see above), fix the section, don't add a
duplicate. This rule is about releases only: an ordinary change does **not** add a changelog
line as it is made, the notes are still derived from the commits when a version is cut.

Then stop. **Do not tag, do not push, do not create or edit the GitHub Release** — the tag *is*
the version (setuptools-scm reads it, `build.yml` fires on it), so tagging ships a release, and
that is the maintainer's call for exactly the reasons under "Never commit". If a commit's effect
can't be worked out from the diff, say so in the notes rather than guessing at it.

## Testing conventions

- **Unit:** state priority across agents; engine factory per config/platform; **hook merge is
  idempotent and lossless** (golden-file tests against a realistic pre-existing `settings.json`);
  stats parsers against the captured fixtures in `tests/fixtures/`; stall-detector timing.
- **Integration:** fake Chroma REST and fake OpenRGB SDK servers, plus a fake DLL object
 injected into `GHubEngine`'s constructor, asserting snapshot/restore round-trips.
- Tests must pass on Windows too — watch for path separators, file permissions (`chmod` is a no-op
  there) and locked files.
- **Language is process-global.** Most of the suite asserts English text, so any test that calls
  `i18n.set_language` must put it back (`tests/test_i18n.py` does it in an autouse fixture; the
  tray/wizard tests use `try/finally`). A leaked language fails a test in another module
  entirely.
- The full-wizard tests in `tests/test_wizard.py` feed `input()` a *positional* list of answers,
  so adding or removing a wizard step means updating every one of those lists.
- **Manual matrix before a release:** Windows+WSL (Chroma), Windows+WSL (G HUB), Windows+WSL
 (OpenRGB), native Ubuntu (OpenRGB), macOS (status-only) × each agent — walk
 `session-start → working → confirm → idle → session-end` and confirm the lights return to
 normal (for G HUB specifically, that G HUB itself takes its own profile back on `close()`).

## Known fragile surfaces

| Surface | Expectation |
| --- | --- |
| Codex hook feature flag and Windows availability | Will keep drifting; detect the version, fall back to `notify` (idle-only), state the limitation in the wizard |
| Cursor usage RPC | Unofficial; will break without warning. Degrade, never block |
| JetBrains `CREDIT_SCALE` | Reverse-engineered from one live widget reading, not documented. Only affects display formatting, never severity |
| Copilot CLI live quota | Windows only, and unofficial: the OAuth token from Credential Manager, sent to GitHub's internal `copilot_internal/user`. Any failure falls back to local token totals, silently. macOS/Linux token storage was never captured, so those get the totals only |
| Cursor confirm heuristic | Tune `stall_seconds` against real sessions; ship conservative; allow disabling |
| G HUB legacy LED SDK + start order | Undocumented/unofficial by Logitech's own admission; `RestoreLighting` does not hand mice back — `close()` must `LogiLedShutdown` and the next `open()` re-inits. If G HUB restarts under us the session is orphaned — surface a status_note and restart TintaView. **`pythonw.exe` silent no-op:** SetLighting returns true but does not paint — tray stays on `pythonw`, paint goes through a `python.exe` sidecar only for this engine |
| OpenRGB SDK version drift | Pin to v5 behaviour, feature-detect, fail soft |
| Unsigned build (accepted) | Ship via the install scripts so no MOTW tag ever reaches anything. If a Defender *heuristic* ever bites, submit to Microsoft's false-positive portal and consider free OSS signing (SignPath) or Azure Trusted Signing |
| Qt size (over 100 MB) | Accepted for the usage-card quality; revisit `pystray` only if it becomes a real problem. The `[ui]` extra is `PySide6-Essentials` + `PySide6-Addons` (QtMultimedia, for custom sounds), never the `PySide6` meta-package: that adds WebEngine (132 MB on Windows) and Pdf, which nothing imports — a test scans the package's Qt imports. Both installers say, in plain words, that the step takes several minutes and the window must stay open (no package names or sizes — the reader is not a developer), and leave pip's progress visible for it |
| `doctor` from a GUI | `run_doctor` is reachable from the tray (Run diagnostics), not just a terminal. Every step that prompts must go through the `interactive` flag: a windowed process has **no** `sys.stdin` at all (it is `None` under `pythonw`, so `sys.stdin.isatty()` raises, not returns False), and a tray started *from* a terminal has one the user cannot see, so it hangs instead. `run_doctor(interactive=None)` auto-detects via `_can_prompt()`; a GUI caller passes an explicit `False`. New interactive checks must be gated the same way |
| macOS lighting | There isn't any realistically — positioned as status + stats only, stated up front |
| Tray left click (GNOME, macOS) | **Left click opens the usage panel on every OS — never a menu item instead.** **macOS:** with a menu attached, a status item opens it on *every* click and Qt reports the click only as the menu opens (`qcocoasystemtrayicon.mm`, `updateMenu`), so `TrayApp._attach_menu` attaches none there and `_on_activated` pops the menu on `Context` itself (from Qt's source; not run on a Mac). **GNOME:** GNOME's AppIndicator extension opens a *D-Bus* (StatusNotifierItem) icon's menu on left click and passes the app only a double click (`indicatorStatusIcon.js` `vfunc_button_press_event`, identical v58–v66), while its *X11* tray icons get the raw click. Qt picks D-Bus whenever the watcher is on the bus, with no switch (`QGenericUnixTheme::shouldUseDBusTray`). So `ui/tray.py` `_use_legacy_tray` starts Qt on `xcb` with a session bus it cannot reach, **only** on GNOME with `legacy-tray-enabled`, and only after a child-process probe proves Qt's xcb plugin loads and an X11 tray host exists (Qt *aborts* on a missing `libxcb-*`); both variables are restored once the icon exists. Anything in doubt falls back to the D-Bus icon. Measured here: Qt on xcb registers via D-Bus when the watcher is present, and the probe answers right with/without a host and without the libraries. **Verified on Ubuntu (GNOME, VM):** without the libraries the log says "X11 tray icon unavailable, using the D-Bus one"; after `install.sh` installed them, "using an X11 tray icon", and a left click opened the usage panel. A user who declines the libraries (the installer asks, with apt, dnf or pacman package names) keeps the D-Bus icon: a double click, or launching TintaView again from the app menu (`/show`), still opens the panel. **Where the panel opens:** at the icon's own rectangle (`QSystemTrayIcon.geometry()`, `TrayApp._flyout_anchor`), never the cursor first — on XWayland the cursor is wherever the pointer last crossed an X11 window, and the panel opened somewhere new each time; only an icon with no known rectangle (D-Bus) uses the cursor. On GNOME the visible icon is a shell actor, and AT-SPI reports that rectangle at every scale (`_shell_tray_geometry`); Qt's XWayland rectangle is not used there. Measured at 200% with `xwayland-native-scaling`: AT-SPI 1246,0 vs Qt 627,4, because GNOME placed the XEmbed window at logical coordinates as physical pixels and Qt divided by the scale again. If AT-SPI cannot be asked, a too-small xcb rectangle is multiplied back by the scale. The attached context menu is placed by Qt from that same Qt rectangle (measured: right-click menu at physical +1264+64, the screen centre), so on GNOME's X11 tray `_attach_menu` attaches none and `_on_activated` pops the menu at the visual icon, the same split as macOS |
| Non-English catalogues | Written in-house, not by native speakers, and not reviewed by one. `en.json` is the source of truth and the parity tests keep the *structure* right; wording is fixed per report, not by re-translating everything. Expect a placeholder mistake to surface as English (by design, see `t()`) rather than as a crash |
