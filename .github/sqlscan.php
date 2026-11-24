<?php
/*
 * The PHP half of the SQL scanner (.github/sqlscan.py runs it), in two modes:
 *
 *   php .github/sqlscan.php strings <root> <file>...   every string expression of the PHP files that reads as SQL, one JSON
 *                                                       object per line: its file, line, the function it is in, the call
 *                                                       it is handed to or the name it is given, the comment above it, and
 *                                                       its text. A run of literals joined by "." reads whole, the other
 *                                                       operands between them shown as {expression}.
 *   php .github/sqlscan.php render                     a JSON list of statements on standard input, each rendered by the
 *                                                       data layer's rewriter (server/game/src/data/sql.php) for MySQL,
 *                                                       MariaDB and PostgreSQL: a JSON list of {"mysql", "mariadb",
 *                                                       "pgsql"} on standard output, a refusal as {"refused": why}.
 *
 * PHP's own tokenizer reads the files, so a string is a string as PHP sees it.
 */

// What a statement starts with: SQL's verbs, as the code writes them (any case).
const SQL_START = '/^\s*(SELECT|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|PRAGMA|BEGIN|COMMIT|ROLLBACK|REPLACE|WITH|VACUUM|ATTACH|DETACH|ANALYZE|REINDEX|SAVEPOINT|RELEASE)\b/i';
// A piece in the middle of a statement that still makes it SQL (a WHERE clause kept in a variable, a filter).
const SQL_PIECE = '/\b(SELECT\s.+\sFROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|\bWHERE\b|ORDER\s+BY|GROUP\s+BY|\bJOIN\b|\bLIMIT\b\s*\d)/is';

$mode = $argv[1] ?? '';
if ($mode === 'render') {
    render_mode();
} elseif ($mode === 'strings') {
    strings_mode(rtrim($argv[2] ?? '.', '/'), array_slice($argv, 3));
} else {
    fwrite(STDERR, "usage: php .github/sqlscan.php strings <root> <file>... | render < statements.json\n");
    exit(2);
}

/* The renderings of the statements on standard input, by the data layer's own rewriter. */
function render_mode(): void
{
    require __DIR__ . '/../server/game/src/data/sql.php';
    $in = json_decode(stream_get_contents(STDIN), true);
    if (!is_array($in)) {
        fwrite(STDERR, "sqlscan.php render: standard input is no JSON list\n");
        exit(2);
    }
    $out = [];
    foreach ($in as $sql) {
        $row = [];
        foreach (['mysql', 'mariadb', 'pgsql'] as $dialect) {
            try {
                $row[$dialect] = OdqSql::render((string)$sql, $dialect);
            } catch (OdqSqlRefused $e) {
                // The rule it is refused by, as the corpus records it.
                $row[$dialect] = ['refused' => $e->why];
            }
        }
        $out[] = $row;
    }
    echo json_encode($out, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), "\n";
}

/* The SQL strings of the PHP files, one JSON object a line. */
function strings_mode(string $root, array $files): void
{
    foreach ($files as $rel) {
        $src = file_get_contents("$root/$rel");
        $lines = explode("\n", $src);
        $tokens = token_get_all($src);
        // The line of every token (single characters carry none: the line of the token before them).
        $line = 1;
        $toks = [];
        foreach ($tokens as $t) {
            if (is_array($t)) {
                $line = $t[2];
                $toks[] = ['id' => $t[0], 'text' => $t[1], 'line' => $t[2]];
                $line += substr_count($t[1], "\n");
            } else {
                $toks[] = ['id' => null, 'text' => $t, 'line' => $line];
            }
        }
        scan_tokens($rel, $toks, $lines);
    }
}

/* The statements of one file's tokens, printed. */
function scan_tokens(string $rel, array $toks, array $lines): void
{
    $n = count($toks);
    // The function each token is in, by the depth of braces: a stack of [name, the depth its body opened at].
    $func_of = array_fill(0, $n, '');
    $stack = [];
    $depth = 0;
    $pending = null;
    for ($i = 0; $i < $n; $i++) {
        $t = $toks[$i];
        if ($t['id'] === T_FUNCTION) {
            // Its name, unless it is a closure.
            for ($j = $i + 1; $j < $n && in_array($toks[$j]['id'], [T_WHITESPACE, T_COMMENT], true); $j++);
            $pending = ($j < $n && $toks[$j]['id'] === T_STRING) ? $toks[$j]['text'] : '{closure}';
        }
        if ($t['text'] === '{' || $t['id'] === T_CURLY_OPEN || $t['id'] === T_DOLLAR_OPEN_CURLY_BRACES) {
            $depth++;
            if ($pending !== null && $t['text'] === '{') {
                $outer = $stack ? end($stack)[0] : '';
                $stack[] = [$pending === '{closure}' && $outer !== '' ? "$outer/{closure}" : $pending, $depth];
                $pending = null;
            }
        } elseif ($t['text'] === '}') {
            if ($stack && end($stack)[1] === $depth) {
                array_pop($stack);
            }
            $depth--;
        } elseif ($t['text'] === ';' && $pending !== null) {
            // An abstract or interface method: no body.
            $pending = null;
        }
        $func_of[$i] = $stack ? end($stack)[0] : '';
    }
    $significant = fn($k) => !in_array($toks[$k]['id'], [T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true);
    // The literal text of a string token or of a whole interpolated string starting at $i: [text, index after it].
    $string_at = function (int $i) use ($toks, $n) {
        $t = $toks[$i];
        if ($t['id'] === T_CONSTANT_ENCAPSED_STRING) {
            $raw = $t['text'];
            $body = substr($raw, 1, -1);
            // Single quotes keep everything but \' and \\; double quotes their escapes (enough for reading SQL).
            $body = $raw[0] === "'" ? str_replace(["\\'", '\\\\'], ["'", '\\'], $body) : stripcslashes($body);
            return [$body, $i + 1];
        }
        if ($t['text'] === '"' || $t['id'] === T_START_HEREDOC) {
            $end = $t['text'] === '"' ? '"' : T_END_HEREDOC;
            $text = '';
            for ($j = $i + 1; $j < $n; $j++) {
                if (($end === '"' && $toks[$j]['text'] === '"' && $toks[$j]['id'] === null) || ($end === T_END_HEREDOC && $toks[$j]['id'] === T_END_HEREDOC)) {
                    return [$text, $j + 1];
                }
                // Literal parts as they read; interpolated ones as {expression}.
                $text .= $toks[$j]['id'] === T_ENCAPSED_AND_WHITESPACE ? stripcslashes($toks[$j]['text']) : '{' . trim($toks[$j]['text'], '{}') . '}';
            }
        }
        return null;
    };
    // The end of a balanced operand starting at $i (a variable, a call, a constant, with its brackets): index after it.
    $operand_end = function (int $i) use ($toks, $n) {
        $level = 0;
        for ($j = $i; $j < $n; $j++) {
            $x = $toks[$j]['text'];
            if ($x === '(' || $x === '[' || $toks[$j]['id'] === T_CURLY_OPEN) {
                $level++;
            } elseif ($x === ')' || $x === ']' || $x === '}') {
                if ($level === 0) {
                    return $j;
                }
                $level--;
            } elseif ($level === 0 && ($x === '.' || $x === ',' || $x === ';' || $x === '?' || $x === ':' || $toks[$j]['id'] === T_DOUBLE_ARROW
                    || $toks[$j]['id'] === T_BOOLEAN_AND || $toks[$j]['id'] === T_BOOLEAN_OR || $x === '=' || $toks[$j]['id'] === T_COALESCE)) {
                return $j;
            }
        }
        return $n;
    };
    $used = [];
    for ($i = 0; $i < $n; $i++) {
        if (isset($used[$i]) || !($toks[$i]['id'] === T_CONSTANT_ENCAPSED_STRING || ($toks[$i]['text'] === '"' && $toks[$i]['id'] === null) || $toks[$i]['id'] === T_START_HEREDOC)) {
            continue;
        }
        $first = $string_at($i);
        if ($first === null) {
            continue;
        }
        // Every token of the string is its own (an interpolated string's closing quote opens nothing).
        for ($q = $i; $q < $first[1]; $q++) {
            $used[$q] = true;
        }
        // Backwards: an operand joined before the first string ($filter . ' GROUP BY').
        $prefix = '';
        $k = $i - 1;
        while ($k >= 0 && !$significant($k)) {
            $k--;
        }
        if ($k >= 0 && $toks[$k]['text'] === '.') {
            $m = $k - 1;
            while ($m >= 0 && !$significant($m)) {
                $m--;
            }
            if ($m >= 0 && in_array($toks[$m]['id'], [T_VARIABLE, T_STRING], true)) {
                $prefix = '{' . $toks[$m]['text'] . '}';
            }
        }
        [$text, $j] = $first;
        $text = $prefix . $text;
        $end_line = $toks[$i]['line'];
        // Forwards: "." and an operand, as long as the run goes on.
        while (true) {
            $k = $j;
            while ($k < $n && !$significant($k)) {
                $k++;
            }
            if ($k >= $n || $toks[$k]['text'] !== '.') {
                break;
            }
            $k++;
            while ($k < $n && !$significant($k)) {
                $k++;
            }
            if ($k >= $n) {
                break;
            }
            $s = $string_at($k);
            if ($s !== null) {
                for ($q = $k; $q < $s[1]; $q++) {
                    $used[$q] = true;
                }
                $text .= $s[0];
                $j = $s[1];
            } else {
                $e = $operand_end($k);
                $piece = '';
                for ($q = $k; $q < $e; $q++) {
                    $piece .= $toks[$q]['text'];
                }
                $text .= '{' . preg_replace('/\s+/', ' ', trim($piece)) . '}';
                $j = $e;
            }
            $end_line = $toks[max($i, $j - 1)]['line'];
        }
        if (!preg_match(SQL_START, ltrim($text, '{}$ ')) && !preg_match(SQL_START, $text) && !preg_match(SQL_PIECE, $text)) {
            continue;
        }
        // The call it is handed to: the nearest open "(" before the run, and the name before it.
        $call = '';
        $level = 0;
        for ($k = $i - 1; $k >= 0; $k--) {
            $x = $toks[$k]['text'];
            if ($x === ')') {
                $level++;
            } elseif ($x === '(') {
                if ($level === 0) {
                    $m = $k - 1;
                    while ($m >= 0 && !$significant($m)) {
                        $m--;
                    }
                    $call = $m >= 0 && $toks[$m]['id'] === T_STRING ? $toks[$m]['text'] : '';
                    break;
                }
                $level--;
            } elseif ($x === ';' || $x === '{' || $x === '}') {
                break;
            }
        }
        // Or the name it is given ($sql = ..., const NAME = ..., 'key' => ...).
        $named = '';
        if ($call === '') {
            for ($k = $i - 1; $k >= 0 && $k > $i - 12; $k--) {
                if ($toks[$k]['text'] === '=' || $toks[$k]['id'] === T_DOUBLE_ARROW) {
                    $m = $k - 1;
                    while ($m >= 0 && !$significant($m)) {
                        $m--;
                    }
                    $named = $m >= 0 ? $toks[$m]['text'] : '';
                    break;
                }
                if ($toks[$k]['text'] === ';' || $toks[$k]['text'] === '{') {
                    break;
                }
            }
        }
        // The comment lines right above the statement's first line (the code says why there).
        $start = $toks[$i]['line'];
        $note = [];
        for ($l = $start - 2; $l >= 0 && $l >= $start - 8; $l--) {
            $ln = trim($lines[$l]);
            if (preg_match('#^(//|\*|/\*)#', $ln)) {
                array_unshift($note, trim(preg_replace('#^(//+|/\*+|\*+/?)#', '', $ln)));
            } else {
                break;
            }
        }
        echo json_encode(['file' => $rel, 'line' => $start, 'end' => $end_line, 'func' => $func_of[$i], 'call' => $call,
            'named' => $named, 'note' => trim(implode(' ', $note)), 'text' => $text], JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE), "\n";
    }
}
