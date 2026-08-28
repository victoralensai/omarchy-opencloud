#!/usr/bin/env node

const assert = require("node:assert/strict")
const Model = require("../Model.js")

const valid = JSON.stringify({
  schemaVersion: 1,
  ok: true,
  client: { state: "running", running: true },
  aggregate: { state: "syncing", lastCompletedSyncTs: 100 },
  accounts: [{ id: "a" }],
  spaces: [{ id: "s", accountId: "a", name: "Personal" }],
  activities: [{ spaceId: "s", direction: "upload", occurredTs: 100, source: "sync_log" }],
  warnings: []
})

const parsed = Model.parseStatus(valid)
assert.equal(parsed.ok, true)
assert.equal(parsed.aggregate.state, "syncing")
assert.equal(Model.parseStatus("not json").ok, false)
assert.equal(Model.parseStatus('{"schemaVersion":2,"ok":true}').ok, false)
assert.equal(Model.parseStatus("x".repeat(Model.LIMITS.stdoutChars + 1)).errorCode, "output_limit_exceeded")

const hostile = {
  schemaVersion: 1,
  ok: true,
  generatedTs: -1,
  detailsIncluded: "yes",
  installed: true,
  client: {
    state: "invented",
    running: 1,
    socketReachable: true,
    version: "v".repeat(Model.LIMITS.version + 50),
    protocolVersion: "p".repeat(Model.LIMITS.protocolVersion + 50)
  },
  aggregate: { state: "syncing", lastCompletedSyncTs: Infinity },
  accounts: Array.from({ length: Model.LIMITS.accounts + 10 }, (_, index) => ({
    id: "i".repeat(Model.LIMITS.identifier + 10),
    host: "<b>cloud</b>\u0000" + index,
    url: "javascript:alert(1)",
    signedOut: "true",
    state: "invented"
  })),
  spaces: Array.from({ length: Model.LIMITS.spaces + 10 }, () => ({
    id: "space",
    accountId: "account",
    name: "<img src=x>" + "n".repeat(Model.LIMITS.display + 10),
    localPath: "relative/path",
    state: "invented",
    stateSource: "invented"
  })),
  activities: Array.from({ length: Model.LIMITS.activities + 10 }, () => ({
    name: "<b>file</b>",
    relativePath: "../../etc/passwd",
    absolutePath: "relative/path",
    action: "invented",
    direction: "invented",
    result: "invented",
    source: "invented",
    detail: "d".repeat(Model.LIMITS.warningMessage + 10)
  })),
  warnings: Array.from({ length: Model.LIMITS.warnings + 10 }, () => ({
    code: "c".repeat(Model.LIMITS.warningCode + 10),
    message: "<b>warning</b>" + "w".repeat(Model.LIMITS.warningMessage + 10)
  })),
  localUsageBytes: -50
}
const bounded = Model.parseStatus(JSON.stringify(hostile))
assert.equal(bounded.ok, true)
assert.equal(bounded.accounts.length, Model.LIMITS.accounts)
assert.equal(bounded.spaces.length, Model.LIMITS.spaces)
assert.equal(bounded.activities.length, Model.LIMITS.activities)
assert.equal(bounded.warnings.length, Model.LIMITS.warnings)
assert.equal(bounded.generatedTs, 0)
assert.equal(bounded.detailsIncluded, false)
assert.equal(bounded.client.state, "unavailable")
assert.equal(bounded.client.running, false)
assert.equal(bounded.client.version.length, Model.LIMITS.version)
assert.equal(bounded.accounts[0].id.length, Model.LIMITS.identifier)
assert.equal(bounded.accounts[0].host, "<b>cloud</b> 0")
assert.equal(bounded.accounts[0].url, "")
assert.equal(bounded.accounts[0].signedOut, false)
assert.equal(bounded.spaces[0].name.length, Model.LIMITS.display)
assert.equal(bounded.spaces[0].localPath, "")
assert.equal(bounded.activities[0].relativePath, "")
assert.equal(bounded.activities[0].absolutePath, "")
assert.equal(bounded.activities[0].action, "update")
assert.equal(bounded.activities[0].direction, "local")
assert.equal(bounded.activities[0].detail.length, Model.LIMITS.warningMessage)
assert.equal(bounded.warnings[0].code.length, Model.LIMITS.warningCode)
assert.equal(bounded.warnings[0].message.length, Model.LIMITS.warningMessage)
assert.equal(bounded.localUsageBytes, 0)

assert.equal(Model.stateLabel("up_to_date"), "Up to date")
assert.equal(Model.stateLabel("made_up"), "Status unknown")
assert.equal(Model.formatBytes(null), "Calculating…")
assert.equal(Model.formatBytes(1500), "1.5 KB")
assert.equal(Model.relativeTime(100, 130000), "Just now")
assert.equal(Model.relativeTime(100, 3700000), "1h ago")
assert.equal(Model.lastCompletedText(0), "Last completed run unavailable")

assert.equal(Model.activityHeading(parsed.activities), "SYNC ACTIVITY")
assert.match(Model.activitySubtitle(parsed.activities[0], parsed.spaces), /^Uploaded · .* · Personal$/)
assert.equal(Model.activityVerb({ result: "error" }), "Failed")
assert.equal(Model.activityVerb({ action: "delete", direction: "download" }), "Deleted locally")

const uri = Model.fileUri("/tmp/100% #question?/café.txt")
assert.equal(uri, "file:///tmp/100%25%20%23question%3F/caf%C3%A9.txt")
assert.equal(Model.fileUri("relative/path"), "")
assert.equal(Model.safeWebUrl("https://cloud.example/path"), "https://cloud.example/path")
assert.equal(Model.safeWebUrl("file:///etc/passwd"), "")
assert.equal(Model.safeWebUrl("https://cloud.example/ bad"), "")
assert.equal(Model.safeWebUrl("https://example/" + "x".repeat(Model.LIMITS.url)), "")

assert.match(Model.barTooltip(parsed, false), /^OpenCloud · Syncing · Last completed run:/)
assert.equal(Model.barTooltip(parsed, true), "OpenCloud · Refreshing…")

console.log("Model tests passed")
