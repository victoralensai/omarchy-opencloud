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
  var text = String(raw || "").trim()
  if (text === "") return failedSnapshot("OpenCloud returned no status")
  try {
    var parsed = JSON.parse(text)
    if (!parsed || typeof parsed !== "object" || parsed.schemaVersion !== 1)
      return failedSnapshot("Unsupported OpenCloud status response")
    if (parsed.ok !== true)
      return failedSnapshot(String(parsed.error || "Could not read OpenCloud status"))
    parsed.client = objectOr(parsed.client, defaultSnapshot().client)
    parsed.aggregate = objectOr(parsed.aggregate, defaultSnapshot().aggregate)
    parsed.accounts = Array.isArray(parsed.accounts) ? parsed.accounts : []
    parsed.spaces = Array.isArray(parsed.spaces) ? parsed.spaces : []
    parsed.activities = Array.isArray(parsed.activities) ? parsed.activities : []
    parsed.warnings = Array.isArray(parsed.warnings) ? parsed.warnings : []
    return parsed
  } catch (error) {
    return failedSnapshot("Could not parse OpenCloud status")
  }
}

function objectOr(value, fallback) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : fallback
}

function failedSnapshot(message) {
  var value = defaultSnapshot()
  value.ok = false
  value.error = message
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
  var value = String(path || "")
  if (value === "" || value.charAt(0) !== "/") return ""
  var parts = value.split("/")
  for (var i = 0; i < parts.length; i++) parts[i] = encodeURIComponent(parts[i])
  return "file://" + parts.join("/")
}

function safeWebUrl(value) {
  var text = String(value || "").trim()
  return /^https?:\/\/[^\s]+$/i.test(text) ? text : ""
}

function warningMessage(warnings) {
  var values = Array.isArray(warnings) ? warnings : []
  if (values.length === 0) return ""
  var first = values[0]
  return typeof first === "string" ? first : String(first.message || "OpenCloud status warning")
}

if (typeof module !== "undefined") {
  module.exports = {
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
