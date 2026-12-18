import sqlite3
from pathlib import Path

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()


V2 = """
ALTER TABLE escalations ADD COLUMN status TEXT NOT NULL DEFAULT 'open';
ALTER TABLE escalations ADD COLUMN note TEXT NOT NULL DEFAULT '';
CREATE INDEX orders_customer ON orders(customer_id);
CREATE INDEX audit_lookup ON audit_log(action, detail, created_at)
"""


class DB:
    """Thin wrapper so the tools run on SQLite (tests) or PostgreSQL."""

    def __init__(self, url: str = ":memory:"):
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        self.url = url
        self.integrity_error = sqlite3.IntegrityError
        self.postgres = url.startswith("postgresql")
        if self.postgres:
            import psycopg
            from psycopg.rows import dict_row
            self.integrity_error = psycopg.IntegrityError
            self.conn = psycopg.connect(url, row_factory=dict_row)
        else:
            self.conn = sqlite3.connect(url, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys = ON")

    def ensure(self):
        if not self.postgres:
            return
        if self.conn.closed:
            self.__init__(self.url)
            return
        try:
            self.conn.execute("SELECT 1")
        except Exception:
            try:
                self.conn.close()
            except Exception:
                pass
            self.__init__(self.url)

    def run(self, sql, *args):
        if self.postgres:
            sql = sql.replace("?", "%s")
        return self.conn.execute(sql, args)

    def one(self, sql, *args):
        return self.run(sql, *args).fetchone()

    def all(self, sql, *args):
        return self.run(sql, *args).fetchall()

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def create_schema(self):
        """Apply pending migrations, each in one transaction."""
        self.run("CREATE TABLE IF NOT EXISTS schema_version (v INTEGER PRIMARY KEY)")
        done = self.one("SELECT MAX(v) AS v FROM schema_version")["v"]
        if done is None:
            try:  # database made before migrations existed
                self.one("SELECT 1 FROM customers")
                done = 1
                self.run("INSERT INTO schema_version VALUES (1)")
            except Exception:
                self.rollback()
                self.run("CREATE TABLE IF NOT EXISTS schema_version (v INTEGER PRIMARY KEY)")
                done = 0
        self.commit()
        for v, sql in enumerate((SCHEMA, V2), 1):
            if v <= done:
                continue
            if not self.postgres:
                self.run("BEGIN")
            text = "\n".join(line.split("--")[0] for line in sql.splitlines())
            for statement in filter(str.strip, text.split(";")):
                self.run(statement)
            self.run("INSERT INTO schema_version VALUES (?)", v)
            self.commit()
