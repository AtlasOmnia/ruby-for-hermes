# Dependencies, third-party material and provenance (Ruby for Hermes Beta 16.1 source preview: beta on macOS and Linux, practice preview on Windows)

Status: prepared from an offline, read-only inspection of this tree. It is not legal advice. Licence values come from
the locally installed package metadata of one host. Ruby does not pin those versions, and nothing here was checked
online. Values marked (*) come from general knowledge and still need confirmation.

## Optional news artwork

The Tech News worker uses Pillow (`PIL`) to shrink and re-encode publisher images. Without it, no image is requested and the
reader shows built-in illustrations. Nothing installs it for you. Headlines, summaries and images belong to their publishers.
None of them is distributed with Ruby.

## Licensing of this repository

- First-party code and documentation in `core/` and `controls/` are released under the MIT License: the root
  `LICENSE`, with byte copies in `core/LICENSE` and `controls/LICENSE`. Metadata: `core/pyproject.toml`
  (`license = "MIT"`), `controls/plugin.yaml` and `core/plugins/ruby_feedback/plugin.yaml` (`license: MIT`).
- The MIT grant does not relicense the copied material in section 7. Each copy keeps its upstream licensing until
  that licensing is confirmed.
- Nothing in sections 1 to 6 is bundled or redistributed. The host or the user provides each item at install or run
  time. If any of them is ever vendored, add its licence text and notices here.

## 1. Host platform (required, not distributed)

| Component | Used by | Declared licence | Notes |
|---|---|---|---|
| Hermes Agent | core, controls | MIT ("Copyright (c) 2025 Nous Research", installed `LICENSE`) | Imported at run time: `hermes_constants`, `cron`, `pm`; `providers` for Conversation Memory provider profiles; and `hermes_cli`, `agent`, `gateway` and `tools` for the in-process host binding, native delivery targets, web look-ups and the optional TickTick connection. Tests and harness also import `hermes_cli`. The desktop host supplies `@hermes/plugin-sdk`, `react` and `react/jsx-runtime` to `controls/desktop/plugin.js`. |
| Python >= 3.11 | core, controls | PSF-2.0 (*) | Otherwise only the standard library. |
| macOS | collectors, sender | proprietary (*) | `osascript`, `osacompile`, `/usr/bin/open`. |

## 2. Python packages from the host environment (not distributed)

| Package | Observed version | Declared licence | Where | Required? |
|---|---|---|---|---|
| Pillow | 12.3.0 | MIT-CMU | `PIL` in `core/ruby/spaces/feeds.py` | Optional, only for publisher thumbnails |
| PyYAML | 6.0.3 | MIT | `core/ruby/asks.py`, `core/ruby/questions.py`, `core/rubyctl.py`, `core/ruby/ticktick_mcp.py` | No: `ruamel.yaml` is used when it is missing |
| ruamel.yaml | 0.18.17 | MIT | `core/ruby/yamlcompat.py` | Yes, when PyYAML is missing |
| mcp | 2.0.0 | MIT | `core/ruby/ticktick_mcp.py`, `core/ruby/collectors/notes_mcp.py` | Only for the optional TickTick, Notion and Evernote connections |
| httpx2 | 2.7.0 | BSD-3-Clause | `core/ruby/ticktick_mcp.py`, `core/ruby/collectors/notes_mcp.py` | Only for the optional TickTick, Notion and Evernote connections |
| cryptography | 50.0.0 | Apache-2.0 OR BSD-3-Clause | `core/ruby/collectors/notes_keep_workspace.py` (its worker process only) | Only for the optional Google Keep for Workspace reader, to sign its Google sign-in request; without it that read fails `signing_unavailable` |
| psutil | 7.2.2 | BSD-3-Clause | `core/ruby/ideas.py` | Optional (ImportError fallback) |
| FastAPI | 0.133.1 | MIT | `controls/dashboard/plugin_api.py` | Yes, for the controls backend |
| Starlette | 1.3.1 | BSD-3-Clause | `controls/dashboard/plugin_api.py` | Yes, for the controls backend |
| Uvicorn | 0.41.0 | BSD-3-Clause | `controls/scripts/harness/serve.py` | Development harness only |
| pytest | 9.1.1 | MIT | tests | Tests only |

The CLI, asks and the Telegram configuration fallback use PyYAML or `ruamel.yaml` from Hermes. The optional TickTick, Notion and
Evernote connections run Hermes' own MCP client (`mcp`, `httpx2`) under Hermes' Python. See `core/README.md`.

The web-lookup worker (`ruby-prep` profile) uses no web package of its own. It calls Hermes' own `web_search_tool`
and `web_extract_tool` (`tools/web_tools.py` in Hermes),
imported lazily inside the two real adapter methods (`core/ruby/prep/adapters.py` `HermesSearch`, `HermesPages`), so
Ruby and the worker module import without Hermes. Which provider packages those tools load is decided by Hermes and by
the providers you configured for the `ruby-prep` profile. No test calls them: every test uses fakes in their place.

## 3. JavaScript (not distributed; resolved read-only from the host Desktop install at test time)

| Package | Observed version | Declared licence | Where |
|---|---|---|---|
| react, react-dom | 19.3.0 | MIT | Supplied by the host at plugin load; UI tests and harness |
| jsdom | 29.1.1 | MIT | UI tests |
| esbuild | 0.28.2 | MIT | `controls/scripts/harness/build_vendor.sh` (output goes to scratch only) |
| playwright-core | not found under the Desktop `node_modules` on this host; Apache-2.0 per the rights audit | Apache-2.0 | `controls/tests/ui/render/shoot.mjs` (render check, not shipped; path from `RC_PLAYWRIGHT_CORE`) |
| Node.js | 24.22.2 observed | MIT (*) | UI tests |

The harness also bundles the host's `apps/shared/src/theme-presets.ts` (Hermes, MIT) into scratch. That bundle is not
shipped. `controls/dashboard/manifest.json` names the host icon `SlidersHorizontal`; no icon asset is shipped.

## 4. External programs invoked as separate processes (not distributed)

| Program | Declared licence | Where |
|---|---|---|
| `imsg` CLI 0.20.0 | MIT (declared by its Homebrew formula, per the rights audit; not re-read here) | `core/ruby/imsgcore` (configurable `imsg_bin`) |
| `git` | GPL-2.0 (*) | Some tests and `controls/scripts/make_package.sh` |
| `patch` | varies by platform (*) | One integration test, skipped when its inputs are absent |
| Google Chrome | proprietary (*) | Render check only |

## 5. Network services (user-configured; their terms and data licences apply at run time)

| Service | Endpoint in code | Where | To confirm before release |
|---|---|---|---|
| Telegram Bot API | `https://api.telegram.org` | `core/ruby/sender.py` | Telegram API terms |
| Todoist API | `https://api.todoist.com/api/v1/`, `/rest/v2/` | `core/ruby/collectors/todoist.py`, `core/ruby/hands/todoist.py` | Todoist API terms |
| Open-Meteo | `https://api.open-meteo.com/v1/forecast` | `core/ruby/collectors/weather.py` | Data licence, attribution, non-commercial limits (*) |
| Google OAuth token service and Google Keep API | `https://oauth2.googleapis.com/token`, `https://keep.googleapis.com/v1/notes` | `core/ruby/collectors/notes_keep_workspace.py` (optional; signs with the `cryptography` package from Hermes' own environment, nothing installed) | Google APIs Terms of Service; the Workspace administrator's authorization |
| Nominatim (OpenStreetMap) | `https://nominatim.openstreetmap.org/search` | `core/ruby/collectors/travel.py` | ODbL attribution and the usage policy (*). The User-Agent `Ruby-heartbeat/0.2 (local, read-only)` (`core/ruby/collectors/http.py:8`) has no contact detail. |
| OSRM public demo server | `https://router.project-osrm.org/route/v1` | `core/ruby/collectors/travel.py` | Demo-server terms (*). `core/config/collectors.example.json:15` enables it by default. |
| Publishers' public feeds and story images: TechCrunch, The Verge, Ars Technica, Engadget | fixed lists `SOURCES` and `IMAGE_HOSTS` | `core/ruby/spaces/feeds.py` (optional Tech News worker; nothing schedules it) | Each publisher's feed and image terms |
| OpenAI-compatible model endpoints | user-configured | `core/ruby/router.py` | Each provider's terms |
| The web search and page-text providers you configured for the `ruby-prep` profile in Hermes (`web.search_backend`, `web.extract_backend`, `web.backend`) | chosen by you in Hermes, none in Ruby's code | `core/ruby/prep/adapters.py` through Hermes' `web_search_tool` / `web_extract_tool` (optional `ruby-prep` worker) | The chosen providers' terms and pricing |

[Chat links](docs/SPACES-MOBILE.md) also need an HTTPS address, a certificate and a reverse proxy that you run yourself. Ruby
doesn't include, install or choose any of them.

## 6. Optional local data sources (interoperability only; no code copied)

These sources are optional: Obsidian-style Markdown vaults, Apple Notes (through automation), an optional
Mnemosyne-style memory database (read by schema), and an optional calendar and reminders bridge app (`almanac` config
key, 25 files). The bridge is a separate companion app with its own public repository
(https://github.com/AtlasOmnia/almanac). It is not distributed with Ruby; its terms are in that repository.

## 7. First-party code shared with other projects

The project owner personally developed the iMessage integration, calendar validator and proactive scanner (`core/ruby/scanner.py`) and confirmed MIT redistribution rights for all three. This does not license separately installed apps or external services.

| Path | What it is | Integrity observed | Licence status |
|---|---|---|---|
| `core/ruby/imsgcore/` (`VERSION = "0.1.3"`, 6 files) | Its docstring says it is "shared by the `ruby_imsg` platform plugin ... vendored byte-identical". | `shasum -a 256 -c SHA256SUMS`: 6/6 OK. The upstream parity half of `test_vendored_imsgcore_matches_its_manifest_and_the_standalone_repo` skips because no `ruby-imsg` checkout is present. Byte identity with the upstream plugin is not verified. | MIT for this copy |
| `core/tests/fixtures/calendar_executor/protocol.py` | Test-only copy of a separate calendar executor's `executor/protocol.py`. It is not shipped or imported at runtime. | none (no pin) | MIT for this test fixture |
## 8. First-party copies and fixtures (no third-party rights expected)

- `core/docs/design/controls-contract-v*.md` and `controls/contract/controls-contract-v*.md` are byte-identical
  (6/6 `cmp`). Tests pin them by SHA-256, so they were not edited.
- `core/tests/fixtures/legacy/controls_v1.py` and `controls_v2.py` are byte copies of earlier releases of Ruby's own
  `ruby/controls.py`, pinned by digest.
- The other fixtures are declared invented or synthetic. Some copy the response shape of public APIs (Todoist,
  Open-Meteo). The ids in `core/tests/fixtures/todoist_v1_projects.json` resemble Todoist's documentation examples
  (low risk, unverified).
