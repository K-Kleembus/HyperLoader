"""Canceling an Instrumentler task never hands the next task to the dying AI process."""
from PySide6.QtCore import QObject, Signal


class FakeRunner(QObject):
    line = Signal(str)
    finished = Signal(int)

    def __init__(self):
        super().__init__()
        self.killed = False
        self.sent = []

    def kill(self, then=None):
        self.killed = True

    def write(self, text):
        self.sent.append(text)


class FakeJob:
    def __init__(self, jid):
        self.id = jid
        self.events = []
        self.failed = None

        class S:
            finished = False
        self.state = S()

    def on_event(self, ev):
        self.events.append(ev)

    def fail(self, msg):
        self.failed = msg


def test_cancel_cuts_the_old_process_loose(hl):
    w = hl.module("instrumentler").worker
    old = FakeRunner()
    w.proc, w.ready = old, True
    old.line.connect(w._on_line)
    old.finished.connect(w._on_exit)
    a, b = FakeJob("a"), FakeJob("b")
    w.current = a
    w.kill()
    assert old.killed and w.proc is None and not w.ready
    # the next task starts a new process; meanwhile the old one says its last words and dies
    w.current = b
    old.line.emit('@@HL {"event": "done", "id": "a", "outputs": ["x.wav"]}')
    old.finished.emit(1)
    assert b.events == [] and b.failed is None and w.current is b
    w.current = None


def test_results_for_another_task_are_ignored(hl):
    w = hl.module("instrumentler").worker
    b = FakeJob("b")
    w.current = b
    w._on_line('@@HL {"event": "done", "id": "a", "outputs": []}')
    w._on_line('@@HL {"event": "progress", "id": "b", "pct": 10}')
    assert [e["id"] for e in b.events] == ["b"]
    w.current = None
