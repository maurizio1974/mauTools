import os
import re
import logging

from PySide6 import QtWidgets, QtCore, QtGui

from . import vex_highlighter

logger = logging.getLogger('vex_snippet_library.main_panel.vex_editor')


class LineNumberArea(QtWidgets.QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.myeditor = editor
        self.bg_color = QtGui.QColor(43, 43, 43)
        self.line_color = QtGui.QColor(75, 75, 75)
        self.num_color = QtGui.QColor(200, 200, 200)

    def sizeHint(self):
        return QtCore.QSize(self.myeditor._line_num_area_width(), 0)

    def paintEvent(self, event):
        self.myeditor.line_num_area_paint(event)

    def disable(self):
        self.bg_color = QtGui.QColor(83, 83, 83)
        self.line_color = QtGui.QColor(105, 105, 105)
        self.num_color = QtGui.QColor(200, 200, 200)

    def enable(self):
        self.bg_color = QtGui.QColor(43, 43, 43)
        self.line_color = QtGui.QColor(75, 75, 75)
        self.num_color = QtGui.QColor(200, 200, 200)


class VexEditor(QtWidgets.QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.line_num_area = LineNumberArea(self)

        # PySide6 signal connections
        self.blockCountChanged.connect(self._update_line_num_width)
        self.updateRequest.connect(self._update_line_num_area)

        self._update_line_num_width(0)
        self._init_ui()

    def _init_ui(self):
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self.installEventFilter(self)

        self.highlighter = vex_highlighter.VexHighlighter(self.document())

        root = os.path.abspath(os.path.join(__file__, '..', '..', '..', '..'))
        fonts = os.path.join(root, 'resources', 'fonts')
        QtGui.QFontDatabase.addApplicationFont(
            os.path.join(fonts, 'SourceCodePro-Regular.ttf')
        )

        font = QtGui.QFont('Source Code Pro')
        self.setFont(font)

        self.enable_editor()

    def eventFilter(self, widget, event):
        if event.type() == QtCore.QEvent.KeyPress and widget is self:
            key = event.key()

            # Tab → spaces
            if key == QtCore.Qt.Key_Tab:
                cursor = self.textCursor()
                if cursor.hasSelection():
                    lines = self._lines_from_sel(cursor)
                    cursor.beginEditBlock()
                    for line in lines:
                        block = self.document().findBlockByLineNumber(line)
                        cursor = QtGui.QTextCursor(block)
                        self.setTextCursor(cursor)
                        self.insertPlainText('    ')
                    cursor.endEditBlock()
                    self._select_lines(lines)
                else:
                    self.insertPlainText('    ')
                return True

            # Shift+Tab
            if key == QtCore.Qt.Key_Backtab:
                cursor = self.textCursor()
                if cursor.hasSelection():
                    lines = self._lines_from_sel(cursor)
                    cursor.beginEditBlock()
                    for line in lines:
                        block = self.document().findBlockByLineNumber(line)
                        cursor = QtGui.QTextCursor(block)
                        self._unindent_line(cursor)
                    cursor.endEditBlock()
                    self._select_lines(lines)
                else:
                    self._unindent_line(cursor)
                return True

            # Enter → keep indentation
            if key == QtCore.Qt.Key_Return:
                cursor = self.textCursor()
                tmp = self.textCursor()
                pos = tmp.position()
                tmp.clearSelection()
                tmp.movePosition(QtGui.QTextCursor.EndOfLine)
                tmp.movePosition(QtGui.QTextCursor.StartOfLine,
                                 QtGui.QTextCursor.KeepAnchor)

                line_txt = tmp.selectedText().replace('\u2029', '\n')
                leading_whitespace = len(line_txt) - len(line_txt.lstrip())
                indent_level = round(leading_whitespace / 4)

                out = '\n' + ('    ' * indent_level)
                cursor.insertText(out)
                return True

        return super().eventFilter(widget, event)

    def disable_editor(self):
        self.setReadOnly(True)
        self.line_num_area.disable()
        self.setStyleSheet("QPlainTextEdit {background-color:#404040;}")

    def enable_editor(self):
        self.setReadOnly(False)
        self.line_num_area.enable()
        self.setStyleSheet("QPlainTextEdit {background-color:#131313;}")

    def _unindent_line(self, cursor):
        pos = cursor.position()
        cursor.clearSelection()
        cursor.movePosition(QtGui.QTextCursor.EndOfLine)
        cursor.movePosition(QtGui.QTextCursor.StartOfLine,
                            QtGui.QTextCursor.KeepAnchor)

        line_txt = cursor.selectedText().replace('\u2029', '\n')
        leading_whitespace = len(line_txt) - len(line_txt.lstrip())
        remove = min(4, leading_whitespace)

        cursor.insertText(line_txt[remove:])
        cursor.setPosition(max(pos - remove, 0))

    def _select_lines(self, lines):
        doc = self.document()
        start_block = doc.findBlockByLineNumber(lines[0])
        cursor = QtGui.QTextCursor(start_block)
        cursor.movePosition(QtGui.QTextCursor.EndOfLine,
                            QtGui.QTextCursor.KeepAnchor)

        for _ in lines[1:]:
            cursor.movePosition(QtGui.QTextCursor.NextBlock,
                                QtGui.QTextCursor.KeepAnchor)
            cursor.movePosition(QtGui.QTextCursor.EndOfBlock,
                                QtGui.QTextCursor.KeepAnchor)

        self.setTextCursor(cursor)

    def _lines_from_sel(self, cursor):
        sel_start = cursor.selectionStart()
        sel_end = cursor.selectionEnd()

        tmp = self.textCursor()
        tmp.setPosition(sel_start)
        start_line = tmp.blockNumber()

        tmp.setPosition(sel_end)
        end_line = tmp.blockNumber()

        return range(start_line, end_line + 1)

    def _line_num_area_width(self):
        digits = 2
        space = 18 + self.fontMetrics().horizontalAdvance('9') * digits
        return space

    def _update_line_num_width(self, _):
        self.setViewportMargins(self._line_num_area_width(), 0, 0, 0)

    def _update_line_num_area(self, rect, dy):
        if dy:
            self.line_num_area.scroll(0, dy)
        else:
            self.line_num_area.update(
                0, rect.y(), self.line_num_area.width(), rect.height()
            )

        if rect.contains(self.viewport().rect()):
            self._update_line_num_width(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.line_num_area.setGeometry(
            QtCore.QRect(cr.left(), cr.top(),
                         self._line_num_area_width(), cr.height())
        )

    def line_num_area_paint(self, event):
        painter = QtGui.QPainter(self.line_num_area)
        painter.fillRect(event.rect(), self.line_num_area.bg_color)

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = self.blockBoundingGeometry(block).translated(
            self.contentOffset()).top()
        bottom = top + self.blockBoundingRect(block).height()

        height = self.fontMetrics().height()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = str(block_number + 1)

                if block == self.textCursor().block():
                    painter.fillRect(
                        QtCore.QRect(0, top,
                                     self.line_num_area.width(), height),
                        self.line_num_area.line_color
                    )

                painter.setPen(self.line_num_area.num_color)
                painter.drawText(
                    0, top,
                    self.line_num_area.width(),
                    height,
                    QtCore.Qt.AlignRight,
                    number
                )

            block = block.next()
            top = bottom
            bottom = top + self.blockBoundingRect(block).height()
            block_number += 1
