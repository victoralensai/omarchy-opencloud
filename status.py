#!/usr/bin/env python3
"""Collect a credential-free OpenCloud Desktop status snapshot."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import heapq
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import Callable, Iterable
import unicodedata
from urllib.parse import urlparse


SCHEMA_VERSION = 1
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "OpenCloud" / "opencloud.cfg"
LOG_NAME = ".OpenCloudSync.log"
MAX_LOG_BYTES = 1024 * 1024
DEFAULT_ACTIVITY_LIMIT = 25
MAX_ACTIVITY_LIMIT = 100
SOCKET_CONNECT_TIMEOUT = 0.25
SOCKET_TOTAL_TIMEOUT = 1.0

MAX_CONFIG_BYTES = 1024 * 1024
MAX_CONFIG_LINES = 8192
MAX_CONFIG_LINE_BYTES = 64 * 1024
MAX_CONFIG_ASSIGNMENTS = 4096
MAX_CONFIG_KEY_CHARS = 256
MAX_RETAINED_CONFIG_FIELDS = 1024
MAX_ACCOUNTS = 32
MAX_SPACES = 128
MAX_WARNINGS = 128
MAX_URL_CHARS = 2048
MAX_HOST_CHARS = 253
MAX_DISPLAY_CHARS = 255
MAX_PATH_CHARS = 4096
MAX_IDENTIFIER_CHARS = 256
MAX_WARNING_CODE_CHARS = 64
MAX_WARNING_MESSAGE_CHARS = 256
MAX_WARNING_CONTEXT_CHARS = 256
MAX_VERSION_CHARS = 128
MAX_PROTOCOL_VERSION_CHARS = 64
MAX_SOCKET_BYTES = 1024 * 1024
MAX_SOCKET_LINES = 512
MAX_SOCKET_LINE_BYTES = 8192
MAX_LOG_LINES = 8192
MAX_LOG_LINE_CHARS = 16384
MAX_LOG_FIELDS = 64
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_SCANNED_FILES = 250000
MAX_SAFE_INTEGER = 9007199254740991

CLIENT_STATES = {
    "checking", "not_installed", "not_configured", "signed_out", "starting",
    "stopping", "stopped", "running", "unavailable", "up_to_date", "syncing",
    "paused", "partially_paused", "warning", "error", "excluded", "configured",
    "unknown",
}
SPACE_STATES = {
    "up_to_date", "syncing", "paused", "warning", "error", "excluded", "unknown",
}
STATE_SOURCES = {"none", "config", "socket"}
ACTIVITY_ACTIONS = {"create", "update", "move", "delete", "conflict", "error", "modified"}
ACTIVITY_DIRECTIONS = {"upload", "download", "local"}
ACTIVITY_RESULTS = {"success", "conflict", "error", "unknown"}
ACTIVITY_SOURCES = {"sync_log", "local_mtime"}

CONFIG_FIELDS = {
    "Accounts": {
        "url": MAX_URL_CHARS,
        "uuid": MAX_IDENTIFIER_CHARS,
        "userexplicitlysignedout": 16,
    },
    "Folders": {
        "localpath": MAX_PATH_CHARS,
        "accountuuid": MAX_IDENTIFIER_CHARS,
        "displaystring": MAX_DISPLAY_CHARS,
        "paused": 16,
        "spaceid": MAX_IDENTIFIER_CHARS,
    },
}

RUN_MARKER = re.compile(
    r"^#=#=#=# Syncrun (?P<kind>started|finished) (?P<timestamp>\S+)", re.IGNORECASE
)


@dataclass
class Account:
  id: str
  config_index: str
  uuid_raw: str
  url: str
  host: str
  signed_out: bool
  state: str = "configured"


@dataclass
class Space:
  id: str
  account_id: str
  name: str
  local_path: Path
  paused: bool
  exists: bool
  state: str = "unknown"
  state_source: str = "none"
  last_run_started_ts: int = 0
  last_completed_sync_ts: int = 0
  local_usage_bytes: int | None = None


@dataclass
class SocketResult:
  reachable: bool = False
  states: dict[str, str] = field(default_factory=dict)
  version: str = ""
  protocol_version: str = ""
  error_code: str = ""


class InputLimitError(Exception):
  def __init__(self, code: str, message: str):
    super().__init__(message)
    self.code = bounded_string(code, MAX_WARNING_CODE_CHARS)
    self.message = display_text(message, MAX_WARNING_MESSAGE_CHARS)


def bounded_string(value: object, max_chars: int) -> str:
  return str(value or "").replace("\0", "")[:max_chars]


def display_text(value: object, max_chars: int = MAX_DISPLAY_CHARS) -> str:
  clean = "".join(
      " " if unicodedata.category(char).startswith("C") else char
      for char in str(value or "")
  )
  return " ".join(clean.split())[:max_chars]


def bounded_enum(value: object, allowed: set[str], fallback: str) -> str:
  token = bounded_string(value, 64)
  return token if token in allowed else fallback


def bounded_nonnegative_int(value: object) -> int:
  try:
    number = int(value)
  except (TypeError, ValueError, OverflowError):
    return 0
  return max(0, min(MAX_SAFE_INTEGER, number))


def warning(code: str, message: str, **context: str) -> dict:
  value = {
      "code": bounded_string(code, MAX_WARNING_CODE_CHARS),
      "message": display_text(message, MAX_WARNING_MESSAGE_CHARS),
  }
  value.update({
      bounded_string(key, MAX_WARNING_CODE_CHARS): display_text(item, MAX_WARNING_CONTEXT_CHARS)
      for key, item in context.items() if item
  })
  return value


def parse_bool(value: str) -> bool:
  return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def parse_timestamp(value: str) -> int:
  try:
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
  except (TypeError, ValueError, OverflowError):
    return 0


def stable_id(prefix: str, value: str) -> str:
  digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:16]
  return f"{prefix}-{digest}"


def read_relevant_sections(path: Path) -> tuple[bool, dict[str, dict[str, str]]]:
  """Parse Accounts/Folders only; credential values are never retained."""
  sections = {"Accounts": {}, "Folders": {}}
  current = ""
  try:
    with path.open("rb") as handle:
      content = handle.read(MAX_CONFIG_BYTES + 1)
  except OSError:
    return False, sections

  if len(content) > MAX_CONFIG_BYTES:
    raise InputLimitError("config_limit_exceeded", "OpenCloud configuration exceeds the safe byte limit")
  raw_lines = content.splitlines()
  if len(raw_lines) > MAX_CONFIG_LINES:
    raise InputLimitError("config_limit_exceeded", "OpenCloud configuration has too many lines")

  assignments = 0
  retained = 0
  for raw_line in raw_lines:
    if len(raw_line) > MAX_CONFIG_LINE_BYTES:
      raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains an oversized line")
    line = raw_line.decode("utf-8", errors="replace").rstrip("\r")
    if line.startswith("[") and line.endswith("]"):
      name = line[1:-1].strip()
      current = name if name in sections else ""
      continue
    if not current or not line or line.lstrip().startswith(("#", ";")):
      continue
    key, separator, value = line.partition("=")
    if not separator:
      continue
    assignments += 1
    if assignments > MAX_CONFIG_ASSIGNMENTS:
      raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains too many fields")
    key = key.strip()
    if len(key) > MAX_CONFIG_KEY_CHARS:
      raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains an oversized field name")
    index, field_separator, field_name = key.rpartition("\\")
    if not field_separator:
      continue
    field_limit = CONFIG_FIELDS[current].get(field_name.lower())
    if field_limit is None:
      continue
    index = index.strip()
    value = value.strip()
    if not index or len(index) > MAX_IDENTIFIER_CHARS or len(value) > field_limit:
      raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains an oversized recognized field")
    retained += 1
    if retained > MAX_RETAINED_CONFIG_FIELDS:
      raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains too many recognized fields")
    sections[current][key] = value
  return True, sections


def indexed_values(entries: dict[str, str], field_name: str) -> dict[str, str]:
  suffix = "\\" + field_name.lower()
  values: dict[str, str] = {}
  for key, value in entries.items():
    lowered = key.lower()
    if lowered.endswith(suffix):
      values[key[: -len(suffix)]] = value
  return values


def _index_sort_key(item: str) -> tuple:
  return (not item.isdigit(), int(item) if item.isdigit() else item)


def discover_configuration(path: Path) -> tuple[list[Account], list[Space], list[dict]]:
  exists, sections = read_relevant_sections(path)
  warnings: list[dict] = []
  if not exists:
    return [], [], [warning("config_missing", "OpenCloud configuration is unavailable")]

  account_entries = sections["Accounts"]
  urls = indexed_values(account_entries, "url")
  uuids = indexed_values(account_entries, "uuid")
  signed_out_values = indexed_values(account_entries, "userExplicitlySignedOut")

  account_indexes = sorted(urls, key=_index_sort_key)
  if len(account_indexes) > MAX_ACCOUNTS:
    raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains too many accounts")

  accounts: list[Account] = []
  account_by_uuid: dict[str, Account] = {}
  for index in account_indexes:
    url = bounded_string(urls[index].strip(), MAX_URL_CHARS)
    parsed = urlparse(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
        or parsed.username is not None or parsed.password is not None):
      warnings.append(warning("invalid_account_url", "An OpenCloud account URL is invalid"))
      continue
    host = bounded_string(parsed.hostname, MAX_HOST_CHARS)
    if not host or len(parsed.hostname) > MAX_HOST_CHARS:
      warnings.append(warning("invalid_account_url", "An OpenCloud account URL is invalid"))
      continue
    uuid_raw = bounded_string(uuids.get(index, ""), MAX_IDENTIFIER_CHARS)
    identity_seed = uuid_raw or f"{index}:{url}"
    account = Account(
        id=stable_id("account", identity_seed),
        config_index=bounded_string(index, MAX_IDENTIFIER_CHARS),
        uuid_raw=uuid_raw,
        url=url.rstrip("/"),
        host=host,
        signed_out=parse_bool(signed_out_values.get(index, "false")),
    )
    account.state = "signed_out" if account.signed_out else "configured"
    accounts.append(account)
    if uuid_raw:
      account_by_uuid[uuid_raw] = account

  folder_entries = sections["Folders"]
  local_paths = indexed_values(folder_entries, "localPath")
  folder_accounts = indexed_values(folder_entries, "accountUUID")
  display_names = indexed_values(folder_entries, "displayString")
  paused_values = indexed_values(folder_entries, "paused")
  space_ids = indexed_values(folder_entries, "spaceId")

  space_indexes = sorted(local_paths, key=_index_sort_key)
  if len(space_indexes) > MAX_SPACES:
    raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains too many sync spaces")

  spaces: list[Space] = []
  seen_paths: set[tuple[str, str]] = set()
  for index in space_indexes:
    uuid_raw = bounded_string(folder_accounts.get(index, ""), MAX_IDENTIFIER_CHARS)
    account = account_by_uuid.get(uuid_raw)
    if not account:
      warnings.append(
          warning("unmatched_folder", "A sync folder is not associated with a configured account")
      )
      continue
    raw_path = os.path.expandvars(os.path.expanduser(local_paths[index]))
    if not raw_path or len(raw_path) > MAX_PATH_CHARS:
      raise InputLimitError("config_limit_exceeded", "OpenCloud configuration contains an oversized local path")
    local_path = Path(raw_path).resolve(strict=False)
    if len(str(local_path)) > MAX_PATH_CHARS:
      raise InputLimitError("config_limit_exceeded", "OpenCloud configuration expands to an oversized local path")
    path_key = (account.id, str(local_path))
    if path_key in seen_paths:
      warnings.append(warning("duplicate_folder", "A duplicate sync folder was ignored"))
      continue
    seen_paths.add(path_key)
    remote_space_id = bounded_string(space_ids.get(index, "").strip(), MAX_IDENTIFIER_CHARS)
    identity_seed = f"{account.id}:{remote_space_id or local_path}"
    name = display_text(display_names.get(index, "").strip() or local_path.name or "OpenCloud")
    paused = parse_bool(paused_values.get(index, "false"))
    spaces.append(
        Space(
            id=stable_id("space", identity_seed),
            account_id=account.id,
            name=name,
            local_path=local_path,
            paused=paused,
            exists=local_path.is_dir(),
            state="paused" if paused else "unknown",
            state_source="config" if paused else "none",
        )
    )

  return accounts, spaces, warnings


def process_running() -> bool:
  try:
    result = subprocess.run(
        ["pgrep", "-x", "opencloud"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=1,
    )
    return result.returncode == 0
  except (OSError, subprocess.TimeoutExpired):
    return False


def default_socket_path() -> Path:
  runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
  if runtime_dir:
    return Path(runtime_dir) / "OpenCloud" / "socket"
  return Path("/run/user") / str(os.getuid()) / "OpenCloud" / "socket"


def canonical_socket_path(value: str) -> str:
  if not value:
    return ""
  raw = str(value)
  if len(raw) > MAX_PATH_CHARS:
    return ""
  normalized = os.path.normpath(raw.rstrip("/"))
  return normalized if len(normalized) <= MAX_PATH_CHARS else ""


def map_socket_state(value: str) -> str:
  token = bounded_string(value, 64).strip().upper().replace("-", "_")
  if token in {"OK", "UP_TO_DATE", "UPTODATE"}:
    return "up_to_date"
  if token in {"SYNC", "SYNCING", "NEW", "SYNCFILE_STATUS_SYNC"}:
    return "syncing"
  if token in {"WARNING", "WARN"}:
    return "warning"
  if token in {"ERROR", "FATAL"}:
    return "error"
  if token in {"IGNORE", "IGNORED", "EXCLUDED"}:
    return "excluded"
  return "unknown"


def parse_socket_line(
    line: str,
    ordered_paths: list[str],
    path_to_space: dict[str, str],
    pathless_index: int,
) -> tuple[str, str, str, int]:
  """Return (space id, state, version, next pathless index)."""
  if len(line.encode("utf-8", errors="replace")) > MAX_SOCKET_LINE_BYTES:
    return "", "", "", pathless_index
  clean = line.strip("\r\n\0 ")
  if not clean:
    return "", "", "", pathless_index
  action, separator, payload = clean.partition(":")
  if not separator:
    return "", "", "", pathless_index
  action = action.upper()
  if action == "VERSION":
    return "", "", display_text(payload.strip(), MAX_VERSION_CHARS), pathless_index
  if action != "STATUS":
    return "", "", "", pathless_index

  status_token, path_separator, response_path = payload.partition(":")
  if len(status_token) > 64 or len(response_path) > MAX_PATH_CHARS:
    return "", "", "", pathless_index
  state = map_socket_state(status_token)
  space_id = ""
  if path_separator:
    space_id = path_to_space.get(canonical_socket_path(response_path), "")
  elif pathless_index < len(ordered_paths):
    space_id = path_to_space.get(ordered_paths[pathless_index], "")
    pathless_index += 1
  return space_id, state, "", pathless_index


def query_socket(
    spaces: Iterable[Space],
    socket_path: Path,
    connect_timeout: float = SOCKET_CONNECT_TIMEOUT,
    total_timeout: float = SOCKET_TOTAL_TIMEOUT,
) -> SocketResult:
  result = SocketResult()
  space_list = list(spaces)[:MAX_SPACES]
  if len(str(socket_path)) > MAX_PATH_CHARS:
    result.error_code = "socket_path_invalid"
    return result
  if not socket_path.exists():
    result.error_code = "socket_missing"
    return result

  ordered_paths = [canonical_socket_path(str(item.local_path)) for item in space_list]
  path_to_space = {path: item.id for path, item in zip(ordered_paths, space_list)}
  deadline = time.monotonic() + max(connect_timeout, total_timeout)
  client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
  try:
    client.settimeout(connect_timeout)
    client.connect(str(socket_path))
    result.reachable = True
    for path in ordered_paths:
      client.sendall(f"RETRIEVE_FOLDER_STATUS:{path}\n".encode("utf-8"))

    pending = bytearray()
    pathless_index = 0
    received_bytes = 0
    received_lines = 0
    limit_exceeded = False
    while time.monotonic() < deadline:
      remaining = max(0.01, deadline - time.monotonic())
      client.settimeout(min(0.1, remaining))
      try:
        chunk = client.recv(65536)
      except socket.timeout:
        if len(result.states) >= len(space_list):
          break
        continue
      if not chunk:
        break
      received_bytes += len(chunk)
      if received_bytes > MAX_SOCKET_BYTES:
        limit_exceeded = True
        break
      pending.extend(chunk)
      if b"\n" not in pending and len(pending) > MAX_SOCKET_LINE_BYTES:
        limit_exceeded = True
        break
      while b"\n" in pending:
        raw_line, _, rest = pending.partition(b"\n")
        pending = bytearray(rest)
        received_lines += 1
        if received_lines > MAX_SOCKET_LINES or len(raw_line) > MAX_SOCKET_LINE_BYTES:
          limit_exceeded = True
          break
        line = raw_line.decode("utf-8", errors="replace")
        space_id, state, version, pathless_index = parse_socket_line(
            line, ordered_paths, path_to_space, pathless_index
        )
        if version:
          result.version = bounded_string(version, MAX_VERSION_CHARS)
          version_parts = version.split(":")
          if len(version_parts) > 1:
            result.protocol_version = display_text(
                version_parts[-1], MAX_PROTOCOL_VERSION_CHARS
            )
        if space_id:
          result.states[space_id] = state
      if limit_exceeded:
        break
      if len(result.states) >= len(space_list) and result.version:
        break

    if limit_exceeded:
      result.states.clear()
      result.version = ""
      result.protocol_version = ""
      result.error_code = "socket_response_limit"
    elif pending:
      received_lines += 1
      if received_lines > MAX_SOCKET_LINES or len(pending) > MAX_SOCKET_LINE_BYTES:
        result.states.clear()
        result.version = ""
        result.protocol_version = ""
        result.error_code = "socket_response_limit"
        return result
      line = pending.decode("utf-8", errors="replace")
      space_id, state, version, _ = parse_socket_line(
          line, ordered_paths, path_to_space, pathless_index
      )
      if version:
        result.version = bounded_string(version, MAX_VERSION_CHARS)
        version_parts = version.split(":")
        if len(version_parts) > 1:
          result.protocol_version = display_text(
              version_parts[-1], MAX_PROTOCOL_VERSION_CHARS
          )
      if space_id:
        result.states[space_id] = state
  except (OSError, UnicodeError):
    result.error_code = "socket_unavailable"
  finally:
    client.close()
  return result


def read_log_tail(path: Path, max_bytes: int = MAX_LOG_BYTES) -> str:
  try:
    with path.open("rb") as handle:
      handle.seek(0, os.SEEK_END)
      size = handle.tell()
      offset = max(0, size - max_bytes)
      handle.seek(offset)
      content = handle.read(max_bytes)
  except OSError:
    return ""
  if offset > 0:
    newline = content.find(b"\n")
    content = content[newline + 1 :] if newline >= 0 else b""
  return content.decode("utf-8", errors="replace")


def safe_relative_path(value: str) -> str:
  if len(str(value or "")) > MAX_PATH_CHARS:
    return ""
  clean = value.strip().replace("\\", "/").lstrip("/")
  parts = [part for part in clean.split("/") if part not in {"", "."}]
  if any(part == ".." for part in parts):
    return ""
  result = "/".join(parts)
  return result if len(result) <= MAX_PATH_CHARS else ""


def safe_absolute_path(root: Path, relative_path: str) -> str:
  if not relative_path:
    return ""
  candidate = (root / relative_path).resolve(strict=False)
  try:
    candidate.relative_to(root.resolve(strict=False))
  except ValueError:
    return ""
  result = str(candidate)
  return result if len(result) <= MAX_PATH_CHARS else ""


def instruction_action(value: str) -> str:
  token = value.upper()
  if "RENAME" in token or "MOVE" in token:
    return "move"
  if "REMOVE" in token or "DELETE" in token:
    return "delete"
  if "NEW" in token or "CREATE" in token:
    return "create"
  if "CONFLICT" in token:
    return "conflict"
  if "ERROR" in token:
    return "error"
  return "update"


def direction_name(value: str) -> str:
  token = value.upper()
  if token.endswith("::UP") or token == "UP":
    return "upload"
  if token.endswith("::DOWN") or token == "DOWN":
    return "download"
  return "local"


def result_name(value: str) -> str:
  token = value.upper()
  if "SUCCESS" in token:
    return "success"
  if "CONFLICT" in token:
    return "conflict"
  if "ERROR" in token or "FATAL" in token:
    return "error"
  return "unknown"


def sanitize_detail(value: str) -> str:
  clean = display_text(value, MAX_WARNING_MESSAGE_CHARS)
  clean = re.sub(r"https?://\S+", "server request", clean)
  return clean[:240]


def parse_activity_line(line: str, space: Space) -> dict | None:
  if len(line) > MAX_LOG_LINE_CHARS:
    return None
  if " | " not in line:
    return None
  parts = [part.strip() for part in line.split("|")]
  if len(parts) < 4 or len(parts) > MAX_LOG_FIELDS:
    return None
  occurred_ts = parse_timestamp(parts[0])
  if not occurred_ts:
    return None

  path_value = parts[1]
  from_path = ""
  if " -> " in path_value:
    from_value, path_value = path_value.split(" -> ", 1)
    from_path = safe_relative_path(from_value)
  relative_path = safe_relative_path(path_value)
  if not relative_path:
    return None

  result_index = -1
  for index, part in enumerate(parts[4:], 4):
    if "SYNCFILEITEM::" in part.upper() and any(
        word in part.upper() for word in ("SUCCESS", "ERROR", "CONFLICT", "FATAL")
    ):
      result_index = index
      break
  result_value = parts[result_index] if result_index >= 0 else ""
  result = result_name(result_value)
  detail = ""
  if result_index >= 0:
    for part in parts[result_index + 1 :]:
      if not part or part.isdigit() or re.fullmatch(r"[0-9a-fA-F-]{16,}", part):
        continue
      detail = sanitize_detail(part)
      if detail:
        break

  action = instruction_action(parts[2])
  if result in {"error", "conflict"}:
    action = result
  absolute_path = safe_absolute_path(space.local_path, relative_path)
  return {
      "occurredTs": occurred_ts,
      "spaceId": space.id,
      "name": display_text(Path(relative_path).name, MAX_DISPLAY_CHARS),
      "relativePath": relative_path,
      "absolutePath": absolute_path,
      "fromPath": from_path,
      "action": action,
      "direction": direction_name(parts[3]),
      "result": result,
      "detail": detail,
      "source": "sync_log",
  }


def parse_space_log(space: Space, max_bytes: int = MAX_LOG_BYTES) -> list[dict]:
  content = read_log_tail(space.local_path / LOG_NAME, max_bytes=max_bytes)
  activities: list[dict] = []
  for line in content.splitlines()[-MAX_LOG_LINES:]:
    if len(line) > MAX_LOG_LINE_CHARS:
      continue
    marker = RUN_MARKER.match(line)
    if marker:
      timestamp = parse_timestamp(marker.group("timestamp"))
      if marker.group("kind").lower() == "started":
        space.last_run_started_ts = max(space.last_run_started_ts, timestamp)
      else:
        space.last_completed_sync_ts = max(space.last_completed_sync_ts, timestamp)
      continue
    activity = parse_activity_line(line, space)
    if activity:
      activities.append(activity)
      if len(activities) > MAX_ACTIVITY_LIMIT:
        activities.pop(0)
  return activities


def collect_log_activity(spaces: Iterable[Space], limit: int) -> list[dict]:
  limit = max(1, min(MAX_ACTIVITY_LIMIT, int(limit)))
  values: list[dict] = []
  seen: set[tuple] = set()
  for space in spaces:
    for activity in parse_space_log(space):
      key = (
          activity["occurredTs"],
          activity["spaceId"],
          activity["relativePath"],
          activity["action"],
      )
      if key in seen:
        continue
      seen.add(key)
      values.append(activity)
  values.sort(
      key=lambda item: (item["occurredTs"], item["spaceId"], item["relativePath"]),
      reverse=True,
  )
  return values[:limit]


def scan_local_usage(spaces: Iterable[Space], limit: int) -> tuple[int, list[dict], list[dict]]:
  limit = max(1, min(MAX_ACTIVITY_LIMIT, int(limit)))
  total = 0
  sequence = 0
  recent: list[tuple[int, int, dict]] = []
  seen_files: set[tuple[int, int]] = set()
  warnings: list[dict] = []
  scanned_files = 0
  scan_limit_reached = False
  for space in spaces:
    space_total = 0
    if not space.exists:
      warnings.append(warning("folder_missing", "A configured sync folder is unavailable", spaceId=space.id))
      space.local_usage_bytes = 0
      continue
    try:
      for current_root, dirs, files in os.walk(space.local_path):
        dirs[:] = [
            name for name in dirs if not os.path.islink(os.path.join(current_root, name))
        ]
        for name in files:
          scanned_files += 1
          if scanned_files > MAX_SCANNED_FILES:
            warnings.append(warning(
                "folder_scan_limit", "The local usage scan reached its safe file limit"
            ))
            scan_limit_reached = True
            break
          if name == LOG_NAME or name.startswith((".sync_journal.db", "._sync_journal.db")):
            continue
          file_path = os.path.join(current_root, name)
          if os.path.islink(file_path):
            continue
          try:
            stat = os.stat(file_path)
          except OSError:
            continue
          identity = (stat.st_dev, stat.st_ino)
          if identity in seen_files:
            continue
          seen_files.add(identity)
          total += stat.st_size
          space_total += stat.st_size
          relative_path = safe_relative_path(
              os.path.relpath(file_path, space.local_path).replace(os.sep, "/")
          )
          absolute_path = safe_absolute_path(space.local_path, relative_path)
          if not relative_path or not absolute_path:
            continue
          row = {
              "occurredTs": int(stat.st_mtime),
              "spaceId": space.id,
              "name": display_text(name, MAX_DISPLAY_CHARS),
              "relativePath": relative_path,
              "absolutePath": absolute_path,
              "fromPath": "",
              "action": "modified",
              "direction": "local",
              "result": "unknown",
              "detail": "",
              "source": "local_mtime",
          }
          sequence += 1
          heap_entry = (row["occurredTs"], sequence, row)
          if len(recent) < limit:
            heapq.heappush(recent, heap_entry)
          else:
            heapq.heappushpop(recent, heap_entry)
        if scan_limit_reached:
          break
    except OSError:
      warnings.append(warning("folder_scan_failed", "A sync folder could not be scanned", spaceId=space.id))
    space.local_usage_bytes = space_total
    if scan_limit_reached:
      break
  rows = [item[2] for item in sorted(recent, reverse=True)]
  return total, rows, warnings


def aggregate_space_state(states: list[str]) -> str:
  if not states:
    return "unknown"
  if "error" in states:
    return "error"
  if "warning" in states:
    return "warning"
  if "syncing" in states:
    return "syncing"
  paused_count = states.count("paused")
  if paused_count == len(states):
    return "paused"
  if paused_count:
    return "partially_paused"
  meaningful = [state for state in states if state != "excluded"]
  if meaningful and all(state == "up_to_date" for state in meaningful):
    return "up_to_date"
  return "unknown"


def account_state(account: Account, spaces: list[Space], client_state: str) -> str:
  if account.signed_out:
    return "signed_out"
  account_spaces = [space for space in spaces if space.account_id == account.id]
  if not account_spaces:
    return "configured"
  if client_state == "stopped":
    return "stopped"
  if client_state == "unavailable":
    return "unknown"
  return aggregate_space_state([space.state for space in account_spaces])


def serialize_account(account: Account) -> dict:
  return {
      "id": bounded_string(account.id, MAX_IDENTIFIER_CHARS),
      "host": display_text(account.host, MAX_HOST_CHARS),
      "url": bounded_string(account.url, MAX_URL_CHARS),
      "signedOut": account.signed_out,
      "state": bounded_enum(account.state, CLIENT_STATES, "unknown"),
  }


def serialize_space(space: Space) -> dict:
  return {
      "id": bounded_string(space.id, MAX_IDENTIFIER_CHARS),
      "accountId": bounded_string(space.account_id, MAX_IDENTIFIER_CHARS),
      "name": display_text(space.name, MAX_DISPLAY_CHARS),
      "localPath": bounded_string(str(space.local_path), MAX_PATH_CHARS),
      "exists": space.exists,
      "paused": space.paused,
      "state": bounded_enum(space.state, SPACE_STATES, "unknown"),
      "stateSource": bounded_enum(space.state_source, STATE_SOURCES, "none"),
      "lastRunStartedTs": bounded_nonnegative_int(space.last_run_started_ts),
      "lastCompletedSyncTs": bounded_nonnegative_int(space.last_completed_sync_ts),
      "localUsageBytes": None if space.local_usage_bytes is None
      else bounded_nonnegative_int(space.local_usage_bytes),
  }


def serialize_activity(activity: dict) -> dict:
  return {
      "occurredTs": bounded_nonnegative_int(activity.get("occurredTs")),
      "spaceId": bounded_string(activity.get("spaceId"), MAX_IDENTIFIER_CHARS),
      "name": display_text(activity.get("name"), MAX_DISPLAY_CHARS),
      "relativePath": bounded_string(activity.get("relativePath"), MAX_PATH_CHARS),
      "absolutePath": bounded_string(activity.get("absolutePath"), MAX_PATH_CHARS),
      "fromPath": bounded_string(activity.get("fromPath"), MAX_PATH_CHARS),
      "action": bounded_enum(activity.get("action"), ACTIVITY_ACTIONS, "update"),
      "direction": bounded_enum(activity.get("direction"), ACTIVITY_DIRECTIONS, "local"),
      "result": bounded_enum(activity.get("result"), ACTIVITY_RESULTS, "unknown"),
      "detail": display_text(activity.get("detail"), MAX_WARNING_MESSAGE_CHARS),
      "source": bounded_enum(activity.get("source"), ACTIVITY_SOURCES, "local_mtime"),
  }


def build_snapshot(
    mode: str = "status",
    limit: int = DEFAULT_ACTIVITY_LIMIT,
    config_path: Path = DEFAULT_CONFIG_PATH,
    socket_path: Path | None = None,
    binary_finder: Callable[[str], str | None] = shutil.which,
    running_checker: Callable[[], bool] = process_running,
    socket_query: Callable[[Iterable[Space], Path], SocketResult] = query_socket,
) -> dict:
  limit = max(1, min(MAX_ACTIVITY_LIMIT, int(limit)))
  accounts, spaces, warnings = discover_configuration(config_path)
  installed = binary_finder("opencloud") is not None
  running = running_checker() if installed else False
  resolved_socket_path = socket_path or default_socket_path()

  socket_result = SocketResult(error_code="not_installed")
  if installed:
    socket_result = socket_query(spaces, resolved_socket_path)

  if not installed:
    client_state = "not_installed"
  elif socket_result.reachable:
    client_state = "running"
    running = True
  elif running:
    client_state = "unavailable"
  else:
    client_state = "stopped"

  if socket_result.error_code == "socket_unavailable" and running:
    warnings.append(warning("socket_unavailable", "OpenCloud is running but its status socket is unavailable"))
  elif socket_result.error_code == "socket_response_limit":
    warnings.append(warning(
        "socket_response_limit", "OpenCloud returned more socket status data than can be processed safely"
    ))

  for space in spaces:
    if space.paused:
      continue
    if socket_result.reachable and space.id in socket_result.states:
      space.state = socket_result.states[space.id]
      space.state_source = "socket"
    else:
      space.state = "unknown"
      space.state_source = "none"

  if socket_result.reachable and spaces and len(socket_result.states) < len(spaces):
    warnings.append(warning("partial_socket_status", "OpenCloud returned status for only some sync folders"))

  activities = collect_log_activity(spaces, limit)
  local_usage_bytes: int | None = None
  details_included = mode == "details"
  if details_included:
    local_usage_bytes, recent_files, scan_warnings = scan_local_usage(spaces, limit)
    warnings.extend(scan_warnings)
    if not activities:
      activities = recent_files

  for account in accounts:
    account.state = account_state(account, spaces, client_state)

  if not installed:
    aggregate_state = "not_installed"
  elif not accounts:
    aggregate_state = "not_configured"
  elif all(account.signed_out for account in accounts):
    aggregate_state = "signed_out"
  elif client_state == "stopped":
    aggregate_state = "stopped"
  elif client_state == "unavailable":
    aggregate_state = "unknown"
  else:
    active_account_ids = {account.id for account in accounts if not account.signed_out}
    aggregate_state = aggregate_space_state(
        [space.state for space in spaces if space.account_id in active_account_ids]
    )

  states = [space.state for space in spaces]
  last_completed = max((space.last_completed_sync_ts for space in spaces), default=0)
  aggregate = {
      "state": aggregate_state,
      "accountCount": len(accounts),
      "spaceCount": len(spaces),
      "syncingCount": states.count("syncing"),
      "pausedCount": states.count("paused"),
      "warningCount": states.count("warning"),
      "errorCount": states.count("error"),
      "unknownCount": states.count("unknown"),
      "lastCompletedSyncTs": bounded_nonnegative_int(last_completed),
  }

  return {
      "schemaVersion": SCHEMA_VERSION,
      "ok": True,
      "generatedTs": int(time.time()),
      "detailsIncluded": details_included,
      "installed": installed,
      "client": {
          "state": bounded_enum(client_state, CLIENT_STATES, "unavailable"),
          "running": running,
          "socketReachable": socket_result.reachable,
          "version": display_text(socket_result.version, MAX_VERSION_CHARS),
          "protocolVersion": display_text(
              socket_result.protocol_version, MAX_PROTOCOL_VERSION_CHARS
          ),
      },
      "accounts": [serialize_account(account) for account in accounts[:MAX_ACCOUNTS]],
      "aggregate": aggregate,
      "spaces": [serialize_space(space) for space in spaces[:MAX_SPACES]],
      "activities": [serialize_activity(activity) for activity in activities[:MAX_ACTIVITY_LIMIT]],
      "localUsageBytes": None if local_usage_bytes is None
      else bounded_nonnegative_int(local_usage_bytes),
      "warnings": warnings[:MAX_WARNINGS],
  }


def encode_snapshot(snapshot: dict) -> str:
  encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
  if len(encoded.encode("utf-8")) > MAX_OUTPUT_BYTES:
    raise InputLimitError("output_limit_exceeded", "OpenCloud status exceeds the safe output limit")
  return encoded


def failure_snapshot(code: str, message: str) -> dict:
  return {
      "schemaVersion": SCHEMA_VERSION,
      "ok": False,
      "generatedTs": int(time.time()),
      "errorCode": bounded_string(code, MAX_WARNING_CODE_CHARS),
      "error": display_text(message, MAX_WARNING_MESSAGE_CHARS),
  }


def parse_args(argv: list[str]) -> argparse.Namespace:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("legacy_limit", nargs="?", type=int, help=argparse.SUPPRESS)
  parser.add_argument("--mode", choices=("status", "details"), default="status")
  parser.add_argument("--limit", type=int, default=None)
  parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
  parser.add_argument("--socket", type=Path, default=None)
  return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
  args = parse_args(sys.argv[1:] if argv is None else argv)
  limit = args.limit if args.limit is not None else args.legacy_limit
  if limit is None:
    limit = DEFAULT_ACTIVITY_LIMIT
  try:
    snapshot = build_snapshot(
        mode=args.mode,
        limit=limit,
        config_path=args.config,
        socket_path=args.socket,
    )
    print(encode_snapshot(snapshot))
    return 0
  except InputLimitError as error:
    print(encode_snapshot(failure_snapshot(error.code, error.message)))
    return 1
  except Exception:
    print(encode_snapshot(failure_snapshot(
        "status_collection_failed", "Could not collect OpenCloud status"
    )))
    return 1


if __name__ == "__main__":
  raise SystemExit(main())
