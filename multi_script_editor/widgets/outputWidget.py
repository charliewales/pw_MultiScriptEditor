import os
import time

from core.base_text_widget import BaseTextWidgetMixin, configure_tab_stops
from core.settings_model import SettingsModel
from vendor.Qt.QtCore import QEvent, Qt, QTimer, Signal
from icons import icons
from vendor.Qt.QtGui import QColor, QFont, QIcon, QTextCursor, QTextDocument, QTextFormat
from vendor.Qt.QtWidgets import QAction, QComboBox, QHBoxLayout, QPlainTextEdit, QTextEdit, QToolButton, QWidget
from widgets.pythonSyntax import design, syntaxHighLighter

font_name = 'monospace'


def execution_summary(record):
    parts = [record['tab_label']]
    if record['elapsed'] is not None:
        seconds, milliseconds = divmod(round(record['elapsed'] * 1000), 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        parts.append('Elapsed {:02d}:{:02d}:{:02d}.{:03d}'.format(hours, minutes, seconds, milliseconds))
    if record['time'] is not None:
        parts.append('Start ' + record['time'].strftime('%H:%M:%S'))
    if record['end_time'] is not None:
        parts.append('End ' + record['end_time'].strftime('%H:%M:%S'))
    if record['success'] is None:
        parts.append('Running…')
    elif record['success'] == 'stopped':
        parts.append('Stopped')
    elif not record['success']:
        parts.append('Failed')
    return ' · '.join(parts)


class ExecutionNavigation(QWidget):
    def __init__(self, output):
        super().__init__(output)
        self.output = output
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        self.previous_button = QToolButton(self)
        self.next_button = QToolButton(self)
        self.start_button = QToolButton(self)
        self.end_button = QToolButton(self)
        for button, text, tip, callback in (
            (self.previous_button, '', 'Go to the previous execution',
             lambda: self.selector.setCurrentIndex(self.selector.currentIndex() - 1)),
            (self.next_button, '', 'Go to the next execution',
             lambda: self.selector.setCurrentIndex(self.selector.currentIndex() + 1)),
            (self.start_button, 'Start', 'Go to the start of the selected execution',
             lambda: self.output.jump_to_execution(self.selector.currentIndex())),
            (self.end_button, 'End', 'Go to the end of the selected execution',
             lambda: self.output.jump_to_execution(self.selector.currentIndex(), end=True)),
        ):
            button.setText(text)
            button.setToolTip(tip)
            button.setStatusTip(tip)
            button.setAccessibleName(tip)
            button.clicked.connect(callback)
        self.previous_button.setArrowType(Qt.UpArrow)
        self.next_button.setArrowType(Qt.DownArrow)
        self.selector = QComboBox(self)
        self.selector.setMinimumContentsLength(12)
        self.selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.selector.setToolTip('Select an execution to navigate to its start')
        self.selector.setStatusTip(self.selector.toolTip())
        self.selector.setAccessibleName('Output executions')
        layout.addWidget(self.previous_button)
        layout.addWidget(self.next_button)
        layout.addWidget(self.selector, 1)
        layout.addWidget(self.start_button)
        layout.addWidget(self.end_button)
        self.selector.currentIndexChanged.connect(self._select_execution)
        output.execution_changed.connect(self._update_execution)
        self._update_buttons()

    def _update_execution(self, index):
        self.selector.blockSignals(True)
        if index < 0:
            self.selector.clear()
        else:
            record = self.output.executions[index]
            text = '#{} · {}'.format(index + 1, execution_summary(record))
            if index == self.selector.count():
                self.selector.addItem(text)
                self.selector.setCurrentIndex(index)
            else:
                self.selector.setItemText(index, text)
        self.selector.blockSignals(False)
        self._update_buttons()

    def _select_execution(self, index):
        self.output.jump_to_execution(index)
        self._update_buttons()

    def _update_buttons(self):
        index = self.selector.currentIndex()
        self.selector.setEnabled(bool(self.selector.count()))
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(0 <= index < self.selector.count() - 1)
        self.start_button.setEnabled(index >= 0)
        self.end_button.setEnabled(index >= 0 and self.output.executions[index]['end'] is not None)


class outputClass(BaseTextWidgetMixin, QPlainTextEdit):
    execution_changed = Signal(int)
    stop_requested = Signal()

    def __init__(self, theme='Multi Script Editor', settings_dir=None):
        self.settings_dir = settings_dir
        super(outputClass, self).__init__()
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setReadOnly(True)
        font = QFont(font_name)
        font.setStyleHint(QFont.Monospace)
        font.setFixedPitch(True)
        self.setFont(font)
        self.fs = 14
        default_font = QFont(font_name, self.fs)
        default_font.setStyleHint(QFont.Monospace)
        self.document().setDefaultFont(default_font)
        configure_tab_stops(self)
        self.setMouseTracking(1)
        self.setAcceptDrops(True)
        self._highlight_word_cache = None
        self.applyHightLighter(theme)
        self._selection_highlight_timer = QTimer(self)
        self._selection_highlight_timer.setSingleShot(True)
        self._selection_highlight_timer.timeout.connect(
            self._apply_selection_highlight
        )
        self._execution_generation = 0
        self.executions = []
        self._navigation_highlight_timer = QTimer(self)
        self._navigation_highlight_timer.setSingleShot(True)
        self._navigation_highlight_timer.timeout.connect(self._apply_selection_highlight)
        self.selectionChanged.connect(self._on_selection_changed)
        self.execution_navigation = ExecutionNavigation(self)
        self.execution_navigation.installEventFilter(self)
        self.stop_button = QToolButton(self)
        self.stop_button.setText('Stop (0)')
        self.stop_button.setEnabled(False)
        self.stop_button.setToolTip('Stop the current execution; paused executions will continue')
        self.stop_button.setStatusTip(self.stop_button.toolTip())
        self.stop_button.setAccessibleName('Stop current execution')
        self.stop_button.clicked.connect(self.stop_requested)
        self.sync_navigation_font()

    def set_active_execution_count(self, count):
        self.stop_button.setText('Stop ({})'.format(count))
        self.stop_button.setEnabled(count > 0)
        self._layout_execution_navigation()

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, 'execution_navigation') and event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self.sync_navigation_font()

    def sync_navigation_font(self):
        font = self.font()
        navigation = self.execution_navigation
        navigation.setFont(font)
        for widget in navigation.findChildren(QWidget):
            widget.setFont(font)
        navigation.selector.view().setFont(font)
        self.stop_button.setFont(font)
        self._layout_execution_navigation()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'execution_navigation'):
            self._layout_execution_navigation()

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'execution_navigation', None) and event.type() in (
                QEvent.LayoutRequest, QEvent.FontChange, QEvent.StyleChange,
                QEvent.Show, QEvent.Hide):
            self._layout_execution_navigation()
        return super().eventFilter(watched, event)

    def _layout_execution_navigation(self):
        navigation = self.execution_navigation
        height = 0 if navigation.isHidden() else navigation.sizeHint().height()
        bottom = self.stop_button.sizeHint().height() + 4
        if self.viewportMargins().top() != height or self.viewportMargins().bottom() != bottom:
            self.setViewportMargins(0, height, 0, bottom)
        viewport = self.viewport().geometry()
        navigation.setGeometry(viewport.left(), viewport.top() - height, viewport.width(), height)
        width = self.stop_button.sizeHint().width()
        self.stop_button.setGeometry(viewport.right() - width + 1, viewport.bottom() + 3, width, bottom - 4)

    def clear(self):
        self._execution_generation += 1
        self.executions.clear()
        self._navigation_highlight_timer.stop()
        self._highlight_word_cache = None
        self.setExtraSelections([])
        super().clear()
        self.execution_changed.emit(-1)

    def begin_execution(self, start, tab_label, show_timestamps=True):
        index = len(self.executions)
        cursor = QTextCursor(self.document().lastBlock())
        cursor.setKeepPositionOnInsert(True)
        # Register first: textChanged handlers can start another execution.
        record = dict(generation=self._execution_generation, index=index,
                      start=cursor, end=None, time=start, end_time=None, elapsed=None, success=None,
                      tab_label=tab_label, show_timestamps=show_timestamps)
        self.executions.append(record)
        self.execution_changed.emit(record['index'])
        if show_timestamps and start is not None:
            self.showMessage('#{} · Start {} · {}'.format(
                index + 1, start.strftime('%H:%M:%S'), tab_label))
        return record

    def finish_execution(self, record, end, elapsed, success):
        if record['generation'] != self._execution_generation:
            return
        record.update(end_time=end, elapsed=elapsed, success=success)
        block = self.document().lastBlock()
        if record['show_timestamps'] and (end is not None or elapsed is not None):
            cursor = QTextCursor(block)
            cursor.setKeepPositionOnInsert(True)
            self.showMessage('#{} · {}\n'.format(record['index'] + 1, execution_summary(record)))
        else:
            if not block.text() and block.previous().isValid():
                block = block.previous()
            cursor = QTextCursor(block)
            cursor.setKeepPositionOnInsert(True)
        # textChanged can clear the output while the footer is inserted.
        if record['generation'] != self._execution_generation:
            return
        record['end'] = cursor
        self.execution_changed.emit(record['index'])

    def jump_to_execution(self, index, end=False):
        if not 0 <= index < len(self.executions):
            return
        cursor = self.executions[index]['end' if end else 'start']
        if cursor is None:
            return
        cursor = QTextCursor(cursor.block())
        self.setTextCursor(cursor)
        self.centerCursor()
        selection = QTextEdit.ExtraSelection()
        selection.cursor = QTextCursor(cursor)
        color = self.palette().highlight().color()
        color.setAlpha(90)
        selection.format.setBackground(color)
        selection.format.setProperty(QTextFormat.FullWidthSelection, True)
        self._highlight_word_cache = None
        self.setExtraSelections([selection])
        self._navigation_highlight_timer.start(900)

    def _on_selection_changed(self):
        self._selection_highlight_timer.start(75)

    def _apply_selection_highlight(self):
        if self._navigation_highlight_timer.isActive():
            return
        cursor = self.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText()
            if text and '\u2029' not in text and text.strip():
                self.highlight_word(text)
            else:
                self.highlight_word("")
        else:
            self.highlight_word("")

    def _highlight_occurrences_enabled(self):
        action = getattr(
            self.window(),
            'highlightAllOccurrences_act',
            None,
        )
        if action is not None:
            return action.isChecked()
        data = SettingsModel(owner=self).read_settings() or {}
        return data.get('highlight_all_occurrences', True)

    def highlight_word(self, word):
        doc = self.document()
        highlight_all = (
            bool(word)
            and self._highlight_occurrences_enabled()
        )
        cache_key = (word, doc.revision(), highlight_all)
        if cache_key == self._highlight_word_cache:
            return

        selections = []
        if highlight_all:
            cursor = QTextCursor(doc)
            while True:
                cursor = doc.find(word, cursor)
                if cursor.isNull():
                    break
                sel = QTextEdit.ExtraSelection()
                sel.cursor = cursor
                sel.format.setBackground(QColor(128, 128, 255, 180))
                selections.append(sel)
        self.setExtraSelections(selections)
        self._highlight_word_cache = cache_key

    def showMessage(self, msg):
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(str(msg)+'\n')
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        main_window = self.window()
        if hasattr(main_window, 'menubar'):
            menu.setFont(main_window.menubar.font())
            menu.setStyleSheet(main_window.menubar.styleSheet())

        first_action = menu.actions()[0] if menu.actions() else None
        cursor = self.textCursor()
        insert_before = first_action
        if cursor.hasSelection():
            selected_text = cursor.selectedText().replace('\u2029', '\n')
            action = QAction("Selection to tab", self)
            action.setStatusTip("Copy the selected output text to a new tab")
            action.setToolTip(action.statusTip())
            if 'save_output_to_tab' in icons:
                action.setIcon(QIcon(icons['save_output_to_tab']))

            def create_selection_tab():
                current_time = time.strftime("%H:%M:%S")
                tab_name = f"selection {current_time}"
                if hasattr(main_window, 'tab') and hasattr(main_window.tab, 'addNewTab'):
                    curr_idx = main_window.tab.currentIndex()
                    insert_idx = curr_idx + 1 if curr_idx >= 0 else None
                    main_window.tab.addNewTab(
                        tab_name,
                        selected_text,
                        insert_index=insert_idx,
                    )

            action.triggered.connect(create_selection_tab)
            if first_action:
                menu.insertAction(first_action, action)
                insert_before = first_action
            else:
                menu.addAction(action)

        output_to_tab = QAction("Output to tab", self)
        output_to_tab.setStatusTip("Copy the output panel text to a new tab")
        output_to_tab.setToolTip(output_to_tab.statusTip())
        if 'save_output_to_tab' in icons:
            output_to_tab.setIcon(QIcon(icons['save_output_to_tab']))
        if hasattr(main_window, 'saveOutputToTab'):
            output_to_tab.triggered.connect(main_window.saveOutputToTab)

        save_output = QAction("Save output to...", self)
        save_output.setStatusTip("Save the output panel text to a file")
        save_output.setToolTip(save_output.statusTip())
        if 'save_output_as' in icons:
            save_output.setIcon(QIcon(icons['save_output_as']))
        if hasattr(main_window, 'saveOutputAs'):
            save_output.triggered.connect(main_window.saveOutputAs)

        if first_action:
            menu.insertAction(insert_before, output_to_tab)
            menu.insertAction(insert_before, save_output)
            menu.insertSeparator(first_action)
        else:
            menu.addAction(output_to_tab)
            menu.addAction(save_output)

        menu.exec_(event.globalPos())
        del menu

    def search(self, text=None, case_sensitive=False):
        if text:
            if not hasattr(self, 'lastSearch'):
                self.lastSearch = [text, 0, case_sensitive]

            if text == self.lastSearch[0] and case_sensitive == self.lastSearch[2]:
                self.lastSearch[1] += 1
            else:
                self.lastSearch = [text, 0, case_sensitive]

            options = QTextDocument.FindCaseSensitively if case_sensitive else QTextDocument.FindFlags()
            found = self.find(text, options)
            if not found:
                cursor = self.textCursor()
                cursor.movePosition(QTextCursor.Start)
                self.setTextCursor(cursor)
                self.find(text, options)

    def setTextEditFontSize(self, size):
        style = '''QPlainTextEdit
    {
        font-size: %spx;
    }''' % size
        self.setStyleSheet(style)
        f = self.font()
        f.setPointSize(size)
        self.setFont(f)


    def wheelEvent(self, event):
        if event.modifiers() == Qt.ControlModifier:
            delta = event.angleDelta().y() if hasattr(event, 'angleDelta') else event.delta()
            if delta > 0:
                self.changeFontSize(True)
            else:
                self.changeFontSize(False)
        # super(outputClass, self).wheelEvent(event)
        QPlainTextEdit.wheelEvent(self, event)

    def applyHightLighter(self, theme=None, qss=None):
        self.blockSignals(True)
        colors = None
        if theme or not theme =='Multi Script Editor':
            colors = design.getColors(theme, owner=self)
        self.hgl = syntaxHighLighter.PythonHighlighterClass(self.document(), colors)
        st = design.editorStyle(theme, owner=self)
        self.setStyleSheet(st)
        self.blockSignals(False)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            QPlainTextEdit.dragEnterEvent(self, event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            QPlainTextEdit.dragMoveEvent(self, event)

    def dragLeaveEvent(self, event):
        event.accept()
        QPlainTextEdit.dragLeaveEvent(self, event)

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            main_window = self.window()
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    file_path = url.toLocalFile()
                    if os.path.isfile(file_path):
                        if hasattr(main_window, 'openRecentFile'):
                            main_window.openRecentFile(file_path)
            return
        QPlainTextEdit.dropEvent(self, event)
