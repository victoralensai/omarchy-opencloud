import QtQuick
import Quickshell
import Quickshell.Io
import "Model.js" as Model

Item {
  id: root

  property var settings: ({})
  property string pluginId: "victor.opencloud"
  property bool panelOpen: false
  property var snapshot: Model.defaultSnapshot()
  property bool refreshing: false
  property bool polling: statusProcess.running
  property bool manualRequestActive: false
  property bool followupDetails: false
  property bool statusTimedOut: false
  property bool statusOutputExceeded: false
  property bool quitTimedOut: false
  property string currentMode: "status"
  property string desiredClientState: ""
  property string actionStatus: ""
  property string lastError: ""

  readonly property bool installed: snapshot.installed === true
  readonly property string clientState: String(snapshot.client && snapshot.client.state || "unavailable")
  readonly property string aggregateState: String(snapshot.aggregate && snapshot.aggregate.state || "unknown")
  readonly property string effectiveState: desiredClientState !== "" ? desiredClientState : aggregateState
  readonly property bool clientRunning: desiredClientState === "starting"
    || (desiredClientState !== "stopping" && snapshot.client && snapshot.client.running === true)
  readonly property bool checked: Number(snapshot.generatedTs || 0) > 0
  readonly property bool syncing: aggregateState === "syncing"
  readonly property var accounts: Array.isArray(snapshot.accounts) ? snapshot.accounts : []
  readonly property var spaces: Array.isArray(snapshot.spaces) ? snapshot.spaces : []
  readonly property var activities: Array.isArray(snapshot.activities) ? snapshot.activities : []
  readonly property var warnings: Array.isArray(snapshot.warnings) ? snapshot.warnings : []
  readonly property double localUsageBytes: snapshot.localUsageBytes === null
    || snapshot.localUsageBytes === undefined ? -1 : Number(snapshot.localUsageBytes)
  readonly property double lastCompletedSyncTs: Number(snapshot.aggregate && snapshot.aggregate.lastCompletedSyncTs || 0)
  readonly property string statusText: Model.stateLabel(effectiveState)
  readonly property string statusJson: JSON.stringify(snapshot)
  readonly property bool busy: statusProcess.running || quitProcess.running || desiredClientState !== ""
  readonly property bool controlBusy: quitProcess.running || desiredClientState !== ""
  readonly property int maxStatusOutputBytes: 2 * 1024 * 1024
  readonly property int maxStatusErrorBytes: 64 * 1024
  readonly property int refreshIntervalSec: Math.max(10, Math.min(3600,
    parseInt(settings.refreshIntervalSec || 60, 10)))
  readonly property int pollIntervalMs: panelOpen || syncing || desiredClientState !== ""
    ? 5000 : refreshIntervalSec * 1000
  readonly property string helperPath: Quickshell.env("HOME")
    + "/.config/omarchy/plugins/" + pluginId + "/status.py"

  function mergeSnapshot(parsed) {
    if (parsed.detailsIncluded !== true && snapshot) {
      if (parsed.localUsageBytes === null || parsed.localUsageBytes === undefined)
        parsed.localUsageBytes = snapshot.localUsageBytes
      var oldSpaces = Array.isArray(snapshot.spaces) ? snapshot.spaces : []
      for (var i = 0; i < parsed.spaces.length; i++) {
        if (parsed.spaces[i].localUsageBytes !== null
            && parsed.spaces[i].localUsageBytes !== undefined) continue
        for (var j = 0; j < oldSpaces.length; j++) {
          if (String(parsed.spaces[i].id || "") === String(oldSpaces[j].id || "")) {
            parsed.spaces[i].localUsageBytes = oldSpaces[j].localUsageBytes
            break
          }
        }
      }
    }
    snapshot = parsed
    if (desiredClientState === "starting" && clientState === "running") {
      desiredClientState = ""
      actionStatus = "OpenCloud started"
      settleTimer.stop()
      messageTimer.restart()
    } else if (desiredClientState === "stopping" && clientState === "stopped") {
      desiredClientState = ""
      actionStatus = "OpenCloud quit"
      settleTimer.stop()
      messageTimer.restart()
    }
  }

  function runRefresh(details, manual) {
    if (manual) {
      manualRequestActive = true
      refreshing = true
      actionStatus = "Refreshing…"
      lastError = ""
      refreshHold.restart()
    }
    if (statusProcess.running) {
      if (details) followupDetails = true
      return
    }
    currentMode = details ? "details" : "status"
    statusTimedOut = false
    statusOutputExceeded = false
    statusProcess.command = [
      "python3", helperPath,
      "--mode", currentMode,
      "--limit", "25"
    ]
    statusProcess.running = true
    statusTimeout.interval = details ? 15000 : 3000
    statusTimeout.restart()
  }

  function poll() {
    runRefresh(false, false)
  }

  function refreshDetails(manual) {
    runRefresh(true, manual === true)
  }

  function manualRefresh() {
    refreshDetails(true)
  }

  function finishManualRefresh(success) {
    if (!manualRequestActive || statusProcess.running || refreshHold.running || followupDetails) return
    manualRequestActive = false
    refreshing = false
    if (success) actionStatus = "Updated"
    messageTimer.restart()
  }

  function showClient() {
    if (!installed) {
      lastError = "Install opencloud-desktop first"
      messageTimer.restart()
      return
    }
    actionStatus = accounts.length === 0 ? "Opening OpenCloud setup…" : "Opening OpenCloud…"
    lastError = ""
    Quickshell.execDetached(["uwsm-app", "--", "opencloud", "--showsettings"])
    if (clientState !== "running") beginSettle("starting")
    messageTimer.restart()
  }

  function startClient() {
    if (!installed || desiredClientState !== "") return
    lastError = ""
    actionStatus = "Starting OpenCloud…"
    Quickshell.execDetached(["uwsm-app", "--", "opencloud"])
    beginSettle("starting")
  }

  function quitClient() {
    if (!installed || quitProcess.running || desiredClientState !== "") return
    lastError = ""
    actionStatus = "Quitting OpenCloud…"
    desiredClientState = "stopping"
    quitTimedOut = false
    quitProcess.command = ["opencloud", "--quit"]
    quitProcess.running = true
    quitTimeout.restart()
  }

  function toggleClient() {
    if (clientRunning) quitClient()
    else startClient()
  }

  function beginSettle(target) {
    desiredClientState = target
    settleTimer.ticks = 0
    settleTimer.restart()
    poll()
  }

  function openAccount(account) {
    var url = Model.safeWebUrl(account && account.url)
    if (url === "") {
      lastError = "This account URL cannot be opened"
      messageTimer.restart()
      return
    }
    Quickshell.execDetached(["uwsm-app", "--", "xdg-open", url])
  }

  function parentPath(path) {
    var value = String(path || "")
    var slash = value.lastIndexOf("/")
    return slash > 0 ? value.slice(0, slash) : value
  }

  function openSpace(space) {
    if (!space || !space.localPath) return
    var uri = Model.fileUri(String(space.localPath))
    if (uri !== "") Quickshell.execDetached(["uwsm-app", "--", "xdg-open", uri])
  }

  function openActivity(activity) {
    if (!activity || !activity.absolutePath) return
    var path = String(activity.absolutePath)
    if (activity.action === "delete" || activity.result === "error") {
      var folderUri = Model.fileUri(parentPath(path))
      if (folderUri !== "") Quickshell.execDetached(["uwsm-app", "--", "xdg-open", folderUri])
      return
    }
    var uri = Model.fileUri(path)
    if (uri !== "") Quickshell.execDetached(["uwsm-app", "--", "nautilus", "--select", uri])
  }

  onPanelOpenChanged: if (panelOpen) refreshDetails(false)

  Timer {
    id: pollTimer
    interval: root.pollIntervalMs
    repeat: true
    running: true
    triggeredOnStart: true
    onTriggered: root.poll()
  }

  Timer {
    interval: 600000
    repeat: true
    running: true
    onTriggered: root.refreshDetails(false)
  }

  Timer {
    id: settleTimer
    interval: 1500
    repeat: true
    property int ticks: 0
    onTriggered: {
      ticks += 1
      root.poll()
      // OpenCloud can need more than 30 seconds after login before its local
      // socket starts answering, even though the process is already healthy.
      var limit = root.desiredClientState === "stopping" ? 7 : 30
      if (ticks >= limit) {
        stop()
        var action = root.desiredClientState === "stopping" ? "quit" : "start"
        var processIsRunning = root.snapshot.client
          && root.snapshot.client.running === true
        root.desiredClientState = ""
        root.actionStatus = ""
        root.lastError = action === "start" && processIsRunning
          ? "OpenCloud started; sync status is still becoming available"
          : "OpenCloud did not " + action + " in time"
        messageTimer.restart()
      }
    }
  }

  Timer {
    id: refreshHold
    interval: 650
    onTriggered: root.finishManualRefresh(root.lastError === "")
  }

  Timer {
    id: statusTimeout
    interval: 3000
    onTriggered: {
      if (!statusProcess.running) return
      root.statusTimedOut = true
      statusProcess.running = false
      root.lastError = root.currentMode === "details"
        ? "OpenCloud detail scan timed out; showing cached data"
        : "OpenCloud status check timed out"
      root.actionStatus = ""
      root.followupDetails = false
      root.finishManualRefresh(false)
      messageTimer.restart()
    }
  }

  Timer {
    id: quitTimeout
    interval: 8000
    onTriggered: {
      if (!quitProcess.running) return
      root.quitTimedOut = true
      quitProcess.running = false
      root.desiredClientState = ""
      root.actionStatus = ""
      root.lastError = "OpenCloud did not respond to the quit request"
      messageTimer.restart()
    }
  }

  Timer {
    id: messageTimer
    interval: 3000
    onTriggered: root.actionStatus = ""
  }

  Process {
    id: statusProcess
    command: []
    stdout: StdioCollector {
      id: statusOutput
      waitForEnd: true
      onDataChanged: {
        if (data.byteLength <= root.maxStatusOutputBytes || root.statusOutputExceeded) return
        root.statusOutputExceeded = true
        if (statusProcess.running) statusProcess.running = false
      }
    }
    stderr: StdioCollector {
      id: statusError
      waitForEnd: true
      onDataChanged: {
        if (data.byteLength <= root.maxStatusErrorBytes || root.statusOutputExceeded) return
        root.statusOutputExceeded = true
        if (statusProcess.running) statusProcess.running = false
      }
    }
    onExited: function(exitCode) {
      statusTimeout.stop()
      if (root.statusTimedOut) {
        root.statusTimedOut = false
        return
      }
      if (root.statusOutputExceeded
          || statusOutput.data.byteLength > root.maxStatusOutputBytes
          || statusError.data.byteLength > root.maxStatusErrorBytes) {
        root.statusOutputExceeded = false
        root.lastError = "OpenCloud status response exceeded the safe size limit"
        root.actionStatus = ""
        root.followupDetails = false
        root.finishManualRefresh(false)
        messageTimer.restart()
        return
      }
      var parsed = Model.parseStatus(statusOutput.text)
      if (exitCode !== 0 || !parsed.ok) {
        root.lastError = parsed.error || "Could not read OpenCloud status"
        root.actionStatus = ""
      } else {
        root.mergeSnapshot(parsed)
        root.lastError = ""
      }
      if (root.followupDetails && root.currentMode !== "details") {
        root.followupDetails = false
        Qt.callLater(function() { root.runRefresh(true, false) })
        return
      }
      root.followupDetails = false
      root.finishManualRefresh(exitCode === 0 && parsed.ok)
    }
  }

  Process {
    id: quitProcess
    command: []
    stdout: StdioCollector { waitForEnd: true }
    stderr: StdioCollector { waitForEnd: true }
    onExited: function(exitCode) {
      quitTimeout.stop()
      if (root.quitTimedOut) {
        root.quitTimedOut = false
        return
      }
      if (exitCode !== 0) {
        root.desiredClientState = ""
        root.actionStatus = ""
        root.lastError = "OpenCloud could not be quit"
        messageTimer.restart()
        return
      }
      settleTimer.ticks = 0
      settleTimer.restart()
      root.poll()
    }
  }
}
