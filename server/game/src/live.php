<?php
/*
 * The live view follows who is in a song: /live/state holds a notice back until the song is over, and the portal
 * shows the song being played. The game's own requests around a song tell it (docs/live.md).
 */

require_once __DIR__ . '/db.php';
require_once __DIR__ . '/signin.php';
// The cache store, where the server has one: who is in a song (odq_live_seen()).
require_once __DIR__ . '/data/cache.php';

/*
 * Whether a live player is in a song, for /live/state (a notice waits until the song is over) and the
 * portal (the song being played). The game makes no requests during a song, so its requests around
 * one tell (seen in a capture of client 1.3.4):
 * - game.getPreviewPlayInfo [guid, patternId] opens a play (game.getPatternUrl follows at once, but it only asks where
 *   the chart's file is, which anybody may ask: it changes nothing here);
 * - game.savePlayResult [guid, patternId, ...] closes it, savePlayResultFailLog closes a failed one;
 * - a song the player quit sends no result: the next menu request says the play is over. The first
 *   ones come in the same batch as getPreviewPlayInfo, so only those some seconds later count.
 * The guid is the first parameter of all of these. Each counts only from the player's own game, signed with the key of a
 * sign-in of theirs (signin.php): nobody else's request puts a player in a song or takes them out of one (a song holds
 * their notices back until its end, and the site names it).
 *
 * Only players with a row that matters are written: a game request costs at most one extra read for
 * everybody else, once per request (the batch after the game's sign-in holds seven of these calls of one player): the
 * row is kept for the rest of the request, as this request last read or wrote it. Nothing here may ever get in the way of
 * the game's reply.
 */
function odq_live_seen($method, $params)
{
    // The player's row as this request last saw it, by guid: [playing, pattern_id, play_at], or false for none.
    static $rows = [];
    // Requests that open a play, close one, or only happen in the menus.
    static $kinds = [
        'game.getPreviewPlayInfo' => 'open',
        'game.savePlayResult' => 'close', 'game.savePlayResultFailLog' => 'close',
        'game.getUserAsset' => 'menu', 'game.getOwnSongList' => 'menu', 'game.getOwnPatternScore' => 'menu',
        'game.getOwnQuestList' => 'menu', 'game.getLineScoreMyRankWithLevel' => 'menu', 'game.setSlotItem' => 'menu',
        'shop.getOwnItemList' => 'menu', 'shop.getUnlockedProductList' => 'menu', 'memo.getMemoList' => 'menu',
    ];
    // Seconds after a play opens during which a menu request still belongs to its start.
    $start_grace = 10;
    try {
        if (!is_string($method) || !isset($kinds[$method]) || !is_array($params)) {
            return;
        }
        $list = array_values($params);
        $guid = isset($list[0]) && is_numeric($list[0]) ? (int)$list[0] : 0;
        if ($guid <= 0) {
            return;
        }
        // The request's handle, with its wait for other writers. Before the table exists (a restored
        // old database) the statements fail and nobody is followed.
        $db = odq_db();
        $kind = $kinds[$method];
        // The row, read once per request (a failed read is read again by the next call).
        if (!array_key_exists($guid, $rows)) {
            $read = odq_try_rows($db, 'SELECT playing, pattern_id, play_at FROM LiveSwitch WHERE guid = :g', [':g' => $guid]);
            // No row is kept as none; a failed read (null) is not kept.
            if ($read !== null) {
                $rows[$guid] = $read[0] ?? false;
            }
        }
        $row = $rows[$guid] ?? false;
        if ($kind === 'open') {
            // From the player's own game alone (a chart's start is taken only signed by it, signin.php: this holds the
            // same for any request that comes this far).
            if (!odq_request_signed_by($guid)) {
                return;
            }
            // For everyone, not only players switched on: the owner may switch one on during a song,
            // and the notice must wait for its end then too. Only for real players, so that made-up
            // numbers cannot fill the table.
            $pattern = isset($list[1]) && is_numeric($list[1]) ? (int)$list[1] : 0;
            $now = time();
            // The two requests that open a play come together: the second finds it written and costs
            // nothing more, not a commit. A play opened again later (a retry) does write.
            if ($row && $row['playing'] && (int)$row['pattern_id'] === $pattern && $now - (int)$row['play_at'] <= $start_grace) {
                return;
            }
            // The player by their guid as the column holds it, text (PostgreSQL compares no text with a number: DESIGN
            // 2.4.5); LiveSwitch keeps it as a number.
            $written = odq_try_run($db, 'INSERT INTO LiveSwitch (guid, playing, pattern_id, play_at)
                        SELECT :g, 1, :p, :now WHERE EXISTS (SELECT 1 FROM Member WHERE guid = :guid)
                        ON CONFLICT (guid) DO UPDATE SET playing = 1, pattern_id = :p, play_at = :now',
                [':g' => $guid, ':p' => $pattern, ':now' => $now, ':guid' => (string)$guid]);
            if (!$written) {
                // Not written (the database busy past the wait): the next call reads the row again.
                unset($rows[$guid]);
            } elseif ($db->changes() > 0) {
                // The play open, as the second request of the pair then finds it.
                $rows[$guid] = ['playing' => 1, 'pattern_id' => $pattern, 'play_at' => $now];
                // The player present, in the cache store where the server has one (DESIGN 7.1, ending by itself in 15 s);
                // LiveSwitch stays what decides.
                OdqCache::main()->set("live:$guid", (string)$now, 15);
            }
            // Otherwise a number without an account: nothing written, the row as it was read.
            return;
        }
        // Asked last, only of a request that would end a play: whose game signed it (one look at the player's sign-ins).
        if ($row && $row['playing'] && ($kind === 'close' || time() - (int)$row['play_at'] > $start_grace)
            && odq_request_signed_by($guid) && odq_try_run($db, 'UPDATE LiveSwitch SET playing = 0 WHERE guid = :g', [':g' => $guid])) {
            // The play is over for the rest of this request too (a write that failed is tried by the next call).
            $rows[$guid]['playing'] = 0;
        }
    } catch (Throwable $e) {
    }
}

/*
 * The live view's state (live/state.php): marks the maintenance's change $id as told to player $guid, raising their
 * notice's number in the same write. True only for the one request whose write marked it (two polls that cross hand it
 * out once), false when it was marked already or the database did not take it. A player with no row of the live view yet
 * gets one (switch off, untouched).
 */
function odq_live_mark_maintenance(OdqDb $db, int $guid, int $id): bool
{
    try {
        // The row's update by its condition first, then the row made where there was none: the form every database takes
        // alike (MySQL and MariaDB have no upsert with a condition, and count an upsert that changed nothing as one row,
        // as they count the rows matched), with SQLite's answer whatever two polls do at once: of two that cross, one
        // marks it and the other finds it marked, or makes the row while the other's insert-if-absent makes nothing.
        $db->run('UPDATE LiveSwitch SET toast_id = toast_id + 1, maint_seen = :m WHERE guid = :g AND maint_seen < :m',
            [':g' => $guid, ':m' => $id]);
        if ($db->changes() === 1) {
            return true;
        }
        $db->run('INSERT OR IGNORE INTO LiveSwitch (guid, live, toast_id, maint_seen) VALUES (:g, 0, 1, :m)', [':g' => $guid, ':m' => $id]);
        return $db->changes() === 1;
    } catch (OdqDbError $e) {
        // Not marked: the next poll tries again.
        return false;
    }
}

/*
 * The live view's state (live/state.php): switches a new player's broadcast on by the owner's choice for new players
 * ($kind: the notice it leaves, "on" or "wait"; $token: the upload key), only while nobody has touched their switch (off,
 * and never set by the admin pages, which set changed_at). True only for the request whose write switched it on, false
 * when it was on or touched already, or the database did not take it. A player with no row of the live view yet gets one.
 */
function odq_live_switch_new(OdqDb $db, int $guid, string $token, string $kind): bool
{
    $values = [':g' => $guid, ':t' => $token, ':k' => $kind, ':now' => time()];
    try {
        // The row's update by its condition first, then the row made where there was none, as odq_live_mark_maintenance()
        // does: one form on every database, the one request that switched it told so.
        $db->run('UPDATE LiveSwitch SET live = 1, token = :t, toast = :k, toast_id = toast_id + 1, changed_at = :now
                  WHERE guid = :g AND live = 0 AND changed_at IS NULL', $values);
        if ($db->changes() === 1) {
            return true;
        }
        $db->run('INSERT OR IGNORE INTO LiveSwitch (guid, live, token, toast, toast_id, changed_at) VALUES (:g, 1, :t, :k, 1, :now)', $values);
        return $db->changes() === 1;
    } catch (OdqDbError $e) {
        // Not switched: the next poll tries again.
        return false;
    }
}
