<?php
/*
 * The server's own client for a Redis-protocol store (Valkey 7.2 and later, Redis 7 and later; DESIGN.md 7.3): RESP2 over
 * PHP's core streams, so that it needs no extension (the Windows zip has no phpredis; TLS needs only openssl, whose DLL the
 * zip ships) and sends the fewest round trips (2 for a cached request against phpredis's 5 and Predis's 3, measured).
 *
 *   - Persistent sockets: Apache's process keeps its socket between requests, one per store, user, database and TLS
 *     identity, so that AUTH and SELECT go once per socket, not once per request.
 *   - TLS by tls://, the store's certificate checked against the owner's authority (or the system's) and the store's
 *     name in verify mode, not checked in on mode, with a client certificate and its key where the store asks for one.
 *   - Both time limits always set: connecting (with TLS's handshake) and every read and write after it, so that a store
 *     that hangs costs a request no more than them.
 *   - A reused socket with bytes waiting unread (a request that died between a command and its reply) is dropped, never
 *     read as the answer to the next command; every failure closes the socket, so that none is kept out of step.
 *
 * It throws OdqRespError for a connection that fails or breaks; a reply of the store's error kind comes back as an
 * OdqRespError object in its place (a pipeline's other replies are still read), and command() throws it. The cache
 * (cache.php) is what the server's code calls; this file is only the protocol.
 */

/* A connection that could not be made or broke, or a reply of the store's error kind. */
final class OdqRespError extends RuntimeException
{
    // connect (no connection was made), io (it broke while in use), reply (the store answered with an error), protocol
    // (the store said something that is not RESP2).
    public string $kind;
    // What it means for the pages (the Cache group's words) and the metrics: refused, name, timeout, certificate,
    // client_cert (the certificate or key cannot be used: said before any connection), client_cert_refused, tls (any other
    // TLS failure), login (WRONGPASS, NOAUTH), permission (NOPERM: the ACL user may not), busy (LOADING, BUSY), full (OOM),
    // read_only (a replica), other.
    public string $reason;

    public function __construct(string $message, string $kind, string $reason = 'other')
    {
        parent::__construct($message);
        $this->kind = $kind;
        $this->reason = $reason;
    }

    /* The reason an error reply's first word gives (the store's own code names). */
    public static function ofReply(string $text): OdqRespError
    {
        // The code is the reply's first word, in capitals by the protocol's custom.
        $code = strtoupper((string)strtok($text, ' '));
        $reason = match ($code) {
            'WRONGPASS', 'NOAUTH', 'INVALIDPASSWORD' => 'login',
            'NOPERM' => 'permission',
            'LOADING', 'BUSY', 'MASTERDOWN', 'TRYAGAIN' => 'busy',
            'OOM' => 'full',
            'READONLY' => 'read_only',
            default => 'other',
        };
        return new OdqRespError($text, 'reply', $reason);
    }
}

final class OdqResp
{
    // The socket (persistent or not), null while not connected.
    private $fp = null;
    // The options: host, port, tls (off, on, verify), ca, cert, key, key_password, user, password, db, connect_timeout and
    // timeout (seconds), persistent (bool).
    private array $o;
    // True when this request took over a socket an earlier request of the process had authenticated.
    public bool $reused = false;
    // Sockets dropped because bytes were waiting on them unread (out of step), for the tests.
    public int $dropped = 0;
    // Round trips made (a pipeline is one), for the tests and the probes.
    public int $trips = 0;
    // True until a new socket's first exchange is done (its warnings are kept for a failure's reason).
    private bool $fresh = false;

    public function __construct(array $options)
    {
        // Defaults for what the caller leaves out: plain TCP, the default user and database, the cache's own time limits.
        $this->o = $options + ['host' => '127.0.0.1', 'port' => 6379, 'tls' => 'off', 'ca' => '', 'cert' => '', 'key' => '',
            'key_password' => '', 'user' => '', 'password' => '', 'db' => 0, 'connect_timeout' => 0.05, 'timeout' => 0.1,
            'persistent' => true];
    }

    /* True while a socket is open. */
    public function connected(): bool
    {
        return $this->fp !== null;
    }

    /*
     * Connects, or takes over the process's persistent socket for the same store, user, database and TLS identity; a new
     * socket is authenticated and its database selected in one round trip.
     */
    public function connect(): void
    {
        if ($this->fp !== null) {
            return;
        }
        $o = $this->o;
        $tls = $o['tls'] !== 'off';
        // An IPv6 address is written in brackets in a stream's address.
        $host = str_contains((string)$o['host'], ':') ? '[' . $o['host'] . ']' : (string)$o['host'];
        $address = ($tls ? 'tls' : 'tcp') . "://$host:" . (int)$o['port'];
        $flags = STREAM_CLIENT_CONNECT;
        if ($o['persistent']) {
            // Kept by the process after the request (PHP checks it is still open before it hands it back).
            $flags |= STREAM_CLIENT_PERSISTENT;
            // PHP finds a persistent socket by its whole address text and ignores what follows the port when it
            // connects: the identity after it keeps a socket of one user, database, password or certificate from ever
            // answering for another.
            $address .= '/' . md5(json_encode([$o['user'], $o['password'], (int)$o['db'], $o['tls'], $o['ca'], $o['cert'],
                    $o['key'], $o['key_password']]));
        }
        $ssl = [];
        if ($tls) {
            // verify: the chain against the owner's authority (or the system's) and the store's name; on: encrypted, the
            // certificate not checked (a store whose certificate nobody can check, as the owner chose).
            $verify = $o['tls'] === 'verify';
            $ssl = ['verify_peer' => $verify, 'verify_peer_name' => $verify, 'allow_self_signed' => false,
                // The name the certificate must hold: the address as the owner wrote it (an IP address is checked against
                // the certificate's IP names).
                'peer_name' => (string)$o['host'],
                // Never TLS 1.0 or 1.1: every store the server works with speaks 1.2 and 1.3.
                'crypto_method' => STREAM_CRYPTO_METHOD_TLSv1_2_CLIENT | STREAM_CRYPTO_METHOD_TLSv1_3_CLIENT,
                // No compression (CRIME) and no renegotiation surprises: PHP's defaults, said outright.
                'disable_compression' => true, 'SNI_enabled' => true];
            if ($o['ca'] !== '') {
                // The owner's authority (one certificate or a bundle), instead of the system's.
                $ssl['cafile'] = (string)$o['ca'];
            }
            if ($o['cert'] !== '') {
                // A client certificate for a store that asks for one (tls-auth-clients), with its key and the key's password.
                $ssl['local_cert'] = (string)$o['cert'];
                $ssl['local_pk'] = (string)$o['key'];
                if ($o['key_password'] !== '') {
                    $ssl['passphrase'] = (string)$o['key_password'];
                }
            }
        }
        // Nagle off: a command is a small write and then a read, which Nagle would hold back by a round trip.
        $ctx = stream_context_create(['ssl' => $ssl, 'socket' => ['tcp_nodelay' => true]]);
        // The warnings a failed connect leaves are the only place its reason is (the error number is 0 for TLS's, and
        // PHP's last warning only says that it could not connect): every one of them is kept, none goes to the log.
        $said = [];
        set_error_handler(function (int $level, string $message) use (&$said): bool {
            $said[] = $message;
            return true;
        });
        try {
            $fp = stream_socket_client($address, $errno, $errstr, (float)$o['connect_timeout'], $flags, $ctx);
        } finally {
            restore_error_handler();
        }
        if ($fp === false) {
            $words = trim("$errstr " . implode(' ', $said));
            throw new OdqRespError("cannot connect to {$o['host']}:{$o['port']}: " . preg_replace('/\s+/', ' ', $words), 'connect',
                self::connectReason((int)$errno, $words, $tls));
        }
        // Every read and write after the handshake waits at most this long: a store that hangs costs no more.
        $t = max(0.001, (float)$o['timeout']);
        stream_set_timeout($fp, (int)floor($t), (int)round(fmod($t, 1.0) * 1e6));
        $this->fp = $fp;
        // A socket that has read before was authenticated by an earlier request: the stream's position counts the bytes it
        // read over its whole life, which PHP keeps with the persistent socket.
        if ($o['persistent'] && ftell($fp) > 0) {
            // Bytes waiting now are a reply nobody took (a request that died between a command and its reply): read as
            // the answer to our next command they would hand us another key's value. Such a socket goes, and a new one is
            // made at once (a new socket has read nothing, so this happens once at most).
            if ($this->waiting()) {
                $this->close();
                $this->dropped++;
                $this->connect();
                return;
            }
            // Authenticated and its database selected already: nothing to send.
            $this->reused = true;
            return;
        }
        $this->reused = false;
        // A new socket's first exchange is where a store that wants a client certificate says so (TLS 1.3 sends its alert
        // after the handshake): its warnings are kept for the reason.
        $this->fresh = true;
        // A new socket: AUTH (as the ACL user when there is one) and SELECT together, one round trip.
        $setup = [];
        if ($o['password'] !== '' || $o['user'] !== '') {
            // A user with no password is a user the store keeps without one (nopass): AUTH still names it.
            $setup[] = $o['user'] !== '' ? ['AUTH', (string)$o['user'], (string)$o['password']] : ['AUTH', (string)$o['password']];
        }
        if ((int)$o['db'] !== 0) {
            $setup[] = ['SELECT', (string)(int)$o['db']];
        }
        if ($setup) {
            foreach ($this->pipeline($setup) as $reply) {
                // A refused AUTH or SELECT leaves a socket nobody may use: closed, so that the process does not keep it,
                // and said as a connection that could not be made (with the store's reason: login, permission, ...).
                if ($reply instanceof OdqRespError) {
                    $this->close();
                    throw new OdqRespError($reply->getMessage(), 'connect', $reply->reason);
                }
            }
        }
    }

    /* True when bytes are waiting to be read on the socket (decrypted or not), without waiting for any. */
    private function waiting(): bool
    {
        $meta = stream_get_meta_data($this->fp);
        // PHP's own read buffer first (bytes it read ahead), then the socket and TLS's buffer through select.
        if (($meta['unread_bytes'] ?? 0) > 0) {
            return true;
        }
        $read = [$this->fp];
        $write = $except = null;
        return @stream_select($read, $write, $except, 0) > 0;
    }

    /*
     * The reason a connect's failure gives, from its error number and every warning PHP gave (their words are OpenSSL's
     * and PHP's own: "certificate verify failed", "Peer certificate subjectAltName did not match expected name",
     * "Unable to set private key file", "failed loading cafile stream", "tlsv13 alert certificate required", "tlsv1 alert
     * unknown ca", "SSL: Handshake timed out", "getaddrinfo ... failed", "Connection refused", "Connection timed out").
     */
    public static function connectReason(int $errno, string $words, bool $tls): string
    {
        $w = strtolower($words);
        return match (true) {
            // The owner's authority's file could not be read: nothing was sent.
            str_contains($w, 'failed loading cafile') || str_contains($w, 'failed loading capath') => 'ca',
            // A certificate or key PHP could not load (not PEM, a key that is not the certificate's, a wrong password).
            str_contains($w, 'unable to set local cert') || str_contains($w, 'unable to set private key')
                || str_contains($w, 'local_cert') || str_contains($w, 'local_pk') => 'client_cert',
            // The store's certificate failed the check: its chain, its name, its dates.
            str_contains($w, 'certificate verify failed') || str_contains($w, 'peer certificate')
                || str_contains($w, 'did not match expected') => 'certificate',
            // The store refused ours or asked for one it did not get (its TLS alerts).
            str_contains($w, 'alert certificate required') || str_contains($w, 'alert unknown ca')
                || str_contains($w, 'alert bad certificate') || str_contains($w, 'alert certificate unknown')
                || str_contains($w, 'alert certificate expired') || str_contains($w, 'alert decrypt error') => 'client_cert_refused',
            // TLS that never became TLS (a plain port, something else there): before the plain time limit's words.
            $tls && (str_contains($w, 'handshake') || str_contains($w, 'wrong version number') || str_contains($w, 'ssl')
                || str_contains($w, 'crypto')) => 'tls',
            // No such name, then nothing answering, then nothing in time.
            str_contains($w, 'getaddrinfo') || str_contains($w, 'name or service not known') || str_contains($w, 'no such host')
                || str_contains($w, 'name resolution') => 'name',
            $errno === 111 || $errno === 10061 || str_contains($w, 'connection refused') => 'refused',
            $errno === 110 || $errno === 10060 || str_contains($w, 'timed out') => 'timeout',
            default => 'other',
        };
    }

    /* Closes the socket; for a persistent one, also takes it out of the process, so that the next connect makes a new one. */
    public function close(): void
    {
        if ($this->fp !== null) {
            @fclose($this->fp);
        }
        $this->fp = null;
    }

    /* One command and its reply; the store's error reply is thrown. */
    public function command(string ...$args)
    {
        $reply = $this->pipeline([$args])[0];
        if ($reply instanceof OdqRespError) {
            throw $reply;
        }
        return $reply;
    }

    /*
     * Several commands written at once and their replies read in order: one round trip for all. An error reply stands in
     * its command's place as an OdqRespError object; a broken connection throws (and closes the socket).
     */
    public function pipeline(array $commands): array
    {
        $this->connect();
        // RESP2 arrays of bulk strings: *<count>, then $<length> and the bytes of each argument.
        $buf = '';
        foreach ($commands as $args) {
            $buf .= '*' . count($args) . "\r\n";
            foreach ($args as $a) {
                $a = (string)$a;
                $buf .= '$' . strlen($a) . "\r\n" . $a . "\r\n";
            }
        }
        // A new socket's first exchange keeps its warnings (a TLS alert's words), every later one costs nothing more.
        $fresh = $this->fresh;
        $this->fresh = false;
        $said = [];
        if ($fresh) {
            set_error_handler(function (int $level, string $message) use (&$said): bool {
                $said[] = $message;
                return true;
            });
        }
        try {
            $this->write($buf);
            $this->trips++;
            // Every reply is read, even after an error reply, so that the socket stays in step.
            $out = [];
            foreach ($commands as $_) {
                $out[] = $this->read();
            }
            return $out;
        } catch (OdqRespError $e) {
            // The store ended the new connection with a TLS alert: it is that connection's failure, with its reason.
            $reason = $said ? self::connectReason(0, implode(' ', $said), $this->o['tls'] !== 'off') : 'other';
            if ($fresh && in_array($reason, ['client_cert_refused', 'tls', 'certificate'], true)) {
                throw new OdqRespError('the store ended the connection: ' . preg_replace('/\s+/', ' ', implode(' ', $said)),
                    'connect', $reason);
            }
            throw $e;
        } finally {
            if ($fresh) {
                restore_error_handler();
            }
        }
    }

    /* Writes all of $buf (a large value may go in parts). */
    private function write(string $buf): void
    {
        $len = strlen($buf);
        for ($done = 0; $done < $len; $done += $n) {
            $n = @fwrite($this->fp, $done === 0 ? $buf : substr($buf, $done));
            // 0 or false: timed out or closed. The socket goes, so that a half-sent command is never continued.
            if (!$n) {
                $this->close();
                throw new OdqRespError('the store took no more of the command (closed or timed out)', 'io',
                    'timeout');
            }
        }
    }

    /* Reads one reply of any RESP2 type. */
    private function read()
    {
        // The type's byte and its line, up to CRLF.
        $line = @fgets($this->fp);
        if ($line === false || substr($line, -2) !== "\r\n") {
            // Timed out or closed in the middle: what comes later on this socket would be out of step, so it goes.
            $timedOut = $this->fp !== null && (stream_get_meta_data($this->fp)['timed_out'] ?? false);
            $this->close();
            throw new OdqRespError($timedOut ? 'no answer from the store in time' : 'the store closed the connection', 'io',
                $timedOut ? 'timeout' : 'refused');
        }
        $body = substr($line, 1, -2);
        switch ($line[0]) {
            case '+':
                // A status, such as OK or PONG.
                return $body;
            case '-':
                // An error reply: returned, so that a pipeline's other replies are still read.
                return OdqRespError::ofReply($body);
            case ':':
                // An integer (INCR, DEL, EXPIRE, EVAL's number).
                return (int)$body;
            case '$':
                // A bulk string of a known length, or -1 for none (a key that is not there).
                $n = (int)$body;
                if ($n < 0) {
                    return null;
                }
                // The bytes and their CRLF; stream_get_contents reads until it has them all or the time limit.
                $data = @stream_get_contents($this->fp, $n + 2);
                if ($data === false || strlen($data) !== $n + 2) {
                    $this->close();
                    throw new OdqRespError('the store sent part of a value', 'io', 'timeout');
                }
                return substr($data, 0, $n);
            case '*':
                // An array of replies (MGET, SCAN), or -1 for none.
                $n = (int)$body;
                if ($n < 0) {
                    return null;
                }
                $out = [];
                for ($i = 0; $i < $n; $i++) {
                    $out[] = $this->read();
                }
                return $out;
        }
        // Not RESP2 (a store that speaks RESP3 only, or something else on the port): the socket is of no use.
        $this->close();
        throw new OdqRespError('the store answered in a form this server does not read: ' . substr(bin2hex($line), 0, 16),
            'protocol', 'other');
    }
}
