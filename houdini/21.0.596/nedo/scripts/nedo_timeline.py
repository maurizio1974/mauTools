"""Shows the memory cache of each NeDO Simulate node as a bookmark on the timeline.

The SOP_NedoSolver plugin calls update() after a cook whenever a node's cached frame range changes
(and with an empty range on Reset Simulation or when "Show Cache on Timeline" is turned off).
The bookmarks are temporary: they are not saved in the .hip file.
"""
import hou

_KEY = "nedo_simulate"              # bookmark metadata: the node's session id
_COLOR = hou.Color((0.30, 0.55, 0.95))
_pending = {}                       # session id -> (first, last), applied on the UI thread
_scheduled = False
_watched = set()                    # session ids with a deletion callback
_hip_callback = False


def update(session_id, first, last):
    """Called by the plugin: show frames first..last for this node (last < first: remove)."""
    _pending[session_id] = (first, last)
    _schedule()


def remove_all():
    """Removes every NeDO cache bookmark."""
    marks = [b for b in hou.anim.bookmarks() if b.metadata(_KEY) is not None]
    if marks:
        hou.anim.removeBookmarks(marks)


def _schedule():
    global _scheduled
    if _scheduled:
        return
    if hou.isUIAvailable():
        # The plugin calls in during a cook: change the bookmarks once the cook is over.
        import hdefereval
        _scheduled = True
        hdefereval.executeDeferred(_flush)
    else:
        _flush()


def _flush():
    global _scheduled
    _scheduled = False
    _watch_hip()
    items = list(_pending.items())
    _pending.clear()
    for sid, (first, last) in items:
        try:
            _apply(sid, first, last)
        except hou.Error:
            pass


def _find(sid):
    for b in hou.anim.bookmarks():
        if b.metadata(_KEY) == sid:
            return b
    return None


def _apply(sid, first, last):
    mark = _find(sid)
    node = hou.nodeBySessionId(sid)
    if node is None or last < first:
        if mark is not None:
            hou.anim.removeBookmarks([mark])
        return
    name = "NeDO cache: " + node.name()
    if mark is None:
        mark = hou.anim.newBookmark(name, first, last)
        mark.setTemporary(True)
        mark.setColor(_COLOR)
        mark.setMetadata(_KEY, sid)
    else:
        if mark.startFrame() != first:
            mark.setStartFrame(first)
        if mark.endFrame() != last:
            mark.setEndFrame(last)
        if mark.name() != name:
            mark.setName(name)
    mark.setComment("%s: frames %d-%d in memory" % (node.path(), first, last))
    _watch_node(node, sid)


def _watch_node(node, sid):
    if sid in _watched:
        return
    _watched.add(sid)

    def deleted(**kwargs):
        _watched.discard(sid)
        update(sid, 0, -1)

    node.addEventCallback((hou.nodeEventType.BeingDeleted,), deleted)


def _watch_hip():
    global _hip_callback
    if _hip_callback:
        return
    _hip_callback = True

    def changed(event_type):
        if event_type == hou.hipFileEventType.BeforeClear:
            _pending.clear()
            _watched.clear()
            try:
                remove_all()
            except hou.Error:
                pass

    hou.hipFile.addEventCallback(changed)
