"""Ruby Controls (agent half). Registers nothing on purpose: no tool, hook, command or skill can change Ruby's
controls from a model turn. The only writer is the authenticated desktop backend (``dashboard/plugin_api.py``),
which calls Ruby's own ``ruby_controls.py``."""


def register(ctx):  # noqa: D401 - the plugin loader's entry point
    return None
