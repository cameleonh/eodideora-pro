import tkinter
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import filedialog, ttk

from eodideora.index import IndexDatabase
from eodideora.models import ParseFailure, ScanReport, SearchHit
from eodideora.scanner import scan_scopes
from eodideora.scopes import suggested_scopes


class EodideoraApp:
    def __init__(
        self,
        root: tkinter.Tk,
        database_path: Path,
        *,
        home: Path | None = None,
    ) -> None:
        self.root = root
        self.database_path = database_path
        self._scan_results: Queue[
            tuple[ScanReport | None, list[ParseFailure], str | None]
        ] = Queue()
        self.status = tkinter.StringVar(value="검색할 폴더를 확인한 뒤 색인을 시작하세요.")
        self.query = tkinter.StringVar()
        self.root.title("어디더라")
        self.root.geometry("1040x720")
        self.root.minsize(760, 520)
        self._build_layout()
        for path in suggested_scopes(home):
            self.scope_list.insert(tkinter.END, str(path))

    def _build_layout(self) -> None:
        container = ttk.Frame(self.root, padding=18)
        container.pack(fill=tkinter.BOTH, expand=True)

        ttk.Label(
            container,
            text="어디더라",
            font=("맑은 고딕", 22, "bold"),
        ).pack(anchor=tkinter.W)
        ttk.Label(
            container,
            text="내 PC의 HWP·HWPX·DOCX·PDF·TXT 문서를 밖으로 보내지 않고 찾습니다.",
        ).pack(anchor=tkinter.W, pady=(2, 16))

        scope_frame = ttk.LabelFrame(container, text="검색 위치", padding=10)
        scope_frame.pack(fill=tkinter.X)
        self.scope_list = tkinter.Listbox(scope_frame, height=4, selectmode=tkinter.EXTENDED)
        self.scope_list.pack(side=tkinter.LEFT, fill=tkinter.X, expand=True)
        scope_buttons = ttk.Frame(scope_frame)
        scope_buttons.pack(side=tkinter.LEFT, padx=(8, 0), fill=tkinter.Y)
        ttk.Button(scope_buttons, text="폴더 추가", command=self._add_scope).pack(fill=tkinter.X)
        ttk.Button(scope_buttons, text="선택 제거", command=self._remove_scope).pack(
            fill=tkinter.X,
            pady=(6, 0),
        )

        action_frame = ttk.Frame(container)
        action_frame.pack(fill=tkinter.X, pady=(10, 12))
        self.scan_button = ttk.Button(
            action_frame,
            text="문서 읽기 시작",
            command=self._start_scan,
        )
        self.scan_button.pack(side=tkinter.LEFT)
        ttk.Label(action_frame, textvariable=self.status).pack(side=tkinter.LEFT, padx=12)

        search_frame = ttk.LabelFrame(container, text="문구 검색", padding=10)
        search_frame.pack(fill=tkinter.X)
        search_entry = ttk.Entry(search_frame, textvariable=self.query)
        search_entry.pack(side=tkinter.LEFT, fill=tkinter.X, expand=True)
        search_entry.bind("<Return>", lambda event: self._search())
        ttk.Button(search_frame, text="찾기", command=self._search).pack(
            side=tkinter.LEFT,
            padx=(8, 0),
        )

        result_frame = ttk.LabelFrame(container, text="찾은 위치", padding=10)
        result_frame.pack(fill=tkinter.BOTH, expand=True, pady=(12, 8))
        self.result_tree = ttk.Treeview(
            result_frame,
            columns=("file", "position", "text"),
            show="headings",
        )
        self.result_tree.heading("file", text="파일")
        self.result_tree.heading("position", text="위치")
        self.result_tree.heading("text", text="문맥")
        self.result_tree.column("file", width=260, minwidth=140)
        self.result_tree.column("position", width=80, minwidth=60, anchor=tkinter.CENTER)
        self.result_tree.column("text", width=600, minwidth=260)
        scrollbar = ttk.Scrollbar(
            result_frame,
            orient=tkinter.VERTICAL,
            command=self.result_tree.yview,
        )
        self.result_tree.configure(yscrollcommand=scrollbar.set)
        self.result_tree.pack(side=tkinter.LEFT, fill=tkinter.BOTH, expand=True)
        scrollbar.pack(side=tkinter.LEFT, fill=tkinter.Y)

        self.failure_text = tkinter.StringVar(value="읽지 못한 문서: 0개")
        ttk.Label(container, textvariable=self.failure_text).pack(anchor=tkinter.W)

    def _add_scope(self) -> None:
        selected = filedialog.askdirectory(title="검색할 폴더 선택")
        if not selected:
            return
        current = set(self.scope_list.get(0, tkinter.END))
        if selected not in current:
            self.scope_list.insert(tkinter.END, selected)

    def _remove_scope(self) -> None:
        for index in reversed(self.scope_list.curselection()):
            self.scope_list.delete(index)

    def _scope_paths(self) -> tuple[Path, ...]:
        return tuple(Path(value) for value in self.scope_list.get(0, tkinter.END))

    def _start_scan(self) -> None:
        scopes = self._scope_paths()
        if not scopes:
            self.status.set("검색할 폴더를 하나 이상 추가하세요.")
            return
        self.scan_button.state(["disabled"])
        self.status.set("문서를 읽고 있습니다.")
        Thread(target=self._scan_worker, args=(scopes,), daemon=True).start()
        self.root.after(50, self._poll_scan)

    def _scan_worker(self, scopes: tuple[Path, ...]) -> None:
        database: IndexDatabase | None = None
        try:
            database = IndexDatabase(self.database_path)
            report = scan_scopes(scopes, database)
            failures = database.failures()
        except Exception as error:
            self._scan_results.put((None, [], str(error)))
        else:
            self._scan_results.put((report, failures, None))
        finally:
            if database is not None:
                database.close()

    def _poll_scan(self) -> None:
        try:
            report, failures, error = self._scan_results.get_nowait()
        except Empty:
            self.root.after(50, self._poll_scan)
            return
        if error is not None or report is None:
            self.scan_button.state(["!disabled"])
            self.status.set(f"문서 읽기 실패: {error or '알 수 없는 오류'}")
            return
        self._finish_scan(report, failures)

    def _finish_scan(
        self,
        report: ScanReport,
        failures: list[ParseFailure],
    ) -> None:
        self.scan_button.state(["!disabled"])
        self.status.set(
            f"완료 {report.indexed}개 · 변경 없음 {report.unchanged}개 · "
            f"실패 {report.failed}개 · 제외 {report.excluded}개"
        )
        self.failure_text.set(f"읽지 못한 문서: {len(failures)}개")
        if self.query.get().strip():
            self._search()

    def _search(self) -> None:
        query = self.query.get().strip()
        if not query:
            self.status.set("찾을 문구를 입력하세요.")
            return
        database: IndexDatabase | None = None
        try:
            database = IndexDatabase(self.database_path)
            hits = database.search(query)
            failures = database.failures()
        except Exception as error:
            self.status.set(f"검색 실패: {error}")
            return
        finally:
            if database is not None:
                database.close()
        self._show_hits(hits)
        self.failure_text.set(f"읽지 못한 문서: {len(failures)}개")
        self.status.set(f"검색 결과 {len(hits)}건")

    def _show_hits(self, hits: list[SearchHit]) -> None:
        for item in self.result_tree.get_children():
            self.result_tree.delete(item)
        for hit in hits:
            position = (
                f"{hit.page}쪽"
                if hit.page is not None
                else f"{hit.line}줄"
                if hit.line is not None
                else hit.location
            )
            self.result_tree.insert(
                "",
                tkinter.END,
                values=(hit.path.name, position, hit.text),
            )


def run(database_path: Path | None = None) -> None:
    root = tkinter.Tk()
    EodideoraApp(
        root,
        database_path or Path.home() / ".eodideora" / "index.sqlite3",
    )
    root.mainloop()
