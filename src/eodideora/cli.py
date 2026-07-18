import argparse
from pathlib import Path

from eodideora.index import DEFAULT_SEARCH_LIMIT, IndexDatabase
from eodideora.scanner import scan_scopes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eodideora",
        description="어디더라: 내 PC의 공공문서를 로컬에서 검색합니다.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path.home() / ".eodideora" / "index.sqlite3",
    )
    commands = parser.add_subparsers(dest="command")
    scan = commands.add_parser("scan", help="선택한 폴더를 읽어 로컬 색인을 만듭니다.")
    scan.add_argument("paths", type=Path, nargs="+")
    search = commands.add_parser("search", help="색인된 문서에서 문구를 찾습니다.")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=DEFAULT_SEARCH_LIMIT)
    search.add_argument("--offset", type=int, default=0)
    commands.add_parser("failures", help="읽지 못한 문서를 표시합니다.")
    commands.add_parser("gui", help="Windows 데스크톱 화면을 엽니다.")
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command in {None, "gui"}:
        from eodideora.gui import run

        run(arguments.db)
        return 0
    database = IndexDatabase(arguments.db)
    try:
        if arguments.command == "scan":
            report = scan_scopes(arguments.paths, database)
            print(
                f"색인 완료: {report.indexed} | 변경 없음: {report.unchanged} | "
                f"실패: {report.failed} | 제외: {report.excluded}"
            )
            return 0
        if arguments.command == "search":
            hits = database.search(
                arguments.query,
                limit=arguments.limit,
                offset=arguments.offset,
            )
            for hit in hits:
                position = (
                    f"{hit.page}쪽"
                    if hit.page is not None
                    else f"{hit.line}줄"
                    if hit.line is not None
                    else hit.location
                )
                print(f"{hit.path} | {position} | {hit.text}")
            failures = database.failures()
            if failures:
                print(f"주의: 현재 색인에 읽지 못한 문서가 {len(failures)}개 있습니다.")
            return 0
        if arguments.command == "failures":
            for failure in database.failures():
                print(f"{failure.path} | {failure.error_code} | {failure.message}")
            return 0
    finally:
        database.close()
    return 2
