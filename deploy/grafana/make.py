#!/usr/bin/env python3
"""The Grafana dashboard of the server's figures (server/schema/metrics.json), in English and in Korean, made from one
description so that the two never drift apart: deploy/grafana/opendmtq.json and opendmtq.ko.json, for any Grafana that
reads the server's Prometheus, and the Helm chart's copies (deploy/helm/opendmtq/files/), which its ConfigMap carries.

    python3 deploy/grafana/make.py           writes the four files
    python3 deploy/grafana/make.py --check   says what differs and exits 1 (the chart's test runs it): a file not as this
                                             makes it, a figure of metrics.json no panel reads, a panel that reads a figure
                                             metrics.json does not have, a value of a label with no colour or no Korean name

Standard library only. The panels go from what an owner looks at first (who plays now, whether the server answers) to
what explains it (requests, the game, the database, the cache, the worker's work, the disk, the parts). Colour means
something or is not there: a state's colour for a line that is a state (done, held back, refused, failed), one of four
hues fixed to a value by its place in metrics.json's list for lines that are kinds, grey for the kinds past four, and the
numbers in the text's own colour unless they need a look."""

import json
import os
import re
import sys

# The repository: two folders up from this file.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The figures' list, which says every name the server writes and the values each label can have.
METRICS = os.path.join(ROOT, "server", "schema", "metrics.json")
# Where each language's dashboard goes: beside this file for anyone's Grafana, and the chart's copies.
OUT = {
    "en": [os.path.join(ROOT, "deploy", "grafana", "opendmtq.json"),
           os.path.join(ROOT, "deploy", "helm", "opendmtq", "files", "opendmtq-dashboard.json")],
    "ko": [os.path.join(ROOT, "deploy", "grafana", "opendmtq.ko.json"),
           os.path.join(ROOT, "deploy", "helm", "opendmtq", "files", "opendmtq-dashboard.ko.json")],
}

# Every query reads the Prometheus the data source variable names, the jobs chosen, and (where the figure has one) the
# parts chosen: the same expressions on one PC (one job, the parts in one answer) and in a cluster (a job per Service).
JOB = 'job=~"$job"'
PART = 'job=~"$job", part=~"$part"'
# A rate over the window Grafana picks for the panel's resolution (never shorter than four scrapes).
RATE = "[$__rate_interval]"

# The colours of states, Grafana's own named colours, which its light and dark themes each step for their background:
# done as asked; another way the game or the store expects; held back; refused; failed.
GOOD, NEUTRAL, WARNING, SERIOUS, CRITICAL = "green", "blue", "yellow", "orange", "red"
STATES = {
    GOOD: ["ok", "stored", "record", "paid", "bought", "unlimited", "committed", "sent", "built", "current", "made", "hit",
           "2xx"],
    NEUTRAL: ["handled", "miss", "3xx", "waiting"],
    WARNING: ["retry", "retried", "throttled", "unpaid", "sending"],
    SERIOUS: ["refused", "refused_signature", "refused_ban", "refused_sign_in", "wrong", "off", "banned", "not_allowed",
              "rolled_back", "dropped", "too_large", "4xx"],
    CRITICAL: ["error", "failed", "down", "5xx"],
}
# The hues of kinds, in this order (blue, aqua, violet, magenta): none is a state's, and each pair next to each other stays
# apart for colour-blind eyes on Grafana's light and dark backgrounds (checked: adjacent CVD delta E 15.1 and more, normal
# vision 19.4 and more). A kind past the fourth is grey, lighter then darker: the first kinds of each list are the ones an
# owner reads most.
HUES = ["#338ced", "#00a888", "#9887ef", "#e24d8b", "#a7a7a7", "#6f6f6f"]

# The routes in families (requests by route would be 29 lines): what each family serves, in the order of its hue.
FAMILIES = [
    ("game", "게임", ["rpc", "platform_login", "platform", "inspection", "score"]),
    ("files", "파일", ["songs_file", "patterns_file", "patch_file", "viewimg_file", "static_file", "thumbs", "ca"]),
    ("site", "사이트", ["site_page", "site_json", "client", "apk", "windows", "updates"]),
    ("live", "방송", ["live_state", "live_upload", "live_end", "live_media"]),
    ("admin", "관리자 페이지", ["admin_page", "api", "sso"]),
    ("checks", "상태 확인", ["health", "ready", "metrics"]),
    ("other", "기타", ["other"]),
]

# Each label value's name on the Korean dashboard (the English one shows the value as the server writes it).
KOREAN = {
    # States.
    "ok": "정상", "handled": "게임 오류 응답", "retry": "다시 시도", "refused_signature": "서명 거부", "refused_ban": "이용 제한",
    "refused_sign_in": "로그인 거부", "error": "오류", "wrong": "비밀번호 틀림", "throttled": "시도 제한", "off": "꺼짐",
    "banned": "이용 제한", "not_allowed": "허용 안 됨", "down": "응답 없음", "stored": "저장", "record": "신기록",
    "paid": "보상 지급", "unpaid": "보상 없음", "refused": "거부", "failed": "실패", "bought": "구매", "unlimited": "무제한",
    "committed": "완료", "rolled_back": "취소", "retried": "다시 실행", "hit": "적중", "miss": "없음", "sent": "보냄",
    "dropped": "버림", "built": "빌드함", "current": "최신", "made": "만듦", "too_large": "너무 큼", "waiting": "대기",
    "sending": "보내는 중", "2xx": "2xx", "3xx": "3xx", "4xx": "4xx", "5xx": "5xx",
    # The game's calls.
    "login": "로그인", "user": "사용자", "start": "곡 시작", "save": "저장", "ranking": "랭킹", "shop": "상점",
    "songs": "곡 목록", "achievements": "업적", "other": "기타",
    # The doors of sign-ins.
    "platform": "플랫폼", "game": "게임", "site": "사이트", "launcher": "PC 런처", "admin": "관리자 페이지", "api": "API",
    # Refusals.
    "signature": "서명", "ban": "이용 제한", "throttle": "시도 제한", "cross_site": "다른 사이트", "csrf": "CSRF",
    "use_https": "HTTPS 필요", "not_local": "허용 안 된 곳",
    # Errors in the log.
    "php": "PHP", "exception": "예외", "database": "데이터베이스", "cache": "캐시",
    # The database.
    "read": "읽기", "write": "쓰기", "member": "계정 번호", "player": "플레이어", "site_user": "사이트 계정",
    "game_settings": "게임 설정", "live_settings": "방송 설정", "webhooks": "웹훅", "restore": "복원", "migrate": "준비",
    "none": "없음", "deadlock": "교착", "lock_wait": "잠금 대기", "serialization": "직렬화", "busy": "사용 중",
    "gone": "연결 끊김", "connect": "연결", "timeout": "시간 초과", "constraint": "제약 조건",
    # The cache.
    "get": "읽기", "set": "쓰기", "incr": "더하기", "lease": "임대", "delete": "지우기",
    # Webhooks, jobs, builds, backups.
    "discord": "Discord", "slack": "Slack", "import": "가져오기", "build": "빌드", "backup": "백업", "move": "옮기기",
    "repair": "복구", "worker": "작업자", "auto": "자동", "hand": "직접",
    # The data and the disk.
    "recordings": "녹화", "apps": "앱", "backups": "백업", "logs": "로그", "state": "데이터", "custom": "추가 곡",
    "apk": "앱",
    # The parts.
    "live": "방송", "assets": "파일", "builder": "앱 빌더",
}


def words(en, ko):
    """A text in both languages, picked by the dashboard being made."""
    return {"en": en, "ko": ko}


# ----------------------------------------------------------------------------------------------------- the panels

def stat(title, expr, unit="none", legend="", mappings=None, steps=None, text="auto", about=None, no_value=None):
    """One number with its name: the newest value of expr. Thresholds colour it only where a value needs a look."""
    return {"kind": "stat", "title": title, "expr": expr, "unit": unit, "legend": legend, "mappings": mappings or [],
            "steps": steps, "text": text, "about": about, "no_value": no_value}


def series(title, expr, legend, unit, about=None, states=False, values=None, minimum=0):
    """Figures over time, one line per value of the legend's label: in their states' colours (states), else each value
    in its hue by its place in the label's list (values: the list where the query makes the label)."""
    return {"kind": "series", "title": title, "expr": expr, "legend": legend, "unit": unit, "about": about,
            "states": states, "values": values, "minimum": minimum}


def bars(title, expr, legend, unit, about=None, states=False):
    """The newest value of each of the legend's label's values as a bar (the data by part, the newest backup by kind)."""
    return {"kind": "bars", "title": title, "expr": expr, "legend": legend, "unit": unit, "about": about,
            "states": states, "values": None}


def column(*stats):
    """Numbers stacked in one place of a line, each a share of the line's height: a line of graphs keeps no gap under a
    number shorter than they are."""
    return {"kind": "column", "stats": list(stats)}


def table(title, expr, columns, about=None):
    """The newest values' labels as rows (which release each part runs)."""
    return {"kind": "table", "title": title, "expr": expr, "columns": columns, "about": about}


def per_minute(name, by, where=PART):
    """A counter's events a minute, summed by the label given: the game's events are few a second on one PC."""
    return f"sum by ({by}) (rate({name}{{{where}}}{RATE})) * 60"


def p95(name, by, where=PART):
    """The 95th percentile of a histogram over the panel's window, by the label given (le kept for the quantile)."""
    keep = f"le, {by}" if by else "le"
    return f"histogram_quantile(0.95, sum by ({keep}) (rate({name}_bucket{{{where}}}{RATE})))"


def age(name, by=""):
    """How long ago a moment the server writes as Unix time was: a stale one reads as a long time."""
    grouped = f"max by ({by}) ({name}{{{JOB}}})" if by else f"max({name}{{{JOB}}})"
    return f"time() - {grouped}"


def family(inner, lang):
    """inner (series with a route label) with a family label added: each route's family by FAMILIES, in the dashboard's
    language; a route of none of them is "other"."""
    out = inner
    for en, ko, routes in FAMILIES:
        out = f'label_replace({out}, "family", "{ko if lang == "ko" else en}", "route", "{"|".join(routes)}")'
    return out


def family_names(lang):
    """The families' names in the dashboard's language, in their hues' order."""
    return [ko if lang == "ko" else en for en, ko, _ in FAMILIES]


def release(lang):
    """Which release the parts run: an image built without a release's number says so in words."""
    unnamed = "built here" if lang == "en" else "직접 빌드"
    return (f'max by (version) (label_replace(opendmtq_build_info{{{JOB}}}, "version", "{unnamed}", "version", ""))')


def sections(lang):
    """Each section: its title, then its panels with their widths (a line of the grid is 24 wide)."""
    fam = family_names(lang)
    return [
        (words("Now", "지금"), [
            (4, stat(words("Release", "릴리스"), release(lang), legend="{{version}}", text="name",
                     about=words("The release the server's parts run.", "서버 구성 요소가 실행하는 릴리스입니다."))),
            (4, stat(words("Database", "데이터베이스"), f"max by (database) (opendmtq_build_info{{{JOB}}})",
                     legend="{{database}}", text="name",
                     about=words("Where the server keeps its data.", "서버가 데이터를 두는 곳입니다."))),
            (4, stat(words("Running for", "실행 시간"), f"min(opendmtq_uptime_seconds{{{PART}}})", unit="dtdurations",
                     about=words("Since the part that started last.", "가장 늦게 시작한 구성 요소부터 잽니다."))),
            (4, stat(words("Requests", "요청"), f"sum(rate(opendmtq_http_requests_total{{{PART}}}{RATE}))", unit="reqps",
                     about=words("Requests answered a second.", "초당 응답한 요청입니다."))),
            (4, stat(words("Server errors", "서버 오류"),
                     f'sum(rate(opendmtq_http_requests_total{{{PART}, code=~"5.."}}{RATE})) / '
                     f"sum(rate(opendmtq_http_requests_total{{{PART}}}{RATE}))",
                     unit="percentunit", steps=[(None, "text"), (0.01, SERIOUS), (0.05, CRITICAL)], no_value="0%",
                     about=words("Of the requests, those answered with a server error (5xx).",
                                 "요청 가운데 서버 오류(5xx)로 응답한 비율입니다."))),
            (4, stat(words("Newest backup", "최근 백업"), age("opendmtq_backup_last_timestamp_seconds"), unit="dtdurations",
                     steps=[(None, "text"), (172800, SERIOUS), (604800, CRITICAL)], no_value=words("none", "없음"),
                     about=words("How long ago the newest backup was made.", "가장 최근 백업을 만든 뒤 지난 시간입니다."))),
            (4, stat(words("Players", "플레이어"), f"max(opendmtq_players{{{JOB}}})",
                     about=words("Players with an account.", "계정이 있는 플레이어입니다."))),
            (4, stat(words("Signed in, last hour", "최근 한 시간 로그인"), f"max(opendmtq_players_signed_in{{{JOB}}})",
                     about=words("Players whose game signed in during the last hour.",
                                 "최근 한 시간 안에 게임이 로그인한 플레이어입니다."))),
            (4, stat(words("In a song", "곡 플레이 중"), f"max(opendmtq_players_in_song{{{JOB}}})",
                     about=words("Players in a song now.", "지금 곡을 플레이하는 플레이어입니다."))),
            (4, stat(words("On air", "방송 중"), f"max(opendmtq_broadcasts_on_air{{{JOB}}})",
                     about=words("Broadcasts with an upload in the last 15 seconds.", "최근 15초 안에 업로드가 있는 방송입니다."))),
            (4, stat(words("Database state", "데이터베이스 상태"), f"min(opendmtq_db_up{{{JOB}}})",
                     mappings=[(1, words("answers", "응답함"), GOOD), (0, words("away", "응답 없음"), CRITICAL)],
                     about=words("Whether the database answered the last look.", "최근 확인에서 데이터베이스가 응답했는지입니다."))),
            (4, stat(words("Cache hits", "캐시 적중률"),
                     f'sum(rate(opendmtq_cache_requests_total{{{PART}, outcome="hit"}}{RATE})) / '
                     f'sum(rate(opendmtq_cache_requests_total{{{PART}, outcome=~"hit|miss"}}{RATE}))',
                     unit="percentunit", no_value=words("no cache", "캐시 없음"),
                     about=words("Of the cache's looks, those that found what they looked for.",
                                 "캐시 조회 가운데 찾던 값이 있었던 비율입니다."))),
            (24, series(words("Players now", "지금 플레이어"),
                        f'label_replace(max(opendmtq_players_signed_in{{{JOB}}}), "what", "{fam_word("signed", lang)}", "", "") '
                        f'or label_replace(max(opendmtq_players_in_song{{{JOB}}}), "what", "{fam_word("song", lang)}", "", "") '
                        f'or label_replace(max(opendmtq_broadcasts_on_air{{{JOB}}}), "what", "{fam_word("air", lang)}", "", "")',
                        "{{what}}", "none",
                        values=[fam_word("signed", lang), fam_word("song", lang), fam_word("air", lang)],
                        about=words("Players signed in during the last hour, in a song, and broadcasting.",
                                    "최근 한 시간 로그인, 곡 플레이 중, 방송 중인 플레이어입니다."))),
        ]),
        (words("Requests", "요청"), [
            (12, series(words("Requests by what they asked for", "요청한 것별 요청"),
                        f"sum by (family) ({family(f'rate(opendmtq_http_requests_total{{{PART}}}{RATE})', lang)})",
                        "{{family}}", "reqps", values=fam,
                        about=words("Requests answered a second: the game's, its files, the site's, the broadcasts', the "
                                    "admin pages' and the checks'.",
                                    "초당 응답한 요청: 게임, 파일, 사이트, 방송, 관리자 페이지, 상태 확인."))),
            (12, series(words("Answers by status", "상태별 응답"),
                        'sum by (status) (label_replace(rate(opendmtq_http_requests_total{' + PART + '}' + RATE
                        + '), "status", "${1}xx", "code", "([0-9]).*"))', "{{status}}", "reqps", states=True,
                        about=words("Answers a second by their status's class.", "초당 응답을 상태 코드의 종류로 나눕니다."))),
            (12, series(words("Time to answer (95th percentile)", "응답 시간(95번째 백분위수)"),
                        "histogram_quantile(0.95, sum by (le, family) ("
                        + family(f"rate(opendmtq_http_request_duration_seconds_bucket{{{PART}}}{RATE})", lang) + "))",
                        "{{family}}", "s", values=fam,
                        about=words("Nineteen in twenty requests of each kind were answered within this time.",
                                    "종류마다 요청 스무 개 가운데 열아홉 개가 이 시간 안에 응답했습니다."))),
            (12, series(words("Data sent", "보낸 데이터"),
                        f"sum by (family) ({family(f'rate(opendmtq_http_response_bytes_total{{{PART}}}{RATE})', lang)})",
                        "{{family}}", "Bps", values=fam,
                        about=words("Bytes of the answers' bodies a second.", "초당 보낸 응답 본문의 바이트입니다."))),
            (12, series(words("Refused before any work", "작업 전에 거부한 요청"),
                        per_minute("opendmtq_refusals_total", "why", JOB), "{{why}}", "opm",
                        about=words("Requests a minute refused before any work, by why.", "분당 작업 전에 거부한 요청을 까닭별로 나눕니다."))),
            (12, series(words("Errors in the log", "로그에 남은 오류"), per_minute("opendmtq_errors_total", "kind"), "{{kind}}",
                        "opm", about=words("Errors a minute the parts wrote to their log, by kind (the parts above choose "
                                           "whose).", "분당 구성 요소가 로그에 남긴 오류를 종류별로 나눕니다(위에서 고른 구성 요소)."))),
        ]),
        (words("The game", "게임"), [
            (8, series(words("Game calls by kind", "종류별 게임 호출"), per_minute("opendmtq_game_calls_total", "kind", JOB),
                       "{{kind}}", "opm", about=words("The game's calls a minute, by kind.", "분당 게임 호출을 종류별로 나눕니다."))),
            (8, series(words("Game calls by outcome", "결과별 게임 호출"),
                       per_minute("opendmtq_game_calls_total", "outcome", JOB), "{{outcome}}", "opm", states=True,
                       about=words("The game's calls a minute, by how each ended.", "분당 게임 호출을 끝난 결과별로 나눕니다."))),
            (8, series(words("Game call time (95th percentile)", "게임 호출 시간(95번째 백분위수)"),
                       p95("opendmtq_game_call_duration_seconds", "kind", JOB), "{{kind}}", "s",
                       about=words("Nineteen in twenty calls of each kind took at most this long.",
                                   "종류마다 호출 스무 개 가운데 열아홉 개가 이 시간 안에 끝났습니다."))),
            (8, series(words("Sign-ins by where", "로그인한 곳별 로그인"), per_minute("opendmtq_signins_total", "door", JOB),
                       "{{door}}", "opm", about=words("Sign-ins a minute, by where they were made.", "분당 로그인을 로그인한 곳별로 나눕니다."))),
            (8, series(words("Sign-ins by outcome", "결과별 로그인"), per_minute("opendmtq_signins_total", "outcome", JOB),
                       "{{outcome}}", "opm", states=True,
                       about=words("Sign-ins a minute, by how each ended.", "분당 로그인을 결과별로 나눕니다."))),
            (8, series(words("Plays saved", "저장한 플레이"), per_minute("opendmtq_saves_total", "outcome", JOB),
                       "{{outcome}}", "opm", states=True,
                       about=words("Plays saved a minute, by outcome.", "분당 저장한 플레이를 결과별로 나눕니다."))),
            (8, series(words("Purchases", "구매"), per_minute("opendmtq_purchases_total", "outcome", JOB), "{{outcome}}",
                       "opm", states=True,
                       about=words("The shop's purchases a minute, by outcome.", "분당 상점 구매를 결과별로 나눕니다."))),
            (8, series(words("Broadcast uploads", "방송 업로드"), per_minute("opendmtq_live_uploads_total", "outcome", JOB),
                       "{{outcome}}", "opm", states=True,
                       about=words("Broadcasts' segments uploaded a minute, by outcome.", "분당 업로드한 방송 조각을 결과별로 나눕니다."))),
            (8, series(words("Broadcast data", "방송 데이터"), f"sum(rate(opendmtq_live_upload_bytes_total{{{JOB}}}{RATE}))",
                       words("stored", "저장"), "Bps",
                       about=words("Bytes of the broadcasts' segments stored a second.", "초당 저장한 방송 조각의 바이트입니다."))),
        ]),
        (words("Database", "데이터베이스"), [
            (8, series(words("Statements", "문장"), f"sum by (kind) (rate(opendmtq_db_queries_total{{{PART}}}{RATE}))",
                       "{{kind}}", "ops", about=words("Database statements a second, reads and writes.",
                                                     "초당 데이터베이스 문장을 읽기와 쓰기로 나눕니다."))),
            (8, series(words("Statement time (95th percentile)", "문장 시간(95번째 백분위수)"),
                       p95("opendmtq_db_query_duration_seconds", "kind"), "{{kind}}", "s",
                       about=words("Nineteen in twenty statements took at most this long.",
                                   "문장 스무 개 가운데 열아홉 개가 이 시간 안에 끝났습니다."))),
            (8, series(words("Write transactions", "쓰기 트랜잭션"), per_minute("opendmtq_db_transactions_total", "outcome"),
                       "{{outcome}}", "opm", states=True,
                       about=words("Write transactions a minute, by how each ended.", "분당 쓰기 트랜잭션을 결과별로 나눕니다."))),
            (8, series(words("Write transactions by what they keep", "보호 대상별 쓰기 트랜잭션"),
                       per_minute("opendmtq_db_transactions_total", "guard"), "{{guard}}", "opm",
                       about=words("Write transactions a minute, by what each kept others out of.",
                                   "분당 쓰기 트랜잭션을 무엇을 보호했는지로 나눕니다."))),
            (8, series(words("Transactions run again", "다시 실행한 트랜잭션"), per_minute("opendmtq_db_retries_total", "why"),
                       "{{why}}", "opm", about=words("Transactions the data layer ran again a minute, by why.",
                                                      "분당 데이터 계층이 다시 실행한 트랜잭션을 까닭별로 나눕니다."))),
            (8, series(words("Database errors", "데이터베이스 오류"), per_minute("opendmtq_db_errors_total", "kind"),
                       "{{kind}}", "opm", about=words("Statements and connections that failed a minute, by kind.",
                                                      "분당 실패한 문장과 연결을 종류별로 나눕니다."))),
            (8, series(words("Connection time (95th percentile)", "연결 시간(95번째 백분위수)"),
                       p95("opendmtq_db_connect_duration_seconds", ""), words("connect", "연결"), "s",
                       about=words("Nineteen in twenty connections opened within this time.",
                                   "연결 스무 개 가운데 열아홉 개가 이 시간 안에 열렸습니다."))),
            (8, series(words("Database size", "데이터베이스 크기"), f"max(opendmtq_db_size_bytes{{{JOB}}})",
                       words("size", "크기"), "bytes", about=words("The database's size.", "데이터베이스의 크기입니다."))),
            (8, stat(words("Schema version", "스키마 버전"), f"max(opendmtq_db_schema_version{{{JOB}}})",
                     about=words("The schema's version the database is at.", "데이터베이스의 스키마 버전입니다."))),
        ]),
        (words("Cache", "캐시"), [
            (8, series(words("Cache use", "캐시 사용"),
                       f"sum by (outcome) (rate(opendmtq_cache_requests_total{{{PART}}}{RATE}))", "{{outcome}}", "ops",
                       states=True, about=words("The cache's use a second, by outcome.", "초당 캐시 사용을 결과별로 나눕니다."))),
            (8, series(words("Cache hits", "캐시 적중률"),
                       f'sum(rate(opendmtq_cache_requests_total{{{PART}, outcome="hit"}}{RATE})) / '
                       f'sum(rate(opendmtq_cache_requests_total{{{PART}, outcome=~"hit|miss"}}{RATE}))',
                       words("found", "적중"), "percentunit",
                       about=words("Of the cache's looks, those that found what they looked for.",
                                   "캐시 조회 가운데 찾던 값이 있었던 비율입니다."))),
            (4, column(stat(words("Cache state", "캐시 상태"), f"min(opendmtq_cache_up{{{JOB}}})",
                     mappings=[(1, words("answers", "응답함"), GOOD), (0, words("away", "응답 없음"), CRITICAL)],
                     no_value=words("none", "없음"),
                     about=words("Whether the cache answered the last look.", "최근 확인에서 캐시가 응답했는지입니다.")),
                     stat(words("Memory", "메모리"), f"max(opendmtq_cache_memory_bytes{{{JOB}}})", unit="bytes",
                          about=words("The memory the cache's store uses.", "캐시 저장소가 쓰는 메모리입니다.")))),
            (4, column(stat(words("Keys", "키"), f"max(opendmtq_cache_keys{{{JOB}}})",
                            about=words("Keys under this server's prefix.", "이 서버의 접두사 아래 키입니다.")),
                       stat(words("Leases", "임대"), f"max by (name) (opendmtq_lease_held{{{JOB}}})", legend="{{name}}",
                            mappings=[(1, words("held", "보유"), "text"), (0, words("free", "없음"), "text")],
                            about=words("The worker's and the app builder's leases: held by one part at a time.",
                                        "작업자와 앱 빌더의 임대: 한 번에 구성 요소 하나만 가집니다.")))),
        ]),
        (words("Webhooks, builds and backups", "웹훅, 앱 빌드, 백업"), [
            (6, series(words("Webhook messages", "웹훅 메시지"), f"max by (state) (opendmtq_webhook_messages{{{JOB}}})",
                       "{{state}}", "none", states=True,
                       about=words("The webhooks' queue, by state.", "웹훅 대기열을 상태별로 나눕니다."))),
            (6, series(words("Webhook messages sent", "보낸 웹훅 메시지"),
                       per_minute("opendmtq_webhook_sends_total", "outcome", JOB), "{{outcome}}", "opm", states=True,
                       about=words("Webhook messages a minute, by outcome.", "분당 웹훅 메시지를 결과별로 나눕니다."))),
            (6, series(words("Jobs running", "실행 중인 작업"), f"max by (kind) (opendmtq_jobs_running{{{JOB}}})", "{{kind}}",
                       "none", about=words("The admin pages' jobs running, by kind.", "관리자 페이지에서 실행 중인 작업을 종류별로 나눕니다."))),
            (6, column(stat(words("Newest good build", "최근 성공한 빌드"), age("opendmtq_build_last_success_timestamp_seconds"),
                            unit="dtdurations", no_value=words("none", "없음"),
                            about=words("How long ago the newest good app build ended.",
                                        "가장 최근에 성공한 앱 빌드가 끝난 뒤 지난 시간입니다.")),
                       stat(words("Build time", "빌드 시간"),
                            f"histogram_quantile(0.95, sum by (le) (increase(opendmtq_build_duration_seconds_bucket{{{JOB}}}[$__range])))",
                            unit="s", no_value=words("none", "없음"),
                            about=words("Nineteen in twenty builds of the time shown took at most this long.",
                                        "보이는 기간의 빌드 스무 개 가운데 열아홉 개가 이 시간 안에 끝났습니다.")))),
            (6, bars(words("App builds in this range", "이 기간의 앱 빌드"),
                     f"sum by (outcome) (increase(opendmtq_builds_total{{{JOB}}}[$__range]))", "{{outcome}}", "none",
                     states=True, about=words("App builds during the time shown, by outcome.", "보이는 기간의 앱 빌드를 결과별로 나눕니다."))),
            (6, bars(words("Backups in this range", "이 기간의 백업"),
                     f"sum by (outcome) (increase(opendmtq_backups_total{{{JOB}}}[$__range]))", "{{outcome}}", "none",
                     states=True, about=words("Backups during the time shown, by outcome.", "보이는 기간의 백업을 결과별로 나눕니다."))),
            (6, bars(words("Newest backup by kind", "종류별 최근 백업"), age("opendmtq_backup_last_timestamp_seconds", "kind"),
                     "{{kind}}", "dtdurations",
                     about=words("How long ago the newest backup of each kind was made (auto: the daily one).",
                                 "종류마다 가장 최근 백업을 만든 뒤 지난 시간입니다(자동: 매일 백업)."))),
            (6, bars(words("Newest backup's size", "최근 백업 크기"),
                     f"max by (kind) (opendmtq_backup_last_size_bytes{{{JOB}}})", "{{kind}}", "bytes",
                     about=words("The newest backup's size, by kind.", "종류별 가장 최근 백업의 크기입니다."))),
        ]),
        (words("Disk and parts", "디스크와 구성 요소"), [
            (8, bars(words("The server's data", "서버의 데이터"), f"max by (part) (opendmtq_data_size_bytes{{{JOB}}})",
                     "{{part}}", "bytes", about=words("The server's data by part, as the Server page counts it.",
                                                      "서버 페이지가 세는 것처럼 서버의 데이터를 부분별로 나눕니다."))),
            (8, bars(words("Free space", "남은 공간"), f"min by (volume) (opendmtq_data_free_bytes{{{JOB}}})", "{{volume}}",
                     "bytes", about=words("Free space on each of the server's folders' disks.",
                                          "서버 폴더가 있는 디스크마다 남은 공간입니다."))),
            (8, bars(words("Running for, by part", "구성 요소별 실행 시간"), f"min by (part) (opendmtq_uptime_seconds{{{PART}}})",
                     "{{part}}", "dtdurations", about=words("Since each part started.", "구성 요소마다 시작한 뒤 지난 시간입니다."))),
            (24, table(words("Parts", "구성 요소"),
                       f"max by (part, version, database, php, python) (opendmtq_build_info{{{PART}}})",
                       [("part", words("Part", "구성 요소")), ("version", words("Release", "릴리스")),
                        ("database", words("Database", "데이터베이스")), ("php", words("PHP", "PHP")),
                        ("python", words("Python", "Python"))],
                       about=words("Which release each part runs, on what.", "구성 요소마다 실행하는 릴리스와 실행 환경입니다."))),
        ]),
    ]


def fam_word(key, lang):
    """The names of the players' three figures on one panel, in the dashboard's language."""
    return {"signed": ("signed in, last hour", "최근 한 시간 로그인"), "song": ("in a song", "곡 플레이 중"),
            "air": ("on air", "방송 중")}[key][0 if lang == "en" else 1]


# ----------------------------------------------------------------------------------------------- Grafana's JSON

def pick(text, lang):
    """A text of the description in the dashboard's language (a plain string is the same in both)."""
    return text[lang] if isinstance(text, dict) else text


def source():
    """The data source every panel and query reads: the variable, so that the dashboard works with any Prometheus."""
    return {"type": "prometheus", "uid": "${datasource}"}


def registry():
    """metrics.json's figures by name and its shared label lists (part, route)."""
    with open(METRICS, encoding="utf-8") as f:
        data = json.load(f)
    return {m["name"]: m for m in data["metrics"]}, data.get("labels", {})


def label_values(spec, lang):
    """The values the legend's label can have: the panel's own list where the query makes the label, else metrics.json's
    for the figure the query reads first (a label of a shared list, such as part, by that list). None where neither says."""
    if spec.get("values"):
        return spec["values"]
    legend = pick(spec.get("legend", ""), lang)
    label = re.fullmatch(r"\{\{(\w+)\}\}", legend or "")
    if not label:
        return None
    if label.group(1) == "status":
        return ["2xx", "3xx", "4xx", "5xx"]
    first = re.search(r"\bopendmtq_[a-z_]+", spec["expr"])
    figures, shared = registry()
    figure = figures.get(re.sub(r"_bucket$", "", first.group(0))) if first else None
    for name, values in (figure or {}).get("labels", []):
        if name == label.group(1):
            return values if isinstance(values, list) else shared.get(values) if isinstance(shared.get(values), list) else None
    return None


def colour_of(spec, value, index):
    """A line's or a bar's colour: its state's, or its kind's hue by its place in the label's list."""
    if spec.get("states"):
        return next((c for c, names in STATES.items() if value in names), None)
    return HUES[min(index, len(HUES) - 1)]


def overrides(spec, lang):
    """For each value the legend's label can have: its colour, fixed whatever else is drawn beside it, and on the Korean
    dashboard its Korean name."""
    values = label_values(spec, lang) or []
    out = []
    for i, value in enumerate(values):
        properties = []
        colour = colour_of(spec, value, i)
        if colour:
            properties.append({"id": "color", "value": {"mode": "fixed", "fixedColor": colour}})
        if lang == "ko" and value in KOREAN and KOREAN[value] != value:
            properties.append({"id": "displayName", "value": KOREAN[value]})
        if properties:
            out.append({"matcher": {"id": "byName", "options": value}, "properties": properties})
    return out


def thresholds(steps):
    """Grafana's threshold steps from (from value, colour) pairs; the number's own text colour where none is given."""
    if not steps:
        return {"mode": "absolute", "steps": [{"color": "text", "value": None}]}
    return {"mode": "absolute", "steps": [{"color": colour, "value": value} for value, colour in steps]}


def mapped(mappings, lang):
    """Value mappings: a number shown as a word in its state's colour (1 answers, 0 away)."""
    if not mappings:
        return []
    options = {str(value): {"text": pick(text, lang), "color": colour, "index": i}
               for i, (value, text, colour) in enumerate(mappings)}
    return [{"type": "value", "options": options}]


def panel(spec, lang, at, width, height, pid):
    """One panel of the grid, from its description."""
    common = {"id": pid, "title": pick(spec["title"], lang), "datasource": source(),
              "gridPos": {"h": height, "w": width, "x": at[0], "y": at[1]}}
    if spec.get("about"):
        common["description"] = pick(spec["about"], lang)
    legend = pick(spec.get("legend", ""), lang)
    target = {"refId": "A", "datasource": source(), "expr": spec["expr"], "legendFormat": legend, "range": True}
    if spec["kind"] == "stat":
        target.update({"range": False, "instant": True})
        defaults = {"unit": spec["unit"], "thresholds": thresholds(spec["steps"]),
                    "color": {"mode": "thresholds"}, "mappings": mapped(spec["mappings"], lang)}
        if spec.get("no_value") is not None:
            defaults["noValue"] = pick(spec["no_value"], lang)
        return {**common, "type": "stat", "targets": [target],
                "fieldConfig": {"defaults": defaults, "overrides": []},
                "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                            "colorMode": "value", "graphMode": "none", "justifyMode": "center", "orientation": "auto",
                            "textMode": spec["text"], "wideLayout": True, "showPercentChange": False,
                            # One size for every number and word: a tile without data does not shout its "No data".
                            "text": {"valueSize": 30}}}
    if spec["kind"] == "series":
        # Thin lines, no fill or points; the axis from 0, so that a small change does not look large.
        custom = {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 0, "gradientMode": "none", "showPoints": "never",
                  "spanNulls": False, "axisSoftMin": spec["minimum"], "lineInterpolation": "linear",
                  "stacking": {"mode": "none", "group": "A"}}
        # A line of a value no list names (a new one the server writes) takes the first hue by its name.
        defaults = {"unit": spec["unit"], "custom": custom, "min": spec["minimum"],
                    "color": {"mode": "palette-classic-by-name"}}
        return {**common, "type": "timeseries", "targets": [target],
                "fieldConfig": {"defaults": defaults, "overrides": overrides(spec, lang)},
                "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                            "tooltip": {"mode": "multi", "sort": "desc"}}}
    if spec["kind"] == "bars":
        target.update({"range": False, "instant": True})
        defaults = {"unit": spec["unit"], "min": 0, "thresholds": thresholds(None),
                    "color": {"mode": "fixed", "fixedColor": HUES[0]}}
        return {**common, "type": "bargauge", "targets": [target],
                "fieldConfig": {"defaults": defaults, "overrides": overrides(spec, lang)},
                "options": {"displayMode": "basic", "orientation": "horizontal", "valueMode": "text",
                            "showUnfilled": False, "namePlacement": "left", "sizing": "auto",
                            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}
    # A table of the labels: the newest sample of each, its value and time hidden, the columns named and in order.
    target.update({"range": False, "instant": True, "format": "table"})
    names = [name for name, _ in spec["columns"]]
    named = []
    if lang == "ko":
        # The parts' column (renamed) shows each part's Korean name.
        parts = registry()[1].get("part", [])
        named = [{"matcher": {"id": "byName", "options": pick(dict(spec["columns"])["part"], lang)},
                  "properties": [{"id": "mappings", "value": [{"type": "value", "options": {
                      p: {"text": KOREAN.get(p, p), "index": i} for i, p in enumerate(parts)}}]}]}]
    return {**common, "type": "table", "targets": [target],
            "fieldConfig": {"defaults": {"custom": {"align": "left"}}, "overrides": named},
            "options": {"showHeader": True, "cellHeight": "sm"},
            "transformations": [{"id": "organize", "options": {
                "excludeByName": {"Time": True, "Value": True},
                "indexByName": {name: i for i, name in enumerate(names)},
                "renameByName": {name: pick(label, lang) for name, label in spec["columns"]}}}]}


def variables(lang):
    """The data source, the jobs (one server's targets, or a cluster's Services) and the parts the panels read."""
    return [
        {"name": "datasource", "label": pick(words("Data source", "데이터 소스"), lang), "type": "datasource",
         "query": "prometheus", "hide": 0, "current": {}, "refresh": 1, "options": []},
        {"name": "job", "label": pick(words("Jobs", "수집 작업"), lang), "type": "query", "datasource": source(),
         "query": {"query": "label_values(opendmtq_build_info, job)", "refId": "jobs"},
         "definition": "label_values(opendmtq_build_info, job)", "refresh": 2, "includeAll": True, "multi": True,
         "allValue": ".*", "current": {"text": "All", "value": "$__all"}, "hide": 0, "sort": 1, "options": []},
        {"name": "part", "label": pick(words("Parts", "구성 요소"), lang), "type": "query", "datasource": source(),
         "query": {"query": 'label_values(opendmtq_uptime_seconds{job=~"$job"}, part)', "refId": "parts"},
         "definition": 'label_values(opendmtq_uptime_seconds{job=~"$job"}, part)', "refresh": 2, "includeAll": True,
         "multi": True, "allValue": ".*", "current": {"text": "All", "value": "$__all"}, "hide": 0, "sort": 1,
         "options": []},
    ]


def lines_of(items):
    """A section's panels in lines of the grid's 24: a panel that does not fit on a line starts the next one."""
    lines, line, x = [], [], 0
    for width, spec in items:
        if x + width > 24:
            lines.append(line)
            line, x = [], 0
        line.append((width, spec))
        x += width
    return lines + [line]


def height_of(line):
    """A line's height: four for numbers alone, seven for the table, eight for graphs and bars (and the numbers beside
    them, which take the whole height or share it in a column), so that no gap is left under a shorter panel."""
    kinds = {spec["kind"] for _, spec in line}
    if kinds == {"stat"}:
        return 4
    return 7 if kinds == {"table"} else 8


def dashboard(lang):
    """The whole dashboard in one language: its sections as rows, their panels on the grid, line after line."""
    panels, y, pid = [], 0, 1
    for title, items in sections(lang):
        panels.append({"id": pid, "type": "row", "title": pick(title, lang), "collapsed": False, "panels": [],
                       "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}})
        pid, y = pid + 1, y + 1
        for line in lines_of(items):
            h, x = height_of(line), 0
            for width, spec in line:
                stack = spec["stats"] if spec["kind"] == "column" else [spec]
                # A column's numbers one under the other, each an equal share of the line's height.
                share = h // len(stack)
                for i, one in enumerate(stack):
                    panels.append(panel(one, lang, (x, y + i * share), width, share, pid))
                    pid += 1
                x += width
            y += h
    return {
        "title": "OpenDMTQ" if lang == "en" else "OpenDMTQ (한국어)",
        "uid": "opendmtq" if lang == "en" else "opendmtq-ko",
        "description": pick(words("The figures of an OpenDMTQ server (docs/monitoring.md).",
                                  "OpenDMTQ 서버의 지표입니다(docs/monitoring.md)."), lang),
        "tags": ["opendmtq"], "editable": True, "graphTooltip": 1, "timezone": "browser", "refresh": "30s",
        "schemaVersion": 39, "version": 1, "time": {"from": "now-6h", "to": "now"}, "fiscalYearStartMonth": 0,
        "links": [], "liveNow": False, "weekStart": "",
        "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                                  "enable": True, "hide": True, "iconColor": "rgba(0, 211, 255, 1)",
                                  "name": "Annotations & Alerts", "type": "dashboard"}]},
        "templating": {"list": variables(lang)},
        "panels": panels,
    }


def text(lang):
    """The file's text: JSON with two spaces, keys in the order made, a newline at the end."""
    return json.dumps(dashboard(lang), ensure_ascii=False, indent=2) + "\n"


# ------------------------------------------------------------------------------------------------------ checks

def problems():
    """What differs from the files and from metrics.json, in words; empty when everything is as it should be."""
    out = []
    figures, shared = registry()
    declared = set(figures)
    read = set()
    for lang in OUT:
        for _, items in sections(lang):
            # A column's numbers are panels like the others.
            specs = [one for _, spec in items for one in (spec["stats"] if spec["kind"] == "column" else [spec])]
            for spec in specs:
                read |= {re.sub(r"_bucket$", "", n) for n in re.findall(r"\bopendmtq_[a-z_]+", spec["expr"])}
                values = label_values(spec, lang) or []
                # A state panel's every value has a state's colour; the Korean dashboard names every value in Korean.
                for value in values:
                    if spec.get("states") and colour_of(spec, value, 0) is None:
                        out.append(f"{spec['title']['en']}: no state's colour for {value}")
                    if lang == "ko" and spec["kind"] in ("series", "bars") and not spec.get("values") and value not in KOREAN:
                        out.append(f"{spec['title']['en']}: no Korean name for {value}")
    # The grid: every cell of every line covered by one panel, none by two (a gap under a short panel, or panels on top
    # of each other, is a layout this description did not mean).
    for lang in OUT:
        cells = {}
        for p in dashboard(lang)["panels"]:
            g = p["gridPos"]
            for x in range(g["x"], g["x"] + g["w"]):
                for y in range(g["y"], g["y"] + g["h"]):
                    cells.setdefault((x, y), []).append(p["id"])
        height = max(y for _, y in cells) + 1
        out += [f"{lang}: panels {ids} on one place of the grid" for ids in cells.values() if len(ids) > 1][:1]
        holes = [(x, y) for y in range(height) for x in range(24) if (x, y) not in cells]
        out += [f"{lang}: a gap on the grid at {holes[0]}"] if holes else []
    # Every route is in one family.
    routes = [r for _, _, rs in FAMILIES for r in rs]
    out += [f"route {r} is in no family (FAMILIES)" for r in shared.get("route", []) if r not in routes]
    out += [f"no panel reads {name} (server/schema/metrics.json)" for name in sorted(declared - read)]
    out += [f"a panel reads {name}, which server/schema/metrics.json does not have" for name in sorted(read - declared)]
    for lang, paths in OUT.items():
        made = text(lang)
        for path in paths:
            try:
                with open(path, encoding="utf-8") as f:
                    there = f.read()
            except OSError:
                there = None
            if there != made:
                out.append(f"{os.path.relpath(path, ROOT)} is not as deploy/grafana/make.py makes it (run it)")
    return out


def main(argv):
    if argv[1:] == ["--check"]:
        found = problems()
        for line in found:
            print(line)
        return 1 if found else 0
    if argv[1:]:
        print(__doc__.split("\n\n")[1])
        return 2
    for lang, paths in OUT.items():
        for path in paths:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text(lang))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
