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

assert.match(Model.barTooltip(parsed, false), /^OpenCloud · Syncing · Last completed run:/)
assert.equal(Model.barTooltip(parsed, true), "OpenCloud · Refreshing…")

console.log("Model tests passed")
