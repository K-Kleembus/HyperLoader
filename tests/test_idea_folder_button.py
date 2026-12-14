"""Idea: the folder button says "Folder" on every page; where it is shows in the tooltip."""


def test_folder_button_is_the_same_everywhere(hl):
    for mid in ("download", "youtube", "spotify", "web", "converter", "instrumentler", "transcribe"):
        hl.go(mid)
        m = hl.module(mid)
        target = m.view.target if getattr(m, "view", None) is not None else m.target
        assert target.text() in ("Folder", "Next to the original"), (mid, target.text())
        assert target.toolTip().startswith("Open output folder"), mid
