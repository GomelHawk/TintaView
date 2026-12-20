# Troubleshooting

The default first move for almost everything below is:

```sh
tintaview doctor -v
```

(On Windows, `tintaview` isn't on PATH: use
`& "$env:LOCALAPPDATA\TintaView\venv\Scripts\tintaview.exe" doctor -v` in PowerShell, or
**Run diagnostics** in the tray menu, which runs every check that doesn't ask you a question.)

It checks environment, config, the daemon, the lighting engine, the hook script, each
agent's installed hooks and each agent's usage stats, in that order — an early failure
(e.g. a broken config) is usually the real cause of everything printed after it. `-v`
additionally offers to wait up to 30 seconds for a real hook event from a live agent
session. Every `WARN`/`FAIL` line names the exact next command or file to fix, not just
"something is wrong" — if you ever see one that doesn't, that's a bug in `doctor` itself.

Reporting a problem? `tintaview doctor --json > tintaview-doctor.json` writes the same
checks as a single JSON document and never prompts, so it can be attached to an issue
whole rather than pasted as a wall of text.

## Lights never change

1. `tintaview doctor` — check the `ENGINE` line. If it says `auto mode found no usable
   lighting engine — running status-only`, TintaView is up and tracking state, but
   nothing is configured to actually drive hardware.
   - **Chroma**: Razer Synapse must be *running* — its Chroma Connect SDK is what's
     probed. If Synapse is closed, SDK calls silently succeed but nothing lights up.
     Also confirm the device is set to app/Chroma-controlled lighting in Chroma Studio;
     a fixed onboard effect overrides the SDK.
   - **G HUB**: see [G HUB lights don't change](#g-hub-lights-dont-change) below.
   - **OpenRGB**: open OpenRGB, enable **Settings → SDK Server → Server**, and leave
     OpenRGB running. `doctor` reports the exact host:port it tried
     (`engine.openrgb.host`/`.port`, default `127.0.0.1:6742`).
2. If `doctor` says the engine is available but lights still don't move, check the
   `DAEMON` line for `effective=` — if it's stuck on `none`, no hook event has reached
   the daemon at all; skip to [Hooks not firing](#hooks-not-firing).
3. Only some devices respond? Confirm each one is listed in `engine.chroma.devices`
   (Chroma) or not filtered out by `engine.openrgb.device_types` /
   `engine.openrgb.direct_mode_only` (OpenRGB — a device with no Direct mode is skipped
   on purpose, to avoid wearing out its flash with the confirm blink).
4. Motherboard, RAM, GPU or case lighting not responding? **That's deliberate.**
   `engine.openrgb.device_types` defaults to `["mouse", "keyboard", "headset"]`, because
   those are the ones in your eyeline while you work. Set it to `[]` to drive every
   device OpenRGB detects, or add specific types by name.

## Lights stuck on after the agent exits

TintaView releases the lights when the agent's `SessionEnd` hook fires. If the agent
crashed, was killed, or its config lost the hook entry, that never happens — but a
**watchdog** thread force-releases the lights after `server.watchdog_timeout` seconds
(default 600 = 10 minutes) of complete hook silence. So:

- If you're willing to wait, it clears itself — no session-end hook is required.
- To recover immediately, run `tintaview doctor` (it doesn't force a release itself, but
  confirms the daemon is alive) and then send a manual `session-end` for the stuck
  session:

  ```sh
  curl "http://127.0.0.1:8777/v1/event/session-end?agent=claude&sid=<sid>"
  ```

  (`sid` isn't shown anywhere convenient today — if you don't know it, it's faster to
  just wait for the watchdog or restart TintaView, which clears all in-memory state.)
- If this happens often, lower `server.watchdog_timeout` in `config.toml` — it trades a
  faster recovery for a slightly higher chance of releasing a session that's just slow,
  not dead.

## Hooks not firing

`tintaview doctor` → the `AGENT HOOKS` section reports one of four states per agent:

| State | Meaning | Fix |
| --- | --- | --- |
| `missing` | No TintaView hook entries in the agent's config at all | `tintaview hooks install --agent <key>` |
| `partial` | Some events wired, others missing | `tintaview hooks install --agent <key>` (idempotent — it fills in the gaps) |
| `stale-path` | Entries exist but point at a `tv-hook` binary that no longer exists — usually a moved or reinstalled TintaView | `tintaview hooks install --agent <key>` to repoint them |
| `installed` | Up to date | — |

`stale-path` is the sneaky one: everything *looks* installed, the agent's config has
TintaView-looking entries, but they call a path that's gone — this fails completely
silently at hook time (the hook shim always exits 0, even on a failed `curl`), so the
only symptom is "the lights just stopped working" days or weeks after a reinstall moved
things. `doctor` catches it explicitly for this reason.

Other things worth checking by hand:

- **The agent rewrote its own config.** Some agents regenerate their settings file on
  upgrade, silently dropping entries they don't recognize. `tintaview hooks status`
  (or `doctor`) catches this the same way as any other drift — just re-run
  `tintaview hooks install`.
- **You hand-edited the file and it's no longer valid JSON.** `hooks install` refuses to
  guess at a broken file rather than risk destroying it — fix the JSON syntax first.
- Every `hooks install`/`uninstall` only ever touches entries whose command contains the
  `tv-hook` sentinel — anything else you've hand-written in the same file is left
  completely alone, including hook entries you added by hand for some other tool.

## "Notify me when it's done" doesn't notify

`tintaview doctor` → the `NOTIFY TOOL` section, one line per agent:

| Line | Meaning | Fix |
| --- | --- | --- |
| `not registered` (WARN) | The agent has no `notify_user` tool — the wizard's Notify tool step was declined or never ran | `tintaview setup` (or `tintaview hooks install --agent <key>` outside a WSL split) |
| `each call will ask for approval` (WARN) | Registered, but the setting that lets it run unattended is gone, so a notification at the end of a task waits for a click | same |
| `registered for another TintaView` (WARN) | Points at a different, still-existing Python — an old dev checkout, a second install | same, to point it at this one |
| `registered for a Python that no longer exists` (FAIL) | TintaView was moved or reinstalled elsewhere; the agent reports a broken `tintaview` MCP server every session | same |

Also check: **a session started before registering doesn't have the tool** — start a new
one. **Nothing pops up but the agent says it sent it** — the tray must be running; a
`--headless` TintaView can't show anything, and the tool tells the agent so. **The phone
stays quiet but the desktop notification appears** — that is `notify.command`
(**Settings… → Alerts**); run it by hand in a terminal with `TINTAVIEW_MESSAGE` set to see
its error, since TintaView only logs a command that fails to start.

## Codex hooks not firing

Codex's lifecycle hooks are newer and version-gated, and the flag name changed between
releases:

- Codex older than **0.114** has no lifecycle hooks at all. `doctor`'s `AGENT HOOKS`
  section reports this as `Codex feature flag: ... predates lifecycle hooks` — the only
  fix is upgrading Codex, or living with the `notify`-based idle-only fallback (see
  below).
- Codex **0.114–0.129** needs `[features] codex_hooks = true` in `~/.codex/config.toml`.
  **Only `tintaview setup` writes this flag** — it's a step in the wizard's hooks page,
  showing the diff first and asking for confirmation, same as any other hook change.
  `tintaview hooks install --agent codex` does **not** touch `config.toml` at all; it
  only writes `~/.codex/hooks.json`. If `doctor` reports the flag isn't set, it prints
  the exact diff it would need but doesn't apply it — re-run `tintaview setup` (or apply
  the printed diff to `~/.codex/config.toml` by hand) to fix it.
- Codex **0.130+** has hooks on by default; no flag is needed (this is a `noop` in
  `doctor`'s output, not a failure).
- Version detection runs `codex --version` and is best-effort: if it can't parse a
  version at all, TintaView writes the legacy `codex_hooks` flag on the theory that a
  newer Codex simply ignores an unknown feature key, which costs a stray config line at
  worst — the alternative (writing nothing) risks hooks silently never firing.

**Windows-native Codex** (Codex running directly on Windows, not inside WSL) did not
support hooks at all in early builds. There, TintaView falls back to Codex's `notify`
program, which only fires on `agent-turn-complete` — meaning you'll see the light go
**idle**, but never accurate `working` or `confirm` transitions. This is a real,
documented limitation, not a bug to chase — if you need full fidelity, run Codex inside
WSL instead.

## Grok Build (formerly Cursor) goes red with no question, or never goes red

**Grok Build has no native "waiting for your approval" hook event at all.** Unlike Claude
Code (`PermissionRequest`) and Codex (`PermissionRequest`), Grok Build's hook payloads never
tell you it's sitting on a permission prompt.

TintaView infers it instead: `tool-start` arms a timer for that session; if
`stall_seconds` (default 8, `agents.cursor.stall_seconds` in `config.toml`) pass with no
`tool-end` and no other event for it, the session is promoted to `confirm`. A long-running
test suite, build or search looks exactly the same — "tool-start, then silence for a
while" — so any tool call that runs longer than `stall_seconds` turns the lights red
until it finishes, even though nothing is being asked. Each time this happens the log
says `stall detected for cursor/<session> -> confirm`.

If it goes red on long-running commands that aren't actually waiting on you, raise
`stall_seconds` (20-30 is a reasonable start). If it goes red too late on a real approval
prompt, lower it. To switch the guess off entirely, set
`agents.cursor.confirm_detection = "event"` — Grok Build then never goes red, including for
real prompts. Restart the tray after editing `config.toml` by hand: the running instance
keeps the values it started with, and saving from **Settings…** before a restart writes
them back. There is no setting that makes this perfectly accurate — it's a heuristic over
an agent that gives no real signal, so some false positives/negatives are inherent, not a
configuration bug.

## G HUB lights don't change

`tintaview doctor` measures the G HUB environment (DLL on disk, whether
`lghub_agent.exe` is running, Windows Dynamic Lighting, and — when readable — whether
TintaView appears in G HUB's Integrations list) and prints only the blockers that
actually apply. Typical `ENGINE` lines:

- **"the Logitech LED Illumination SDK is Windows-only"** — the `ghub` engine only runs
  on Windows (including a WSL-split install, where the daemon itself is on the Windows
  side). Nothing to fix on Linux/macOS other than picking a different engine.
- **"the SDK DLL wasn't found"** — G HUB isn't installed on this machine at all; the DLL
  ships inside G HUB itself. Install it from
  [logitechg.com](https://www.logitechg.com/en-us/innovation/g-hub.html) (the wizard
  offers to do this with `winget` when it's available) and re-run `tintaview doctor`.
- **"Logitech G HUB is not running"** — start G HUB and leave it running. TintaView's
  `probe()` no longer calls `LogiLedInit` just to ask this question.
- **"Windows 11 Dynamic Lighting is on"** — turn it off in Settings → Personalization →
  Dynamic lighting. It fights G HUB for the same LEDs.
- **"TintaView is not in G HUB's Integrations list yet"** — open one agent session so
  `LogiLedInitWithName("TintaView")` registers the entry, then enable lighting for it.

If `doctor` says the G HUB engine is available but the lights still don't move:

- Confirm the tray is **`pythonw.exe -m tintaview`** (autostart / Start Menu), **not**
  a manual `python.exe -m tintaview` for day-to-day use. While an agent session is
  active, Task Manager should also show a child **`python.exe`** running
  `-m tintaview.engines.ghub_worker` — that sidecar is the only process that may load
  the LED SDK for painting. Under `pythonw` the SDK returns success but does not
  paint. If no child appears, check the log for `G HUB sidecar` errors and that
  `python.exe` sits next to `pythonw.exe` in the venv. (`tintaview doctor --paint`
  deliberately uses console `python.exe` in-process; that is fine for the self-test
  and is not how the tray runs.)
- In G HUB, **Settings → Allow games and applications to control illumination** (the
  wording drifts; look for "Game lighting control"). Then under **Integrations** (or
  the Games list), find **TintaView** — or `python.exe` / `pythonw.exe` on an older
  build — and enable lighting for it. New entries are often off by default. Some G HUB
  builds have no Integrations UI; the sidecar still matters.
- Take the device **off onboard memory mode**. Onboard profiles ignore the SDK
  entirely; switch the device to a G HUB (automatic) profile.
- If the tray balloon says **"G HUB restarted; restart TintaView to reclaim
  lighting"** — do that. After G HUB auto-updates under a live tray the SDK session is
  orphaned; a normal session end already calls `LogiLedShutdown` and re-inits on the
  next open, but a G HUB process restart mid-hold still needs a TintaView relaunch.
- Run `tintaview doctor --paint` to cycle red/yellow/green through the configured
  engine and confirm with your eyes. SDK "success" and visible light are not the same
  thing on G HUB.

TintaView registers with the SDK as **TintaView** (`LogiLedInitWithName`), not as
`python.exe`. After the first successful session it should appear under that name.
Mice are zoned: the engine paints mouse zones 0–1 and then a 1% colour nudge so G HUB
commits the colour immediately (without that, the mouse shows the *previous* status
until the next event).

Unlike OpenRGB, **G HUB does not need to be closed** — TintaView drives lighting through
the same SDK G HUB itself uses, so the two coexist. The SDK also has no way to address a
single device (mouse vs. keyboard): `set_color` lands on every device matching
`engine.ghub.device_types` at once.

## OpenRGB fights Synapse / G HUB

OpenRGB and Razer Synapse (or Logitech G HUB) both try to drive the same hardware
directly. Running two SDK-level controllers against one device at the same time makes
them fight over it — flickering, one program's colour winning intermittently, or a
device getting stuck. The wizard warns about this explicitly when you pick OpenRGB as
the engine. **Only run one at a time**: close Synapse/G HUB if you want OpenRGB to drive
those devices, or set `engine.mode = "chroma"` (or run Synapse) if you'd rather let
Synapse own them. If your devices are Logitech, there's a better option than closing
G HUB: set `engine.mode = "ghub"` and let TintaView's own `ghub` engine drive them
through the same SDK G HUB uses — see [G HUB lights don't
change](#g-hub-lights-dont-change) above.

## OpenRGB on Linux needs udev rules / i2c-dev

OpenRGB usually can't see USB/I2C RGB hardware on Linux out of the box — you need its
udev rules installed and the `i2c-dev` kernel module loaded. This is entirely between
you and OpenRGB, not something TintaView installs on your behalf (the wizard just warns
about it when you choose OpenRGB on Linux). See
[openrgb.org](https://openrgb.org/) for your distro's install steps.

## GNOME needs an AppIndicator extension for the tray

GNOME dropped legacy `XEmbed` tray icons; Qt's tray (what TintaView uses) needs an
AppIndicator-compatible extension to show up at all. Ubuntu usually ships one already —
just make sure it's enabled:

```sh
# Ubuntu (often preinstalled):
gnome-extensions enable ubuntu-appindicators@ubuntu.com
# Upstream GNOME:
sudo apt install gnome-shell-extension-appindicator && \
  gnome-extensions enable appindicatorsupport@rgcjonas.gmail.com
```

KDE, XFCE, Cinnamon, etc. show tray icons natively — no extension needed. If you'd
rather not deal with this at all, run headless (`tintaview run --headless`, or install
with `install.sh --headless`) — status and lighting still work, you just lose the tray
icon and usage panel.

## GNOME: a click opens the menu instead of the usage panel

On GNOME a **left click** should open the usage panel and a **right click** the menu,
as on Windows. That needs an X11 tray icon, and Qt can only create one when its X11
libraries are installed. Without them TintaView falls back to a D-Bus icon: GNOME
opens the menu on a click, and the usage panel opens on a **double click** (or by
starting TintaView again from the applications menu).

`tintaview doctor` (and **Run diagnostics** in the tray menu) reports this as:

```
[WARN] ENVIRONMENT    GNOME: Qt X11 libraries missing (…) — a click on the tray icon opens the menu instead of the usage panel
```

The libraries can disappear after `apt autoremove` if they were only present as
another program's dependency. Install the packages the WARN names, for example:

```sh
sudo apt install libxcb-xkb1 libxkbcommon-x11-0
```

Then quit TintaView from its menu and start it again from the applications menu.
Lighting and agent hooks are unaffected.

## Usage shows "login expired" / "not signed in" (per agent)

The section shows no figures, just a line like *"Claude Code login expired — current
usage can't be shown. Run `claude` to sign in again."* Nothing to reconfigure: the
agent's own access token has expired, so the endpoint TintaView reads usage from
rejects it. Lighting is unaffected either way.

- **Claude Code**: the OAuth token in `~/.claude/.credentials.json` is invalid — run
  `claude` (or restart Claude Code) to sign in again; it refreshes the token on the way
  up.
- **Codex CLI**: Codex has no "signed in" concept for usage — this message instead means
  no recent session files were found under `~/.codex/sessions/`. Run a Codex session
  first.
- **Grok Build**: TintaView couldn't find (or read) an access token in Grok Build's local
  `state.vscdb`, or the one it found was rejected — sign in to Grok Build normally and it
  should resolve on the next poll. This path is **unofficial** (see the README) — if
  signing in doesn't fix it, the underlying Grok Build endpoint or token storage may have
  changed since this was written.

Then wait for the next 5-minute poll, or use **Refresh usage** in the tray menu.

TintaView deliberately does not renew these tokens for you: both agents rotate their
refresh token when they use it, so a second refresher racing the agent's own is a good
way to invalidate the login TintaView is meant to be watching.

Note the deliberate difference from an *unreachable* endpoint. A network error or a
rate-limit response leaves the last good figures on screen — they are still the best
answer available, and the next poll will probably fix it. An expired login is not that:
no poll will refresh those figures until you sign in, so once they are more than a couple
of poll intervals old the section drops them rather than letting Friday's numbers read as
today's. Figures fetched moments before the token died are still shown.

## Grok Build usage says "Couldn't refresh"

The Grok Build section still shows figures, with a muted line like *"Couldn't refresh —
usage from 7d ago."* Those numbers are the last successful poll, not a live reading.
**Run diagnostics** (or `tintaview doctor`) reports this as a `STATS` warning:

```
[WARN] STATS          Grok Build: saved login is encrypted and can't be read (…)
```

Grok Build can store its access token encrypted (`cursor.storage.authTokenEncryptionAtRest`).
TintaView has to decrypt that value before it can ask for usage. A new sign-in writes
another encrypted token, so the same read still fails. Lighting is unaffected.

What to do depends on the system:

- **Linux (GNOME and other libsecret desktops):** install the tool TintaView uses to
  read the login keyring, then restart TintaView.

  ```sh
  sudo apt install libsecret-tools          # Debian/Ubuntu
  sudo dnf install libsecret                # Fedora
  sudo pacman -S --needed libsecret         # Arch
  ```

  `secret-tool` is the program that reads the keyring; `gnome-keyring` stores the item.
  After installing, quit TintaView from its menu and start it again from the applications
  menu. Then wait for the next poll, or use **Refresh usage**.
- **Linux (KDE):** install `kwallet-query` if that is the keyring Grok Build used, unlock
  KWallet, and restart TintaView.
- **Linux, tools already installed:** unlock the login keyring (GNOME Passwords and Keys,
  or KWallet), confirm Grok Build is signed in, and restart TintaView. A locked keyring
  looks the same as a missing tool.
- **macOS:** in Keychain Access, allow access to the **Cursor Safe Storage** item, then
  restart TintaView.
- **Windows:** run TintaView as the same Windows user who is signed into Grok Build, and
  check that Grok Build's `Local State` file is readable.

If the warning is gone and the section still says "Couldn't refresh", the cause is a
network error or a rate limit — wait for the next poll. If the section instead says
Grok Build encrypts its saved login and usage can't be shown, there were no cached
figures to keep on screen; the same steps above still apply.

## Part of the interface is still in English

TintaView's interface language (`ui.language`, set in the tray's **Settings…** window or
by the first question of `tintaview setup`) covers the tray menu and tooltip, the About
and update dialogs, the settings window and the usage panel. Three things stay English
whatever you pick, and none of them is a bug:

- **The setup wizard, `doctor` and the rest of the CLI**, deliberately — half their
  output is a diff of your own config files, and a partial translation there is worse
  than plain English (see the README's [Interface
  language](../README.md#interface-language) section).
- **Anything an agent's own API reported** — a plan name ("Max", "Copilot Free"), a model
  name, release notes, an HTTP error string. Those are quoted exactly as they arrived.
- **A usage section still showing cached numbers.** Row *labels* are worded when they
  are fetched, and the last good result is cached on disk, so right after switching
  language a cached section keeps its old labels. "Refresh usage" in the tray menu, or
  the next 5-minute poll, replaces them. (Reset times are the exception — those are
  worded each time the panel is drawn, so they switch language immediately, and are
  also why a countdown is correct when you look at it rather than as of the last poll.)

If a *whole* language looks like it did nothing — every string still English on an
installed copy while a source checkout is fine — the wheel is missing its catalogues.
Check `python -c "from tintaview.i18n import catalog; print(len(catalog('ru')))"`; a `0`
there means the install is broken, and re-running the installer (which is also the update
mechanism) is the fix.

## The WSL split (daemon on Windows, hooks in the distro)

If your coding agents run inside a WSL distro but you want physical lighting, the
lighting engine (Chroma in particular) only exists on the Windows side — so the daemon
and tray run on Windows while the hooks run inside the distro. Symptoms and fixes:

- **Nothing happens at all**: confirm you ran the *Windows* installer/wizard (not one
  inside the distro) and picked "WSL split" — or, if you're inside the distro, that
  you've also run the Windows-side installer once, since a WSL-only wizard run installs
  hooks with no lighting behind them yet.
- **How it reaches the daemon with no firewall rule**: the hook script inside WSL uses
  `curl.exe` (the *Windows* curl, not WSL's own), because a process launched that way
  runs in the Windows network namespace — so `127.0.0.1:8777` reaches the Windows-side
  daemon directly, with no mirrored networking and no firewall exception needed. This is
  written into `hook.env` (`TINTAVIEW_CURL=curl.exe`) by the installer automatically;
  don't "fix" it back to plain `curl` by hand.
- **Agent home paths**: the Windows-side config stores each agent's home directory as a
  UNC path (e.g. `\\wsl.localhost\Ubuntu\home\<user>\.claude`) so the Windows tray can
  read transcripts/credentials living inside the distro. If usage stats or hook status
  look wrong after renaming a distro or moving your home directory, re-run
  `tintaview setup` on Windows to refresh these paths.
- **Live verification isn't automatic across the boundary** — the wizard says so
  explicitly on a WSL-split install. After setup, start a session in your agent inside
  the distro and watch the tray icon on Windows, or run `tintaview doctor -v` there.

## Port 8777 already in use

`tintaview doctor` reports this as a `DAEMON` failure: `{base}/healthz answered, but not
the way TintaView does`. That means something else — not TintaView — is bound to
`server.port` (default `8777`). Two ways to resolve it:

1. Free the port (stop whatever else is using it), or
2. Change `server.port` in `config.toml` to something free, then re-run `tintaview
   setup` and restart TintaView. Hooks call the daemon URL from `hook.env`
   (`TINTAVIEW_URL`), not from anything baked into the per-hook command itself, and
   `tintaview setup` is what rewrites `hook.env` — so a port change needs a re-run of
   setup, not `tintaview hooks install` (which only touches the agents' own config
   files, not `hook.env`).

If instead `doctor` says nothing is answering at all (`TintaView is not running`), that's
a different problem: start it with `tintaview run` (tray) or `tintaview run --headless`
(broker only).
