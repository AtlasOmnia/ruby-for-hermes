# Collector setup addendum v1

Optional route `/collectors-setup`, contract `ruby-collectors-setup/v1`.
It does not change the v1–v5 Controls contracts. An older Ruby or an unverified
setup closure makes this route unavailable; existing collector reads continue.
GET returns the exact settings revision and saved weather/bills selections.
POST requires an authenticated owner, `target_profile: ruby`, and one operation:

* `search`: `query` (2–100 characters). Explicitly queries only Open-Meteo's
  geocoding service. Returns up to ten places with labels and coordinates;
  does not save a place or choose the first result.
* `weather`: `revision`, `lat`, `lon`, `city`, `temperature_unit` (celsius or
  fahrenheit), `enabled` (boolean). Saves exactly these five weather keys.
* `bills`: `revision`, `path`, `enabled` (boolean). Enabled files must be readable
  UTF-8 bills-register/v1 Markdown tables before the settings save.

`weather` and `bills` may also carry `declare`: `{source, environment}`. A strict
planning firewall that refuses a save only because the source being saved is
not declared answers `collectors_invalid` with that `declare` object (the source
and the environment the firewall block already names). Sent back unchanged after
the person confirms it, the declaration and the settings are saved in one write
through the same checks. Any other declaration, or one that is not needed, is
refused; nothing is ever declared without it.

No source is enabled by viewing this route or searching. Saves use the existing
settings workspace lock, refuse stale revisions and unsafe settings files, retain
all unnamed JSON values, and verify the exact bytes by reading back. Formatting
may change. No source defaults or existing choices are rewritten by viewing it.
Invalid files and stale revisions return a clear refusal. An unknown save outcome
must not be retried automatically. No notes, bills or account data is edited.
