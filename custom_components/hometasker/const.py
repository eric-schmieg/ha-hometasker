"""Constants for the HomeTasker integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "hometasker"

BASE_URL = "https://backend.hometasker.io"
DEFAULT_FIREBASE_AUTH_DOMAIN = "hometaskerproject.firebaseapp.com"
DEFAULT_LANGUAGE = "en-US"

DEFAULT_SCAN_INTERVAL_MINUTES = 15
MIN_SCAN_INTERVAL_MINUTES = 1
MAX_SCAN_INTERVAL_MINUTES = 60

# Config entry data keys
CONF_ACCESS_TOKEN = "token"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_FIREBASE_REFRESH_TOKEN = "firebase_refresh_token"
CONF_USER_ID = "user_id"
CONF_USER_NAME = "user_name"
CONF_USER_EMAIL = "user_email"

# Config entry option keys
CONF_HOUSES = "houses"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_DEFAULT_COMPLETER = "default_completer"
CONF_ENABLE_ZONE_TODOS = "enable_zone_todos"
CONF_ENABLE_HOUSE_TODOS = "enable_house_todos"
CONF_ENABLE_MEMBER_TODOS = "enable_member_todos"

# Service names
SERVICE_COMPLETE_TASK = "complete_task"
SERVICE_SKIP_TASK = "skip_task"
SERVICE_UNCOMPLETE_TASK = "uncomplete_task"
SERVICE_REFRESH = "refresh"

# Service field names
ATTR_HOUSE_ID = "house_id"
ATTR_TASK_ID = "task_id"
ATTR_TASK_IDS = "task_ids"
ATTR_COMPLETER_ID = "completer_id"
ATTR_NEXT_DEADLINE = "next_deadline"
ATTR_COMPLETION_TYPE = "completion_type"
ATTR_LOG_ID = "log_id"

PLATFORMS: list[Platform] = [
    Platform.TODO,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
]
