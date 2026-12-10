"""
save_keep_meta.py - Maya (Linux) "save in place" that keeps the file's metadata.

Overwrites the currently open scene at the same path, then puts back:
  - modification and access times (nanosecond precision)
  - owner, group and permission bits
  - extended attributes (user.* data, POSIX ACLs, SELinux label)
  - the creation ("birth") time, by making sure the file keeps its original inode

Usage (Script Editor, shelf button or hotkey, Python):
    import save_keep_meta
    save_keep_meta.save_keep_metadata()

Right-click menu on the Status Line save button ("Save and keep meta"):
    save_keep_meta.install_menu()
To have it every session, add to ~/maya/scripts/userSetup.py:
    import maya.cmds as cmds
    cmds.evalDeferred("import save_keep_meta; save_keep_meta.install_menu()",
                      lowestPriority=True)
"""
import os
import shutil

import maya.cmds as cmds

_KEEP_SUFFIX = ".keepmeta~"


def _snapshot(path):
    """Record stat info and extended attributes of path."""
    st = os.stat(path)
    xattrs = {}
    try:
        for name in os.listxattr(path):
            try:
                xattrs[name] = os.getxattr(path, name)
            except OSError:
                pass
    except OSError:
        pass  # filesystem without xattr support
    return st, xattrs


def _restore(path, st, xattrs):
    """Put the recorded metadata back on path. Returns a list of warnings."""
    problems = []
    cur = os.stat(path)

    if (cur.st_uid, cur.st_gid) != (st.st_uid, st.st_gid):
        try:
            os.chown(path, st.st_uid, st.st_gid)
        except OSError as exc:
            problems.append("owner/group: %s" % exc)

    try:
        os.chmod(path, st.st_mode & 0o7777)
    except OSError as exc:
        problems.append("permissions: %s" % exc)

    for name, value in xattrs.items():
        try:
            if os.getxattr(path, name) == value:
                continue
        except OSError:
            pass
        try:
            os.setxattr(path, name, value)
        except OSError as exc:
            problems.append("xattr %s: %s" % (name, exc))

    # Timestamps last: the calls above would otherwise not matter for mtime,
    # but doing this at the end guarantees nothing touches the file afterwards.
    try:
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError as exc:
        problems.append("timestamps: %s" % exc)

    return problems


def save_keep_metadata():
    """Save the open scene over itself, keeping the file's original metadata."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene:
        raise RuntimeError("Scene has never been saved - use Save As first.")

    path = os.path.realpath(scene)  # follow symlinks to the real file
    if not os.path.isfile(path):
        # Nothing on disk to preserve: plain save.
        return cmds.file(save=True, force=True)

    st, xattrs = _snapshot(path)

    # A hard link keeps the original inode alive in case the save replaces the
    # file with a new one (the birth time lives on the inode and cannot be set).
    keep = path + _KEEP_SUFFIX
    linked = False
    try:
        os.link(path, keep)
        linked = True
    except OSError:
        pass  # not allowed here; birth time survives only if Maya writes in place

    same_inode = True
    try:
        cmds.file(save=True, force=True)

        same_inode = os.stat(path).st_ino == st.st_ino
        if not same_inode and linked:
            # Copy the freshly saved data into the original inode, then move
            # that inode back to the scene path.
            with open(path, "rb") as src, open(keep, "r+b") as dst:
                dst.truncate(0)
                shutil.copyfileobj(src, dst, 16 * 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(keep, path)
            linked = False
            same_inode = True
    finally:
        if linked:
            try:
                os.unlink(keep)
            except OSError:
                pass

    problems = _restore(path, st, xattrs)
    if not same_inode:
        problems.append("creation time: file was replaced and could not be kept")

    if problems:
        cmds.warning("Saved %s, but could not restore: %s" % (path, "; ".join(problems)))
    else:
        print("Saved with original metadata kept: %s" % path)
    return path


# ---------------------------------------------------------------------------
# UI: right-click menu on the Status Line save button
# ---------------------------------------------------------------------------
_POPUP_NAME = "saveKeepMetaPopup"


def _find_save_buttons():
    """Return the Status Line save button(s) as full UI paths."""
    found = []
    for ctrl in cmds.lsUI(type="iconTextButton", long=True) or []:
        short = ctrl.split("|")[-1]
        try:
            image = cmds.iconTextButton(ctrl, query=True, image1=True) or ""
            command = cmds.iconTextButton(ctrl, query=True, command=True) or ""
        except RuntimeError:
            continue
        is_save_cmd = "SaveScene" in str(command) and "SaveSceneAs" not in str(command)
        if short == "saveSceneButton" or image == "fileSave.png" or is_save_cmd:
            found.append(ctrl)
    return found


def install_menu():
    """Add a right-click 'Save and keep meta' item to Maya's save button.

    Safe to call more than once. Returns the buttons it was attached to.
    """
    if cmds.about(batch=True):
        return []

    buttons = _find_save_buttons()
    if not buttons:
        cmds.warning("save_keep_meta: could not find the Status Line save button.")
        return []

    for button in buttons:
        for popup in cmds.control(button, query=True, popupMenuArray=True) or []:
            if popup.split("|")[-1].startswith(_POPUP_NAME):
                cmds.deleteUI(button + "|" + popup.split("|")[-1])
        cmds.popupMenu(_POPUP_NAME, parent=button, button=3)
        cmds.menuItem(
            label="Save and keep meta",
            annotation="Save over the current file, keeping its timestamps, "
                       "owner, permissions and attributes",
            command=lambda *_: save_keep_metadata(),
        )
    return buttons