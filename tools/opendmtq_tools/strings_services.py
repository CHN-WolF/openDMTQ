"""The admin pages' lines of the services' split (DESIGN 6, 8), in their own file as each area's are (DESIGN 14.1), merged
into strings.py's table: a job whose admin service stopped while it ran (another replica answers for it), the API's
tokens that read the server's figures only, and the first setup's line of where the server keeps its data with its way
to another database (DESIGN 10.2). Every line in both languages, with the same values to fill in."""

STRINGS = {
    "en": {
        "job.stopped_replica": "The admin service that ran it stopped.",
        "tok.scope_metrics": "Figures only",
        # The setup's address step: where the data is, and the quiet link to the Database group's move fields.
        "setup.db_file": "The server keeps its data in a file on this PC.",
        "setup.db_in": "The server keeps its data in {where}.",
        "setup.db_other": "Use another database",
        "setup.db_lead": "The server's data goes into that database, and the server starts again on it.",
        "setup.db_use": "Use this database",
        "setup.db_running": "Preparing the database. The server starts again on it at the end.",
        "setup.db_failed": "The server stays on the database it has.",
    },
    "ko": {
        "job.stopped_replica": "작업하던 관리자 서비스가 멈췄습니다.",
        "tok.scope_metrics": "지표만 읽기",
        "setup.db_file": "서버는 이 PC의 파일에 데이터를 둡니다.",
        "setup.db_in": "서버는 {where}에 데이터를 둡니다.",
        "setup.db_other": "다른 데이터베이스 쓰기",
        "setup.db_lead": "서버의 데이터를 그 데이터베이스로 옮기고, 그 데이터베이스로 서버를 다시 시작합니다.",
        "setup.db_use": "이 데이터베이스 쓰기",
        "setup.db_running": "데이터베이스를 준비하고 있습니다. 끝나면 그 데이터베이스로 서버를 다시 시작합니다.",
        "setup.db_failed": "서버는 지금의 데이터베이스를 그대로 씁니다.",
    },
}
