from pathlib import Path

from eodideora.scopes import suggested_scopes


def test_suggested_scopes_only_include_existing_documents_and_downloads(
    tmp_path: Path,
) -> None:
    documents = tmp_path / "Documents"
    downloads = tmp_path / "Downloads"
    documents.mkdir()
    downloads.mkdir()

    scopes = suggested_scopes(tmp_path)

    assert scopes == (documents, downloads)
