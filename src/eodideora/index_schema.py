import sqlite3

SCHEMA_VERSION = 2


def configure_connection(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = NORMAL")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA temp_store = MEMORY")
    connection.execute("PRAGMA cache_size = -32768")
    connection.execute("PRAGMA mmap_size = 268435456")
    connection.execute("PRAGMA busy_timeout = 5000")


def ensure_schema(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Unsupported index schema version: {version} > {SCHEMA_VERSION}"
        )
    unit_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(units)").fetchall()
    }
    migrated = "compact_folded" in unit_columns
    if migrated:
        _migrate_v1_schema(connection)
    else:
        _create_current_schema(connection)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    connection.commit()
    if migrated:
        connection.execute("VACUUM")


def _create_current_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        "CREATE TABLE IF NOT EXISTS documents ("
        "path TEXT PRIMARY KEY,"
        "parser TEXT NOT NULL,"
        "fingerprint TEXT NOT NULL,"
        "status TEXT NOT NULL,"
        "error_code TEXT,"
        "error_message TEXT,"
        "page_count INTEGER,"
        "has_page_info INTEGER NOT NULL DEFAULT 0"
        ");"
        "CREATE TABLE IF NOT EXISTS units ("
        "id INTEGER PRIMARY KEY,"
        "document_path TEXT NOT NULL REFERENCES documents(path) ON DELETE CASCADE,"
        "text TEXT NOT NULL,"
        "location TEXT NOT NULL,"
        "page INTEGER,"
        "line INTEGER,"
        "search_text TEXT NOT NULL"
        ");"
        "CREATE INDEX IF NOT EXISTS units_document_path ON units(document_path);"
        "CREATE VIRTUAL TABLE IF NOT EXISTS units_fts USING fts5("
        "search_text,"
        "content='units',"
        "content_rowid='id',"
        "tokenize='trigram'"
        ");"
        "CREATE TRIGGER IF NOT EXISTS units_after_insert AFTER INSERT ON units BEGIN "
        "INSERT INTO units_fts(rowid, search_text) VALUES (new.id, new.search_text);"
        "END;"
        "CREATE TRIGGER IF NOT EXISTS units_after_delete AFTER DELETE ON units BEGIN "
        "INSERT INTO units_fts(units_fts, rowid, search_text) "
        "VALUES ('delete', old.id, old.search_text);"
        "END;"
        "CREATE TRIGGER IF NOT EXISTS units_after_update AFTER UPDATE ON units BEGIN "
        "INSERT INTO units_fts(units_fts, rowid, search_text) "
        "VALUES ('delete', old.id, old.search_text);"
        "INSERT INTO units_fts(rowid, search_text) VALUES (new.id, new.search_text);"
        "END;"
    )


def _migrate_v1_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        "DROP TRIGGER IF EXISTS units_after_insert;"
        "DROP TRIGGER IF EXISTS units_after_delete;"
        "DROP TRIGGER IF EXISTS units_after_update;"
        "DROP TABLE IF EXISTS units_fts;"
        "DROP INDEX IF EXISTS units_document_path;"
        "ALTER TABLE units RENAME TO units_v1;"
    )
    _create_current_schema(connection)
    connection.execute(
        "INSERT INTO units "
        "(id, document_path, text, location, page, line, search_text) "
        "SELECT id, document_path, text, location, page, line, compact_folded "
        "FROM units_v1"
    )
    connection.execute("DROP TABLE units_v1")
