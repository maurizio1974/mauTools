import os
from zipfile import ZipFile

from PySide6 import QtGui, QtCore


class VexSyntaxUtilities:
    def __init__(self):
        self.package = os.path.abspath(
            os.path.join(__file__, '..', '..', '..', '..')
        )
        self.vex_dir = os.path.join(self.package, 'resources', 'vex_syntax')
        self.vex_data_types = ''
        self.vex_functions = ''
        self.vex_keywords = ''
        self.vex_macros = ''
        self.vex_comments = ''

    def load_vex_syntax(self):
        def read_file(name):
            path = os.path.join(self.vex_dir, name)
            with open(path, 'r') as f:
                return '|'.join(f.read().splitlines())

        self.vex_data_types = read_file('vex_data_types.txt')
        self.vex_functions = read_file('vex_functions.txt')
        self.vex_keywords = read_file('vex_keywords.txt')
        self.vex_macros = read_file('vex_macros.txt')
        self.vex_comments = read_file('vex_comments.txt')

    def verify_vex_syntax(self):
        if not os.path.isdir(self.vex_dir):
            os.makedirs(self.vex_dir)
            self.write_vex_function_list()

    def write_vex_function_list(self):
        hfs = os.path.abspath(os.environ['HFS'])
        zip_file = os.path.join(hfs, 'houdini', 'help', 'vex.zip')

        vex_functions = []
        with ZipFile(zip_file, 'r') as zip_obj:
            for name in zip_obj.namelist():
                if 'functions/' in name:
                    vex_functions.append(
                        name.split('/')[-1].replace('.txt', '')
                    )

        textfile = os.path.join(self.vex_dir, 'vex_functions.txt')
        with open(textfile, 'w') as f:
            for fn in vex_functions:
                f.write(f'{fn}\n')


class VexColors:
    def __init__(self):
        self.colors = {
            'default': QtGui.QTextCharFormat(),
            'data_types': QtGui.QTextCharFormat(),
            'functions': QtGui.QTextCharFormat(),
            'keywords': QtGui.QTextCharFormat(),
            'macros': QtGui.QTextCharFormat(),
            'comment': QtGui.QTextCharFormat(),
            'string_double': QtGui.QTextCharFormat(),
            'string_single': QtGui.QTextCharFormat(),
            'attributes': QtGui.QTextCharFormat(),
        }

        for fmt in self.colors.values():
            fmt.setFontWeight(QtGui.QFont.Bold)

        self.colors['default'].setForeground(QtGui.QColor(255, 255, 255))
        self.colors['data_types'].setForeground(QtGui.QColor(255, 128, 255))
        self.colors['functions'].setForeground(QtGui.QColor(115, 230, 230))
        self.colors['keywords'].setForeground(QtGui.QColor(237, 119, 237))
        self.colors['macros'].setForeground(QtGui.QColor(207, 162, 104))
        self.colors['attributes'].setForeground(QtGui.QColor(207, 162, 104))
        self.colors['comment'].setForeground(QtGui.QColor(250, 250, 125))
        self.colors['string_double'].setForeground(QtGui.QColor(102, 204, 102))
        self.colors['string_single'].setForeground(QtGui.QColor(102, 204, 102))


class VexHighlighter(QtGui.QSyntaxHighlighter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.utils = VexSyntaxUtilities()
        self.utils.load_vex_syntax()

        self.colors = VexColors().colors

        self.patterns = {
            'data_types': rf'\b({self.utils.vex_data_types})\b(?=\s|$)',
            'functions': rf'\b({self.utils.vex_functions})(?=\s|[(]|$)',
            'keywords': rf'\b({self.utils.vex_keywords})(?=\s|[(]|$)',
            'attributes': r'((?<!\w)[A-Za-z0-9]?)\@\w+',
            'string_double': r'"[^"\\]*(\\.[^"\\]*)*"',
            'string_single': r"'[^'\\]*(\\.[^'\\]*)*'",
            'macros': r'#[^\n]*',
            'comment': r'\/\/[^\n]*',
        }

        self._compiled_patterns = {
            key: QtCore.QRegularExpression(pattern)
            for key, pattern in self.patterns.items()
        }

        self.comment_start = QtCore.QRegularExpression(r'/\*')
        self.comment_end = QtCore.QRegularExpression(r'\*/')

    def highlightBlock(self, text):
        self.setFormat(0, len(text), self.colors['default'])

        for name, regex in self._compiled_patterns.items():
            it = regex.globalMatch(text)
            while it.hasNext():
                match = it.next()
                self.setFormat(
                    match.capturedStart(),
                    match.capturedLength(),
                    self.colors[name],
                )

        self.setCurrentBlockState(0)
        self._highlight_multiline_comment(text)

    def _highlight_multiline_comment(self, text):
        start = 0

        if self.previousBlockState() == 1:
            start = 0
        else:
            match = self.comment_start.match(text)
            start = match.capturedStart() if match.hasMatch() else -1

        while start >= 0:
            end_match = self.comment_end.match(text, start + 2)

            if end_match.hasMatch():
                end = end_match.capturedEnd()
                length = end - start
                self.setCurrentBlockState(0)
            else:
                self.setCurrentBlockState(1)
                length = len(text) - start

            self.setFormat(start, length, self.colors['comment'])

            next_match = self.comment_start.match(text, start + length)
            start = next_match.capturedStart() if next_match.hasMatch() else -1
