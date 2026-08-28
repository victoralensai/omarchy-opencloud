#!/usr/bin/env python3

import json
import io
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

  def test_unknown_config_metadata_is_not_retained(self):
    with tempfile.TemporaryDirectory() as temporary:
      config = Path(temporary) / "opencloud.cfg"
      config.write_text(
          "[Accounts]\n1\\opaque=" + ("x" * 12000) + "\n"
          "1\\url=https://cloud.example\n1\\uuid=account\n",
          encoding="utf-8",
      )
      exists, sections = status.read_relevant_sections(config)
      self.assertTrue(exists)
      self.assertNotIn("1\\opaque", sections["Accounts"])
      self.assertEqual(sections["Accounts"]["1\\url"], "https://cloud.example")

  def test_config_byte_line_field_and_count_limits_fail_closed(self):
    with tempfile.TemporaryDirectory() as temporary:
      base = Path(temporary)

      oversized = base / "bytes.cfg"
      oversized.write_bytes(b"x" * (status.MAX_CONFIG_BYTES + 1))
      with self.assertRaises(status.InputLimitError):
        status.read_relevant_sections(oversized)

      long_line = base / "line.cfg"
      long_line.write_bytes(b"[Accounts]\n#" + b"x" * status.MAX_CONFIG_LINE_BYTES + b"\n")
      with self.assertRaises(status.InputLimitError):
        status.read_relevant_sections(long_line)

      too_many_lines = base / "lines.cfg"
      too_many_lines.write_text("\n".join(["#"] * 5), encoding="utf-8")
      with mock.patch.object(status, "MAX_CONFIG_LINES", 4):
        with self.assertRaises(status.InputLimitError):
          status.read_relevant_sections(too_many_lines)

      too_many_fields = base / "fields.cfg"
      too_many_fields.write_text(
          "[Accounts]\n1\\unused=a\n2\\unused=b\n3\\unused=c\n", encoding="utf-8"
      )
      with mock.patch.object(status, "MAX_CONFIG_ASSIGNMENTS", 2):
        with self.assertRaises(status.InputLimitError):
          status.read_relevant_sections(too_many_fields)

      too_many_retained = base / "retained.cfg"
      too_many_retained.write_text(
          "[Accounts]\n1\\url=https://one.example\n1\\uuid=one\n", encoding="utf-8"
      )
      with mock.patch.object(status, "MAX_RETAINED_CONFIG_FIELDS", 1):
        with self.assertRaises(status.InputLimitError):
          status.read_relevant_sections(too_many_retained)

      oversized_value = base / "value.cfg"
      oversized_value.write_text(
          "[Accounts]\n1\\url=https://example/" + ("x" * status.MAX_URL_CHARS) + "\n",
          encoding="utf-8",
      )
      with self.assertRaises(status.InputLimitError):
        status.read_relevant_sections(oversized_value)

  def test_account_and_space_counts_are_limited(self):
    with tempfile.TemporaryDirectory() as temporary:
      base = Path(temporary)
      accounts_config = base / "accounts.cfg"
      write_config(
          accounts_config,
          {
              str(index): {"url": f"https://{index}.example", "uuid": f"uuid-{index}"}
              for index in range(status.MAX_ACCOUNTS + 1)
          },
          {},
      )
      with self.assertRaises(status.InputLimitError):
        status.discover_configuration(accounts_config)

      root = base / "space"
      root.mkdir()
      spaces_config = base / "spaces.cfg"
      write_config(
          spaces_config,
          {"1": {"url": "https://cloud.example", "uuid": "uuid"}},
          {
              str(index): {
                  "localPath": str(root / str(index)),
                  "accountUUID": "uuid",
                  "displayString": str(index),
                  "spaceId": str(index),
              }
              for index in range(status.MAX_SPACES + 1)
          },
      )
      with self.assertRaises(status.InputLimitError):
        status.discover_configuration(spaces_config)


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

  def _query_response(self, response, **limit_overrides):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    base = Path(temporary.name)
    socket_path = base / "socket"
    socket_path.touch()
    root = base / "One"
    root.mkdir()
    spaces = [status.Space("one", "account", "One", root, False, True)]

    class FakeSocket:
      def __init__(self):
        self.chunks = [response, b""]

      def settimeout(self, _value):
        pass

      def connect(self, _value):
        pass

      def sendall(self, _value):
        pass

      def recv(self, _size):
        return self.chunks.pop(0)

      def close(self):
        pass

    patches = [mock.patch.object(status, name, value) for name, value in limit_overrides.items()]
    for patcher in patches:
      patcher.start()
      self.addCleanup(patcher.stop)
    with mock.patch.object(status.socket, "socket", return_value=FakeSocket()):
      return status.query_socket(spaces, socket_path, total_timeout=0.5)

  def test_socket_total_line_and_line_count_limits_clear_partial_results(self):
    total = self._query_response(
        b"STATUS:OK\n" + (b"x" * 40), MAX_SOCKET_BYTES=32
    )
    self.assertEqual(total.error_code, "socket_response_limit")
    self.assertEqual(total.states, {})
    self.assertEqual(total.version, "")

    long_line = self._query_response(
        b"STATUS:OK:" + (b"x" * 32), MAX_SOCKET_LINE_BYTES=20
    )
    self.assertEqual(long_line.error_code, "socket_response_limit")
    self.assertEqual(long_line.states, {})

    too_many_lines = self._query_response(
        b"IGNORED:a\nIGNORED:b\nIGNORED:c\n", MAX_SOCKET_LINES=2
    )
    self.assertEqual(too_many_lines.error_code, "socket_response_limit")
    self.assertEqual(too_many_lines.states, {})

  def test_socket_version_is_bounded(self):
    parsed = status.parse_socket_line(
        "VERSION:" + ("v" * (status.MAX_VERSION_CHARS + 100)), [], {}, 0
    )
    self.assertEqual(len(parsed[2]), status.MAX_VERSION_CHARS)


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

  def test_serializers_and_final_json_are_bounded(self):
    account = status.Account(
        "i" * 400, "1", "", "https://example/" + ("u" * 3000),
        "<b>host</b>" + ("h" * 300), False, "invented",
    )
    serialized = status.serialize_account(account)
    self.assertLessEqual(len(serialized["id"]), status.MAX_IDENTIFIER_CHARS)
    self.assertLessEqual(len(serialized["host"]), status.MAX_HOST_CHARS)
    self.assertLessEqual(len(serialized["url"]), status.MAX_URL_CHARS)
    self.assertEqual(serialized["state"], "unknown")

    with self.assertRaises(status.InputLimitError):
      status.encode_snapshot({"value": "x" * status.MAX_OUTPUT_BYTES})

  def test_main_reports_limit_failures_as_small_json(self):
    output = io.StringIO()
    error = status.InputLimitError("config_limit_exceeded", "too much config")
    with mock.patch.object(status, "build_snapshot", side_effect=error), mock.patch("sys.stdout", output):
      exit_code = status.main([])
    payload = json.loads(output.getvalue())
    self.assertEqual(exit_code, 1)
    self.assertFalse(payload["ok"])
    self.assertEqual(payload["errorCode"], "config_limit_exceeded")
    self.assertLess(len(output.getvalue().encode()), 1024)


class QmlBoundaryTests(unittest.TestCase):
  def test_panel_text_and_direct_tooltip_are_plain_text(self):
    panel = (ROOT / "Panel.qml").read_text(encoding="utf-8")
    self.assertEqual(
        panel.count("Text {") + panel.count("PanelToolTip {"),
        panel.count("textFormat: Text.PlainText"),
    )
    self.assertIn("contentItem.textFormat: Text.PlainText", panel)
    self.assertNotIn('tooltipText: "Open " +', panel)

  def test_service_caps_collected_stdout_before_text_parsing(self):
    service = (ROOT / "Service.qml").read_text(encoding="utf-8")
    self.assertIn("statusOutput.data.byteLength > root.maxStatusOutputBytes", service)
    self.assertLess(
        service.index("statusOutput.data.byteLength > root.maxStatusOutputBytes"),
        service.index("Model.parseStatus(statusOutput.text)"),
    )


if __name__ == "__main__":
  unittest.main()
