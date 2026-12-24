"""Activity log: live, filterable event table with CSV / JSON export."""

from __future__ import annotations

import csv
import json
from collections import deque
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from screenwatcher.core.events import ActivityEvent, EventKind
from screenwatcher.ui.controller import AppController
from screenwatcher.ui.widgets import button, label, page_header

Index = QModelIndex | QPersistentModelIndex
MAX_EVENTS = 10_000
COLUMNS = [
    "Time",
    "Type",
    "Keyword",
    "Detected text",
    "Confidence",
    "Coordinates",
    "Action",
    "Latency",
    "Message",
]
EXPORT_FIELDS = [
    "timestamp",
    "kind",
    "rule_name",
    "keyword",
    "detected_text",
    "confidence",
    "x",
    "y",
    "action",
    "latency_ms",
    "message",
]
KIND_COLORS = {
    EventKind.ERROR: "#ef4444",
    EventKind.WARNING: "#f59e0b",
    EventKind.CLICK: "#22c55e",
    EventKind.DRY_RUN: "#38bdf8",
    EventKind.DETECTION: "#a78bfa",
    EventKind.SKIPPED: "#f59e0b",
}
FILTERS = {
    "All events": None,
    "Detections": {EventKind.DETECTION},
    "Clicks": {EventKind.CLICK, EventKind.DRY_RUN},
    "Skipped clicks": {EventKind.SKIPPED},
    "Warnings & errors": {EventKind.WARNING, EventKind.ERROR},
    "Errors": {EventKind.ERROR},
}


class ActivityModel(QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self._events: deque[ActivityEvent] = deque()

    @property
    def events(self) -> list[ActivityEvent]:
        return list(self._events)

    def append(self, event: ActivityEvent) -> None:
        if len(self._events) >= MAX_EVENTS:
            self.beginRemoveRows(QModelIndex(), 0, 0)
            self._events.popleft()
            self.endRemoveRows()
        row = len(self._events)
        self.beginInsertRows(QModelIndex(), row, row)
        self._events.append(event)
        self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._events.clear()
        self.endResetModel()

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._events)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def event_at(self, row: int) -> ActivityEvent:
        return self._events[row]

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        event = self._events[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return event.timestamp.strftime("%H:%M:%S.%f")[:-3]
            if column == 1:
                return event.kind.value.replace("_", " ")
            if column == 2:
                return event.rule_name or event.keyword
            if column == 3:
                return event.detected_text
            if column == 4:
                return "" if event.confidence is None else f"{event.confidence:.0f}%"
            if column == 5:
                return "" if event.x is None or event.y is None else f"({event.x:.0f}, {event.y:.0f})"
            if column == 6:
                return event.action
            if column == 7:
                return "" if event.latency_ms is None else f"{event.latency_ms:.0f} ms"
            return event.message
        if role == Qt.ItemDataRole.ForegroundRole and column == 1:
            color = KIND_COLORS.get(event.kind)
            return QColor(color) if color else None
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{event.timestamp.isoformat(timespec='milliseconds')}\n{event.message}"
        if role == Qt.ItemDataRole.UserRole:
            return event.kind.value
        return None


class ActivityFilter(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.kinds: set[EventKind] | None = None
        self.text = ""

    def set_filter(self, kinds: set[EventKind] | None, text: str) -> None:
        if hasattr(self, "beginFilterChange"):  # Qt >= 6.10
            self.beginFilterChange()
            self.kinds = kinds
            self.text = text.casefold().strip()
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:  # pragma: no cover - older Qt
            self.kinds = kinds
            self.text = text.casefold().strip()
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: Index) -> bool:
        model = self.sourceModel()
        assert isinstance(model, ActivityModel)
        event = model.event_at(source_row)
        if self.kinds is not None and event.kind not in self.kinds:
            return False
        if self.text:
            haystack = " ".join(
                (event.message, event.rule_name, event.keyword, event.detected_text, event.action)
            )
            return self.text in haystack.casefold()
        return True


def export_events(events: list[ActivityEvent], path: Path) -> None:
    rows = [event.to_dict() for event in events]
    if path.suffix.lower() == ".json":
        path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPORT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


class ActivityLogPage(QWidget):
    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.setObjectName("Page")
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        root.addWidget(
            page_header("Activity log", "Every detection, click, skipped click and error from this session.")
        )

        bar = QHBoxLayout()
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(list(FILTERS))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setClearButtonEnabled(True)
        self.autoscroll = QCheckBox("Auto-scroll")
        self.autoscroll.setChecked(True)
        self.count_label = label("", "muted")
        clear = button("Clear")
        export_csv = button("Export CSV…")
        export_json = button("Export JSON…")
        bar.addWidget(self.filter_combo)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.autoscroll)
        bar.addWidget(self.count_label)
        bar.addWidget(clear)
        bar.addWidget(export_csv)
        bar.addWidget(export_json)
        root.addLayout(bar)

        self.model = ActivityModel()
        self.proxy = ActivityFilter()
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for column, width in enumerate((96, 80, 130, 200, 96, 110, 140, 76)):
            self.table.setColumnWidth(column, width)
        root.addWidget(self.table, 1)

        self.filter_combo.currentTextChanged.connect(self._apply_filter)
        self.search.textChanged.connect(self._apply_filter)
        clear.clicked.connect(self.clear)
        export_csv.clicked.connect(lambda: self._export("csv"))
        export_json.clicked.connect(lambda: self._export("json"))
        controller.activity.connect(self.add_event)
        self._update_count()

    def add_event(self, event: ActivityEvent) -> None:
        self.model.append(event)
        self._update_count()
        if self.autoscroll.isChecked() and self.isVisible():
            self.table.scrollToBottom()

    def clear(self) -> None:
        self.model.clear()
        self._update_count()

    def _apply_filter(self) -> None:
        self.proxy.set_filter(FILTERS[self.filter_combo.currentText()], self.search.text())
        self._update_count()

    def _update_count(self) -> None:
        self.count_label.setText(f"{self.proxy.rowCount()} / {self.model.rowCount()}")

    def visible_events(self) -> list[ActivityEvent]:
        events = []
        for row in range(self.proxy.rowCount()):
            source = self.proxy.mapToSource(self.proxy.index(row, 0))
            events.append(self.model.event_at(source.row()))
        return events

    def _export(self, fmt: str) -> None:
        filters = "CSV files (*.csv)" if fmt == "csv" else "JSON files (*.json)"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export activity log", f"screenwatcher-activity.{fmt}", filters
        )
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != f".{fmt}":
            target = target.with_suffix(f".{fmt}")
        try:
            export_events(self.visible_events(), target)
        except OSError as exc:
            QMessageBox.critical(self, "Export failed", str(exc))
