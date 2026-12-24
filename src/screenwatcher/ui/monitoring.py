"""Monitoring area page: choose display / window / region and preview recognition."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QRadioButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from screenwatcher.capture.base import WindowInfo
from screenwatcher.capture.window import find_window
from screenwatcher.core.automation import click_point
from screenwatcher.core.coordinates import MonitorInfo, Point, Rect
from screenwatcher.core.events import MonitorState
from screenwatcher.core.monitor import PreviewSnapshot
from screenwatcher.models.profile import MonitorMode, MonitorTarget, Profile, RegionModel, WindowTarget
from screenwatcher.ui.controller import AppController
from screenwatcher.ui.preview import PreviewWidget
from screenwatcher.ui.region_selector import ScreenMarker
from screenwatcher.ui.widgets import Banner, button, card, label, page_header

log = logging.getLogger(__name__)


class _TestSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _TestJob(QRunnable):
    def __init__(self, controller: AppController, profile: Profile) -> None:
        super().__init__()
        self.signals = _TestSignals()
        self._controller = controller
        self._profile = profile

    def run(self) -> None:
        try:
            snapshot = self._controller.engine.analyze_once(self._profile)
        except Exception as exc:
            log.exception("test OCR failed")
            self.signals.failed.emit(str(exc))
            return
        self.signals.done.emit(snapshot)


class MonitoringPage(QWidget):
    select_region_requested = Signal()

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.controller = controller
        self._monitors: list[MonitorInfo] = []
        self._windows: list[WindowInfo] = []
        self._test_snapshot: PreviewSnapshot | None = None
        self._last_live: PreviewSnapshot | None = None
        self._markers: list[ScreenMarker] = []
        self._loading = False
        self._pool = QThreadPool.globalInstance()

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)
        root.addWidget(
            page_header(
                "Monitoring area",
                "Choose what to watch, then use the preview to confirm keywords are detected at the right place.",
            )
        )
        self.banner = Banner("info")
        root.addWidget(self.banner)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)

        # -- target selection ------------------------------------------------------
        target_card, target_layout = card(spacing=12)
        target_card.setMinimumWidth(330)
        target_layout.addWidget(label("Watch", "h2"))
        self.mode_group = QButtonGroup(self)
        modes = QVBoxLayout()
        modes.setSpacing(6)
        self.mode_buttons: dict[MonitorMode, QRadioButton] = {}
        for index, mode in enumerate(MonitorMode):
            radio = QRadioButton(mode.label)
            self.mode_group.addButton(radio, index)
            self.mode_buttons[mode] = radio
            modes.addWidget(radio)
        target_layout.addLayout(modes)

        self.mode_stack = QStackedWidget()
        # display
        display_page = QWidget()
        display_layout = QVBoxLayout(display_page)
        display_layout.setContentsMargins(0, 0, 0, 0)
        self.display_combo = QComboBox()
        display_layout.addWidget(label("Display", "muted"))
        display_layout.addWidget(self.display_combo)
        show_display = button("Show on screen")
        show_display.clicked.connect(self._flash_display)
        display_layout.addWidget(show_display, 0, Qt.AlignmentFlag.AlignLeft)
        display_layout.addStretch(1)
        # window
        window_page = QWidget()
        window_layout = QVBoxLayout(window_page)
        window_layout.setContentsMargins(0, 0, 0, 0)
        search_row = QHBoxLayout()
        self.window_search = QLineEdit()
        self.window_search.setPlaceholderText("Filter windows…")
        refresh = button("Refresh")
        refresh.clicked.connect(self.refresh_windows)
        search_row.addWidget(self.window_search, 1)
        search_row.addWidget(refresh)
        window_layout.addLayout(search_row)
        self.window_list = QListWidget()
        self.window_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        window_layout.addWidget(self.window_list, 1)
        self.window_status = label("", "muted", wrap=True)
        window_layout.addWidget(self.window_status)
        self.match_title = QCheckBox("Re-attach only to a window with the same title")
        window_layout.addWidget(self.match_title)
        highlight = button("Show selected window")
        highlight.clicked.connect(self._flash_window)
        window_layout.addWidget(highlight, 0, Qt.AlignmentFlag.AlignLeft)
        # region
        region_page = QWidget()
        region_layout = QVBoxLayout(region_page)
        region_layout.setContentsMargins(0, 0, 0, 0)
        draw = button("Draw region on screen…", "primary")
        draw.clicked.connect(self.select_region_requested)
        region_layout.addWidget(draw, 0, Qt.AlignmentFlag.AlignLeft)
        grid = QGridLayout()
        self.region_spins: dict[str, QSpinBox] = {}
        for i, (key, text) in enumerate((("x", "X"), ("y", "Y"), ("width", "Width"), ("height", "Height"))):
            spin = QSpinBox()
            spin.setRange(-32000, 32000) if key in ("x", "y") else spin.setRange(1, 32000)
            spin.setKeyboardTracking(False)
            self.region_spins[key] = spin
            grid.addWidget(label(text, "muted"), i // 2 * 2, i % 2)
            grid.addWidget(spin, i // 2 * 2 + 1, i % 2)
        region_layout.addLayout(grid)
        region_layout.addWidget(
            label(
                "Coordinates are desktop units: points on macOS, pixels on Windows. Negative values are "
                "valid for displays left of / above the primary display.",
                "muted",
                wrap=True,
            )
        )
        show_region = button("Show region on screen")
        show_region.clicked.connect(self._flash_region)
        region_layout.addWidget(show_region, 0, Qt.AlignmentFlag.AlignLeft)
        region_layout.addStretch(1)

        self.mode_stack.addWidget(display_page)
        self.mode_stack.addWidget(window_page)
        self.mode_stack.addWidget(region_page)
        target_layout.addWidget(self.mode_stack, 1)
        splitter.addWidget(target_card)

        # -- preview ----------------------------------------------------------------
        preview_card, preview_layout = card(spacing=10)
        bar = QHBoxLayout()
        bar.addWidget(label("Preview", "h2"))
        self.live_label = label("", "muted")
        bar.addWidget(self.live_label)
        bar.addStretch(1)
        self.show_boxes = QCheckBox("OCR boxes")
        self.show_matches = QCheckBox("Matches")
        self.show_roi = QCheckBox("Changed area")
        self.show_boxes.setChecked(controller.settings.preview_show_ocr_boxes)
        self.show_matches.setChecked(controller.settings.preview_show_matches)
        self.show_roi.setChecked(controller.settings.debug_mode)
        for box in (self.show_boxes, self.show_matches, self.show_roi):
            bar.addWidget(box)
            box.toggled.connect(self._apply_overlay_options)
        self.test_button = button("Test OCR now", "primary")
        self.test_button.clicked.connect(self._test_ocr)
        bar.addWidget(self.test_button)
        preview_layout.addLayout(bar)
        self.preview = PreviewWidget()
        self.preview.hovered.connect(lambda text: self.hover_label.setText(text))
        preview_layout.addWidget(self.preview, 3)
        self.hover_label = label("", "muted")
        self.hover_label.setProperty("role", "mono")
        preview_layout.addWidget(self.hover_label)

        self.detections = QTableWidget(0, 5)
        self.detections.setHorizontalHeaderLabels(
            ["Rule", "Detected text", "Confidence", "Click point (desktop)", ""]
        )
        self.detections.verticalHeader().setVisible(False)
        self.detections.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.detections.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.detections.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.detections.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.detections.setMaximumHeight(170)
        self.detections.itemSelectionChanged.connect(self._on_detection_selected)
        preview_layout.addWidget(self.detections, 1)
        self.ocr_summary = label("", "muted", wrap=True)
        preview_layout.addWidget(self.ocr_summary)
        splitter.addWidget(preview_card)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([360, 900])

        # -- wiring -----------------------------------------------------------------
        self.mode_group.idClicked.connect(self._on_mode_clicked)
        self.display_combo.currentIndexChanged.connect(self._on_display_changed)
        self.window_list.itemSelectionChanged.connect(self._on_window_selected)
        self.window_search.textChanged.connect(self._filter_windows)
        self.match_title.toggled.connect(self._on_window_selected)
        for spin in self.region_spins.values():
            spin.valueChanged.connect(self._on_region_spin)
        controller.profileChanged.connect(self.load_profile)
        controller.stateChanged.connect(self._on_state)

        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll_live)
        self._timer.start()

        self.refresh_displays()
        self.load_profile(controller.profile)
        self._on_state(controller.state, "")

    # ------------------------------------------------------------------ profile <-> widgets
    def load_profile(self, profile: Profile) -> None:
        self._loading = True
        try:
            target = profile.target
            self.mode_buttons[target.mode].setChecked(True)
            self.mode_stack.setCurrentIndex(list(MonitorMode).index(target.mode))
            for index in range(self.display_combo.count()):
                if self.display_combo.itemData(index) == target.display_index:
                    self.display_combo.setCurrentIndex(index)
            region = target.region
            if region is not None:
                for key in ("x", "y", "width", "height"):
                    self.region_spins[key].setValue(getattr(region, key))
            if target.window is not None:
                self.match_title.setChecked(target.window.match_title)
                self._update_window_status(target.window)
            else:
                self.match_title.setChecked(True)
                self.window_status.setText("No window selected.")
        finally:
            self._loading = False
        if target.mode is MonitorMode.WINDOW and not self._windows:
            self.refresh_windows()

    def _commit_target(self, target: MonitorTarget) -> None:
        profile = self.controller.profile
        if target == profile.target:
            return
        try:
            updated = self.controller.validate_profile_data(
                dict(profile.model_dump(), target=target.model_dump())
            )
        except Exception as exc:
            self.banner.show_message(str(exc), "error")
            return
        self.controller.update_profile(updated)
        if self.controller.engine.is_active:
            self.banner.show_message(
                "The new monitoring target is used the next time monitoring starts.", "info"
            )

    def _current_target(self) -> MonitorTarget:
        return self.controller.profile.target.model_copy()

    def _on_mode_clicked(self, index: int) -> None:
        mode = list(MonitorMode)[index]
        self.mode_stack.setCurrentIndex(index)
        if mode is MonitorMode.WINDOW:
            self.refresh_windows()
        target = self._current_target()
        if mode is MonitorMode.REGION and target.region is None:
            self.banner.show_message("Draw a region (or enter coordinates) to monitor a custom area.", "info")
            self._commit_region_from_spins(force_mode=True)
            return
        if mode is MonitorMode.WINDOW and target.window is None:
            self.banner.show_message("Select a window from the list.", "info")
            return
        self._commit_target(target.model_copy(update={"mode": mode}))

    # ------------------------------------------------------------------ displays
    def refresh_displays(self) -> None:
        try:
            self._monitors = self.controller.engine.list_monitors()
        except Exception as exc:
            self._monitors = []
            self.banner.show_message(f"Could not list displays: {exc}", "error")
        self.display_combo.blockSignals(True)
        self.display_combo.clear()
        for monitor in self._monitors:
            self.display_combo.addItem(monitor.label, monitor.index)
        self.display_combo.blockSignals(False)

    def _on_display_changed(self) -> None:
        if self._loading:
            return
        index = self.display_combo.currentData()
        if index is None:
            return
        target = self._current_target()
        self._commit_target(
            target.model_copy(update={"mode": MonitorMode.SCREEN, "display_index": int(index)})
        )

    def _flash_display(self) -> None:
        index = self.display_combo.currentData()
        for monitor in self._monitors:
            if monitor.index == index:
                self._mark(rect=monitor.rect.expanded(-4))

    # ------------------------------------------------------------------ windows
    def refresh_windows(self) -> None:
        try:
            self._windows = self.controller.platform.list_windows()
        except Exception as exc:
            self._windows = []
            self.window_status.setText(f"Could not list windows: {exc}")
        self._filter_windows()

    def _filter_windows(self) -> None:
        text = self.window_search.text().strip().casefold()
        selected = self.controller.profile.target.window
        self.window_list.blockSignals(True)
        self.window_list.clear()
        for window in self._windows:
            if text and text not in window.label.casefold():
                continue
            size = f"{window.bounds.width:.0f}×{window.bounds.height:.0f}"
            item = QListWidgetItem(f"{window.app_name}\n{window.title or '(untitled)'}  ·  {size}")
            item.setData(Qt.ItemDataRole.UserRole, window)
            self.window_list.addItem(item)
            if selected is not None and (
                window.id == selected.window_id
                or (window.app_name == selected.app_name and window.title == selected.title)
            ):
                item.setSelected(True)
        self.window_list.blockSignals(False)
        if not self._windows:
            self.window_status.setText(
                "No windows found. On macOS, window titles require Screen Recording permission."
            )

    def _on_window_selected(self) -> None:
        if self._loading:
            return
        items = self.window_list.selectedItems()
        target = self._current_target()
        if not items:
            if target.window is not None:
                self._commit_target(
                    target.model_copy(
                        update={
                            "window": target.window.model_copy(
                                update={"match_title": self.match_title.isChecked()}
                            )
                        }
                    )
                )
            return
        window: WindowInfo = items[0].data(Qt.ItemDataRole.UserRole)
        window_target = WindowTarget(
            app_name=window.app_name,
            title=window.title,
            window_id=window.id,
            match_title=self.match_title.isChecked(),
        )
        self._commit_target(target.model_copy(update={"mode": MonitorMode.WINDOW, "window": window_target}))
        self._update_window_status(window_target)

    def _update_window_status(self, target: WindowTarget) -> None:
        info = find_window(target, self.controller.platform)
        if info is None:
            self.window_status.setText(f"Selected: {target.label} — not currently open")
        else:
            warning = self.controller.platform.click_warning(info)
            extra = f"\n⚠ {warning}" if warning else ""
            self.window_status.setText(
                f"Selected: {info.label}\n{info.bounds.width:.0f}×{info.bounds.height:.0f} at "
                f"({info.bounds.x:.0f}, {info.bounds.y:.0f}){extra}"
            )

    def _flash_window(self) -> None:
        target = self.controller.profile.target.window
        if target is None:
            return
        info = find_window(target, self.controller.platform)
        if info is not None:
            self._mark(rect=info.bounds)

    # ------------------------------------------------------------------ region
    def set_region(self, rect: Rect) -> None:
        self._loading = True
        try:
            x, y, w, h = rect.as_int_tuple()
            for key, value in (("x", x), ("y", y), ("width", w), ("height", h)):
                self.region_spins[key].setValue(value)
        finally:
            self._loading = False
        self.mode_buttons[MonitorMode.REGION].setChecked(True)
        self.mode_stack.setCurrentIndex(list(MonitorMode).index(MonitorMode.REGION))
        self._commit_region_from_spins(force_mode=True)
        self._flash_region()

    def _on_region_spin(self) -> None:
        if not self._loading:
            self._commit_region_from_spins(
                force_mode=self.controller.profile.target.mode is MonitorMode.REGION
            )

    def _commit_region_from_spins(self, *, force_mode: bool) -> None:
        values = {key: spin.value() for key, spin in self.region_spins.items()}
        region = RegionModel(**values)
        target = self._current_target()
        update: dict[str, object] = {"region": region}
        if force_mode:
            update["mode"] = MonitorMode.REGION
        self._commit_target(target.model_copy(update=update))

    def _flash_region(self) -> None:
        region = self.controller.profile.target.region
        if region is not None:
            self._mark(rect=region.to_rect())

    # ------------------------------------------------------------------ markers
    def _mark(self, **kwargs: object) -> None:
        marker = ScreenMarker(**kwargs)  # type: ignore[arg-type]
        self._markers = [m for m in self._markers if m.isVisible()]
        self._markers.append(marker)
        marker.show()

    # ------------------------------------------------------------------ preview
    def latest_snapshot(self) -> PreviewSnapshot | None:
        return self._last_live or self._test_snapshot

    def _rules(self) -> dict:
        return {rule.id: rule for rule in self.controller.profile.rules}

    def _apply_overlay_options(self) -> None:
        self.preview.show_boxes = self.show_boxes.isChecked()
        self.preview.show_matches = self.show_matches.isChecked()
        self.preview.show_roi = self.show_roi.isChecked()
        self.preview.update()
        settings = self.controller.settings
        if (settings.preview_show_ocr_boxes, settings.preview_show_matches) != (
            self.show_boxes.isChecked(),
            self.show_matches.isChecked(),
        ):
            self.controller.update_settings(
                settings.model_copy(
                    update={
                        "preview_show_ocr_boxes": self.show_boxes.isChecked(),
                        "preview_show_matches": self.show_matches.isChecked(),
                    }
                )
            )

    def _on_state(self, state: MonitorState, reason: str) -> None:
        live = state.is_active
        self.test_button.setEnabled(not live)
        self.test_button.setToolTip(
            "The preview is live while monitoring" if live else "Capture and recognise once"
        )
        self.live_label.setText("● live" if state is MonitorState.RUNNING else ("paused" if live else ""))

    def _poll_live(self) -> None:
        if not self.isVisible() or not self.controller.engine.is_active:
            return
        snapshot = self.controller.engine.latest_preview()
        if snapshot is None or snapshot is self._last_live:
            return
        self._last_live = snapshot
        self._show(snapshot)

    def _show(self, snapshot: PreviewSnapshot) -> None:
        rules = self._rules()
        self.preview.set_snapshot(snapshot, rules)
        current = [
            (d.rule_id, d.matched_text, round(d.center.x), round(d.center.y)) for d in snapshot.detections
        ]
        if getattr(self, "_shown_detections", None) != current:
            self._shown_detections = current
            self.detections.setRowCount(len(snapshot.detections))
            for row, detection in enumerate(snapshot.detections):
                rule = rules.get(detection.rule_id)
                point = click_point(detection, rule) if rule else detection.center
                values = [
                    detection.rule_name,
                    detection.matched_text,
                    f"{detection.confidence:.0f}%",
                    f"({point.x:.0f}, {point.y:.0f})",
                ]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setData(Qt.ItemDataRole.UserRole, (point.x, point.y))
                    self.detections.setItem(row, column, item)
        frame = snapshot.frame
        ocr = f"OCR {snapshot.ocr_ms:.0f} ms" if snapshot.ocr_performed else "OCR skipped (unchanged)"
        self.ocr_summary.setText(
            f"{len(snapshot.words)} words · {len(snapshot.detections)} matches · {ocr} · capture "
            f"{frame.capture_ms:.0f} ms · frame {frame.image.shape[1]}×{frame.image.shape[0]} px for "
            f"{frame.region.width:.0f}×{frame.region.height:.0f} at ({frame.region.x:.0f}, {frame.region.y:.0f}) "
            f"· scale {frame.scale:.2f}"
        )

    def _on_detection_selected(self) -> None:
        rows = self.detections.selectionModel().selectedRows()
        if not rows:
            self.preview.highlight_index = -1
            self.preview.update()
            return
        row = rows[0].row()
        self.preview.highlight_index = row
        self.preview.update()
        item = self.detections.item(row, 0)
        if item is None:
            return
        x, y = item.data(Qt.ItemDataRole.UserRole)
        self._mark(point=Point(x, y))

    def _test_ocr(self) -> None:
        self.test_button.setEnabled(False)
        self.test_button.setText("Recognising…")
        self.banner.hide()
        job = _TestJob(self.controller, self.controller.profile)
        job.signals.done.connect(self._on_test_done)
        job.signals.failed.connect(self._on_test_failed)
        self._job = job
        self._pool.start(job)

    def _on_test_done(self, snapshot: PreviewSnapshot) -> None:
        self.test_button.setText("Test OCR now")
        self.test_button.setEnabled(not self.controller.engine.is_active)
        self._test_snapshot = snapshot
        self._show(snapshot)
        if not snapshot.detections:
            self.banner.show_message(
                f"Recognised {len(snapshot.words)} words but none matched your enabled rules.", "info"
            )

    def _on_test_failed(self, message: str) -> None:
        self.test_button.setText("Test OCR now")
        self.test_button.setEnabled(not self.controller.engine.is_active)
        self.banner.show_message(f"<b>Test failed:</b> {message}", "error")
