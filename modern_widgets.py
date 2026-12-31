import re

from PyQt5.QtWidgets import (
    QPushButton, QLineEdit, QCheckBox, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QLabel, QComboBox, QStyledItemDelegate,
    QDialog, QVBoxLayout, QTextEdit, QStyle, QStyleOptionComboBox
)
from PyQt5.QtCore import Qt, QPropertyAnimation, QEasingCurve, pyqtProperty, QPoint, QRect, QSize
from PyQt5.QtGui import (
    QColor, QFont, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor,
    QTextDocument, QTextDocumentFragment, QTextFormat
)

from styles import COLORS, FONTS


_LINE_END = "\ue000"  # a private character that no answer contains
_FENCE = re.compile(r" *(`{3,}(?=[^`]*$)|~{3,})(.*)")
_NUMBERED = re.compile(r"(\d+)([.)] +)")
# shortcut: any line with a | counts as a table row, so prose with a | joins the next line; parse tables if that matters
_NO_LINE_END = re.compile(r"[\s*_=:-]*$|.*\|| *#| *\[[^\]]+\]:|.*\\$")  # rules, tables, headings, link targets, hard breaks


def _prepare_markdown(text):
    """Work around two limits of Qt's importer: it joins lines, and it restarts every numbered list at 1.

    Mark the line ends outside code, and turn an item of a list that does not start at 1 into a plain paragraph.
    """
    lines = []
    fence = ""         # the marker that opened the current code block
    in_list = False    # inside a numbered list that Qt numbers correctly
    dedent = 0         # the indentation to remove below an item turned into a paragraph
    after_blank = True
    for line in text.split("\n"):
        indent = len(line) - len(line.lstrip(" "))
        line = line[min(indent, dedent):]
        mark = _FENCE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
        elif mark:
            fence = mark[1]
            if not indent:
                in_list, dedent = False, 0
        elif line.strip():
            item = _NUMBERED.match(line) if not indent else None
            if item and not in_list:
                in_list = int(item[1]) == 1
                dedent = 0 if in_list else item.end()
                if not in_list:
                    line = f"{item[1]}\\{line[item.end(1):]}"
            elif not item and not indent and (after_blank or line.startswith(("#", "- ", "* ", "+ "))):
                in_list, dedent = False, 0
            if not _NO_LINE_END.match(line):
                line = f"{line.rstrip()} {_LINE_END}"
        after_blank = not line.strip()
        lines.append(line)
    return "\n".join(lines)


def _markdown_document(text, color):
    """`text` as a formatted document in `color`, with HTML shown as text (UI-014)."""
    doc = QTextDocument()
    doc.setMarkdown(_prepare_markdown(text), QTextDocument.MarkdownFeatures(
        QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML))
    line_end = doc.find(_LINE_END)
    while not line_end.isNull():
        start, end = line_end.selectionStart(), line_end.selectionEnd()
        last = line_end.atBlockEnd()
        line_end.setPosition(start - 1)  # the space before the mark
        line_end.setPosition(end if last else end + 1, QTextCursor.KeepAnchor)  # and the space Qt made of the newline
        line_end.insertText("" if last else "\u2028")
        line_end = doc.find(_LINE_END, line_end)
    code = []
    block = doc.begin()
    while block.isValid():
        level = block.blockFormat().headingLevel()
        if level:  # Qt drops the heading's size and weight from its first inline code on
            heading = QTextCharFormat()
            heading.setFontWeight(QFont.Bold)
            heading.setProperty(QTextFormat.FontSizeAdjustment, 4 - level)
            cursor = QTextCursor(block)
            cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
            cursor.mergeCharFormat(heading)
        fragments = block.begin()
        while not fragments.atEnd():
            fragment = fragments.fragment()
            if fragment.charFormat().hasProperty(QTextFormat.FontFamily):  # the importer sets it only for code
                code.append((fragment.position(), fragment.length(), level))
            fragments += 1
        block = block.next()
    # Qt's own code format has a fixed point size, which would ignore the window's font size (UI-015)
    mono = QTextCharFormat()
    mono.setFontFamily("monospace")
    mono.setFontFamilies(["Consolas", "Courier New", "monospace"])
    mono.setFontStyleHint(QFont.Monospace)
    mono.setFontFixedPitch(True)
    cursor = QTextCursor(doc)
    for position, length, level in code:
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.KeepAnchor)
        code_format = QTextCharFormat(mono)
        if level:
            code_format.setFontWeight(QFont.Bold)
            code_format.setProperty(QTextFormat.FontSizeAdjustment, 4 - level)
        cursor.setCharFormat(code_format)
    cursor.movePosition(QTextCursor.End)
    if cursor.block().text() == "" and cursor.blockFormat().hasProperty(QTextFormat.BlockCodeLanguage):
        cursor.deletePreviousChar()  # the importer ends a code block with an empty line
    cursor.select(QTextCursor.Document)
    colored = QTextCharFormat()
    colored.setForeground(QColor(color))
    cursor.mergeCharFormat(colored)
    return doc


class AnswerView(QTextEdit):
    """Read-only list of answers. Each stream writes under its own heading (SCR-006), messages go below (UI-022)."""

    def __init__(self, color, max_answers=None):
        super().__init__()
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)  # the undo history would keep the removed answers (UI-016)
        self._color = color
        self._max_answers = max_answers
        self._headings = []  # a cursor at the start of each answer's heading, oldest first
        self._streams = {}   # source: (cursor at the answer's start, cursor at its end, tokens)

    def _fixed_cursor(self, position):
        """A cursor that stays in place when text is inserted right at it."""
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        cursor.setKeepPositionOnInsert(True)
        return cursor

    def add_html(self, html, top_margin=0):
        """Add a paragraph at the end and return its position."""
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        if not self.document().isEmpty():
            block_format = QTextBlockFormat()
            block_format.setTopMargin(top_margin)  # insertHtml drops the margins of a <div>
            cursor.insertBlock(block_format, QTextCharFormat())  # not append(): it would continue a list
        position = cursor.position()
        cursor.insertHtml(html)
        self.moveCursor(QTextCursor.End)
        return position

    def start_answer(self, source, heading_html, label_html):
        self._headings.append(self._fixed_cursor(self.add_html(heading_html, top_margin=15)))
        self.add_html(label_html)
        end = self.textCursor().position()
        self._streams[source] = (self._fixed_cursor(end), self._fixed_cursor(end), [])
        if self._max_answers and len(self._headings) > self._max_answers:
            self._remove_oldest()

    def _remove_oldest(self):
        """Remove everything above the second answer's heading (UI-016)."""
        del self._headings[0]
        cursor = self._headings[0]
        position, block_format = cursor.position(), cursor.blockFormat()
        self._streams = {source: stream for source, stream in self._streams.items() if stream[0].position() > position}
        oldest = QTextCursor(self.document())
        oldest.setPosition(position, QTextCursor.KeepAnchor)
        oldest.removeSelectedText()
        oldest.setBlockFormat(block_format)
        self.moveCursor(QTextCursor.End)

    def add_token(self, source, token):
        if source not in self._streams:  # its answer was removed (UI-016)
            return
        _, end, tokens = self._streams[source]
        tokens.append(token)
        plain = QTextCharFormat()
        plain.setForeground(QColor(self._color))
        end.setPosition(end.position())  # text added below moved the anchor: a selection that insertText would replace
        end.setKeepPositionOnInsert(False)
        end.insertText(token, plain)
        end.setKeepPositionOnInsert(True)
        self.moveCursor(QTextCursor.End)

    def finish_answer(self, source):
        """Replace the streamed text with the same text rendered from Markdown (UI-014)."""
        start, end, tokens = self._streams.pop(source, (None, None, []))
        text = "".join(tokens)
        if not text.strip():
            return
        doc = _markdown_document(text, self._color)
        first = doc.begin()
        cursor = QTextCursor(self.document())
        cursor.setPosition(start.position())
        cursor.setPosition(end.position(), QTextCursor.KeepAnchor)
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        # A paragraph continues the label's line. Lists and tables start their own line; headings, code and quotes need one.
        extra = set(first.blockFormat().properties()) - {QTextFormat.BlockTopMargin, QTextFormat.BlockBottomMargin}
        if extra and not first.textList():
            cursor.insertBlock(first.blockFormat(), QTextCharFormat())
        cursor.insertFragment(QTextDocumentFragment(doc))
        cursor.endEditBlock()
        self.moveCursor(QTextCursor.End)


class ModernCard(QFrame):
    def __init__(self, theme="dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.update_style()

    def update_style(self):
        c = COLORS[self.theme]
        self.setStyleSheet(f"""
            ModernCard {{
                background-color: {c['card']};
                color: {c['text_primary']};
                border-radius: 12px;
                border: 1px solid {c['border']};
            }}
        """)
        # Refresh shadow color
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(20)
        shadow.setXOffset(0)
        shadow.setYOffset(4)
        shadow.setColor(QColor(c['shadow']))
        self.setGraphicsEffect(shadow)


class ModernButton(QPushButton):
    def __init__(self, text, theme="dark", parent=None, accent=False):
        super().__init__(text, parent)
        self.theme = theme
        self.accent = accent
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(40)
        self.update_style()

    def update_style(self):
        c = COLORS[self.theme]
        bg = c['accent'] if self.accent else c['card']
        fg = "#FFFFFF" if self.accent else c['text_primary']
        border = "none" if self.accent else f"1px solid {c['border']}"

        self.setStyleSheet(f"""
            QPushButton {{
                background-color: {bg};
                color: {fg};
                border: {border};
                border-radius: 8px;
                font-weight: 600;
                font-size: 14px;
                padding: 5px 15px;
                {FONTS['ui']}
            }}
            QPushButton:hover {{
                background-color: {c['accent_hover'] if self.accent else c['input_bg']};
            }}
            QPushButton:pressed {{
                background-color: {c['accent'] if self.accent else c['border']};
            }}
        """)


class ModernInput(QLineEdit):
    def __init__(self, theme="dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setFixedHeight(36)
        self.update_style()

    def update_style(self):
        c = COLORS[self.theme]
        self.setStyleSheet(f"""
            QLineEdit {{
                background-color: {c['input_bg']};
                color: {c['text_primary']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 0 10px;
                font-size: 14px;
                {FONTS['ui']}
            }}
            QLineEdit:focus {{
                border: 2px solid {c['accent']};
            }}
        """)


class ModernToggle(QCheckBox):
    def __init__(self, theme="dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setFixedSize(52, 30)
        self.setCursor(Qt.PointingHandCursor)

        # Animation
        self._position = 3.0
        self._anim = QPropertyAnimation(self, b"circle_pos")
        self._anim.setDuration(250)
        self._anim.setEasingCurve(QEasingCurve.InOutCubic)

        # Wire stateChanged → animate
        self.stateChanged.connect(self._on_state_changed)

    # ---- animated property ----
    @pyqtProperty(float)
    def circle_pos(self):
        return self._position

    @circle_pos.setter
    def circle_pos(self, val):
        self._position = val
        self.update()

    # ---- click region ----
    def hitButton(self, pos: QPoint):
        return self.contentsRect().contains(pos)

    # ---- animation driver ----
    def _on_state_changed(self, state):
        end = 25.0 if state == Qt.Checked else 3.0
        self._anim.stop()
        self._anim.setStartValue(self._position)
        self._anim.setEndValue(end)
        self._anim.start()

    # ---- programmatic set (skip animation when not visible) ----
    def setChecked(self, checked):
        self._anim.stop()
        if not self.isVisible():
            self._position = 25.0 if checked else 3.0
        super().setChecked(checked)

    # ---- paint ----
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        c = COLORS[self.theme]

        # Track
        track_color = QColor(c['accent']) if self.isChecked() else QColor(c['border'])
        p.setBrush(track_color)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(0, 0, self.width(), self.height(), 15, 15)

        # Knob
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(int(self._position), 3, 24, 24)
        p.end()

    def update_style(self):
        self.update()  # repaint with new theme colors


class ModernComboBox(QComboBox):
    def __init__(self, theme="dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(36)
        self.setItemDelegate(QStyledItemDelegate())
        self.update_style()

    def sizeHint(self):
        """At least as wide as the longest entry needs. Qt's hint measures the ink, which can be narrower (UI-019)."""
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.rect = QRect(0, 0, 1000, self.height())  # any width: only the space around the text matters
        field = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
        around = 1000 - field.width() + (4 if self.isEditable() else 0)  # QLineEdit keeps 2 px free on each side
        metrics = self.fontMetrics()
        text = max((metrics.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        return super().sizeHint().expandedTo(QSize(text + around, 0))

    def minimumSizeHint(self):
        return super().minimumSizeHint().expandedTo(self.sizeHint())

    def update_style(self):
        c = COLORS[self.theme]
        self.setStyleSheet(f"""
            QComboBox {{
                background-color: {c['input_bg']};
                color: {c['text_primary']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 5px 12px;
                font-size: 14px;
                {FONTS['ui']}
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 24px;
                border: none;
            }}
            QComboBox::down-arrow {{
                width: 0; height: 0;
                border-left: 5px solid transparent;
                border-right: 5px solid transparent;
                border-top: 5px solid {c['text_secondary']};
                margin-right: 8px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {c['card']};
                color: {c['text_primary']};
                selection-background-color: {c['accent']};
                selection-color: #FFFFFF;
                border: 1px solid {c['border']};
                border-radius: 6px;
                outline: none;
                padding: 4px;
            }}
            QComboBox QAbstractItemView::item {{
                padding: 6px 10px;
                min-height: 24px;
            }}
        """)


class ModernDialog(QDialog):
    def __init__(self, title, message, theme="dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        self.setLayout(outer)

        card = ModernCard(theme)
        card_layout = QVBoxLayout()
        card_layout.setContentsMargins(24, 24, 24, 24)
        card_layout.setSpacing(16)
        card.setLayout(card_layout)
        outer.addWidget(card)

        c = COLORS[theme]

        # Title
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet(f"""
            font-size: 18px; font-weight: bold;
            color: {c['text_primary']};
            {FONTS['ui']}
        """)
        card_layout.addWidget(lbl_title)

        # Message
        lbl_msg = QLabel(message)
        lbl_msg.setWordWrap(True)
        lbl_msg.setStyleSheet(f"""
            color: {c['text_secondary']};
            font-size: 14px;
            {FONTS['ui']}
        """)
        card_layout.addWidget(lbl_msg)

        # OK button
        btn = ModernButton("OK", theme, accent=True)
        btn.clicked.connect(self.accept)
        card_layout.addWidget(btn)

        self.setFixedWidth(340)


class ModernConfirmDialog(QDialog):
    """Modern confirmation dialog with Yes/No buttons matching theme"""
    def __init__(self, title, message, theme="dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        self.setLayout(outer)

        card = ModernCard(theme)
        card_layout = QVBoxLayout()
        card_layout.setContentsMargins(24, 24, 24, 24)
        card_layout.setSpacing(16)
        card.setLayout(card_layout)
        outer.addWidget(card)

        c = COLORS[theme]

        # Title
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet(f"""
            font-size: 18px; font-weight: bold;
            color: {c['text_primary']};
            {FONTS['ui']}
        """)
        card_layout.addWidget(lbl_title)

        # Message
        lbl_msg = QLabel(message)
        lbl_msg.setWordWrap(True)
        lbl_msg.setStyleSheet(f"""
            color: {c['text_secondary']};
            font-size: 14px;
            {FONTS['ui']}
        """)
        card_layout.addWidget(lbl_msg)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)

        btn_cancel = ModernButton("Cancel", theme)
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)

        btn_confirm = ModernButton("Confirm", theme, accent=True)
        btn_confirm.clicked.connect(self.accept)
        btn_row.addWidget(btn_confirm)

        card_layout.addLayout(btn_row)
        self.setFixedWidth(360)
