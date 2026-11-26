<?php
/*
 * The tables the admin pages of 0.11.3 made themselves where they were first needed (before the schema made every table),
 * as that release's own files had them: tools/opendmtq_tools/admin/webhooks.py (HOOK_TABLE, MESSAGE_TABLE, STATE_TABLE,
 * TOP_TABLE, MESSAGE_INDEX), auth.py (ACCOUNT_TABLE), tokens.py (TOKEN_TABLE) and recordings.py (LIVE_TABLE,
 * SETTING_TABLE) at the tag v0.11.3, copied word for word. Since 0.12.0 the admin pages keep no statement of their own,
 * so the release is where they are read from: tests/data/php/schema.php builds a database of 0.11.3 with them.
 */

return [
    // webhooks.py HOOK_TABLE
    "CREATE TABLE IF NOT EXISTS Webhook (id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
                lang TEXT NOT NULL, events TEXT NOT NULL, made_by TEXT NOT NULL DEFAULT '', made_at INTEGER NOT NULL,
                ok_at INTEGER, fail_at INTEGER, fail_code TEXT, fail_status INTEGER, gave_up INTEGER NOT NULL DEFAULT 0)",
    // webhooks.py MESSAGE_TABLE
    "CREATE TABLE IF NOT EXISTS WebhookMessage (id INTEGER PRIMARY KEY, hook INTEGER NOT NULL, key TEXT NOT NULL,
                   kind TEXT NOT NULL, event TEXT NOT NULL, made_at INTEGER NOT NULL, next_at REAL NOT NULL,
                   tries INTEGER NOT NULL DEFAULT 0, claim TEXT, claim_until INTEGER, state TEXT NOT NULL DEFAULT 'waiting',
                   done_at INTEGER, UNIQUE (hook, key))",
    // webhooks.py STATE_TABLE
    "CREATE TABLE IF NOT EXISTS WebhookState (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
    // webhooks.py TOP_TABLE
    "CREATE TABLE IF NOT EXISTS WebhookTop (pattern_id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
               score INTEGER NOT NULL, judgement INTEGER)",
    // webhooks.py MESSAGE_INDEX
    "CREATE INDEX IF NOT EXISTS WebhookMessage_due ON WebhookMessage (state, next_at)",
    // auth.py ACCOUNT_TABLE
    "CREATE TABLE IF NOT EXISTS SiteUser (name TEXT PRIMARY KEY COLLATE NOCASE, pass TEXT NOT NULL,
                   note TEXT NOT NULL DEFAULT '', admin INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
                   signed_in_at INTEGER, off INTEGER NOT NULL DEFAULT 0, guid INTEGER)",
    // tokens.py TOKEN_TABLE
    "CREATE TABLE IF NOT EXISTS ApiToken (id TEXT PRIMARY KEY, name TEXT NOT NULL, scope TEXT NOT NULL,
                 hash TEXT NOT NULL, admin TEXT NOT NULL COLLATE NOCASE, owner INTEGER NOT NULL DEFAULT 0,
                 admin_since INTEGER, created_at INTEGER NOT NULL, used_at INTEGER)",
    // recordings.py LIVE_TABLE
    "CREATE TABLE IF NOT EXISTS LiveSwitch (guid INTEGER PRIMARY KEY, live INTEGER NOT NULL DEFAULT 0,
                   token TEXT, toast TEXT, changed_at INTEGER, playing INTEGER NOT NULL DEFAULT 0,
                   pattern_id INTEGER, play_at INTEGER, toast_id INTEGER NOT NULL DEFAULT 0,
                   maint_seen INTEGER NOT NULL DEFAULT 0)",
    // recordings.py SETTING_TABLE
    "CREATE TABLE IF NOT EXISTS LiveSetting (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
];
