"""The admin pages' lines of the services' split (DESIGN 6, 8), in their own file as each area's are (DESIGN 14.1), merged
into strings.py's table: a job whose admin service stopped while it ran (another replica answers for it), and the API's
tokens that read the server's figures only. Every line in both languages, with the same values to fill in."""

STRINGS = {
    "en": {
        "job.stopped_replica": "The admin service that ran it stopped.",
        "tok.scope_metrics": "Figures only",
    },
    "ko": {
        "job.stopped_replica": "작업하던 관리자 서비스가 멈췄습니다.",
        "tok.scope_metrics": "지표만 읽기",
    },
}
