<?php
/*
 * A cached request as the server's are (tests/cache/run.sh's Apache part, CACHE-022): the request's cache from CACHE_URL,
 * one GET and one SET of a key, and what the socket was (taken over from an earlier request of the process, or new).
 */

require '/r/server/game/src/data/cache.php';

$c = OdqCache::main();
// The tests' made-up database id: no database here.
$c->useDbId('feedc0de');
$key = 'reuse:' . mt_rand(0, 999);
$value = $c->get($key);
$c->set($key, 'x', 60);
header('Content-Type: application/json');
// One length for every answer (ab counts an answer of another length as failed): the value found as 0 or 1.
echo json_encode(['state' => $c->why() === '' ? 'ok' : $c->why(), 'had' => $value !== null ? 1 : 0]), "\n";
