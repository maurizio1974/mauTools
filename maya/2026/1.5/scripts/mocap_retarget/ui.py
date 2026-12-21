"""Window for mocap_retarget."""
import functools
import os
import traceback

import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel
import maya.OpenMayaUI as omui

from . import core, fullbody, live

try:
    from PySide6 import QtCore, QtWidgets
    from shiboken6 import wrapInstance
except ImportError:
    from PySide2 import QtCore, QtWidgets
    from shiboken2 import wrapInstance

OBJECT_NAME = "MocapRetargetWindow"
HEADERS = ("Part", "Source joint", "Target joint", "Control (FK)", "IK control / pole", "Follow", "Rotate offset",
           "Translate offset")
FOLLOW, TURN, MOVE = 5, 6, 7       # columns
RESTS = (("Bind pose", "bind"), ("Zero rotations", "zero"), ("Pose at frame", "frame"), ("Stored pose", "stored"))
_window = None


def safe(fn):
    """Show errors in the window instead of failing silently."""
    @functools.wraps(fn)
    def run(self, *_):
        try:
            return fn(self)
        except Exception as e:
            self.stop_live()
            if not isinstance(e, RuntimeError):
                traceback.print_exc()
            self.say(str(e) or type(e).__name__, True)
    return run


LIVE_MS = 33      # how often Live looks for a source that moves between frames


class Ladder(QtWidgets.QFrame):
    """Value ladder as in Houdini: hold the middle mouse button on a value, move up or down to pick the step, drag right
    to raise the value and left to lower it."""
    STEPS = (10.0, 1.0, 0.1)
    PIXELS = 8              # drag this far for one step

    def __init__(self, parent, begin, end):
        super(Ladder, self).__init__(parent, QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.field, self.begin, self.end, self.places = None, begin, end, []
        self.row, self.active = 1, False
        box = QtWidgets.QVBoxLayout(self)
        box.setContentsMargins(1, 1, 1, 1)
        box.setSpacing(1)
        self.head = QtWidgets.QLabel()
        self.labels = [QtWidgets.QLabel("%g" % x) for x in self.STEPS]
        for w in [self.head] + self.labels:
            w.setAlignment(QtCore.Qt.AlignCenter)
            w.setFixedSize(76, 22 if w is self.head else 32)
            box.addWidget(w)
        self.setStyleSheet("Ladder {background: #111;} QLabel {background: #3a3a3a; color: #ddd;}")
        self.head.setStyleSheet("background: #222; color: #fff;")

    def attach(self, widget, ready):
        """ready(position in the widget) gives the number field to change from there, or None."""
        widget.setProperty("ladderPlace", len(self.places))     # Qt may pass the same widget as another Python object
        self.places.append(ready)
        widget.installEventFilter(self)

    def eventFilter(self, widget, event):
        kind = event.type()
        if kind not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease,
                        QtCore.QEvent.MouseButtonDblClick):
            return False
        middle = QtCore.Qt.MiddleButton
        if self.active:
            if kind == QtCore.QEvent.MouseMove and event.buttons() & middle:
                self.drag(self.where(event))
            elif kind == QtCore.QEvent.MouseMove or event.button() == middle:
                self.active = False
                self.hide()
                self.end()
            return True
        if kind == QtCore.QEvent.MouseMove or event.button() != middle:
            return False
        if kind != QtCore.QEvent.MouseButtonRelease:
            self.field = self.places[int(widget.property("ladderPlace"))](event.pos())
            if self.field:
                self.begin()
                self.open(self.where(event))
        return True                 # on Linux a middle click would paste text into the field

    @staticmethod
    def where(event):
        return event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()

    def open(self, at):
        self.adjustSize()
        spot = at - self.labels[self.row].geometry().center()
        screen = QtWidgets.QApplication.screenAt(at)
        if screen:
            r = screen.availableGeometry()
            spot.setX(max(r.left(), min(spot.x(), r.right() - self.width())))
            spot.setY(max(r.top(), min(spot.y(), r.bottom() - self.height())))
        self.move(spot)
        self.box = QtCore.QRect(spot, self.size())
        self.active = True
        self.hold(at)
        self.show()
        self.raise_()

    def hold(self, at):
        """Count from here, with the step that is picked now."""
        self.x, self.base = at.x(), self.field.value()
        for i, w in enumerate(self.labels):
            w.setStyleSheet("background: #5285a6; color: #fff;" if i == self.row else "")
        self.head.setText(self.field.text())

    def drag(self, at):
        if self.box.left() <= at.x() <= self.box.right():      # beside the ladder the step stays as it is
            y = at.y() - self.box.top()
            row = next((i for i, w in enumerate(self.labels) if y <= w.geometry().bottom()), len(self.labels) - 1)
            if row != self.row:
                self.row = row
                self.hold(at)
        value = round(self.base + int((at.x() - self.x) / float(self.PIXELS)) * self.STEPS[self.row], 4)
        if abs(value - self.field.value()) > 1e-6:
            self.field.setValue(value)
            self.head.setText(self.field.text())


class Window(QtWidgets.QDialog):

    def __init__(self, parent=None):
        super(Window, self).__init__(parent)
        self.setObjectName(OBJECT_NAME)
        self.setWindowTitle("Mocap Retarget")
        self.setWindowFlags(QtCore.Qt.Window)
        self.resize(860, 920)
        self.setups, self.at = [self.blank()], 0
        self.busy = True
        self.live_jobs = []         # [setup, solver, what it last saw, node handles, pose set at the last frame change]
        self.live_nets = []         # characters driven by plug-in nodes; live_jobs holds the ones that cannot be
        self.live_hook = self.live_save = self.live_error = None
        self.live_busy = False
        self.picked = []            # the scene selection that the list last reacted to
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(LIVE_MS)
        self.timer.timeout.connect(self.live_tick)
        self.body = None
        self.body_timer = QtCore.QTimer(self)
        self.body_timer.setInterval(33)
        self.body_timer.timeout.connect(self.body_tick)
        self.build()
        self.read_scene()
        # called by Maya right after the scene changed; script jobs wait for idle time and can come too late
        self.jobs = [om.MSceneMessage.addCallback(m, self.read_scene)
                     for m in (om.MSceneMessage.kAfterOpen, om.MSceneMessage.kAfterNew)]
        self.jobs.append(om.MEventMessage.addEventCallback("SelectionChanged", self.scene_picked))
        self.jobs += [om.MEventMessage.addEventCallback("timeChanged", self.time_moved),
                      om.MConditionMessage.addConditionCallback("playingBack", self.time_moved)]
        self.jobs += [om.MEventMessage.addEventCallback(e, self.undone) for e in ("Undo", "Redo")]

    # ---- the characters of this scene
    @property
    def p(self):
        """The setup of the character shown in the window."""
        return self.setups[self.at]

    @p.setter
    def p(self, value):
        self.setups[self.at] = value

    @staticmethod
    def blank():
        p = core.new_profile()
        p["rows"] = core.all_rows()
        p["range"] = [int(cmds.playbackOptions(q=True, min=True)), int(cmds.playbackOptions(q=True, max=True))]
        return p

    def read_scene(self, *_):
        """Show the characters stored in the scene that is open now."""
        self.stop_live(False)
        self.stop_follow()
        self.body = None
        self.setups, self.at, note = [], 0, ""
        try:
            self.setups, self.at = core.load_scene()
        except Exception:
            traceback.print_exc()
            note = "The characters stored in this scene could not be read. "
        for p in self.setups:
            p["rows"] = core.all_rows(p["rows"])
            p["range"] = p["range"] or self.blank()["range"]
        found = len(self.setups)
        if not found:
            self.setups, self.at = [self.blank()], 0
        self.refresh(keep=False)
        if found:
            self.say("Found %d character%s stored in this scene." % (found, "" if found == 1 else "s"))
        else:
            self.say(note + "Select the mocap skeleton's root and press Set from selection, then do the same for the "
                     "target.", bool(note))

    def keep(self):
        if not self.live_nets and not self.live_jobs:
            for p in self.setups:
                core.lock_again(p)
        core.save_scene(self.setups, self.at)

    def chars(self):
        """The characters that the buttons act on."""
        if not self.everyone.isChecked():
            return [self.p]
        out = [p for p in self.setups if p["tgt_root"]]
        if not out:
            raise RuntimeError("Set a target character first.")
        seen = set()
        for p in out:
            if p["tgt_root"] in seen:
                raise RuntimeError("%s is the target of two characters in the list. Remove one, or turn off "
                                   "All characters." % p["tgt_root"].split("|")[-1])
            seen.add(p["tgt_root"])
        return out

    def pick(self, i):
        if not self.busy and 0 <= i < len(self.setups):
            self.at = i
            self.refresh()
            self.say("Showing " + core.label(self.p))

    @safe
    def add_char(self):
        self.setups.append(self.blank())
        self.at = len(self.setups) - 1
        self.refresh()
        self.say("New character. Set its mocap source and its target; the others are kept.")

    @safe
    def drop_char(self):
        self.stop_live()
        name = core.label(self.p)
        core.forget_values(self.p["rows"])
        self.setups.pop(self.at)
        if not self.setups:
            self.setups.append(self.blank())
        self.at = min(self.at, len(self.setups) - 1)
        self.refresh()
        self.say("Removed from the list: %s. Nothing in the scene was changed." % name)

    # ---- layout
    def button(self, text, slot, tip=""):
        b = QtWidgets.QPushButton(text)
        b.setAutoDefault(False)
        b.setToolTip(tip)
        b.clicked.connect(slot)
        return b

    def combo(self, items):
        c = QtWidgets.QComboBox()
        for text, data in items:
            c.addItem(text, data)
        c.currentIndexChanged.connect(self.pull)
        return c

    def build(self):
        main = QtWidgets.QVBoxLayout(self)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(QtWidgets.QLabel("Character"))
        self.who = QtWidgets.QComboBox()
        self.who.setToolTip("Each character has its own mocap, mapping, start poses, options and range.\n"
                            "The list is saved with the scene.")
        self.who.currentIndexChanged.connect(self.pick)
        h.addWidget(self.who, 1)
        h.addWidget(self.button("Add character", self.add_char, "Map another character to another mocap"))
        h.addWidget(self.button("Remove from list", self.drop_char,
                                "Forget this setup, with the keys on its Follow and Rotate values.\n"
                                "The character and its animation are not touched."))
        self.everyone = QtWidgets.QCheckBox("All characters")
        self.everyone.setToolTip("Preview, Live, Bake, Original position and Default pose act on every character in "
                                 "the list")
        self.everyone.toggled.connect(lambda *_: self.stop_live())
        h.addWidget(self.everyone)
        main.addLayout(h)
        box = QtWidgets.QGroupBox("1. Mocap, target and start poses")
        g = QtWidgets.QGridLayout(box)
        self.root, self.rest, self.frame = {}, {}, {}
        for i, (side, text) in enumerate((("src", "Source (mocap)"), ("tgt", "Target"))):
            self.root[side] = QtWidgets.QLineEdit()
            self.root[side].setReadOnly(True)
            self.rest[side] = self.combo(RESTS)
            self.frame[side] = QtWidgets.QSpinBox()
            self.frame[side].setRange(-100000, 100000)
            self.frame[side].valueChanged.connect(self.pull)
            g.addWidget(QtWidgets.QLabel(text), i, 0)
            g.addWidget(self.root[side], i, 1)
            g.addWidget(self.button("Set from selection", functools.partial(self.set_root, side),
                                    "Select the root joint, or the top group of a rig"), i, 2)
            g.addWidget(QtWidgets.QLabel("Start pose"), i, 3)
            g.addWidget(self.rest[side], i, 4)
            g.addWidget(self.frame[side], i, 5)
            g.addWidget(self.button("Store current", functools.partial(self.store, side),
                                    "Use the pose on screen now as the start pose"), i, 6)
        self.match = self.combo((("Match arms, legs and fingers", "limbs"), ("Match whole body", "body"),
                                 ("Do not match (poses already equal)", "off")))
        g.addWidget(QtWidgets.QLabel("Pose difference"), 2, 0)
        g.addWidget(self.match, 2, 1)
        main.addWidget(box)

        box = QtWidgets.QGroupBox("2. Mapping")
        v = QtWidgets.QVBoxLayout(box)
        h = QtWidgets.QHBoxLayout()
        for b in (self.button("Set from selection", self.set_cell,
                              "Click a cell, select the node in the scene, press this (or double-click the cell).\n"
                              "With several nodes selected in order, they fill the rows going down."),
                  self.button("Fill other side", self.other_side,
                              "Complete the empty left or right cells from the opposite side, by name"),
                  self.button("Auto map", self.auto_map,
                              "Guess the empty cells from joint and control names. Cells you set are kept."),
                  self.button("Select in scene", self.select_cells),
                  self.button("Find in list", self.find_row,
                              "Show the row of the bone or control selected in the scene.\n"
                              "While Live is on this happens by itself whenever you select one.")):
            h.addWidget(b)
        v.addLayout(h)
        h = QtWidgets.QHBoxLayout()
        for b in (self.button("Clear cells", self.clear_cells), self.button("Clear all", self.clear_all),
                  self.button("Load...", self.load), self.button("Save...", self.save)):
            h.addWidget(b)
        self.only_mapped = QtWidgets.QCheckBox("Hide empty rows")
        self.only_mapped.toggled.connect(lambda *_: self.refresh())
        h.addWidget(self.only_mapped)
        v.addLayout(h)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(QtWidgets.QLabel("Preset"))
        self.preset = QtWidgets.QComboBox()
        self.preset.setToolTip("Saved in the folder " + core.preset_dir())
        h.addWidget(self.preset, 1)
        h.addWidget(self.button("Load preset", self.load_preset, "Use the chosen preset on this character"))
        h.addWidget(self.button("Save as preset", self.save_preset,
                                "Save the mapping, start poses, options, adjustments and all Follow, Rotate and\n"
                                "Translate values under the name of the target"))
        v.addLayout(h)
        self.table = QtWidgets.QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(lambda r, c: self.set_cell() if c <= len(core.COLUMNS) else None)
        v.addWidget(self.table)
        main.addWidget(box, 1)

        self.tabs = QtWidgets.QTabWidget()
        page = QtWidgets.QWidget()
        self.tabs.addTab(page, "Retarget mocap")
        outer, main = main, QtWidgets.QVBoxLayout(page)
        box = QtWidgets.QGroupBox("3. Options")
        g = QtWidgets.QGridLayout(box)
        self.arms = self.combo((("FK", "fk"), ("IK", "ik")))
        self.legs = self.combo((("FK", "fk"), ("IK", "ik")))
        self.scale = self.number(0, 10000, "Auto", "0 = measured from leg length")
        self.height = self.number(-100000, 100000, None, "Raise or lower the result (cm)")
        self.lock = QtWidgets.QCheckBox("Lock planted feet (IK legs, bake only)")
        self.in_place = QtWidgets.QCheckBox("In place")
        for w in (self.lock, self.in_place):
            w.toggled.connect(self.pull)
        for k, (t, w) in enumerate((("Arms", self.arms), ("Legs", self.legs), ("Scale", self.scale), ("Height", self.height))):
            g.addWidget(QtWidgets.QLabel(t), 0, k * 2)
            g.addWidget(w, 0, k * 2 + 1)
        g.addWidget(self.lock, 1, 0, 1, 4)
        g.addWidget(self.in_place, 1, 4, 1, 2)
        main.addWidget(box)

        box = QtWidgets.QGroupBox("4. Retarget")
        v = QtWidgets.QVBoxLayout(box)
        h = QtWidgets.QHBoxLayout()
        h.addWidget(self.button("Preview this frame", self.preview))
        h.addWidget(self.button("Store adjustments", self.store_fix,
                                "Preview, rotate or move target controls by hand, then store. Applied to every frame.\n"
                                "Moves are added to the Translate offset of the part."))
        h.addWidget(self.button("Clear adjustments", self.clear_fix,
                                "Forget the stored rotations. For stored moves, use Reset on the part."))
        self.live = self.button("Live", self.toggle_live, "Follow the source continuously, for streaming")
        self.live.setCheckable(True)
        h.addWidget(self.live)
        v.addLayout(h)
        v.addWidget(self.button("Bake", self.bake, "Key every frame in the range"))
        main.addWidget(box)
        grid = QtWidgets.QGridLayout()
        drag = ("\n\nHold the middle mouse button and drag: up or down picks the step, right raises, left lowers.\n"
                "Right-click for keys. Once a value has a key, changing it sets a key on the current frame.")
        tips = ("How much of its own motion the part gets: 100% = as the mocap, 0% = still compared with what it hangs "
                "from,\nbelow 0% = the other way. The Follow column of the table can be dragged as well.",
                "Turns the part about this axis of its control, on top of the mocap.",
                "Moves the part (cm), on top of the mocap. FK: added to the control's own Translate values.\n"
                "Hips and IK hands and feet: along the control's axes, and it goes along when the part turns.\n"
                "Translate channels that the rig has locked are unlocked in this scene, and locked again by Reset.")
        self.follow_name = QtWidgets.QLabel()
        self.follow_name.setFixedWidth(88)          # so that the fields stay put
        grid.addWidget(self.follow_name, 0, 0)
        self.fields = []
        self.ladder = Ladder(self, self.drag_begin, self.drag_end)
        for i, name in enumerate(("Follow", "Rotate X", "Y", "Z", "Translate X", "Y", "Z")):
            kind = (i + 2) // 3             # 0 = follow, 1 = rotate, 2 = translate
            w = QtWidgets.QDoubleSpinBox()
            w.setDecimals(2 if i else 1)
            w.setRange(*((-200, 200), (-360, 360), (-100000, 100000))[kind])
            w.setSuffix((" %", u"\u00b0", " cm")[kind])
            w.setMinimumWidth(76)
            w.setAlignment(QtCore.Qt.AlignCenter)
            w.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
            w.setKeyboardTracking(False)
            w.setToolTip(tips[kind] + drag)
            w.valueChanged.connect(functools.partial(self.set_value, i))
            line = w.findChild(QtWidgets.QLineEdit)
            line.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            line.customContextMenuRequested.connect(functools.partial(self.key_menu, i))
            self.ladder.attach(line, lambda at, w=w: w if w.isEnabled() else None)
            self.fields.append(w)
            at = (int(kind == 2), 2 * (i - 3 if kind == 2 else i) + 1)
            grid.addWidget(QtWidgets.QLabel(name), *at)
            grid.addWidget(w, at[0], at[1] + 1)
            grid.setColumnStretch(at[1] + 1, 1)
        self.amount = self.fields[0]
        self.ladder.attach(self.table.viewport(), self.over_amount)
        v.insertLayout(1, grid)
        h = QtWidgets.QHBoxLayout()
        self.both = QtWidgets.QCheckBox("Both sides")
        self.both.setChecked(True)
        self.both.setToolTip("Change the left and the right part together; rotations and moves are mirrored")
        h.addWidget(self.both)
        self.key_buttons = [
            self.button("Set key", self.set_keys, "Key Follow and both offsets of the chosen parts on this frame.\n"
                                                  "Right-click a field to key only that one."),
            self.button("Remove key", self.cut_keys, "Remove their keys on this frame"),
            self.button("Show curves", self.show_curves, "Open the keys of the chosen parts in the Graph Editor"),
            self.button("Reset", self.reset_values, "Back to 100% and no offsets (sets a key where there is animation)")]
        for b in self.key_buttons:
            h.addWidget(b)
        v.insertLayout(2, h)
        self.table.itemSelectionChanged.connect(self.show_values)
        main.addStretch()
        main = outer
        self.tabs.addTab(self.build_body(), "Full body IK")
        main.addWidget(self.tabs)
        h = QtWidgets.QHBoxLayout()
        self.start, self.end = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for t, w in (("Start", self.start), ("End", self.end)):
            w.setRange(-100000, 1000000)
            w.valueChanged.connect(self.pull_range)
            h.addWidget(QtWidgets.QLabel(t))
            h.addWidget(w)
        h.addWidget(self.button("Use timeline range", self.timeline))
        h.addWidget(self.button("Use mocap range", self.mocap_range, "First to last key of the source"))
        h.addStretch()
        h.addWidget(self.button("Original position", self.home,
                                "Put the character back as it was before this tool first moved it"))
        h.addWidget(self.button("Default pose", self.default, "Mapped controls to zero; a plain skeleton to its "
                                "bind pose"))
        main.addLayout(h)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setAlignment(QtCore.Qt.AlignTop)
        # room for long messages, or the fields above would move while you drag them
        self.status.setMinimumHeight(3 * self.status.fontMetrics().lineSpacing() + 4)
        main.addWidget(self.status)

    def build_body(self):
        page = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(page)
        h = QtWidgets.QHBoxLayout()
        self.create_btn = self.button("Create on target", self.body_create,
                                      "Build the control rig from the target's start pose. Needs no source.")
        self.follow = self.button("Target follows", self.body_follow, "Show the result on the target while you pose")
        self.follow.setCheckable(True)
        self.remove_btn = self.button("Remove", self.body_remove,
                                      "Delete the control rig. Bake first to keep the work.")
        for b in (self.create_btn, self.follow, self.remove_btn):
            h.addWidget(b)
        v.addLayout(h)

        self.body_panel = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(self.body_panel)
        h.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.body_panel)
        box = QtWidgets.QGroupBox("Pins: what stays put when you pull something else")
        g = QtWidgets.QGridLayout(box)
        self.pin = {}
        columns = (("Head", "Chest", "Hips"), ("hand", "elbow"), ("foot", "knee"))
        for c, want in enumerate(columns):
            for k, t in enumerate(("Move", "Turn")):
                g.addWidget(QtWidgets.QLabel(t), 0, c * 3 + 1 + k)
            part = [x for x in fullbody.PINS if x[0].split()[-1] in want]
            for i, (label, eff) in enumerate(part):
                g.addWidget(self.button(label, functools.partial(self.body_select, eff),
                                        "Select this control (Shift adds)"), i + 1, c * 3)
                for k, tip in enumerate(("Hold its position", "Hold its rotation")):
                    w = QtWidgets.QCheckBox()
                    w.setToolTip(tip)
                    w.clicked.connect(functools.partial(self.body_pin, eff))
                    g.addWidget(w, i + 1, c * 3 + 1 + k)
                    self.pin[eff, k] = w
        h.addWidget(box, 1)
        side = QtWidgets.QVBoxLayout()
        for t, k in (("Pin feet", "feet"), ("Pin hands and feet", "ends"), ("Unpin all", "none")):
            side.addWidget(self.button(t, functools.partial(self.body_preset, k)))
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("Whole body follows", 1)
        self.mode.addItem("Only the pulled limb", 2)
        self.mode.activated.connect(self.body_mode)
        side.addWidget(self.mode)
        side.addStretch()
        h.addLayout(side)

        self.body_keys = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(self.body_keys)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.button("Copy motion to body", self.body_capture,
                                "Copy the target's animation in the range to the control rig, to edit it"))
        h.addWidget(self.button("Key pose", self.body_key, "Key the whole pose at this frame"))
        h.addWidget(QtWidgets.QLabel("Fade"))
        self.fade = QtWidgets.QSpinBox()
        self.fade.setRange(0, 1000)
        self.fade.setValue(10)
        self.fade.setSuffix(" frames")
        self.fade.setSpecialValueText("Off")
        self.fade.setToolTip("Blend the edit in and out over this many frames, on its own animation layer.\n"
                             "Off = a plain key.")
        h.addWidget(self.fade)
        h.addWidget(self.button("Bake to target", self.body_bake, "Key the target on every frame in the range"), 1)
        v.addWidget(self.body_keys)
        v.addStretch()
        return page

    def number(self, lo, hi, special, tip):
        w = QtWidgets.QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setDecimals(3)
        w.setToolTip(tip)
        if special:
            w.setSpecialValueText(special)
        w.valueChanged.connect(self.pull)
        return w

    def say(self, text, error=False):
        self.status.setText(text)
        self.status.setStyleSheet("color: #ff8070;" if error else "")

    # ---- profile <-> widgets
    def refresh(self, keep=True):
        self.busy = True
        p = self.p
        self.who.clear()
        self.who.addItems(["%d.  %s" % (i + 1, core.label(x)) for i, x in enumerate(self.setups)])
        self.who.setCurrentIndex(self.at)
        for w, v in zip((self.start, self.end), p["range"]):
            w.setValue(v)
        for side in ("src", "tgt"):
            self.root[side].setText(p[side + "_root"].split("|")[-1])
            r = p[side + "_rest"]
            self.rest[side].setCurrentIndex(self.rest[side].findData(r["kind"]))
            self.frame[side].setValue(int(r["frame"]))
            self.frame[side].setEnabled(r["kind"] == "frame")
        for c, k in ((self.match, "match"), (self.arms, "arms"), (self.legs, "legs")):
            c.setCurrentIndex(c.findData(p[k]))
        self.scale.setValue(p["scale"])
        self.height.setValue(p["height"])
        self.lock.setChecked(p["foot_lock"])
        self.in_place.setChecked(p["in_place"])
        self.table.setRowCount(len(p["rows"]))
        for i, r in enumerate(p["rows"]):
            for c, text in enumerate([r["slot"]] + [core.leaf(r[k]) for k in core.COLUMNS]):
                item = QtWidgets.QTableWidgetItem(text)
                if c:
                    item.setToolTip(r[core.COLUMNS[c - 1]])
                self.table.setItem(i, c, item)
            self.table.setItem(i, FOLLOW, QtWidgets.QTableWidgetItem(self.percent(r)))
            self.table.setItem(i, TURN, QtWidgets.QTableWidgetItem(self.turn(r)))
            self.table.setItem(i, MOVE, QtWidgets.QTableWidgetItem(self.move_text(r)))
            self.table.setRowHidden(i, self.only_mapped.isChecked() and not core.mapped(r))
        self.list_presets()
        self.busy = False
        self.show_values()
        self.body_adopt()
        if keep:
            self.keep()

    def pull_range(self, *_):
        if not self.busy:
            self.p["range"] = [self.start.value(), self.end.value()]
            self.keep()

    def pull(self, *_):
        if self.busy:
            return
        p = self.p
        for side in ("src", "tgt"):
            p[side + "_rest"]["kind"] = self.rest[side].currentData()
            p[side + "_rest"]["frame"] = self.frame[side].value()
            self.frame[side].setEnabled(self.rest[side].currentData() == "frame")
        p.update(match=self.match.currentData(), arms=self.arms.currentData(), legs=self.legs.currentData(),
                 scale=self.scale.value(), height=self.height.value(), foot_lock=self.lock.isChecked(),
                 in_place=self.in_place.isChecked())
        self.stop_live()
        self.keep()

    # ---- Follow amounts and offsets
    @staticmethod
    def percent(r):
        return "" if r["slot"] == "hips" or not core.mapped(r) else "%g %%" % round(core.values(r)[0], 1)

    @staticmethod
    def turn(r, at=1):
        v = [round(x, 2) + 0.0 for x in core.values(r)[at:at + 3]] if core.mapped(r) else []
        return ",  ".join("%g" % x for x in v) if any(v) else ""

    def move_text(self, r):
        return self.turn(r, 4)

    def value_rows(self):
        """The chosen parts."""
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [r for r in rows if r < len(self.p["rows"]) and core.mapped(self.p["rows"][r])]

    def show_values(self):
        if self.busy:
            return
        rows = [self.p["rows"][i] for i in self.value_rows()]
        now = core.values(rows[0]) if rows else core.PLAIN
        self.busy = True
        for i, w in enumerate(self.fields):
            w.setEnabled(bool(rows) and (i > 0 or rows[0]["slot"] != "hips" or len(rows) > 1))
            w.setValue(now[i])
            state = core.key_state(rows[0], i) if rows else 0       # the colours of Maya's channel box
            w.setStyleSheet(("", "background: #dd727a; color: #111;", "background: #cd2729; color: #fff;")[state])
        for w in [self.both] + self.key_buttons:
            w.setEnabled(bool(rows))
        self.follow_name.setText((rows[0]["slot"] + (" +%d" % (len(rows) - 1) if len(rows) > 1 else "")) + ":"
                                 if rows else "Pick a part:")
        self.busy = False

    def show_cells(self, rows):
        for i in rows:
            for c, text in ((FOLLOW, self.percent), (TURN, self.turn), (MOVE, self.move_text)):
                self.table.item(i, c).setText(text(self.p["rows"][i]))

    def time_moved(self, *_):
        """Another frame: show the values as they are now. Not during playback, as that would slow it down."""
        if self.ladder.active or cmds.play(q=True, state=True) or not any(r.get("node") for p in self.setups for r in p["rows"]):
            return
        self.show_cells([i for i, r in enumerate(self.p["rows"]) if r.get("node")])
        self.show_values()

    def undone(self, *_):
        self.time_moved()
        for p in self.setups:
            if any(r.get("node") for r in p["rows"]):
                self.use_values(p)

    def over_amount(self, at):
        """Middle button on the table: is this a Follow cell? Its row gets selected, unless it already is."""
        i = self.table.indexAt(at)
        if i.column() != FOLLOW or not self.percent(self.p["rows"][i.row()]):
            return None
        if i.row() not in self.value_rows():
            self.table.setCurrentCell(i.row(), i.column())
        return self.amount

    def drag_begin(self):
        cmds.undoInfo(openChunk=True, chunkName="MocapRetargetValue")

    def drag_end(self):
        cmds.undoInfo(closeChunk=True)
        self.show_values()

    def set_value(self, i, *_):
        if not self.busy:
            self.change([i], self.fields[i].value())

    def reset_values(self, *_):
        self.change(range(len(core.VALUES)), None)

    def partners(self):
        """{row: the row it mirrors, or itself} for the chosen parts, and their other side if that goes along."""
        rows = self.value_rows()
        out = {i: i for i in rows}
        if not rows or not self.both.isChecked():
            return out
        slots = {r["slot"]: i for i, r in enumerate(self.p["rows"]) if core.mapped(r)}
        side = next((self.p["rows"][i]["slot"][-2:] for i in rows if self.p["rows"][i]["slot"][-2:] in ("_L", "_R")), "")
        for i in rows:
            s = self.p["rows"][i]["slot"]
            if s[-2:] in ("_L", "_R"):
                a, b = s[:-2] + side, s[:-2] + ("_R" if side == "_L" else "_L")
                if a in slots:
                    out[slots[a]] = slots[a]
                    if b in slots:
                        out[slots[b]] = slots[a]
        return out

    def mirror_solver(self):
        """Knows how the axes of left and right controls relate. Kept, because it has to pose the target to find out."""
        p = self.p
        want = core.json.dumps([[[r[c] for c in core.COLUMNS] for r in p["rows"]], p["tgt_rest"], p["arms"], p["legs"]],
                               sort_keys=True)
        if getattr(self, "mirror", (None,))[0] != want:
            net = next((n for n in self.live_nets if n.s.p is p), None)
            self.mirror = want, net.s if net else core.Retargeter(p, target_only=True)
        return self.mirror[1]

    def change(self, which, value):
        """Set values on the chosen parts; None = back to the start."""
        try:
            p, pairs = self.p, self.partners()
            rows = p["rows"]
            s = self.mirror_solver() if any(which) and value is not None and any(a != b for a, b in pairs.items()) else None
            names = {own["slot"]: r["slot"] for r, own in s.links} if s else {}
            for i in sorted(pairs, key=lambda i: pairs[i] != i):        # originals first, then what mirrors them
                for k in which:
                    if k == 0 and rows[i]["slot"] == "hips":
                        continue
                    new = core.PLAIN[k] if value is None else value
                    if pairs[i] == i or value is None or k == 0:
                        core.put_value(rows[i], k, new)
                    else:
                        own = rows[pairs[i]]
                        for j, x in core.mirror_value(s, names[own["slot"]], k, core.values(own)).items():
                            core.put_value(rows[i], j, x)
            core.remember(p)
            opened = core.unlock(p)
            for job in self.live_jobs if opened else ():
                job[3].clear()              # it remembers which channels were locked
            self.show_cells(pairs)
            if not self.ladder.active:
                self.show_values()
            self.keep()
            on = self.use_values(p)
            text = "reset" if value is None else "%s %g" % (("follow", "rotate X", "rotate Y", "rotate Z", "translate X", "translate Y",
                                                                   "translate Z")[which[0]], value)
            note = ""
            if any(rows[i]["slot"].split("_")[0] in part for k, part in (
                    ("arms", ("upperArm", "lowerArm")), ("legs", ("thigh", "shin"))) if p[k] == "ik" for i in pairs):
                note = " Upper and lower limbs only use this in FK; with IK the hand or foot places them."
            elif opened:
                note = " The rig had Translate locked on %s; unlocked in this scene until you reset it." % ", ".join(opened)
            elif value and which[0] > 3:
                stuck = [rows[i]["slot"] for i in sorted(pairs) if self.held(rows[i], which[0])]
                if stuck:
                    note = " This Translate channel is locked or driven, so it cannot move: %s." % ", ".join(stuck[:6])
            self.say("%s: %s.%s%s" % (", ".join(rows[i]["slot"] for i in sorted(pairs)[:6]), text, note,
                                      "" if on else " Turn Live on to see it, or Preview. Bake uses it too."))
        except Exception as e:
            if not isinstance(e, RuntimeError):
                traceback.print_exc()
            self.say(str(e) or type(e).__name__, True)

    def held(self, row, i):
        """Is this part an FK control whose translate channel cannot be set? (Live drives the ones it can.)"""
        node = core.driven_node(self.p, row)
        if not node or not cmds.objExists(node):
            return False
        plug = "%s.t%s" % (node, "xyz"[i - 4])
        feed = cmds.listConnections(plug, s=True, d=False) or []
        return not cmds.getAttr(plug, settable=True) and not any(cmds.nodeType(x) == live.NODE for x in feed)

    def use_values(self, p):
        """Pass changed values on to Live. Returns whether this character is live."""
        on = False
        for n in self.live_nets:
            if n.s.p is p:
                on = True
                n.set_values()
        for job in self.live_jobs:
            if job[0] is p:
                job[2] = None                   # pose it again
                on = True
        return on

    # ---- keys on them
    def keyed_rows(self):
        rows = [self.p["rows"][i] for i in sorted(self.partners())]
        if not rows:
            raise RuntimeError("Click a part in the table first.")
        return rows

    def edit_keys(self, which, what):
        """what: set, cut (this frame) or clear (all)"""
        try:
            rows, n = self.keyed_rows(), 0
            cmds.undoInfo(openChunk=True, chunkName="MocapRetargetKeys")
            try:
                for r in rows:
                    use = [i for i in which if i or r["slot"] != "hips"]
                    if what == "set":
                        core.key_values(self.p, r, use)
                        n += len(use)
                    else:
                        n += core.unkey_values(r, use, what == "clear")
            finally:
                cmds.undoInfo(closeChunk=True)
            self.show_cells([i for i, r in enumerate(self.p["rows"]) if r.get("node")])
            self.show_values()
            self.keep()
            self.use_values(self.p)
            where = "" if what == "clear" else " on frame %g" % cmds.currentTime(q=True)
            self.say("%s %d keys%s: %s" % ("Set" if what == "set" else "Removed", n, where,
                                           ", ".join(r["slot"] for r in rows[:6])) if n else "There is no key%s." % where)
        except Exception as e:
            if not isinstance(e, RuntimeError):
                traceback.print_exc()
            self.say(str(e) or type(e).__name__, True)

    def set_keys(self, *_):
        self.edit_keys(range(len(core.VALUES)), "set")

    def cut_keys(self, *_):
        self.edit_keys(range(len(core.VALUES)), "cut")

    def key_menu(self, i, at):
        m = QtWidgets.QMenu(self)
        for text, what in (("Set key", "set"), ("Remove key on this frame", "cut"), ("Remove all keys", "clear")):
            m.addAction(text).triggered.connect(functools.partial(lambda w, *_: self.edit_keys([i], w), what))
        m.popup(self.fields[i].mapToGlobal(at))

    @safe
    def show_curves(self):
        nodes = [core.holder(r) for r in self.keyed_rows() if core.holder(r)]
        if not nodes:
            raise RuntimeError("These parts have no keys yet. Press Set key first.")
        cmds.select(nodes)
        mel.eval("GraphEditor")

    # ---- characters and mapping
    def selected(self):
        sel = cmds.ls(sl=True, long=True, type="transform")
        if not sel:
            raise RuntimeError("Select something in the scene first.")
        return sel[0]

    def set_root(self, side, *_):
        try:
            self.p[side + "_root"] = self.selected()
        except RuntimeError as e:
            return self.say(str(e), True)
        self.p[side + "_rest"]["stored"] = {}
        for r in self.p["rows"]:
            r.update(source="") if side == "src" else r.update(source="", joint="", ctrl="", ik="")
        self.p["corrections"] = {}
        if side == "tgt":
            self.stop_live()
            core.forget_values(self.p["rows"])
            # the same character may already be in the list with another mocap
            twin = [q for q in self.setups if q is not self.p and q["tgt_root"] == self.p["tgt_root"]]
            self.p["home"] = dict(twin[0]["home"]) if twin else {}
            self.p["unlocked"] = {}
        self.stop_live()
        if self.p["tgt_root"]:
            self.auto_map()
        else:
            self.refresh()
        keys = core.key_range(self.p["src_root"]) if side == "src" else None
        if keys and (keys[0] > self.end.value() or keys[1] < self.start.value()):
            self.start.setValue(keys[0])
            self.end.setValue(keys[1])
            self.say("%s The mocap is on frames %d-%d, outside the timeline, so the range was set to that." % (
                (self.status.text(),) + keys))

    def need_roots(self, *sides):
        for k, n in (("src_root", "source"), ("tgt_root", "target")):
            if sides and n not in sides:
                continue
            if not self.p[k] or not cmds.objExists(self.p[k]):
                raise RuntimeError("Set the %s character first." % n)

    @safe
    def auto_map(self):
        self.need_roots("target")
        if self.p["src_root"]:
            self.need_roots("source")
        self.stop_live()
        found = core.automap(self.p["src_root"], self.p["tgt_root"])
        self.p["rows"] = core.all_rows(self.p["rows"], found)      # cells set by hand are kept
        has = lambda part: any(r["ik"] for r in self.p["rows"] if r["slot"].startswith(part + "_"))
        self.p["arms"], self.p["legs"] = "fk", "ik" if has("foot") else "fk"
        self.refresh()
        n = sum(1 for r in self.p["rows"] if r["joint"] or r["ctrl"] or r["ik"])
        joints, ctrls = core.scan(self.p["tgt_root"])
        if n < 15:
            names = [core.leaf(x) for x in (ctrls or joints)
                     if not any(x in (r["joint"], r["ctrl"], r["ik"]) for r in self.p["rows"])]
            return self.say("Only %d parts recognised among %d joints and %d controls under %s. Fill in the rest by "
                            "hand. Names not recognised: %s" % (n, len(joints), len(ctrls), core.leaf(
                                self.p["tgt_root"]), ", ".join(names[:8]) or "none"), True)
        if not self.p["src_root"]:
            return self.say("Mapped %d target parts. Set the source to retarget, or open Full body IK to pose." % n)
        gaps = [r["slot"] for r in self.p["rows"] if not r["source"] and core.mapped(r)]
        self.say("Mapped %d parts.%s Check the table, then Preview." %
                 (n, " No source joint for: %s." % ", ".join(gaps[:8]) if gaps else ""))

    def cells(self):
        out = [(i.row(), core.COLUMNS[i.column() - 1]) for i in self.table.selectedIndexes()
               if 0 < i.column() <= len(core.COLUMNS)]
        if not out:
            raise RuntimeError("Click a joint or control cell in the table first (not Part or Follow).")
        return out

    @safe
    def set_cell(self):
        """Put the selection in the table, one node per row going down, then move on to the next row."""
        nodes = cmds.ls(sl=True, long=True, type="transform")
        if not nodes:
            raise RuntimeError("Select a joint or control in the scene first.")
        row, col = min(self.cells())
        shown = [i for i in range(row, len(self.p["rows"])) if not self.table.isRowHidden(i)]
        if len(nodes) > len(shown):
            raise RuntimeError("%d nodes are selected but only %d rows are left." % (len(nodes), len(shown)))
        for i, n in zip(shown, nodes):
            r = self.p["rows"][i]
            r[col] = n
            if col == "ik" and r["slot"][:4] in ("hand", "foot"):
                self.p["arms" if r["slot"][:4] == "hand" else "legs"] = "ik"
        side = "src_root" if col == "source" else "tgt_root"
        if not self.p[side]:
            self.p[side] = "|" + nodes[0].split("|")[1]
        self.stop_live()
        self.refresh()
        done = "%s = %s" % (self.p["rows"][shown[len(nodes) - 1]]["slot"], core.leaf(nodes[-1]))
        if len(nodes) < len(shown):
            nxt = shown[len(nodes)]
            self.table.setCurrentCell(nxt, core.COLUMNS.index(col) + 1)
            done += ".  Next: " + self.p["rows"][nxt]["slot"]
        self.say(done)

    @safe
    def clear_cells(self):
        for row, col in self.cells():
            self.p["rows"][row][col] = ""
        self.stop_live()
        self.refresh()

    @safe
    def clear_all(self):
        self.stop_live()
        core.forget_values(self.p["rows"])
        self.p.update(rows=core.all_rows(), corrections={})
        self.refresh()
        self.say("Mapping cleared. Click a cell, select a node in the scene, then Set from selection.")

    @safe
    def other_side(self):
        n = core.fill_other_side(self.p["rows"])
        self.stop_live()
        self.refresh()
        self.say("Filled %d cells on the other side." % n if n else
                 "Nothing filled: no matching left/right names for the empty cells.", not n)

    @safe
    def select_cells(self):
        cmds.select([n for n in (self.p["rows"][r][c] for r, c in self.cells()) if n and cmds.objExists(n)])

    def rows_of(self, p, nodes):
        """Where the nodes are mapped: {(row, column)}. A node that is not mapped counts for its nearest mapped parent."""
        cells = {}
        for i, r in enumerate(p["rows"]):
            for c, k in enumerate(core.COLUMNS):
                if r[k]:
                    cells.setdefault(r[k], set()).add((i, c + 1))
        out = set()
        for n in nodes:
            while n and n not in cells:
                n = n.rpartition("|")[0]
            out |= cells.get(n, set())
        return out

    def reveal(self):
        """Bring the rows of the scene selection into view. False if none of it is mapped."""
        nodes = cmds.ls(sl=True, long=True, objectsOnly=True, dag=False) or []
        order = [self.at] + [i for i in range(len(self.setups)) if i != self.at]
        for at in order:
            found = self.rows_of(self.setups[at], nodes)
            if found:
                break
        else:
            return False
        if at != self.at:
            self.who.setCurrentIndex(at)
        rows = sorted({r for r, _ in found})
        marked = {(i.row(), i.column()) for i in self.table.selectedIndexes()}
        if not found <= marked:
            model, sel = self.table.model(), QtCore.QItemSelection()
            for r, c in found | {(r, c) for r in rows for c in (0, FOLLOW, TURN, MOVE)}:
                sel.select(model.index(r, c), model.index(r, c))
            pick = self.table.selectionModel()
            r, c = min(found)
            pick.setCurrentIndex(model.index(r, c), QtCore.QItemSelectionModel.NoUpdate)
            pick.select(sel, QtCore.QItemSelectionModel.ClearAndSelect)
        self.table.scrollToItem(self.table.item(rows[0], 0), QtWidgets.QAbstractItemView.PositionAtCenter)
        return True

    @safe
    def find_row(self):
        if not cmds.ls(sl=True):
            raise RuntimeError("Select a bone or control in the scene first.")
        if not self.reveal():
            raise RuntimeError("The selection is not mapped on any character in the list.")
        self.say("Found: " + ", ".join(self.p["rows"][i]["slot"] for i in
                                       sorted({x.row() for x in self.table.selectedIndexes()})))

    def scene_picked(self, *_):
        """Only while Live is on: when mapping, the cell you clicked has to stay selected."""
        now = cmds.ls(sl=True, long=True)
        if now != self.picked:              # Maya also reports this when nothing changed, like when Live starts
            self.picked = now
            if self.live.isChecked() and not self.ladder.active:
                self.reveal()

    @safe
    def save(self):
        f = cmds.fileDialog2(fileMode=0, fileFilter="Mapping (*.json)")
        if f:
            core.save_profile(self.p, f[0])
            self.say("Saved " + f[0])

    @safe
    def load(self):
        self.need_roots()
        f = cmds.fileDialog2(fileMode=1, fileFilter="Mapping (*.json)")
        if f:
            self.load_file(f[0])

    def list_presets(self):
        """Offer what is in the folder now, with this character's own preset chosen."""
        own, names = core.preset_name(self.p["tgt_root"]), core.presets()
        self.preset.clear()
        for n, path in names.items():
            self.preset.addItem(n, path)
        self.preset.setCurrentIndex(self.preset.findText(own) if own in names else -1)

    @safe
    def save_preset(self):
        self.need_roots("target")
        name = core.preset_name(self.p["tgt_root"])
        if name in core.presets() and cmds.confirmDialog(
                title="Mocap Retarget", icon="question", message="Replace the preset %s?" % name,
                button=["Replace", "Cancel"], defaultButton="Replace", cancelButton="Cancel",
                dismissString="Cancel") != "Replace":
            return self.say("Cancelled.")
        try:
            path = core.save_preset(self.p)
        except (IOError, OSError) as e:
            raise RuntimeError("The preset could not be saved: %s" % e)
        self.list_presets()
        self.say("Saved preset " + path)

    @safe
    def load_preset(self):
        path = self.preset.currentData()
        if not path:
            raise RuntimeError("Choose a preset in the list first.")
        if not os.path.exists(path):
            self.list_presets()
            raise RuntimeError("That preset is no longer in the folder.")
        self.need_roots()
        self.load_file(path)

    def load_file(self, path):
        self.stop_live()
        old = self.p
        new, missing = core.load_profile(path, old["src_root"], old["tgt_root"])
        have = {r["slot"]: r for r in old["rows"]}
        other = not any(r["source"] for r in new["rows"])       # made with another mocap skeleton: keep this mapping
        if other:
            new["src_rest"] = old["src_rest"]
        self.p = new
        self.p.update(home=old["home"], range=old["range"], unlocked=old["unlocked"])
        self.p["rows"] = core.all_rows(self.p["rows"])
        for r in self.p["rows"]:
            was = have.get(r["slot"], {})
            if other:
                r["source"] = was.get("source", "")
            if was and core.shifts(was):        # so that a control that was moved goes back
                r.setdefault("shift", [0.0, 0.0, 0.0])
        nodes = {r["slot"]: core.holder(r) for r in old["rows"]}
        for r in self.p["rows"]:        # values with keys keep them
            if nodes.get(r["slot"]):
                new = core.values(r)
                r["node"] = nodes[r["slot"]]
                for i, v in enumerate(new):
                    if not core.key_state(r, i):
                        core.put_value(r, i, v)
        self.refresh()
        self.say("Not found on these characters: " + ", ".join(missing[:8]) if missing else
                 "Loaded %s.%s" % (os.path.basename(path), " It was made with another mocap skeleton, so the source "
                                   "column was kept." if other else ""), bool(missing))

    def store(self, side, *_):
        try:
            core.store_pose(self.p, side + "_rest")
        except RuntimeError as e:
            return self.say(str(e), True)
        self.stop_live()
        self.refresh()
        self.say("Stored the current pose as the start pose.")

    # ---- retargeting
    def solver(self, p=None):
        s = core.Retargeter(p or self.p)
        return s, (" Note: " + " ".join(s.warnings)) if s.warnings else ""

    def solvers(self):
        """Ready to move the characters: ([(setup, solver)], note). Fails before anything has moved."""
        out, notes = [], []
        chars = self.chars()
        for p in chars:
            try:
                s, note = self.solver(p)
            except RuntimeError as e:
                raise RuntimeError("%s: %s" % (core.label(p), e) if len(chars) > 1 else str(e))
            out.append((p, s))
            if note not in notes:
                notes.append(note)
        for p in chars:
            core.remember(p)
            core.unlock(p)                  # a preset can bring offsets for channels that are locked here
        self.keep()
        return out, ("  %d characters." % len(out) if len(out) > 1 else "") + "".join(notes)

    def put_back(self, fn, done):
        """Original position / Default pose, in one undo step."""
        self.stop_live()
        self.stop_follow()
        chars = self.chars()
        keys = [k for p in chars for k in core.animated(p)]
        cut = False
        if keys:
            answer = cmds.confirmDialog(
                title="Mocap Retarget", icon="question", button=["Remove keys", "Keep keys", "Cancel"],
                defaultButton="Keep keys", cancelButton="Cancel", dismissString="Cancel",
                message="The mapped controls have animation. If it stays, they go back to it on the next frame change.\n\n"
                        "Remove ALL keys on the mapped controls, including any made by hand? (Undo brings them back.)")
            if answer == "Cancel":
                return self.say("Cancelled.")
            cut = answer == "Remove keys"
        auto = cmds.autoKeyframe(q=True, state=True)
        cmds.undoInfo(openChunk=True, chunkName="MocapRetargetPutBack")
        cmds.autoKeyframe(state=False)
        try:
            if fn is core.go_default:
                for p in chars:
                    core.remember(p)
            if cut:
                for n, a in keys:
                    cmds.cutKey(n, at=a, clear=True)
            stuck = [n for p in chars for n in fn(p)]
        finally:
            cmds.autoKeyframe(state=auto)
            cmds.undoInfo(closeChunk=True)
        self.keep()
        if stuck:
            return self.say("%s Held by something else: %s" % (done, ", ".join(core.leaf(n) for n in stuck[:6])), True)
        self.say(done + (" The keys are still there and take over on the next frame change." if keys and not cut else ""))

    @safe
    def home(self):
        self.put_back(core.go_home, "Back in the original position.")

    @safe
    def default(self):
        self.put_back(core.go_default, "Default pose set.")

    @safe
    def preview(self):
        self.stop_live()
        todo, note = self.solvers()
        cmds.undoInfo(openChunk=True)
        auto = cmds.autoKeyframe(q=True, state=True)
        cmds.autoKeyframe(state=False)
        try:
            for _, s in todo:
                s.preview()
        finally:
            cmds.autoKeyframe(state=auto)
            cmds.undoInfo(closeChunk=True)
        self.say("Previewed at scale %s.%s" % (", ".join("%.3f" % s.scale for _, s in todo), note))

    @safe
    def store_fix(self):
        self.stop_live()
        # the start pose is read without disturbing the hand-made adjustment
        n, moved = core.Retargeter(self.p, by_hand=True).store_corrections()
        self.refresh()
        self.say("Stored adjustments: %d controls turned, %d moved.%s" % (
            n, moved, " The moves are in the Translate offset column." if moved else ""))

    @safe
    def clear_fix(self):
        self.p["corrections"] = {}
        self.stop_live()
        self.keep()
        self.say("Stored rotations cleared. Translate offsets stay; use Reset on a part to clear them.")

    @safe
    def timeline(self):
        self.start.setValue(int(cmds.playbackOptions(q=True, min=True)))
        self.end.setValue(int(cmds.playbackOptions(q=True, max=True)))

    @safe
    def mocap_range(self):
        self.need_roots("source")
        r = core.key_range(self.p["src_root"])
        if not r:
            raise RuntimeError("The source has no keys.")
        self.start.setValue(r[0])
        self.end.setValue(r[1])
        self.say("Range set to the mocap: %d-%d." % r)

    @safe
    def bake(self):
        self.stop_live()
        todo, note = self.solvers()
        for p, _ in todo:
            if p["range"][1] < p["range"][0]:
                raise RuntimeError("%s: the end frame is before the start frame." % core.label(p))
        self.stop_follow()
        dlg, progress = self.progress("Baking...")
        cmds.undoInfo(openChunk=True, chunkName="MocapRetarget")
        try:
            for i, (p, s) in enumerate(todo):
                if len(todo) > 1:
                    dlg.setLabelText("Baking %d of %d: %s" % (i + 1, len(todo), p["tgt_root"].split("|")[-1]))
                done = s.bake(p["range"][0], p["range"][1],
                              lambda k, n, i=i: progress(i * n + k, len(todo) * n))
                if not done:
                    break
        finally:
            cmds.undoInfo(closeChunk=True)
            dlg.close()
        spans = ", ".join(dict.fromkeys("%d-%d" % tuple(p["range"]) for p, _ in todo))
        self.say("Baked frames %s.%s" % (spans, note) if done
                 else "Cancelled. Undo to remove the partial result.", not done)

    @safe
    def toggle_live(self):
        if not self.live.isChecked():
            return self.stop_live()
        self.stop_follow()
        self.picked = cmds.ls(sl=True, long=True)
        todo, note = self.solvers()
        self.live_error, why = None, []
        if not cmds.pluginInfo(live.PLUGIN, q=True, loaded=True):
            self.say("Loading the Live plug-in. If Maya asks about mocapRetargetNode.so, press Allow.")
            QtWidgets.QApplication.processEvents()
        for p, s in todo:
            try:
                self.live_nets.append(live.Network(s))
            except RuntimeError as e:       # pose this one from outside, a frame late while playing
                self.live_jobs.append([p, s, None, {}, None])
                why.append("%s: %s" % (p["tgt_root"].split("|")[-1], e))
        self.live_save = om.MSceneMessage.addCallback(om.MSceneMessage.kBeforeSave, self.live_saving)
        if self.live_jobs:
            self.live_tick()
            self.live_hook = om.MDGMessage.addTimeChangeCallback(self.live_frame)
            self.timer.start(LIVE_MS)
        self.live.setChecked(True)
        if why:
            self.say("Live, but slower and less exact for %s. If it has keys, use Default pose > Remove keys first.%s" %
                     ("; ".join(why), note))
        else:
            self.say("Live: the target follows the source. Its controls are locked to the mocap until you turn Live "
                     "off." + note)

    def live_saving(self, *_):
        """Never save the temporary Live nodes with the scene."""
        self.stop_live()
        self.say("Live was turned off to save the scene. Press it again to go on.")

    def live_frame(self, *_):
        """The frame changed: pose the targets now, so that mocap and character are drawn together."""
        self.live_run(True)

    @safe
    def live_tick(self):
        """Between frames: follow a source that moves by itself (streaming). Costs little while nothing changes."""
        if self.live_error:
            raise self.live_error
        self.live_run(False)

    @staticmethod
    def live_pose(handles):
        return [v for n, h in handles.items() if n for v in h.values()]

    def live_run(self, frame):
        if self.live_busy or self.live_error:
            return
        self.live_busy = True
        try:
            for job in self.live_jobs:
                p, s, last, handles, posed = job
                try:
                    with core.quick(handles):
                        state = s.read()
                        now = [cmds.currentTime(q=True)] + [v for k in sorted(state) for part in state[k] for v in part]
                        same = last and max(abs(a - b) for a, b in zip(now, last)) < 1e-6
                        if same and posed and not frame:      # keys on the target may have undone the last pose
                            same = max(abs(a - b) for a, b in zip(self.live_pose(handles), posed)) < 1e-6
                            job[4] = None                     # look once: after that, controls can be moved by hand
                        if same:
                            continue
                        with core._keep_scene():
                            s.apply(state)
                        job[4] = self.live_pose(handles) if frame else None
                    job[2] = now
                except Exception as e:          # reported by the next tick: a frame callback cannot stop itself
                    cmds.warning("Mocap Retarget: Live stopped at " + core.label(p))
                    self.live_error = e
                    return
        finally:
            self.live_busy = False

    def stop_live(self, tidy=True):
        self.timer.stop()
        if self.live_hook is not None:
            om.MMessage.removeCallback(self.live_hook)
            self.live_hook = None
        if self.live_save is not None:
            om.MMessage.removeCallback(self.live_save)
            self.live_save = None
        nets, self.live_nets = self.live_nets, []
        for n in nets:
            n.stop()
        jobs, self.live_jobs = self.live_jobs, []
        if tidy and (nets or jobs):
            self.keep()
        if hasattr(self, "live"):
            self.live.setChecked(False)

    # ---- full body
    def body_adopt(self):
        """Pick up the setup that belongs to the current target, if the scene has one."""
        root = self.p["tgt_root"]
        found = fullbody.find(root) if root else []
        if self.body is None or self.body.group not in found:
            self.stop_follow()
            self.body = None
            if found:
                fullbody._load()
                try:
                    self.body = fullbody.Body(found[0])
                except RuntimeError as e:
                    self.say(str(e), True)
        self.body_refresh()
        self.remove_btn.setEnabled(bool(found))

    def body_refresh(self):
        on = self.body is not None
        self.create_btn.setEnabled(not on)
        for w in (self.follow, self.body_panel, self.body_keys):
            w.setEnabled(on)
        if on:
            pins = self.body.pins()
            for (eff, k), w in self.pin.items():
                w.setChecked(bool(pins.get(eff, 0) & (k + 1)))
            mode = cmds.optionVar(q="keyFullBody") if cmds.optionVar(ex="keyFullBody") else 1
            self.mode.setCurrentIndex(max(self.mode.findData(mode), 0))

    def need_body(self):
        if self.body is None or not cmds.objExists(self.body.group):
            self.body_adopt()
        if self.body is None:
            raise RuntimeError("Press Create on target first.")
        return self.body

    def progress(self, text):
        dlg = QtWidgets.QProgressDialog(text, "Cancel", 0, 100, self)
        dlg.setWindowModality(QtCore.Qt.WindowModal)
        dlg.setMinimumDuration(0)

        def step(done, total):
            dlg.setValue(int(99.0 * done / total))
            return not dlg.wasCanceled()
        return dlg, step

    @safe
    def body_create(self):
        self.need_roots("target")
        self.stop_live()
        if not any(r["joint"] or r["ctrl"] for r in self.p["rows"]):
            self.auto_map()
        self.body = fullbody.Body.create(self.p)
        self.body_adopt()
        self.start_follow()
        self.say("Ready. Select a hand here or in the view and drag it with the Move tool. To edit existing "
                 "animation, press Copy motion to body first.")

    @safe
    def body_remove(self):
        self.stop_follow()
        for g in fullbody.find(self.p["tgt_root"]):
            fullbody.remove(g)
        self.body = None
        self.body_adopt()
        self.say("Removed the full-body rig. The target keeps its baked animation.")

    def start_follow(self):
        self.stop_live()
        core.remember(self.p)
        self.keep()
        self.body._last = None
        self.follow.setChecked(True)
        self.body_timer.start()

    def stop_follow(self):
        self.body_timer.stop()
        self.follow.setChecked(False)

    @safe
    def body_follow(self):
        if not self.follow.isChecked():
            return self.stop_follow()
        self.need_body()
        self.start_follow()

    @safe
    def body_tick(self):
        try:
            if self.body is None or not cmds.objExists(self.body.group):
                self.stop_follow()
                return self.body_adopt()
            self.body.follow()
        except Exception:
            self.stop_follow()
            raise

    def body_select(self, eff, *_):
        e = self.body and self.body.effector(eff)
        if e:
            add = bool(QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.ShiftModifier)
            cmds.select(e, add=add)
            cmds.setToolTo("moveSuperContext")

    def body_pin(self, eff, *_):
        if self.body and self.body.effector(eff):
            self.body.set_pin(eff, self.pin[eff, 0].isChecked(), self.pin[eff, 1].isChecked())

    def body_preset(self, key, *_):
        if self.body:
            self.body.pin_preset(key)
            self.body_refresh()

    def body_mode(self, *_):
        fullbody.set_mode(self.mode.currentData())

    @safe
    def body_capture(self):
        body, on = self.need_body(), self.follow.isChecked()
        self.stop_follow()
        dlg, step = self.progress("Copying motion...")
        try:
            done = body.capture(self.start.value(), self.end.value(), step)
        finally:
            dlg.close()
        if on and done:
            self.start_follow()
        self.say("Copied frames %d-%d to the body." % (self.start.value(), self.end.value()) if done
                 else "Cancelled. Undo to remove the partial result.", not done)

    @safe
    def body_key(self):
        self.need_body().key(self.fade.value())
        n = self.fade.value()
        self.say("Keyed, fading over %d frames each side." % n if n else "Keyed.")

    @safe
    def body_bake(self):
        body = self.need_body()
        self.stop_follow()
        core.remember(self.p)
        self.keep()
        dlg, step = self.progress("Baking...")
        try:
            done = body.bake(self.start.value(), self.end.value(), step)
        finally:
            dlg.close()
        self.say("Baked frames %d-%d to the target. It now plays by itself; press Target follows to keep posing." %
                 (self.start.value(), self.end.value()) if done
                 else "Cancelled. Undo to remove the partial result.", not done)

    def closeEvent(self, event):
        for j in self.jobs:
            om.MMessage.removeCallback(j)
        self.jobs = []
        self.stop_live()
        self.stop_follow()
        super(Window, self).closeEvent(event)


def show():
    global _window
    if _window is not None:
        try:
            _window.close()
            _window.deleteLater()
        except RuntimeError:
            pass
    ptr = omui.MQtUtil.mainWindow()
    _window = Window(wrapInstance(int(ptr), QtWidgets.QWidget) if ptr else None)
    _window.show()
    return _window
