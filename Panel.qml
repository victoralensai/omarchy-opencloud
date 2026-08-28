import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "victor.opencloud"
  ipcTarget: "victor.opencloud"
  manageIpc: false

  property bool cursorActive: false
  property string selectedKey: ""

  readonly property color foreground: bar ? bar.foreground : Color.foreground
  readonly property color urgent: bar ? bar.urgent : Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property bool needsSetup: service.aggregateState === "not_configured"
    || service.aggregateState === "signed_out"
  readonly property bool headerHasCursor: cursorActive && selectedKey === "control"
  readonly property color iconColor: stateColor(service.effectiveState)
  readonly property color barIconColor: barStateColor(service.effectiveState)
  readonly property string toggleHint: service.clientRunning
    ? "Quit OpenCloud client" : "Start OpenCloud client"

  function stateColor(state) {
    var value = String(state || "unknown")
    if (value === "error" || value === "warning") return urgent
    if (["stopped", "signed_out", "not_installed", "not_configured", "unknown", "excluded"].indexOf(value) >= 0)
      return dim
    return foreground
  }

  function barStateColor(state) {
    var value = String(state || "unknown")
    if (value === "error" || value === "warning") return urgent
    if (["stopped", "signed_out", "not_installed", "not_configured", "unknown", "excluded"].indexOf(value) >= 0)
      return Qt.darker(barForeground, 1.55)
    return barForeground
  }

  function spacesForAccount(accountId) {
    var result = []
    for (var i = 0; i < service.spaces.length; i++)
      if (String(service.spaces[i].accountId || "") === String(accountId || "")) result.push(service.spaces[i])
    return result
  }

  function activityKey(index) {
    return "activity:" + index
  }

  function navigableRows() {
    var rows = []
    if (service.installed) rows.push({ key: "control", kind: "control", value: null })
    if (service.installed && (service.accounts.length === 0 || root.needsSetup))
      rows.push({ key: "setup", kind: "setup", value: null })
    for (var i = 0; i < service.accounts.length; i++) {
      var account = service.accounts[i]
      rows.push({ key: "account:" + account.id, kind: "account", value: account })
      var accountSpaces = spacesForAccount(account.id)
      for (var j = 0; j < accountSpaces.length; j++)
        rows.push({ key: "space:" + accountSpaces[j].id, kind: "space", value: accountSpaces[j] })
    }
    for (var k = 0; k < service.activities.length; k++)
      rows.push({ key: activityKey(k), kind: "activity", value: service.activities[k] })
    return rows
  }

  function selectedRow() {
    var rows = navigableRows()
    for (var i = 0; i < rows.length; i++) if (rows[i].key === selectedKey) return rows[i]
    return null
  }

  function ensureCursor() {
    if (!cursorActive) return
    var rows = navigableRows()
    if (rows.length === 0) {
      selectedKey = ""
      return
    }
    for (var i = 0; i < rows.length; i++) if (rows[i].key === selectedKey) return
    selectedKey = rows[0].key
  }

  function setCursor(key, item) {
    cursorActive = true
    selectedKey = key
    if (item) scrollItemIntoView(item)
  }

  function moveCursor(dx, dy) {
    if (dy === 0) return
    var rows = navigableRows()
    if (rows.length === 0) return
    if (!cursorActive) {
      cursorActive = true
      selectedKey = rows[dy < 0 ? rows.length - 1 : 0].key
      return
    }
    var index = -1
    for (var i = 0; i < rows.length; i++) if (rows[i].key === selectedKey) index = i
    if (index < 0) index = dy < 0 ? rows.length : -1
    index = Math.max(0, Math.min(rows.length - 1, index + dy))
    selectedKey = rows[index].key
  }

  function activateCursor() {
    var row = selectedRow()
    if (!row) return
    if (row.kind === "control") toggleClient()
    else if (row.kind === "setup") service.showClient()
    else if (row.kind === "account") service.openAccount(row.value)
    else if (row.kind === "space") service.openSpace(row.value)
    else if (row.kind === "activity") service.openActivity(row.value)
  }

  function toggleClient() {
    if (service.installed && !service.controlBusy) service.toggleClient()
  }

  function scrollItemIntoView(item) {
    if (!panelFlick || !item) return
    Qt.callLater(function() {
      if (!item) return
      var margin = Style.space(6)
      var point = item.mapToItem(panelFlick.contentItem, 0, 0)
      var top = point.y
      var bottom = top + item.height
      var viewTop = panelFlick.contentY
      var viewBottom = viewTop + panelFlick.height
      var maxY = Math.max(0, panelFlick.contentHeight - panelFlick.height)
      if (top < viewTop + margin) panelFlick.contentY = Math.max(0, top - margin)
      else if (bottom > viewBottom - margin)
        panelFlick.contentY = Math.min(maxY, bottom + margin - panelFlick.height)
    })
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  onOpenedChanged: {
    service.panelOpen = opened
    if (opened) {
      cursorActive = false
      selectedKey = ""
      panelFlick.contentY = 0
      Qt.callLater(function() { keyCatcher.forceActiveFocus() })
    }
  }
  onSelectedKeyChanged: ensureCursor()

  Service {
    id: service
    settings: root.settings
    pluginId: root.moduleName
  }

  Connections {
    target: service
    function onAccountsChanged() { root.ensureCursor() }
    function onSpacesChanged() { root.ensureCursor() }
    function onActivitiesChanged() { root.ensureCursor() }
  }

  IpcHandler {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { service.manualRefresh(); return "ok" }
    function login(): string { service.showClient(); return "ok" }
    function openClient(): string { service.showClient(); return "ok" }
    function startClient(): string { service.startClient(); return "ok" }
    function quitClient(): string { service.quitClient(); return "ok" }
    function status(): string { return service.statusText }
    function statusJson(): string { return service.statusJson }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    tooltipText: Model.barTooltip(service.snapshot, service.refreshing)
    iconComponent: Component {
      Text {
        id: barGlyph
        textFormat: Text.PlainText
        anchors.centerIn: parent
        text: "󰅟"
        color: root.barIconColor
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter

        SequentialAnimation {
          running: service.refreshing || service.syncing || service.desiredClientState === "starting"
          loops: Animation.Infinite
          NumberAnimation { target: barGlyph; property: "opacity"; from: 1.0; to: 0.35; duration: 320; easing.type: Easing.InOutQuad }
          NumberAnimation { target: barGlyph; property: "opacity"; from: 0.35; to: 1.0; duration: 320; easing.type: Easing.InOutQuad }
          onStopped: barGlyph.opacity = 1.0
        }
      }
    }
    onPressed: function(buttonCode) {
      if (buttonCode === Qt.RightButton) service.manualRefresh()
      else if (buttonCode === Qt.MiddleButton) service.showClient()
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(400))
    contentHeight: panel.fittedContentHeight(content.implicitHeight, Style.space(590))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) { root.moveCursor(dx, dy) }
      onActivateRequested: if (root.cursorActive) root.activateCursor()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onTextKey: function(text) {
        if (text === "r" || text === "R") service.manualRefresh()
        else if (text === "o" || text === "O") service.showClient()
        else if (text === "c" || text === "C") root.toggleClient()
      }

      Flickable {
        id: panelFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: content.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: content
          width: panelFlick.width
          spacing: Style.space(12)

          Item {
            id: header
            width: parent.width
            implicitHeight: hero.implicitHeight
            readonly property bool ringVisible: root.headerHasCursor
            readonly property bool clientOn: service.clientRunning
            readonly property bool controlBusy: service.controlBusy
            readonly property string hint: root.toggleHint
            function focusControl() { root.setCursor("control", header) }
            function toggleControl() { root.toggleClient() }

            PanelHero {
              id: hero
              width: parent.width
              title: "OpenCloud"
              meta: service.checked ? service.statusText : "Checking…"
              detail: service.spaces.length > 0 ? service.spaces.length + (service.spaces.length === 1 ? " space" : " spaces") : ""
              foreground: root.foreground
              fontFamily: root.fontFamily
              iconOpacity: service.installed ? 1.0 : 0.55
              iconComponent: Component {
                Text {
                  textFormat: Text.PlainText
                  text: "󰅟"
                  color: root.iconColor
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.display
                }
              }
              trailingControl: Component {
                ToggleSwitch {
                  id: clientSwitch
                  visible: service.installed
                  checked: header.clientOn
                  busy: header.controlBusy
                  hasCursor: header.ringVisible
                  foreground: hero.foreground
                  onHovered: function(hovered) { if (hovered) header.focusControl() }
                  onToggled: header.toggleControl()

                  PanelToolTip {
                    visible: clientSwitch.containsMouse
                    text: header.hint
                    contentItem.textFormat: Text.PlainText
                    fontFamily: hero.fontFamily
                  }
                }
              }
            }
          }

          Text {
            textFormat: Text.PlainText
            visible: service.actionStatus !== "" || service.lastError !== ""
              || (service.warnings.length > 0 && service.accounts.length > 0)
            width: parent.width
            text: service.lastError !== "" ? service.lastError
              : (service.actionStatus !== "" ? service.actionStatus : Model.warningMessage(service.warnings))
            color: service.lastError !== "" || ["warning", "error"].indexOf(service.effectiveState) >= 0
              ? root.urgent : root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            wrapMode: Text.WordWrap
          }

          SetupRow {
            visible: !service.checked || !service.installed || service.accounts.length === 0 || root.needsSetup
            width: parent.width
          }

          Column {
            visible: service.accounts.length > 0
            width: parent.width
            spacing: Style.spacing.labelGap

            InfoPair {
              label: "Stored locally"
              value: Model.formatBytes(service.localUsageBytes < 0 ? null : service.localUsageBytes)
            }
            InfoPair {
              label: "Last completed run"
              value: service.lastCompletedSyncTs > 0 ? Model.relativeTime(service.lastCompletedSyncTs) : "Unavailable"
            }
          }

          RowLayout {
            visible: service.installed
            width: parent.width

            PanelActionButton {
              id: refreshButton
              iconText: service.refreshing ? "󰑐" : "󰑓"
              tooltipText: service.refreshing ? "Refreshing…"
                : "Refresh · " + Model.lastCompletedText(service.lastCompletedSyncTs)
              foreground: root.foreground
              fontFamily: root.fontFamily
              enabled: !service.refreshing
              onClicked: service.manualRefresh()

              SequentialAnimation {
                running: service.refreshing
                loops: Animation.Infinite
                NumberAnimation { target: refreshButton; property: "opacity"; from: 1.0; to: 0.35; duration: 300; easing.type: Easing.InOutQuad }
                NumberAnimation { target: refreshButton; property: "opacity"; from: 0.35; to: 1.0; duration: 300; easing.type: Easing.InOutQuad }
                onStopped: refreshButton.opacity = 1.0
              }
            }

            Item { Layout.fillWidth: true }

            PanelActionButton {
              iconText: "󰋜"
              tooltipText: "Open OpenCloud"
              foreground: root.foreground
              fontFamily: root.fontFamily
              onClicked: service.showClient()
            }
          }

          PanelSeparator {
            visible: service.accounts.length > 0
            foreground: root.foreground
          }

          Column {
            visible: service.accounts.length > 0
            width: parent.width
            spacing: Style.space(8)

            PanelSectionHeader {
              text: "ACCOUNTS & SPACES"
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            Repeater {
              model: service.accounts

              Column {
                id: accountGroup
                required property var modelData
                width: parent.width
                spacing: Style.space(5)

                AccountRow {
                  width: accountGroup.width
                  account: accountGroup.modelData
                }

                Repeater {
                  model: root.spacesForAccount(accountGroup.modelData.id)
                  SpaceRow {
                    required property var modelData
                    width: accountGroup.width
                    space: modelData
                  }
                }
              }
            }
          }

          PanelSeparator {
            visible: service.accounts.length > 0
            foreground: root.foreground
          }

          Column {
            visible: service.accounts.length > 0
            width: parent.width
            spacing: Style.space(8)

            PanelSectionHeader {
              text: Model.activityHeading(service.activities)
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            Text {
              textFormat: Text.PlainText
              visible: service.activities.length === 0
              width: parent.width
              text: service.spaces.length === 0 ? "No sync spaces configured." : "No sync activity recorded yet."
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              horizontalAlignment: Text.AlignHCenter
            }

            Column {
              visible: service.activities.length > 0
              width: parent.width
              spacing: Style.space(6)

              Repeater {
                model: service.activities
                ActivityRow {
                  required property var modelData
                  required property int index
                  width: parent.width
                  activity: modelData
                  rowIndex: index
                }
              }
            }
          }
        }
      }
    }
  }

  component SetupRow: CursorSurface {
    id: setupRow

    hasCursor: root.cursorActive && root.selectedKey === "setup"
    foreground: root.foreground
    implicitHeight: setupContent.implicitHeight + Style.spacing.rowPaddingX
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(setupRow)

    readonly property bool actionable: service.checked && service.installed
    readonly property string heading: !service.checked ? "Checking OpenCloud…"
      : (!service.installed ? "OpenCloud Desktop is not installed"
        : (service.aggregateState === "signed_out" ? "Reconnect OpenCloud" : "Connect an OpenCloud account"))
    readonly property string detail: !service.checked ? "Reading local client state"
      : (!service.installed ? "Install with: omarchy pkg add opencloud-desktop"
        : "Open the official OpenCloud setup")

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      enabled: setupRow.actionable
      cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: root.setCursor("setup", setupRow)
      onClicked: service.showClient()
    }

    RowLayout {
      id: setupContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        textFormat: Text.PlainText
        text: service.installed ? "󰒓" : "󰅙"
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.heading
      }

      ColumnLayout {
        Layout.fillWidth: true
        spacing: Style.space(1)
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: setupRow.heading
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: setupRow.detail
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }

      PanelActionButton {
        visible: setupRow.actionable
        iconText: "󰌋"
        foreground: root.foreground
        fontFamily: root.fontFamily
        onClicked: service.showClient()
      }
    }
  }

  component AccountRow: CursorSurface {
    id: accountRow
    property var account: null
    readonly property string key: "account:" + String(account && account.id || "")
    readonly property string state: String(account && account.state || "unknown")

    hasCursor: root.cursorActive && root.selectedKey === key
    foreground: root.foreground
    implicitHeight: accountContent.implicitHeight + Style.spacing.rowPaddingX
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(accountRow)

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Model.safeWebUrl(accountRow.account && accountRow.account.url) !== ""
        ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: root.setCursor(accountRow.key, accountRow)
      onClicked: service.openAccount(accountRow.account)
    }

    RowLayout {
      id: accountContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        textFormat: Text.PlainText
        text: "󰖟"
        color: root.stateColor(accountRow.state)
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
      }
      ColumnLayout {
        Layout.fillWidth: true
        spacing: Style.space(1)
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: String(accountRow.account && accountRow.account.host || "OpenCloud")
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          font.bold: true
          elide: Text.ElideRight
        }
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: Model.stateLabel(accountRow.state)
          color: root.stateColor(accountRow.state)
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
      PanelActionButton {
        iconText: "󰖟"
        tooltipText: "Open account server"
        foreground: root.foreground
        fontFamily: root.fontFamily
        enabled: Model.safeWebUrl(accountRow.account && accountRow.account.url) !== ""
        onClicked: service.openAccount(accountRow.account)
      }
    }
  }

  component SpaceRow: CursorSurface {
    id: spaceRow
    property var space: null
    readonly property string key: "space:" + String(space && space.id || "")
    readonly property string state: String(space && space.state || "unknown")

    hasCursor: root.cursorActive && root.selectedKey === key
    foreground: root.foreground
    implicitHeight: spaceContent.implicitHeight + Style.spacing.rowPaddingX
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(spaceRow)

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: spaceRow.space && spaceRow.space.exists ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: root.setCursor(spaceRow.key, spaceRow)
      onClicked: service.openSpace(spaceRow.space)
    }

    RowLayout {
      id: spaceContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(22)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        textFormat: Text.PlainText
        text: Model.stateGlyph(spaceRow.state)
        color: root.stateColor(spaceRow.state)
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
      }
      ColumnLayout {
        Layout.fillWidth: true
        spacing: Style.space(1)
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: String(spaceRow.space && spaceRow.space.name || "Sync space")
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: Model.stateLabel(spaceRow.state) + " · "
            + (Number(spaceRow.space && spaceRow.space.lastCompletedSyncTs || 0) > 0
              ? Model.relativeTime(spaceRow.space.lastCompletedSyncTs) : "No completed run")
          color: root.stateColor(spaceRow.state)
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
      Text {
        textFormat: Text.PlainText
        visible: spaceRow.space && spaceRow.space.localUsageBytes !== null
          && spaceRow.space.localUsageBytes !== undefined
        text: visible ? Model.formatBytes(spaceRow.space.localUsageBytes) : ""
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }
    }
  }

  component ActivityRow: CursorSurface {
    id: activityRow
    property var activity: null
    property int rowIndex: 0
    readonly property string key: root.activityKey(rowIndex)
    readonly property bool attention: activity && (activity.result === "error" || activity.result === "conflict")

    hasCursor: root.cursorActive && root.selectedKey === key
    foreground: root.foreground
    implicitHeight: activityContent.implicitHeight + Style.spacing.rowPaddingX
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(activityRow)

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: activityRow.activity && activityRow.activity.absolutePath
        ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: root.setCursor(activityRow.key, activityRow)
      onClicked: service.openActivity(activityRow.activity)
    }

    RowLayout {
      id: activityContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        textFormat: Text.PlainText
        text: Model.activityGlyph(activityRow.activity)
        color: activityRow.attention ? root.urgent : root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.icon
      }
      ColumnLayout {
        Layout.fillWidth: true
        spacing: Style.space(1)
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: String(activityRow.activity && activityRow.activity.name || "Activity")
          color: activityRow.attention ? root.urgent : root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }
        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: Model.activitySubtitle(activityRow.activity, service.spaces)
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
        Text {
          textFormat: Text.PlainText
          visible: String(activityRow.activity && activityRow.activity.detail || "") !== ""
          Layout.fillWidth: true
          text: String(activityRow.activity && activityRow.activity.detail || "")
          color: root.urgent
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }
  }

  component InfoPair: Row {
    property string label: ""
    property string value: ""
    width: parent.width
    spacing: Style.space(8)

    Text {
      textFormat: Text.PlainText
      text: parent.label
      color: root.foreground
      opacity: 0.6
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }
    Item {
      width: Math.max(0, parent.width - parent.children[0].implicitWidth
        - parent.children[2].implicitWidth - parent.spacing * 2)
      height: 1
    }
    Text {
      textFormat: Text.PlainText
      text: parent.value
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      elide: Text.ElideRight
    }
  }
}
