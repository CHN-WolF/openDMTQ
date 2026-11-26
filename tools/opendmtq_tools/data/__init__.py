"""The data layer of the Python parts (the admin pages and their API, their background jobs, the command line's
tools): one way to SQLite, MySQL, MariaDB and PostgreSQL for every statement, as the PHP layer is for the game and the
site.

    db.py        Database (a connection, its statements, write transactions guarded per purpose), Pool, Row, DbError
    sql.py       the statement rewriter: the code's SQLite text in each dialect's form (the PHP layer's rules)
    schema.py    server/schema/schema.json read and rendered for each dialect
    settings.py  DATABASE_URL, its password, and a client certificate's key password
    move.py      backups' snapshots from any database, loads into any database, the canonical dump, a move's checks,
                 and what a restore keeps of the live server

The drivers are imported only by a connection that needs them: SQLite alone needs nothing beyond Python's own sqlite3.
"""
