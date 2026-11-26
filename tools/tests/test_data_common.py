"""What the data layer's tests share (test_data_*.py): the schema (server/schema/schema.json, the PHP layer's file, found
as the layer finds it), the database a run is given (OPENDMTQ_TEST_DATABASE_URL, as tests/data/run.sh and CI's db job
set it: a server with an account that has an owner's rights only, its password in the URL or in
OPENDMTQ_TEST_DATABASE_PASSWORD), and fresh databases made from the schema for each test class. No test here: the
classes that use these are in the other files.

On SQLite every test runs; on a network database the tests that need one run when OPENDMTQ_TEST_DATABASE_URL names it
(a second, empty database of the same server for the tests that need two: OPENDMTQ_TEST_DATABASE_URL_B, else the same
URL with the database's name ending in _b, as tests/data/run.sh makes it).
"""

import os
import shutil
import tempfile
import unittest

from opendmtq_tools.data import db as dbm
from opendmtq_tools.data import schema as sm
from opendmtq_tools.data import settings as st

# The schema's file, where the layer looks for it (schema.schema_folder()).
SCHEMA_FILE = os.path.join(sm.schema_folder(), "schema.json")


def schema_or_skip():
    """The schema, or the test skipped with why: the file is the PHP layer's (server/schema), in the tree with it."""
    if not os.path.isfile(SCHEMA_FILE):
        raise unittest.SkipTest(f"no schema at {SCHEMA_FILE}: server/schema comes with the PHP data layer")
    return sm.Schema.load(SCHEMA_FILE)


def backend_settings(second=False):
    """The settings of the database the run names (its second database with second), or None when it names none."""
    url = os.environ.get("OPENDMTQ_TEST_DATABASE_URL", "")
    if not url:
        return None
    if second:
        url = os.environ.get("OPENDMTQ_TEST_DATABASE_URL_B", "") or url.replace("/opendmtq", "/opendmtq_b", 1)
    password = os.environ.get("OPENDMTQ_TEST_DATABASE_PASSWORD") or None
    return st.parse(url, password=password)


def backend_or_skip(second=False):
    """The run's network database's settings, or the test skipped when it names none."""
    s = backend_settings(second)
    if s is None:
        raise unittest.SkipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
    return s


def raw_run(db, statement):
    """A schema statement of the test's own, as it is (not through the rewriter)."""
    if db.dialect == "sqlite":
        db.raw.execute(statement)
    else:
        db._raw(statement)


def make_schema(db, schema):
    """db's every table dropped, then made again from the schema at its version, with OdqSchema's row: a database as the
    migrations leave it."""
    for statement in schema.drop(db.dialect):
        raw_run(db, statement)
    for statement in schema.create(db.dialect):
        raw_run(db, statement)
    db.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, ?, ?, ?)",
               (schema.version, "test", 1, "test"))


def empty_tables(db, schema):
    """Every row of every table gone and the first rows put back (between two tests: faster than making the schema
    again); OdqSchema's row too."""
    for table in reversed(schema.tables_on(db.dialect)):
        raw_run(db, f"DELETE FROM {db.q(table.name)}")
    for table in schema.tables_on(db.dialect):
        for row in schema.seed_rows(table, db.dialect):
            raw_run(db, schema.insert_sql(table, row, db.dialect))
    db.execute("INSERT INTO OdqSchema (version, name, applied_at, applied_by) VALUES (?, ?, ?, ?)",
               (schema.version, "test", 1, "test"))


# The network databases whose tables this run made already (a test that makes them again itself leaves them made).
MADE = set()


def sqlite_settings(folder, name="dmtq.db3"):
    """The settings of a SQLite file in folder."""
    return st.DbSettings("sqlite", path=os.path.join(folder, name))


class FreshDatabases(unittest.TestCase):
    """A test class with a SQLite database and, when the run names one, a network database, both made from the schema
    once for the class and emptied before each test. self.dbs: the handles, SQLite's first."""

    # Whether the class needs the network database (else its tests run on SQLite alone where none is named).
    network = False

    @classmethod
    def setUpClass(cls):
        cls.schema = schema_or_skip()
        cls.folder = tempfile.mkdtemp(prefix="odq-data-test-")
        cls.lite = dbm.Database.connect(sqlite_settings(cls.folder), "test", timed=False, schema=cls.schema, create=True)
        make_schema(cls.lite, cls.schema)
        cls.dbs = [cls.lite]
        cls.net = None
        s = backend_settings()
        if s is not None:
            cls.net = dbm.Database.connect(s, "test", timed=False, schema=cls.schema)
            # The network database's tables made once a run (MySQL takes seconds for them); every test empties them.
            if s.url not in MADE:
                make_schema(cls.net, cls.schema)
                MADE.add(s.url)
            cls.dbs.append(cls.net)

    @classmethod
    def tearDownClass(cls):
        for d in cls.dbs:
            d.close()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        if self.network and self.net is None:
            self.skipTest("no network database: OPENDMTQ_TEST_DATABASE_URL is not set")
        for d in self.dbs:
            empty_tables(d, self.schema)

    def connect(self, settings=None, **kw):
        """Another connection to the network database (or settings'), closed with the test."""
        s = settings or backend_settings()
        d = dbm.Database.connect(s, kw.pop("role", "test"), schema=self.schema, **kw)
        self.addCleanup(d.close)
        return d
