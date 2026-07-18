from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eodideora.index import IndexDatabase  # noqa: E402
from eodideora.scanner import scan_scopes  # noqa: E402

DOCUMENTS = 1_000
REPETITIONS = 50
TARGETS = {
    "cold_index_seconds_max": 4.0,
    "unchanged_scan_seconds_max": 0.5,
    "single_hit_p95_ms_max": 15.0,
    "common_query_p95_ms_max": 25.0,
    "short_query_p95_ms_max": 50.0,
    "database_megabytes_max": 35.0,
}


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(len(ordered) * percentile))
    return ordered[index]


def _write_corpus(directory: Path, documents: int) -> None:
    common = (
        "공공 AX 사업계획 예산집행 디지털전환 행정서비스 데이터기반 "
        "업무혁신 성과관리 보안 개인정보보호 접근성 품질관리 "
    )
    padding = (common * 80).strip()
    for index in range(documents):
        unique = f"문서고유검색어{index:04d}"
        (directory / f"document-{index:04d}.txt").write_text(
            f"{unique}\n{padding}\n",
            encoding="utf-8",
        )


def _measure_search(
    database: IndexDatabase,
    query: str,
    repetitions: int,
) -> tuple[float, int]:
    samples = []
    hit_count = 0
    for _ in range(repetitions):
        started = time.perf_counter()
        hits = database.search(query)
        samples.append((time.perf_counter() - started) * 1_000)
        hit_count = len(hits)
    return _percentile(samples, 0.95), hit_count


def run_benchmark(documents: int, repetitions: int) -> dict[str, float | int]:
    temporary_root = Path(tempfile.mkdtemp(prefix="eodideora-performance-"))
    try:
        corpus = temporary_root / "corpus"
        corpus.mkdir()
        _write_corpus(corpus, documents)
        database_path = temporary_root / "index.sqlite3"
        database = IndexDatabase(database_path)
        try:
            started = time.perf_counter()
            cold_report = scan_scopes([corpus], database)
            cold_seconds = time.perf_counter() - started

            started = time.perf_counter()
            unchanged_report = scan_scopes([corpus], database)
            unchanged_seconds = time.perf_counter() - started

            single_p95, single_hits = _measure_search(
                database,
                f"문서고유검색어{documents - 1:04d}",
                repetitions,
            )
            common_p95, common_hits = _measure_search(
                database,
                "예산 집행",
                repetitions,
            )
            short_p95, short_hits = _measure_search(
                database,
                "예산",
                repetitions,
            )
        finally:
            database.close()

        database_bytes = sum(
            path.stat().st_size
            for path in temporary_root.glob("index.sqlite3*")
            if path.is_file()
        )
        return {
            "documents": documents,
            "corpus_megabytes": round(
                sum(path.stat().st_size for path in corpus.iterdir())
                / (1024 * 1024),
                3,
            ),
            "cold_index_seconds": round(cold_seconds, 3),
            "cold_documents_per_second": round(documents / cold_seconds, 1),
            "cold_indexed": cold_report.indexed,
            "cold_failed": cold_report.failed,
            "unchanged_scan_seconds": round(unchanged_seconds, 3),
            "unchanged_count": unchanged_report.unchanged,
            "single_hit_p95_ms": round(single_p95, 3),
            "single_hit_count": single_hits,
            "common_query_p95_ms": round(common_p95, 3),
            "common_hit_count": common_hits,
            "short_query_p95_ms": round(short_p95, 3),
            "short_hit_count": short_hits,
            "database_megabytes": round(database_bytes / (1024 * 1024), 3),
        }
    finally:
        shutil.rmtree(temporary_root, ignore_errors=True)


def _failures(results: dict[str, float | int]) -> list[str]:
    checks = (
        (
            "cold_index_seconds",
            TARGETS["cold_index_seconds_max"],
        ),
        (
            "unchanged_scan_seconds",
            TARGETS["unchanged_scan_seconds_max"],
        ),
        (
            "single_hit_p95_ms",
            TARGETS["single_hit_p95_ms_max"],
        ),
        (
            "common_query_p95_ms",
            TARGETS["common_query_p95_ms_max"],
        ),
        (
            "short_query_p95_ms",
            TARGETS["short_query_p95_ms_max"],
        ),
        (
            "database_megabytes",
            TARGETS["database_megabytes_max"],
        ),
    )
    failures = [
        f"{metric}={results[metric]} exceeds {maximum}"
        for metric, maximum in checks
        if float(results[metric]) > maximum
    ]
    if results["cold_failed"] != 0:
        failures.append(f"cold_failed={results['cold_failed']} must be 0")
    if results["cold_indexed"] != results["documents"]:
        failures.append("cold_indexed must equal documents")
    if results["unchanged_count"] != results["documents"]:
        failures.append("unchanged_count must equal documents")
    if results["single_hit_count"] != 1:
        failures.append("single_hit_count must be 1")
    if results["common_hit_count"] == 0:
        failures.append("common_hit_count must be greater than 0")
    if results["short_hit_count"] == 0:
        failures.append("short_hit_count must be greater than 0")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--documents", type=int, default=DOCUMENTS)
    parser.add_argument("--repetitions", type=int, default=REPETITIONS)
    parser.add_argument("--assert-targets", action="store_true")
    arguments = parser.parse_args()

    results = run_benchmark(arguments.documents, arguments.repetitions)
    failures = _failures(results)
    print(
        json.dumps(
            {
                "results": results,
                "targets": TARGETS,
                "failures": failures,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(arguments.assert_targets and bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
