<?php
/*
 * CACHE-021, CACHE-040, CACHE-041: the RESP client on every store: every reply's kind read right, a pipeline that holds an
 * error reply staying in step, values of any bytes and of 200 KB, persistent sockets taken over by the next handle of
 * the process without a second AUTH, and a socket left out of step (a reply nobody read) dropped instead of read as the
 * next answer.
 *
 * Usage: php tests/cache/php/resp.php
 */

require __DIR__ . '/lib.php';

foreach (test_main_stores() as $store) {
    $GLOBALS['odq_where'] = "{$store['name']} {$store['version']}";
    $o = ['host' => $store['ip'], 'port' => $store['port'], 'user' => 'odq', 'password' => 'odq-cache-test', 'db' => 2,
        'connect_timeout' => 0.5, 'timeout' => 2, 'persistent' => true];
    $admin = admin($store);
    $admin->command('FLUSHDB');

    // CACHE-040: each kind of reply.
    $r = new OdqResp($o);
    check_same('CACHE-040 a status', 'PONG', $r->command('PING'));
    check_same('CACHE-040 an integer', 1, $r->command('INCR', 'odqt:resp:n'));
    check_same('CACHE-040 a missing value is null', null, $r->command('GET', 'odqt:resp:none'));
    $bytes = "a\r\nb\0c" . random_bytes(32);
    $r->command('SET', 'odqt:resp:bin', $bytes, 'EX', '60');
    check_same('CACHE-040 a value of any bytes (CR LF, NUL) comes back whole', $bytes, $r->command('GET', 'odqt:resp:bin'));
    $big = random_bytes(200 * 1024);
    $r->command('SET', 'odqt:resp:big', $big, 'EX', '60');
    check('CACHE-040 a 200 KB value comes back byte for byte', $r->command('GET', 'odqt:resp:big') === $big);
    check_same('CACHE-040 an array with a missing member', [$bytes, null], $r->command('MGET', 'odqt:resp:bin', 'odqt:resp:none'));
    $scan = $r->command('SCAN', '0', 'MATCH', 'odqt:resp:*', 'COUNT', '100');
    check('CACHE-040 a nested array (SCAN: a cursor and its keys)', is_array($scan) && is_string($scan[0]) && is_array($scan[1]));
    // An error reply in the middle of a pipeline: in its place, and the replies after it still the right ones.
    $out = $r->pipeline([['SET', 'odqt:resp:a', '1'], ['INCR', 'odqt:resp:bin'], ['GET', 'odqt:resp:a']]);
    check('CACHE-040 an error reply stands in its place in a pipeline', $out[0] === 'OK' && $out[1] instanceof OdqRespError
        && $out[2] === '1', json_encode([$out[0], get_class((object)$out[1]), $out[2]]));
    check_same('CACHE-040 and the socket stays in step', 'PONG', $r->command('PING'));
    // An ACL refusal: thrown by command() with its reason, the socket still usable.
    try {
        $r->command('SET', 'elsewhere:key', 'x');
        check('CACHE-040 a key outside the prefix is refused', false);
    } catch (OdqRespError $e) {
        check_same('CACHE-040 a key outside the ACL user\'s prefix is refused as permission', ['reply', 'permission'],
            [$e->kind, $e->reason]);
    }
    check_same('CACHE-040 the socket answers after a refusal', 'PONG', $r->command('PING'));

    // CACHE-021: the next handle of the process takes the socket over: no AUTH and SELECT again, one round trip a command.
    $admin->command('CONFIG', 'RESETSTAT');
    $b = new OdqResp($o);
    $b->command('GET', 'odqt:resp:a');
    check('CACHE-021 the next handle takes over the persistent socket', $b->reused);
    $stats = (string)$admin->command('INFO', 'commandstats');
    check('CACHE-021 and sends no AUTH for it', !preg_match('/cmdstat_auth:calls=/', $stats), $stats);
    check_same('CACHE-021 one command, one round trip', 1, $b->trips);
    // A handle for another database or user is another socket.
    $c = new OdqResp(['db' => 3] + $o);
    $c->command('PING');
    check('CACHE-021 another database is another socket (authenticated anew)', !$c->reused);

    // CACHE-041: a request that died between a command and its reply left the reply on the socket: the next handle drops
    // that socket and reads its own answer on a new one.
    $r->command('SET', 'odqt:resp:mine', 'right', 'EX', '60');
    $r->command('SET', 'odqt:resp:other', 'wrong', 'EX', '60');
    $address = "tcp://{$store['ip']}:{$store['port']}/" . md5(json_encode(['odq', 'odq-cache-test', 2, 'off', '', '', '', '']));
    $raw = stream_socket_client($address, $errno, $errstr, 1, STREAM_CLIENT_CONNECT | STREAM_CLIENT_PERSISTENT);
    fwrite($raw, "*2\r\n\$3\r\nGET\r\n\$15\r\nodqt:resp:other\r\n");
    usleep(50000);
    $d = new OdqResp($o);
    $got = $d->command('GET', 'odqt:resp:mine');
    check_same('CACHE-041 a socket with a reply waiting is dropped, and the right value read on a new one', ['right', 1, false],
        [$got, $d->dropped, $d->reused]);
    $admin->command('FLUSHDB');
    $admin->close();
}
finish();
