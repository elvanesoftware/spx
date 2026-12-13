"""SPX's building blocks, split out of spx.py (Dec 2026). spx.py is still the app: it imports these and
re-exports every name, so `spx.<name>` keeps working everywhere (tests, tools, the GUI).

Rule for code in here: anything that lives in spx.py, or that tests replace (spx.report = ..., spx.STATS_FILE = ...),
is reached through `S.<name>` (S = the spx module), never copied. That keeps one source of truth and lets tests
swap pieces out exactly as before.
"""

# Load spx first, whatever is imported first: `from spxlib.updater import x` in a tool would otherwise start spx
# half-way through spxlib.updater and fail on the circular import. (When spx itself is loading, this is a no-op.)
import spx  # noqa: E402,F401
