"""EnviroSense web API.

Settings in app/.env (template: app/.env.example) are loaded here, before any module of the API reads them; a variable already set
in the environment wins.
"""
from ..agents.common import config as _settings  # noqa: F401  (loads app/.env)
