# Weather and bills in Controls

Open **Setup → Weather and bills** in matching, verified Ruby and Controls.
No collector is enabled by viewing the screen, searching for a city, or changing
a draft. Save each source explicitly. Both switches start off for new setups.
Existing hand-written files are not migrated or rewritten on read.

## Weather

1. Type a city and press **Search cities**. Only that button makes a city lookup.
2. Pick the intended region/country from the matches. Coordinates are displayed
   too; Ruby never silently picks the first same-named place.
3. Choose Celsius or Fahrenheit and whether Ruby may read scheduled forecasts.
4. Press **Save weather**. Open-Meteo is the only service; no account is needed.

Existing coordinates keep working and default to Fahrenheit. The stored setting
`weather.temperature_unit` accepts `celsius` or `fahrenheit`. For Celsius, collected
records and the model prompt contain `temp_min_c`, `temp_max_c` and the explicit
unit, not Fahrenheit values. Weather alert/bucket thresholds and identities stay
unchanged. Forecast data is still requested in Fahrenheit and converted locally.

## Bills

Enter an absolute file path in **Bills file path**, choose whether scheduled reads
are enabled and press **Save bills**. This is a local path editor, not an upload to
another service. The path must exist and be readable when enabling. The file must
be UTF-8, no more than 2 MB, contain `bills-register/v1` and the existing nine-column
Markdown register table. Invalid dates are refused with a clear message. See the
[register format](USER-GUIDE.md#keep-a-bills-file). Empty valid registers are allowed.
Ruby reads only; it does not edit bills, connect accounts, or make payments.

## Save and compatibility

The shared source-scoped writer keeps every unnamed JSON value, including other
sources, unknown extension keys and comments stored as keys. Formatting can change.
Invalid documents, unsafe links/permissions and stale revisions refuse rather than
replacing an unknown file. A lost response is an unknown outcome: read the latest
settings before retrying. The new optional route requires its verified closure;
old Ruby or stale Controls pins show unavailable, without changing existing reads.

Saving one source keeps the other source's unsaved choice on the page: only the
saved source is refreshed from the answer, and the settings revision moves on, so
the other one can be saved next.

With a strict `firewall` block that does not declare the bills file (or a weather
test address), the save is refused and the answer names the source and the
environment the block already names. Confirmed with **Declare … and save**, the
declaration and the setting are saved in one write through the same checks. Ruby
never declares a source otherwise, and offers nothing when the firewall refuses
something else.

Offline coverage uses fictional locations, register files and HTTP answers. City
search and a forecast were also run once against the real Open-Meteo service, in
Celsius and Fahrenheit. No real user's bills file was used.
