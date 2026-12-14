"""Shared test setup. Runs before any scout module is imported.

Jooble issues one key per country, and the agent only searches countries that have a key.
Placeholder keys make the US and India searchable in tests; no test touches the network.
"""

import os

os.environ.setdefault("JOOBLE_KEY_US", "test-key-us")
os.environ.setdefault("JOOBLE_KEY_IN", "test-key-in")
