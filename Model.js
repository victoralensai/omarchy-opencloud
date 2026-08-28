var LIMITS = {
  stdoutChars: 2 * 1024 * 1024,
  accounts: 32,
  spaces: 128,
  activities: 100,
  warnings: 128,
  url: 2048,
  host: 253,
  display: 255,
  path: 4096,
  identifier: 256,
  warningCode: 64,
  warningMessage: 256,
  version: 128,
  protocolVersion: 64,
  safeInteger: 9007199254740991
}

var CLIENT_STATES = [
  "checking", "not_installed", "not_configured", "signed_out", "starting",
  "stopping", "stopped", "running", "unavailable", "up_to_date", "syncing",
  "paused", "partially_paused", "warning", "error", "excluded", "configured",
  "unknown"
]
var SPACE_STATES = ["up_to_date", "syncing", "paused", "warning", "error", "excluded", "unknown"]
var STATE_SOURCES = ["none", "config", "socket"]
var ACTIVITY_ACTIONS = ["create", "update", "move", "delete", "conflict", "error", "modified"]
var ACTIVITY_DIRECTIONS = ["upload", "download", "local"]
var ACTIVITY_RESULTS = ["success", "conflict", "error", "unknown"]
var ACTIVITY_SOURCES = ["sync_log", "local_mtime"]

function defaultSnapshot() {
  return {
    schemaVersion: 1,
    ok: true,
    generatedTs: 0,
    detailsIncluded: false,
    installed: false,
    client: {
      state: "checking",
      running: false,
      socketReachable: false,
      version: "",
      protocolVersion: ""
    },
    accounts: [],
    aggregate: {
      state: "checking",
      accountCount: 0,
      spaceCount: 0,
      syncingCount: 0,
      pausedCount: 0,
      warningCount: 0,
      errorCount: 0,
      unknownCount: 0,
      lastCompletedSyncTs: 0
    },
    spaces: [],
    activities: [],
    localUsageBytes: null,
    warnings: []
  }
}

function parseStatus(raw) {
  if (typeof raw !== "string") return failedSnapshot("OpenCloud returned invalid status", "invalid_output")
  if (raw.length > LIMITS.stdoutChars)
    return failedSnapshot("OpenCloud status response exceeds the safe size limit", "output_limit_exceeded")
  var text = raw.trim()
  if (text === "") return failedSnapshot("OpenCloud returned no status", "empty_output")
  try {
    var parsed = JSON.parse(text)
    if (!parsed || typeof parsed !== "object" || parsed.schemaVersion !== 1)
      return failedSnapshot("Unsupported OpenCloud status response", "unsupported_schema")
    if (parsed.ok !== true)
      return failedSnapshot(
        plainString(parsed.error, LIMITS.warningMessage) || "Could not read OpenCloud status",
        plainString(parsed.errorCode, LIMITS.warningCode) || "helper_error"
      )
    return normalizeSnapshot(parsed)
  } catch (error) {
    return failedSnapshot("Could not parse OpenCloud status", "invalid_json")
  }
}

function objectOr(value, fallback) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : fallback
}

function plainString(value, maxLength) {
  if (typeof value !== "string") return ""
  return value.replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]/gi, " ").replace(/\s+/g, " ").trim().slice(0, maxLength)
}

function rawString(value, maxLength) {
  if (typeof value !== "string") return ""
  return value.replace(/\u0000/g, "").slice(0, maxLength)
}

function enumValue(value, allowed, fallback) {
  return typeof value === "string" && allowed.indexOf(value) >= 0 ? value : fallback
}

function nonnegativeInteger(value) {
  if (typeof value !== "number" || !isFinite(value) || value < 0) return 0
  return Math.min(LIMITS.safeInteger, Math.floor(value))
}

function nullableNonnegativeInteger(value) {
  return value === null || value === undefined ? null : nonnegativeInteger(value)
}

function absolutePath(value) {
  var path = rawString(value, LIMITS.path)
  return path.charAt(0) === "/" ? path : ""
}

function relativePath(value) {
  var path = rawString(value, LIMITS.path).replace(/\\/g, "/").replace(/^\/+/, "")
  var parts = path.split("/")
  for (var i = 0; i < parts.length; i++) if (parts[i] === "..") return ""
  return path
}

function normalizedArray(value, limit, normalizer) {
  if (!Array.isArray(value)) return []
  var output = []
  var count = Math.min(value.length, limit)
  for (var i = 0; i < count; i++) {
    var normalized = normalizer(value[i])
    if (normalized !== null) output.push(normalized)
  }
  return output
}

function normalizeAccount(value) {
  var item = objectOr(value, null)
  if (!item) return null
  return {
    id: rawString(item.id, LIMITS.identifier),
    host: plainString(item.host, LIMITS.host),
    url: safeWebUrl(item.url),
    signedOut: item.signedOut === true,
    state: enumValue(item.state, CLIENT_STATES, "unknown")
  }
}

function normalizeSpace(value) {
  var item = objectOr(value, null)
  if (!item) return null
  return {
    id: rawString(item.id, LIMITS.identifier),
    accountId: rawString(item.accountId, LIMITS.identifier),
    name: plainString(item.name, LIMITS.display),
    localPath: absolutePath(item.localPath),
    exists: item.exists === true,
    paused: item.paused === true,
    state: enumValue(item.state, SPACE_STATES, "unknown"),
    stateSource: enumValue(item.stateSource, STATE_SOURCES, "none"),
    lastRunStartedTs: nonnegativeInteger(item.lastRunStartedTs),
    lastCompletedSyncTs: nonnegativeInteger(item.lastCompletedSyncTs),
    localUsageBytes: nullableNonnegativeInteger(item.localUsageBytes)
  }
}

function normalizeActivity(value) {
  var item = objectOr(value, null)
  if (!item) return null
  return {
    occurredTs: nonnegativeInteger(item.occurredTs),
    spaceId: rawString(item.spaceId, LIMITS.identifier),
    name: plainString(item.name, LIMITS.display),
    relativePath: relativePath(item.relativePath),
    absolutePath: absolutePath(item.absolutePath),
    fromPath: relativePath(item.fromPath),
    action: enumValue(item.action, ACTIVITY_ACTIONS, "update"),
    direction: enumValue(item.direction, ACTIVITY_DIRECTIONS, "local"),
    result: enumValue(item.result, ACTIVITY_RESULTS, "unknown"),
    detail: plainString(item.detail, LIMITS.warningMessage),
    source: enumValue(item.source, ACTIVITY_SOURCES, "local_mtime")
  }
}

function normalizeWarning(value) {
  var item = objectOr(value, null)
  if (!item) return null
  return {
    code: plainString(item.code, LIMITS.warningCode),
    message: plainString(item.message, LIMITS.warningMessage)
  }
}

function normalizeSnapshot(parsed) {
  var value = defaultSnapshot()
  var client = objectOr(parsed.client, {})
  var aggregate = objectOr(parsed.aggregate, {})
  value.generatedTs = nonnegativeInteger(parsed.generatedTs)
  value.detailsIncluded = parsed.detailsIncluded === true
  value.installed = parsed.installed === true
  value.client = {
    state: enumValue(client.state, CLIENT_STATES, "unavailable"),
    running: client.running === true,
    socketReachable: client.socketReachable === true,
    version: plainString(client.version, LIMITS.version),
    protocolVersion: plainString(client.protocolVersion, LIMITS.protocolVersion)
  }
  value.accounts = normalizedArray(parsed.accounts, LIMITS.accounts, normalizeAccount)
  value.spaces = normalizedArray(parsed.spaces, LIMITS.spaces, normalizeSpace)
  value.activities = normalizedArray(parsed.activities, LIMITS.activities, normalizeActivity)
  value.warnings = normalizedArray(parsed.warnings, LIMITS.warnings, normalizeWarning)
  value.aggregate = {
    state: enumValue(aggregate.state, CLIENT_STATES, "unknown"),
    accountCount: nonnegativeInteger(aggregate.accountCount),
    spaceCount: nonnegativeInteger(aggregate.spaceCount),
    syncingCount: nonnegativeInteger(aggregate.syncingCount),
    pausedCount: nonnegativeInteger(aggregate.pausedCount),
    warningCount: nonnegativeInteger(aggregate.warningCount),
    errorCount: nonnegativeInteger(aggregate.errorCount),
    unknownCount: nonnegativeInteger(aggregate.unknownCount),
    lastCompletedSyncTs: nonnegativeInteger(aggregate.lastCompletedSyncTs)
  }
  value.localUsageBytes = nullableNonnegativeInteger(parsed.localUsageBytes)
  return value
}

function failedSnapshot(message, code) {
  var value = defaultSnapshot()
  value.ok = false
  value.error = plainString(message, LIMITS.warningMessage) || "Could not read OpenCloud status"
  value.errorCode = plainString(code, LIMITS.warningCode)
  value.client.state = "unavailable"
  value.aggregate.state = "unknown"
  return value
}

function stateLabel(state) {
  var labels = {
    checking: "Checking…",
    not_installed: "Not installed",
    not_configured: "Not configured",
    signed_out: "Signed out",
    starting: "Starting…",
    stopping: "Quitting…",
    stopped: "Client stopped",
    running: "Running",
    unavailable: "Status unavailable",
    up_to_date: "Up to date",
    syncing: "Syncing",
    paused: "Paused",
    partially_paused: "Partially paused",
    warning: "Needs attention",
    error: "Sync error",
    excluded: "Excluded",
    configured: "Configured",
    unknown: "Status unknown"
  }
  return labels[String(state || "unknown")] || labels.unknown
}

function stateGlyph(state) {
  var glyphs = {
    up_to_date: "󰄬",
    syncing: "󰑐",
    paused: "󰏤",
    partially_paused: "󰏤",
    warning: "󰀪",
    error: "󰅚",
    excluded: "󰈉",
    stopped: "󰅖",
    signed_out: "󰍃",
    not_configured: "󰒓",
    not_installed: "󰅙",
    unknown: "󰋗"
  }
  return glyphs[String(state || "unknown")] || glyphs.unknown
}

function formatBytes(bytes) {
  if (bytes === null || bytes === undefined) return "Calculating…"
  var value = Number(bytes || 0)
  if (!isFinite(value) || value <= 0) return "0 B"
  var units = ["B", "KB", "MB", "GB", "TB", "PB"]
  var index = 0
  while (value >= 1000 && index < units.length - 1) {
    value /= 1000
    index++
  }
  var decimals = value >= 100 || index === 0 ? 0 : (value >= 10 ? 1 : 2)
  return value.toFixed(decimals).replace(/\.0+$/, "").replace(/(\.\d)0$/, "$1") + " " + units[index]
}

function relativeTime(timestampSec, nowMs) {
  var timestamp = Number(timestampSec || 0)
  if (!isFinite(timestamp) || timestamp <= 0) return "Unavailable"
  var clock = nowMs === undefined ? Date.now() : Number(nowMs)
  var diff = Math.max(0, Math.floor((clock - timestamp * 1000) / 1000))
  if (diff < 60) return "Just now"
  var minutes = Math.floor(diff / 60)
  if (minutes < 60) return minutes + "m ago"
  var hours = Math.floor(minutes / 60)
  if (hours < 24) return hours + "h ago"
  var days = Math.floor(hours / 24)
  if (days < 30) return days + "d ago"
  var months = Math.floor(days / 30)
  if (months < 12) return months + "mo ago"
  return Math.floor(days / 365) + "y ago"
}

function lastCompletedText(timestampSec) {
  var value = Number(timestampSec || 0)
  return value > 0 ? "Last completed run: " + relativeTime(value) : "Last completed run unavailable"
}

function barTooltip(snapshot, refreshing) {
  if (refreshing) return "OpenCloud · Refreshing…"
  var aggregate = snapshot && snapshot.aggregate ? snapshot.aggregate : {}
  return "OpenCloud · " + stateLabel(aggregate.state) + " · " + lastCompletedText(aggregate.lastCompletedSyncTs)
}

function summaryText(snapshot) {
  var aggregate = snapshot && snapshot.aggregate ? snapshot.aggregate : {}
  return stateLabel(aggregate.state)
}

function accountForSpace(accounts, space) {
  var values = Array.isArray(accounts) ? accounts : []
  for (var i = 0; i < values.length; i++)
    if (String(values[i].id || "") === String(space && space.accountId || "")) return values[i]
  return null
}

function spaceForActivity(spaces, activity) {
  var values = Array.isArray(spaces) ? spaces : []
  for (var i = 0; i < values.length; i++)
    if (String(values[i].id || "") === String(activity && activity.spaceId || "")) return values[i]
  return null
}

function activityVerb(activity) {
  var value = activity || {}
  if (value.result === "error") return "Failed"
  if (value.result === "conflict") return "Conflict"
  if (value.action === "move") return value.direction === "download" ? "Moved locally" : "Moved remotely"
  if (value.action === "delete") return value.direction === "download" ? "Deleted locally" : "Deleted remotely"
  if (value.direction === "upload") return "Uploaded"
  if (value.direction === "download") return "Downloaded"
  return "Modified locally"
}

function activityGlyph(activity) {
  var value = activity || {}
  if (value.result === "error") return "󰅚"
  if (value.result === "conflict") return "󰀪"
  if (value.action === "delete") return "󰆴"
  if (value.action === "move") return "󰁔"
  if (value.direction === "upload") return "󰕒"
  if (value.direction === "download") return "󰇚"
  return fileGlyph(value.name)
}

function activitySubtitle(activity, spaces) {
  var value = activity || {}
  var space = spaceForActivity(spaces, value)
  var location = space ? String(space.name || "") : ""
  var parts = [activityVerb(value), relativeTime(value.occurredTs)]
  if (location) parts.push(location)
  return parts.join(" · ")
}

function activityHeading(activities) {
  var values = Array.isArray(activities) ? activities : []
  for (var i = 0; i < values.length; i++)
    if (values[i].source === "sync_log") return "SYNC ACTIVITY"
  return "RECENT LOCAL FILES"
}

function fileGlyph(name) {
  var parts = String(name || "").toLowerCase().split(".")
  var extension = parts.length > 1 ? parts.pop() : ""
  if (["jpg", "jpeg", "png", "gif", "webp", "svg", "heic"].indexOf(extension) >= 0) return "󰋩"
  if (["mp4", "mov", "mkv", "webm", "avi"].indexOf(extension) >= 0) return "󰈫"
  if (["mp3", "flac", "ogg", "wav", "m4a"].indexOf(extension) >= 0) return "󰈣"
  if (["zip", "tar", "gz", "xz", "7z", "rar"].indexOf(extension) >= 0) return "󰛫"
  if (["pdf", "txt", "md", "odt", "doc", "docx", "xls", "xlsx", "ppt", "pptx"].indexOf(extension) >= 0) return "󰈙"
  return "󰈔"
}

function fileUri(path) {
  var value = absolutePath(path)
  if (value === "" || value.charAt(0) !== "/") return ""
  var parts = value.split("/")
  for (var i = 0; i < parts.length; i++) parts[i] = encodeURIComponent(parts[i])
  return "file://" + parts.join("/")
}

function safeWebUrl(value) {
  var text = rawString(value, LIMITS.url).trim()
  if (typeof value !== "string" || value.length > LIMITS.url) return ""
  return /^https?:\/\/[^\s]+$/i.test(text)
    && !/[\u0000-\u001f\u007f-\u009f]/.test(text) ? text : ""
}

function warningMessage(warnings) {
  var values = normalizedArray(warnings, LIMITS.warnings, normalizeWarning)
  if (values.length === 0) return ""
  var first = values[0]
  return first.message || "OpenCloud status warning"
}

if (typeof module !== "undefined") {
  module.exports = {
    LIMITS: LIMITS,
    defaultSnapshot: defaultSnapshot,
    parseStatus: parseStatus,
    failedSnapshot: failedSnapshot,
    stateLabel: stateLabel,
    stateGlyph: stateGlyph,
    formatBytes: formatBytes,
    relativeTime: relativeTime,
    lastCompletedText: lastCompletedText,
    barTooltip: barTooltip,
    summaryText: summaryText,
    accountForSpace: accountForSpace,
    spaceForActivity: spaceForActivity,
    activityVerb: activityVerb,
    activityGlyph: activityGlyph,
    activitySubtitle: activitySubtitle,
    activityHeading: activityHeading,
    fileGlyph: fileGlyph,
    fileUri: fileUri,
    safeWebUrl: safeWebUrl,
    warningMessage: warningMessage
  }
}
