"""Nothing may open as a window of its own – every page, section, toast and job card stays inside the main window.
(The autouse check in conftest.py fails a test as soon as a stray window shows up.)"""
from conftest import pump


def test_toasts_stay_inside_the_window(hl):
    hl.win.toasts.show("Saved", "To YouTube Video", "success")
    hl.win.toasts.show("Only a title", "", "info")
    hl.win.toasts.show("Couldn't download", "The site is limiting downloads. Wait a few minutes and try again.",
                       "error")
    pump(300)


def test_every_page_and_settings_section(hl):
    for m in hl.ctx.modules:
        if m.id != "settings":
            hl.go(m.id)
    hl.go("settings")
    st = hl.module("settings")
    for sid in ["general", "tabbar", "components", "about", "more-tools", *st.tool_modules]:
        st.show_section(getattr(sid, "id", sid))
        pump(150)


def test_job_cards_and_finish_toasts(hl):
    from hyperloader.core.jobs import JobState, ThreadJob
    jobs = []
    for mid in ("instrumentler", "transcribe", "converter", "download"):
        hl.go(mid)
        q = hl.module(mid).queue
        j = ThreadJob(q.module_id, "Test task", lambda job: "Done", icon="download")
        q.add(j)
        jobs.append(j)
    from conftest import pump_until
    assert pump_until(lambda: all(j.state == JobState.DONE for j in jobs), timeout=10)
    pump(300)


def test_at_most_four_toasts_at_a_time(hl):
    host = hl.win.toasts
    for t in list(host.toasts):
        t.dismiss()
    pump(400)
    for n in range(12):
        host.show(f"Done {n}", "Saved", "success")
    pump(500)
    staying = [t for t in host.toasts if not getattr(t, "leaving", False)]
    assert len(staying) == 4
    assert all(t.y() >= 0 for t in host.toasts)  # none pushed above the window
