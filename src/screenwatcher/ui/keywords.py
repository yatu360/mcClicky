"""Keyword rules page: table of rules with add/edit/duplicate/delete/reorder."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from screenwatcher.core.monitor import PreviewSnapshot
from screenwatcher.models.keyword import KeywordRule, MatchMode, TriggerMode
from screenwatcher.models.profile import Profile
from screenwatcher.ui.controller import AppController
from screenwatcher.ui.rule_editor import RuleEditorDialog
from screenwatcher.ui.widgets import button, label, page_header

Index = QModelIndex | QPersistentModelIndex
COLUMNS = ["On", "#", "Name", "Pattern", "Match", "Trigger", "Action", "Cooldown"]


def describe_match(rule: KeywordRule) -> str:
    if rule.match_mode is MatchMode.TEMPLATE:
        return f"Template ≥ {rule.template_threshold:.0%}"
    parts = [rule.match_mode.label]
    parts.append("Aa" if rule.case_sensitive else "aA")
    if rule.fuzzy:
        parts.append(f"fuzzy {rule.fuzzy_threshold:.0%}")
    if rule.min_confidence is not None:
        parts.append(f"≥{rule.min_confidence:.0f}%")
    return " · ".join(parts)


def describe_action(rule: KeywordRule) -> str:
    if rule.trigger is TriggerMode.DETECTION_ONLY:
        return "Log only"
    action = rule.action
    text = action.click_type.label
    if action.offset_x or action.offset_y:
        text += f" ({action.offset_x:+d}, {action.offset_y:+d})"
    if action.delay_ms:
        text += f" after {action.delay_ms} ms"
    return text


class RuleTableModel(QAbstractTableModel):
    def __init__(self, on_toggle: Callable[[str, bool], None]) -> None:
        super().__init__()
        self._rules: list[KeywordRule] = []
        self._on_toggle = on_toggle

    def set_rules(self, rules: list[KeywordRule]) -> None:
        self.beginResetModel()
        self._rules = list(rules)
        self.endResetModel()

    def rule_at(self, row: int) -> KeywordRule | None:
        return self._rules[row] if 0 <= row < len(self._rules) else None

    def rowCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rules)

    def columnCount(self, parent: Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def flags(self, index: Index) -> Qt.ItemFlag:
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == 0:
            base |= Qt.ItemFlag.ItemIsUserCheckable
        return base

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole):
        rule = self.rule_at(index.row())
        if rule is None:
            return None
        column = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            return Qt.CheckState.Checked if rule.enabled else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            return {
                1: str(rule.priority),
                2: rule.display_name,
                3: rule.pattern if rule.match_mode is not MatchMode.TEMPLATE else (rule.template_path or ""),
                4: describe_match(rule),
                5: rule.trigger.label,
                6: describe_action(rule),
                7: f"{rule.action.cooldown_ms} ms",
            }.get(column)
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{rule.display_name}\nPattern: {rule.pattern}\n{describe_match(rule)}\n{describe_action(rule)}"
        if role == Qt.ItemDataRole.ForegroundRole and not rule.enabled:
            from PySide6.QtGui import QColor

            return QColor("#8b93a3")
        return None

    def setData(self, index: Index, value: object, role: int = Qt.ItemDataRole.EditRole) -> bool:
        rule = self.rule_at(index.row())
        if rule is None or index.column() != 0 or role != Qt.ItemDataRole.CheckStateRole:
            return False
        enabled = Qt.CheckState(value) == Qt.CheckState.Checked if not isinstance(value, bool) else value
        self._on_toggle(rule.id, bool(enabled))
        return True


class KeywordsPage(QWidget):
    def __init__(
        self, controller: AppController, snapshot_provider: Callable[[], PreviewSnapshot | None]
    ) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.controller = controller
        self._snapshot_provider = snapshot_provider
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        root.addWidget(
            page_header(
                "Keyword rules",
                "Rules are checked in priority order (1 = highest). When several keywords are visible, only the "
                "highest-priority one is clicked; the screen is re-read before the next action.",
            )
        )

        toolbar = QHBoxLayout()
        self.add_button = button("+  Add rule", "primary")
        self.edit_button = button("Edit…")
        self.duplicate_button = button("Duplicate")
        self.delete_button = button("Delete")
        self.up_button = button("↑  Higher priority")
        self.down_button = button("↓  Lower priority")
        for widget in (self.add_button, self.edit_button, self.duplicate_button, self.delete_button):
            toolbar.addWidget(widget)
        toolbar.addStretch(1)
        toolbar.addWidget(self.up_button)
        toolbar.addWidget(self.down_button)
        root.addLayout(toolbar)

        self.model = RuleTableModel(self._toggle_rule)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda _index: self._edit())
        self.table.selectionModel().selectionChanged.connect(self._sync_buttons)
        root.addWidget(self.table, 1)
        self.empty_hint = label(
            "No rules yet. Click “Add rule” and enter a keyword or phrase to watch for.", "muted", wrap=True
        )
        root.addWidget(self.empty_hint)

        self.add_button.clicked.connect(self._add)
        self.edit_button.clicked.connect(self._edit)
        self.duplicate_button.clicked.connect(self._duplicate)
        self.delete_button.clicked.connect(self._delete)
        self.up_button.clicked.connect(lambda: self._move(-1))
        self.down_button.clicked.connect(lambda: self._move(1))
        controller.profileChanged.connect(self._on_profile)
        self._on_profile(controller.profile)

    # ------------------------------------------------------------------ helpers
    def _selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _sync_buttons(self) -> None:
        row = self._selected_row()
        count = self.model.rowCount()
        has = row >= 0
        for widget in (self.edit_button, self.duplicate_button, self.delete_button):
            widget.setEnabled(has)
        self.up_button.setEnabled(has and row > 0)
        self.down_button.setEnabled(has and row < count - 1)

    def _on_profile(self, profile: Profile) -> None:
        row = self._selected_row()
        selected = self.model.rule_at(row).id if row >= 0 and self.model.rule_at(row) else None
        self.model.set_rules(profile.rules)
        self.empty_hint.setVisible(not profile.rules)
        if selected is not None:
            for index, rule in enumerate(profile.rules):
                if rule.id == selected:
                    self.table.selectRow(index)
        self._sync_buttons()

    def _commit(self, rules: list[KeywordRule], select_id: str | None = None) -> None:
        profile = self.controller.profile.reordered(rules)
        self.controller.update_profile(profile)
        if select_id is not None:
            for index, rule in enumerate(profile.rules):
                if rule.id == select_id:
                    self.table.selectRow(index)

    def _toggle_rule(self, rule_id: str, enabled: bool) -> None:
        rules = [
            r.model_copy(update={"enabled": enabled}) if r.id == rule_id else r
            for r in self.controller.profile.rules
        ]
        self._commit(rules, rule_id)

    # ------------------------------------------------------------------ actions
    def _dialog(self, rule: KeywordRule | None) -> KeywordRule | None:
        dialog = RuleEditorDialog(
            rule,
            default_cooldown_ms=self.controller.profile.clicks.default_cooldown_ms,
            snapshot_provider=self._snapshot_provider,
            parent=self,
        )
        dialog.exec()
        return dialog.result_rule

    def add_rule(self) -> None:
        self._add()

    def _add(self) -> None:
        rule = self._dialog(None)
        if rule is None:
            return
        rules = [*self.controller.profile.rules, rule]
        self._commit(rules, rule.id)

    def _edit(self) -> None:
        rule = self.model.rule_at(self._selected_row())
        if rule is None:
            return
        updated = self._dialog(rule)
        if updated is None:
            return
        rules = [updated if r.id == rule.id else r for r in self.controller.profile.rules]
        self._commit(rules, updated.id)

    def _duplicate(self) -> None:
        row = self._selected_row()
        rule = self.model.rule_at(row)
        if rule is None:
            return
        copy = rule.duplicate()
        rules = list(self.controller.profile.rules)
        rules.insert(row + 1, copy)
        self._commit(rules, copy.id)

    def _delete(self) -> None:
        rule = self.model.rule_at(self._selected_row())
        if rule is None:
            return
        answer = QMessageBox.question(self, "Delete rule", f"Delete the rule “{rule.display_name}”?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._commit([r for r in self.controller.profile.rules if r.id != rule.id])

    def _move(self, delta: int) -> None:
        row = self._selected_row()
        rules = list(self.controller.profile.rules)
        target = row + delta
        if row < 0 or not 0 <= target < len(rules):
            return
        rules[row], rules[target] = rules[target], rules[row]
        self._commit(rules, rules[target].id)
