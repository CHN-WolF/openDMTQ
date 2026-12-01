"""The admin pages' lines of the services' split (DESIGN 6, 8), in their own file as each area's are (DESIGN 14.1), merged
into strings.py's table: a job whose admin service stopped while it ran (another replica answers for it), the API's
tokens that read the server's figures only, and the first setup's line of where the server keeps its data with its way
to another database (DESIGN 10.2). Every line in both languages, with the same values to fill in."""

STRINGS = {
    "en": {
        "job.stopped_replica": "The admin service that ran it stopped.",
        "tok.scope_metrics": "Figures only",
        # The setup's address step: where the data is, and the quiet link to the Database group's move fields.
        "setup.db_file": "The server keeps its data in a file on the server PC.",
        "setup.db_in": "The server keeps its data in {where}.",
        "setup.db_other": "Use another database",
        "setup.db_lead": "The server starts again on that database.",
        "setup.db_use": "Use this database",
        "setup.db_failed": "The server stays on the database it has.",
        "setup.db_restarting": "Starting again on the new database",
    },
    "ko": {
        "job.stopped_replica": "작업하던 관리자 서비스가 멈췄습니다.",
        "tok.scope_metrics": "지표만 읽기",
        "setup.db_file": "서버는 서버 PC의 파일에 데이터를 둡니다.",
        "setup.db_in": "서버는 {where}에 데이터를 둡니다.",
        "setup.db_other": "다른 데이터베이스 쓰기",
        "setup.db_lead": "서버가 그 데이터베이스로 다시 시작합니다.",
        "setup.db_use": "이 데이터베이스 쓰기",
        "setup.db_failed": "서버는 지금의 데이터베이스를 그대로 씁니다.",
        "setup.db_restarting": "새 데이터베이스로 다시 켜는 중",
    },
}
