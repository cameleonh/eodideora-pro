import tkinter
from pathlib import Path

import pytest

from eodideora.gui import EodideoraApp


@pytest.fixture(scope="module")
def tk_root() -> tkinter.Tk:
    root = tkinter.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture(autouse=True)
def clear_root_widgets(tk_root: tkinter.Tk):
    for child in tk_root.winfo_children():
        child.destroy()
    yield
    for child in tk_root.winfo_children():
        child.destroy()


def test_gui_starts_with_documents_and_downloads_as_suggested_scopes(
    tmp_path: Path,
    tk_root: tkinter.Tk,
) -> None:
    documents = tmp_path / "Documents"
    downloads = tmp_path / "Downloads"
    documents.mkdir()
    downloads.mkdir()
    app = EodideoraApp(tk_root, tmp_path / "index.sqlite3", home=tmp_path)
    tk_root.update_idletasks()

    assert tk_root.title() == "어디더라"
    assert app.scope_list.get(0, tkinter.END) == (str(documents), str(downloads))


def test_gui_recovers_when_background_scan_fails(
    tmp_path: Path,
    tk_root: tkinter.Tk,
) -> None:
    documents = tmp_path / "Documents"
    documents.mkdir()
    blocked_parent = tmp_path / "blocked"
    blocked_parent.write_text("not a directory", encoding="utf-8")
    app = EodideoraApp(
        tk_root,
        blocked_parent / "index.sqlite3",
        home=tmp_path,
    )
    app.scan_button.state(["disabled"])

    app._scan_worker((documents,))
    app._poll_scan()

    assert "disabled" not in app.scan_button.state()
    assert "실패" in app.status.get()


def test_gui_reports_search_database_errors(
    tmp_path: Path,
    tk_root: tkinter.Tk,
) -> None:
    blocked_parent = tmp_path / "blocked"
    blocked_parent.write_text("not a directory", encoding="utf-8")
    app = EodideoraApp(
        tk_root,
        blocked_parent / "index.sqlite3",
        home=tmp_path,
    )
    app.query.set("검색어")

    app._search()

    assert "검색 실패" in app.status.get()
