"""Small things the screenshot review found: nothing opens empty, nothing too faint, nothing says the same twice."""
from conftest import pump


def _contrast(a: str, b: str) -> float:
    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_faint_text_is_readable_on_cards():
    from hyperloader.core import theme as T
    assert _contrast(T.TEXT_FAINT, T.SURFACE) >= 4.5
    assert _contrast(T.BORDER_CHECK, T.SURFACE_2) >= 2.9  # an empty checkbox doesn't look disabled


def test_more_tools_never_opens_empty(hl):
    settings = hl.module("settings")
    hl.go("settings")
    if settings._nav_tools()[1]:
        return  # some tool isn't pinned here: the page has something to list
    settings._open(settings.MORE_TOOLS)
    pump(100)
    assert settings.current == "tabbar"
    assert settings.nav.currentItem().data(0x0100) == "tabbar"


def test_other_sites_tab_has_no_doubled_subtitle(hl):
    hl.go("web")
    _icon, title, sub, _a = hl.module("web").view.head.state
    assert (title, sub) == ("Other sites", "Download from 1000+ sites")


def test_every_page_title_has_a_subtitle(hl):
    from hyperloader.ui.widgets import PageHeader
    for mid in ("more", "converter", "instrumentler", "transcribe"):
        hl.go(mid)
        heads = [h for h in hl.ctx.module(mid).page().findChildren(PageHeader)]
        assert heads and all(h.state[2] for h in heads), mid


def test_no_zero_duration_on_instant_tasks(hl):
    from conftest import pump_until
    from hyperloader.core.jobs import Job, JobState
    from hyperloader.ui.job_list import JobCard

    class Fake(Job):
        def _start(self):
            pass

        def _cancel(self):
            pass
    q = hl.module("download").queue
    hl.go("download")
    j = q.add(Fake("youtube", "Instant", "MP4"))
    assert pump_until(lambda: j.started_at, 5)  # the queue starts it; it ends at once (skipped, failed early)
    j.succeed("Skipped, already exists")
    assert pump_until(lambda: any(c.job is j and c.isVisible() for c in hl.win.findChildren(JobCard)), 5)
    card = next(c for c in hl.win.findChildren(JobCard) if c.job is j and c.isVisible())
    card.refresh()
    assert "0s" not in card.sub.text() and card.sub.text() == "MP4"
    q.remove_many([j])
    pump(100)
