#!/usr/bin/env python3

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import status


def write_config(path, accounts, folders, credential="super-secret-token"):
  lines = ["[Accounts]"]
  for index, values in accounts.items():
    for key, value in values.items():
      lines.append(f"{index}\\{key}={value}")
  lines.extend(["size=" + str(len(accounts)), "[Credentials]", f"token={credential}", "[Folders]"])
  for index, values in folders.items():
    for key, value in values.items():
      lines.append(f"{index}\\{key}={value}")
  lines.append("size=" + str(len(folders)))
  path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class ConfigurationTests(unittest.TestCase):
  def test_multiple_accounts_are_strictly_matched_and_credentials_are_ignored(self):
    with tempfile.TemporaryDirectory() as temporary:
      base = Path(temporary)
      first = base / "First"
      second = base / "Second"
      unmatched = base / "Unmatched"
      first.mkdir()
      second.mkdir()
      unmatched.mkdir()
      config = base / "opencloud.cfg"
      write_config(
          config,
          {
              "1": {"url": "https://one.example", "uuid": "uuid-one", "userExplicitlySignedOut": "false"},
              "2": {"url": "https://two.example/", "uuid": "uuid-two", "userExplicitlySignedOut": "true"},
          },
          {
              "1": {"localPath": str(first), "accountUUID": "uuid-one", "displayString": "One", "spaceId": "space-one", "paused": "false"},
              "2": {"localPath": str(second), "accountUUID": "uuid-two", "displayString": "Two", "spaceId": "space-two", "paused": "true"},
              "3": {"localPath": str(unmatched), "accountUUID": "uuid-missing", "displayString": "Nope", "spaceId": "space-three", "paused": "false"},
          },
      )

      accounts, spaces, warnings = status.discover_configuration(config)

      self.assertEqual([account.host for account in accounts], ["one.example", "two.example"])
      self.assertEqual([account.signed_out for account in accounts], [False, True])
      self.assertEqual([space.name for space in spaces], ["One", "Two"])
      self.assertEqual(spaces[1].state, "paused")
      self.assertIn("unmatched_folder", [item["code"] for item in warnings])
      serialized = json.dumps([status.serialize_account(item) for item in accounts])
      self.assertNotIn("super-secret-token", serialized)

  def test_missing_and_invalid_configs_are_safe(self):
    with tempfile.TemporaryDirectory() as temporary:
      base = Path(temporary)
      accounts, spaces, warnings = status.discover_configuration(base / "missing.cfg")
      self.assertEqual(accounts, [])
      self.assertEqual(spaces, [])
      self.assertEqual(warnings[0]["code"], "config_missing")

      config = base / "invalid.cfg"
      write_config(config, {"1": {"url": "not-a-url", "uuid": "u"}}, {})
      accounts, spaces, warnings = status.discover_configuration(config)
      self.assertEqual(accounts, [])
      self.assertIn("invalid_account_url", [item["code"] for item in warnings])


class SocketTests(unittest.TestCase):
  def test_socket_line_parser_handles_paths_colons_and_pathless_responses(self):
    paths = ["/sync/One", "/sync/Two"]
    mapping = {paths[0]: "one", paths[1]: "two"}
    self.assertEqual(
        status.parse_socket_line("STATUS:OK:/sync/One", paths, mapping, 0)[:2],
        ("one", "up_to_date"),
    )
    self.assertEqual(
        status.parse_socket_line("STATUS:ERROR", paths, mapping, 0)[:2],
        ("one", "error"),
    )
    self.assertEqual(
        status.parse_socket_line("VERSION:3.0.3.0:1.1", paths, mapping, 0)[2],
        "3.0.3.0:1.1",
    )

  def test_query_socket_collects_real_protocol_lines(self):
    with tempfile.TemporaryDirectory() as temporary:
      base = Path(temporary)
      socket_path = base / "socket"
      socket_path.touch()
      roots = [base / "One", base / "Two"]
      for root in roots:
        root.mkdir()
      spaces = [
          status.Space("one", "account", "One", roots[0], False, True),
          status.Space("two", "account", "Two", roots[1], False, True),
      ]
      response = (
          "REGISTER_PATH:" + str(roots[0]) + "\n"
          "VERSION:3.0.3.0:1.1\n"
          "STATUS:OK:" + str(roots[0]) + "\n"
          "STATUS:WARNING:" + str(roots[1]) + "\n"
      ).encode()

      class FakeSocket:
        def __init__(self):
          self.sent = []
          self.chunks = [response, b""]

        def settimeout(self, _value):
          pass

        def connect(self, value):
          self.connected = value

        def sendall(self, value):
          self.sent.append(value)

        def recv(self, _size):
          return self.chunks.pop(0)

        def close(self):
          pass

      fake_socket = FakeSocket()
      with mock.patch.object(status.socket, "socket", return_value=fake_socket):
        result = status.query_socket(spaces, socket_path, total_timeout=0.5)

      self.assertTrue(result.reachable)
      self.assertEqual(result.states, {"one": "up_to_date", "two": "warning"})
      self.assertEqual(result.version, "3.0.3.0:1.1")
      self.assertEqual(result.protocol_version, "1.1")
      self.assertEqual(len(fake_socket.sent), 2)


class LogAndScanTests(unittest.TestCase):
  def test_log_activity_and_run_markers(self):
    with tempfile.TemporaryDirectory() as temporary:
      root = Path(temporary)
      log = root / status.LOG_NAME
      log.write_text(
          "#=#=#=# Syncrun started 2026-01-02T03:04:05Z\n"
          "2026-01-02T03:04:06+00:00 | Notes/old.txt -> Notes/café #1?.txt | CSyncEnums::CSYNC_INSTRUCTION_RENAME | OCC::SyncFileItem::Up | | 1 | etag | 2 | id | OCC::SyncFileItem::Success | | 201 |\n"
          "2026-01-02T03:04:07+00:00 | Notes/broken.txt | CSyncEnums::CSYNC_INSTRUCTION_SYNC | OCC::SyncFileItem::Down | | 1 | etag | 2 | id | OCC::SyncFileItem::Error | https://secret.example/token failed | 500 |\n"
          "#=#=#=# Syncrun finished 2026-01-02T03:04:08Z\n",
          encoding="utf-8",
      )
      space = status.Space("space", "account", "Docs", root, False, True)
      activities = status.parse_space_log(space)

      self.assertEqual(len(activities), 2)
      self.assertEqual(activities[0]["action"], "move")
      self.assertEqual(activities[0]["direction"], "upload")
      self.assertEqual(activities[0]["name"], "café #1?.txt")
      self.assertEqual(activities[1]["result"], "error")
      self.assertNotIn("secret.example", activities[1]["detail"])
      self.assertGreater(space.last_completed_sync_ts, space.last_run_started_ts)

  def test_usage_scan_deduplicates_hardlinks_and_ignores_internal_files(self):
    with tempfile.TemporaryDirectory() as temporary:
      root = Path(temporary)
      first = root / "first.txt"
      first.write_bytes(b"12345")
      os.link(first, root / "hardlink.txt")
      (root / ".sync_journal.db").write_bytes(b"ignored")
      (root / status.LOG_NAME).write_text("ignored", encoding="utf-8")
      external = root.parent / (root.name + "-external")
      external.mkdir()
      try:
        (external / "outside.txt").write_text("outside", encoding="utf-8")
        (root / "linked").symlink_to(external, target_is_directory=True)
        space = status.Space("space", "account", "Docs", root, False, True)
        total, recent, warnings = status.scan_local_usage([space], 25)
      finally:
        for item in external.iterdir():
          item.unlink()
        external.rmdir()

      self.assertEqual(total, 5)
      self.assertEqual(len(recent), 1)
      self.assertEqual(warnings, [])


class SnapshotTests(unittest.TestCase):
  def test_snapshot_aggregates_socket_state_and_never_emits_credentials(self):
    with tempfile.TemporaryDirectory() as temporary:
      base = Path(temporary)
      one = base / "One"
      two = base / "Two"
      one.mkdir()
      two.mkdir()
      config = base / "opencloud.cfg"
      write_config(
          config,
          {"1": {"url": "https://cloud.example", "uuid": "uuid", "userExplicitlySignedOut": "false"}},
          {
              "1": {"localPath": str(one), "accountUUID": "uuid", "displayString": "One", "spaceId": "one", "paused": "false"},
              "2": {"localPath": str(two), "accountUUID": "uuid", "displayString": "Two", "spaceId": "two", "paused": "false"},
          },
          credential="never-emit-this",
      )

      def fake_query(spaces, _path):
        items = list(spaces)
        return status.SocketResult(
            reachable=True,
            states={items[0].id: "syncing", items[1].id: "error"},
            version="3.0.3.0:1.1",
            protocol_version="1.1",
        )

      snapshot = status.build_snapshot(
          mode="status",
          config_path=config,
          socket_path=base / "socket",
          binary_finder=lambda _name: "/usr/bin/opencloud",
          running_checker=lambda: True,
          socket_query=fake_query,
      )

      self.assertEqual(snapshot["aggregate"]["state"], "error")
      self.assertEqual(snapshot["client"]["state"], "running")
      self.assertIsNone(snapshot["localUsageBytes"])
      self.assertNotIn("never-emit-this", json.dumps(snapshot))

  def test_not_installed_precedes_missing_configuration(self):
    with tempfile.TemporaryDirectory() as temporary:
      snapshot = status.build_snapshot(
          config_path=Path(temporary) / "missing.cfg",
          binary_finder=lambda _name: None,
          running_checker=lambda: False,
      )
      self.assertEqual(snapshot["client"]["state"], "not_installed")
      self.assertEqual(snapshot["aggregate"]["state"], "not_installed")


if __name__ == "__main__":
  unittest.main()
