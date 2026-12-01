<?php
/*
 * The database's settings (DESIGN.md 4.1): DATABASE_URL, unset for the SQLite file as now, with the password from
 * DATABASE_PASSWORD_FILE (a Docker or Kubernetes secret: its first line), else DATABASE_PASSWORD, else the URL's own.
 * Parsed here by our own parser, as PHP's parse_url() gives false for sqlite:///path and breaks on a password with # or
 * /; the Python layer (tools/opendmtq_tools/data/settings.py) has the same parser, and both run the table of examples in
 * server/schema/settings.json.
 *
 *   sqlite:///srv/opendmtq/dmtq.db3, sqlite:data/state/dmtq.db3 (relative to the install's folder, OPENDMTQ_ROOT)
 *   mysql://user[:password]@host[:3306]/name     MySQL 8.4 or later (MariaDB when the server says it is)
 *   mariadb://user@host[:3306]/name              MariaDB 10.11 or later
 *   postgres://user@host[:5432]/name             PostgreSQL 14 or later (postgresql:// too)
 *   ?tls=prefer|off|on|verify&ca=/path/ca.pem&cert=/path/client.pem&key=/path/client.key&connect_timeout=5
 *    &lock_timeout=5&statement_timeout=30&schema=public&persistent=no
 *
 * cert= and key= are a client certificate (PEM: the certificate first, then any chain) and its private key (PEM, plain
 * or encrypted), for a server that asks for one (MySQL's and MariaDB's REQUIRE X509, PostgreSQL's cert authentication):
 * both or neither, never with tls=off, and under the default prefer they make TLS required (prefer is on then). The key's
 * password: DATABASE_KEY_PASSWORD_FILE's first line, else DATABASE_KEY_PASSWORD; never in the URL.
 */

/* A DATABASE_URL (or its password's file) that names nothing the layer can open: $why says which part. */
final class OdqDbSettingsError extends RuntimeException
{
    // url_scheme, url_host, url_port, url_name, url_option, url_value, url_cert, password_file, key_password_file: the
    // same in both languages.
    public string $why;

    public function __construct(string $why, string $message)
    {
        parent::__construct($message);
        $this->why = $why;
    }
}

final class OdqDbSettings
{
    // sqlite, mysql (MySQL or MariaDB, told apart by the server), mariadb, pgsql.
    public string $driver = 'sqlite';
    // SQLite: the file. Others: the server's address and port, the database's name, the account.
    public string $path = '';
    public string $host = '';
    public int $port = 0;
    public string $name = '';
    public string $user = '';
    // Never shown, never in a log line: shown() leaves it out.
    public string $password = '';
    // Where the password came from: file, env, url, or '' (none).
    public string $passwordFrom = '';
    // prefer (encrypted when the server offers it, its certificate not checked), off, on (encrypted or nothing), verify
    // (encrypted, the certificate checked against ca or the system's authorities, and the server's name).
    public string $tls = 'prefer';
    public string $ca = '';
    // A client certificate and its key (paths, both or neither), and the key's password (never shown, never in a log
    // line) with where it came from: file, env, or '' (none).
    public string $cert = '';
    public string $key = '';
    public string $keyPassword = '';
    public string $keyPasswordFrom = '';
    // Seconds: to connect, to wait for another writer's lock, for one statement of a request (0: none, as a tool has).
    public int $connectTimeout = 5;
    public int $lockTimeout = 5;
    public int $statementTimeout = 30;
    // PostgreSQL's schema (search_path), '' for the server's default.
    public string $schema = '';
    // One connection kept per process (DATABASE_PERSISTENT=yes, or ?persistent=yes), else one per request.
    public bool $persistent = false;

    // The URL's schemes and the driver each names; the default port of each.
    private const SCHEMES = ['mysql' => 'mysql', 'mariadb' => 'mariadb', 'postgres' => 'pgsql', 'postgresql' => 'pgsql'];
    private const PORTS = ['mysql' => 3306, 'mariadb' => 3306, 'pgsql' => 5432];
    // The options after "?", each with the values it takes (null: a number of seconds, '': any text).
    private const OPTIONS = ['tls' => ['prefer', 'off', 'on', 'verify'], 'ca' => '', 'cert' => '', 'key' => '',
        'connect_timeout' => null, 'lock_timeout' => null, 'statement_timeout' => null, 'schema' => '',
        'persistent' => ['yes', 'no']];

    /* The settings of this process: its environment (Apache's variables too, as odq_env() reads them). */
    public static function current(): OdqDbSettings
    {
        $env = [];
        foreach (['DATABASE_URL', 'DATABASE_PASSWORD', 'DATABASE_PASSWORD_FILE', 'DATABASE_KEY_PASSWORD',
                  'DATABASE_KEY_PASSWORD_FILE', 'DATABASE_PERSISTENT', 'OPENDMTQ_DB', 'OPENDMTQ_STATE', 'OPENDMTQ_ROOT'] as $name) {
            // The real environment first, then Apache's own (only visible without the flag).
            $value = getenv($name, true);
            if ($value === false) {
                $value = getenv($name);
            }
            if ($value !== false) {
                $env[$name] = $value;
            }
        }
        return self::parse($env);
    }

    /*
     * The settings that $env (name => value, as the environment has them) gives. Unset or empty DATABASE_URL: the SQLite
     * file OPENDMTQ_DB names, else dmtq.db3 in OPENDMTQ_STATE, else /data/dmtq.db3 (config.php's odq_db_path()).
     */
    public static function parse(array $env): OdqDbSettings
    {
        $s = new OdqDbSettings();
        $url = trim((string)($env['DATABASE_URL'] ?? ''));
        if ($url === '') {
            $s->path = (string)($env['OPENDMTQ_DB'] ?? '') !== '' ? $env['OPENDMTQ_DB']
                : rtrim((string)($env['OPENDMTQ_STATE'] ?? '') !== '' ? $env['OPENDMTQ_STATE'] : '/data', '/') . '/dmtq.db3';
            return $s;
        }
        $colon = strpos($url, ':');
        $scheme = $colon === false ? '' : strtolower(substr($url, 0, $colon));
        if ($scheme === 'sqlite') {
            $s->path = self::sqlitePath(substr($url, $colon + 1), (string)($env['OPENDMTQ_ROOT'] ?? ''));
            return $s;
        }
        if (!isset(self::SCHEMES[$scheme]) || substr($url, $colon, 3) !== '://') {
            throw new OdqDbSettingsError('url_scheme', 'DATABASE_URL names no database this server works with: it starts '
                . 'with sqlite:, mysql://, mariadb://, postgres:// or postgresql://');
        }
        $s->driver = self::SCHEMES[$scheme];
        $rest = substr($url, $colon + 3);
        // The options: from the first "?" that an option's name and "=" follow (a password may hold a "?", an option's
        // value an "@": /certs/a@b/ca.pem), else none.
        $query = '';
        if (preg_match('/\?(?=(?:' . implode('|', array_map('preg_quote', array_keys(self::OPTIONS))) . ')=)/', $rest, $m, PREG_OFFSET_CAPTURE)) {
            $query = substr($rest, $m[0][1] + 1);
            $rest = substr($rest, 0, $m[0][1]);
        }
        // The account: everything before the last "@" of what is left (a password may hold "@", "/", "?" or "#"
        // unencoded).
        $at = strrpos($rest, '@');
        if ($at !== false) {
            $account = substr($rest, 0, $at);
            $rest = substr($rest, $at + 1);
            $c = strpos($account, ':');
            $s->user = rawurldecode($c === false ? $account : substr($account, 0, $c));
            if ($c !== false) {
                $s->password = rawurldecode(substr($account, $c + 1));
                $s->passwordFrom = 'url';
            }
        }
        // A "?" that no option follows ends the address too (an empty or unknown option is said below).
        $q = strpos($rest, '?');
        if ($q !== false) {
            $query = substr($rest, $q + 1) . ($query !== '' ? "&$query" : '');
            $rest = substr($rest, 0, $q);
        }
        // The database's name after the first "/".
        $slash = strpos($rest, '/');
        $hostPort = $slash === false ? $rest : substr($rest, 0, $slash);
        $s->name = $slash === false ? '' : rawurldecode(substr($rest, $slash + 1));
        // [IPv6]:port, host:port, or a host alone.
        if (str_starts_with($hostPort, '[')) {
            $end = strpos($hostPort, ']');
            if ($end === false) {
                throw new OdqDbSettingsError('url_host', 'DATABASE_URL has an address that opens "[" and does not close it');
            }
            $s->host = substr($hostPort, 1, $end - 1);
            $portText = substr($hostPort, $end + 1);
            $portText = str_starts_with($portText, ':') ? substr($portText, 1) : ($portText === '' ? '' : '!');
        } else {
            $c = strrpos($hostPort, ':');
            $s->host = rawurldecode($c === false ? $hostPort : substr($hostPort, 0, $c));
            $portText = $c === false ? '' : substr($hostPort, $c + 1);
        }
        if ($s->host === '') {
            throw new OdqDbSettingsError('url_host', 'DATABASE_URL names no address of the database server');
        }
        if ($portText === '') {
            $s->port = self::PORTS[$s->driver];
        } elseif (preg_match('/^[0-9]{1,5}$/', $portText) && (int)$portText >= 1 && (int)$portText <= 65535) {
            $s->port = (int)$portText;
        } else {
            throw new OdqDbSettingsError('url_port', "DATABASE_URL has a port that is no number from 1 to 65535: $portText");
        }
        if ($s->name === '' || str_contains($s->name, '/')) {
            throw new OdqDbSettingsError('url_name', 'DATABASE_URL names no database after the address (…/opendmtq)');
        }
        foreach ($query === '' ? [] : explode('&', $query) as $pair) {
            $eq = strpos($pair, '=');
            $key = rawurldecode($eq === false ? $pair : substr($pair, 0, $eq));
            $value = rawurldecode($eq === false ? '' : substr($pair, $eq + 1));
            if (!array_key_exists($key, self::OPTIONS)) {
                throw new OdqDbSettingsError('url_option', "DATABASE_URL has an option this server does not know: $key");
            }
            $allowed = self::OPTIONS[$key];
            $ok = $allowed === null ? preg_match('/^[0-9]{1,6}$/', $value) === 1 : ($allowed === '' ? $value !== '' : in_array($value, $allowed, true));
            if (!$ok) {
                throw new OdqDbSettingsError('url_value', "DATABASE_URL's option $key has a value it does not take: $value");
            }
            match ($key) {
                'tls' => $s->tls = $value,
                'ca' => $s->ca = $value,
                'cert' => $s->cert = $value,
                'key' => $s->key = $value,
                'connect_timeout' => $s->connectTimeout = (int)$value,
                'lock_timeout' => $s->lockTimeout = (int)$value,
                'statement_timeout' => $s->statementTimeout = (int)$value,
                'schema' => $s->schema = $value,
                'persistent' => $s->persistent = $value === 'yes',
            };
        }
        // A client certificate takes its key, and TLS: refused here, before anything tries the server.
        if (($s->cert === '') !== ($s->key === '')) {
            throw new OdqDbSettingsError('url_cert', "DATABASE_URL gives a client certificate's " . ($s->cert === '' ? 'key= without its cert=' : 'cert= without its key='));
        }
        if ($s->cert !== '' && $s->tls === 'off') {
            throw new OdqDbSettingsError('url_cert', 'DATABASE_URL gives a client certificate with tls=off: a client certificate needs TLS');
        }
        // A server that asks for a client certificate takes no plain connection: prefer is on then (encrypted, the
        // server's certificate not checked; verify checks it).
        if ($s->cert !== '' && $s->tls === 'prefer') {
            $s->tls = 'on';
        }
        // DATABASE_PERSISTENT beats the URL's option (the Helm chart and .env set it on its own).
        $persistent = strtolower(trim((string)($env['DATABASE_PERSISTENT'] ?? '')));
        if ($persistent !== '') {
            $s->persistent = in_array($persistent, ['yes', 'true', '1', 'on'], true);
        }
        // The password: its file's first line, else its variable, else the URL's.
        $file = self::installFile((string)($env['DATABASE_PASSWORD_FILE'] ?? ''), $env);
        if ($file !== '') {
            $text = @file_get_contents($file);
            if ($text === false) {
                throw new OdqDbSettingsError('password_file', "cannot read DATABASE_PASSWORD_FILE: $file");
            }
            $s->password = preg_split('/\r?\n/', $text, 2)[0];
            $s->passwordFrom = 'file';
        } elseif ((string)($env['DATABASE_PASSWORD'] ?? '') !== '') {
            $s->password = $env['DATABASE_PASSWORD'];
            $s->passwordFrom = 'env';
        }
        // The key's password the same way: its file's first line, else its variable (never the URL).
        $keyFile = self::installFile((string)($env['DATABASE_KEY_PASSWORD_FILE'] ?? ''), $env);
        if ($keyFile !== '') {
            $text = @file_get_contents($keyFile);
            if ($text === false) {
                throw new OdqDbSettingsError('key_password_file', "cannot read DATABASE_KEY_PASSWORD_FILE: $keyFile");
            }
            $s->keyPassword = preg_split('/\r?\n/', $text, 2)[0];
            $s->keyPasswordFrom = 'file';
        } elseif ((string)($env['DATABASE_KEY_PASSWORD'] ?? '') !== '') {
            $s->keyPassword = $env['DATABASE_KEY_PASSWORD'];
            $s->keyPasswordFrom = 'env';
        }
        return $s;
    }

    /*
     * A file a password's setting names (DATABASE_PASSWORD_FILE and the like), as it is read: a relative one from the
     * install's folder (OPENDMTQ_ROOT, else the working folder), as .env names the server's own secrets
     * (data/secrets/database-password), so that the folder taken elsewhere with data/ and .env still reads them; an
     * absolute one (a Docker or Kubernetes secret) as it is.
     */
    public static function installFile(string $path, array $env): string
    {
        if ($path === '' || $path[0] === '/' || preg_match('#^[A-Za-z]:[/\\\\]#', $path) || str_starts_with($path, '\\\\')) {
            return $path;
        }
        $root = (string)($env['OPENDMTQ_ROOT'] ?? '');
        if ($root === '') {
            $root = (string)(getenv('OPENDMTQ_ROOT') ?: '');
        }
        return $root !== '' ? rtrim($root, '/\\') . '/' . $path : $path;
    }

    /*
     * The file of a sqlite: URL: sqlite:///abs/path is /abs/path (and /C:/x on Windows is C:/x), sqlite:/abs/path the same,
     * sqlite:rel/path relative to the install's folder (OPENDMTQ_ROOT, else the working folder).
     */
    private static function sqlitePath(string $rest, string $root): string
    {
        // sqlite://rest: the two slashes of an authority that is not there.
        $path = str_starts_with($rest, '//') ? substr($rest, 2) : $rest;
        $path = rawurldecode($path);
        // /C:/OpenDMTQ/... (a URL's form of a Windows path): C:/OpenDMTQ/...
        if (preg_match('#^/[A-Za-z]:[/\\\\]#', $path)) {
            $path = substr($path, 1);
        }
        if ($path === '') {
            throw new OdqDbSettingsError('url_name', 'DATABASE_URL names no SQLite file after sqlite:');
        }
        // Absolute already (/x, C:/x, C:\x, \\server\share).
        if ($path[0] === '/' || preg_match('#^[A-Za-z]:[/\\\\]#', $path) || str_starts_with($path, '\\\\')) {
            return $path;
        }
        $base = $root !== '' ? $root : (getcwd() ?: '.');
        return rtrim($base, '/\\') . '/' . $path;
    }

    /* The database as the pages and the logs show it: mysql://opendmtq@192.168.1.20:3306/opendmtq, never the password. */
    public function shown(): string
    {
        if ($this->driver === 'sqlite') {
            return 'sqlite:' . $this->path;
        }
        $scheme = ['mysql' => 'mysql', 'mariadb' => 'mariadb', 'pgsql' => 'postgres'][$this->driver];
        $host = str_contains($this->host, ':') ? "[{$this->host}]" : $this->host;
        return "$scheme://" . ($this->user !== '' ? rawurlencode($this->user) . '@' : '') . "$host:{$this->port}/" . rawurlencode($this->name);
    }

    /* The same settings for a tool (a move, a backup, the migrations): no time limit on one statement. */
    public function forTool(): OdqDbSettings
    {
        $copy = clone $this;
        $copy->statementTimeout = 0;
        return $copy;
    }

    /* Every setting as the examples' table (server/schema/settings.json) writes them, the made-up passwords included. */
    public function described(): array
    {
        return ['driver' => $this->driver, 'path' => $this->path, 'host' => $this->host, 'port' => $this->port,
                'name' => $this->name, 'user' => $this->user, 'password' => $this->password, 'password_from' => $this->passwordFrom,
                'tls' => $this->tls, 'ca' => $this->ca, 'cert' => $this->cert, 'key' => $this->key,
                'key_password' => $this->keyPassword, 'key_password_from' => $this->keyPasswordFrom,
                'connect_timeout' => $this->connectTimeout,
                'lock_timeout' => $this->lockTimeout, 'statement_timeout' => $this->statementTimeout, 'schema' => $this->schema,
                'persistent' => $this->persistent, 'shown' => $this->shown()];
    }
}
