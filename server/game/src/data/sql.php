<?php
/*
 * The statement rewriter: the code keeps writing SQLite's SQL, and on MySQL, MariaDB and PostgreSQL the data layer runs
 * each statement through OdqSql::render() first, which turns the handful of SQLite forms that have no portable spelling
 * into the dialect's own (DESIGN.md 2.3). On SQLite nothing is rendered: the layer runs the text as written.
 *
 * It works on tokens (string literals, quoted names, parameters, words, numbers, the code's {pieces}), never on a
 * statement's meaning: the forms that need a column's type or a statement's purpose are written portably by hand at the
 * call site, and the ones it cannot render it refuses (OdqSqlRefused, with a short reason), so that a test sees them.
 * The Python layer (tools/opendmtq_tools/data/sql.py) follows the same rules; server/schema/corpus.json holds what both
 * must render for every statement of the code, and a few made-up ones for the edges.
 *
 * The rules, in the order they run (each a pass over the tokens):
 *   1. refusals: PRAGMA, sqlite_master, transactions written as SQL, schema statements (but a temporary table), ATTACH,
 *      VACUUM; a derived table without a name (all three); on MySQL and MariaDB a LIMIT inside IN (...), an UPDATE or
 *      DELETE whose subquery reads its own table outside a derived table, and an upsert's DO UPDATE ... WHERE.
 *  1b. an upsert's DO UPDATE SET: a name of the new row there qualified by the table (MySQL with one row of VALUES,
 *      PostgreSQL), where the new row's names make it ambiguous; on the code's own tokens, before any rule writes.
 *   2. CREATE TEMP TABLE: TEMPORARY on MySQL and MariaDB.
 *   3. ifnull( as COALESCE(.
 *   4. max(a, b) and min(a, b) of two values or more: GREATEST and LEAST on MySQL and MariaDB (NULL when one is NULL, as
 *      SQLite's), odq_greatest and odq_least on PostgreSQL (functions of the schema: its own GREATEST skips NULLs).
 *   5. x IS [NOT] y, y no NULL, TRUE, FALSE or DISTINCT: (x <=> y) and NOT (x <=> y) on MySQL and MariaDB, IS NOT
 *      DISTINCT FROM and IS DISTINCT FROM on PostgreSQL.
 *   6. CAST(x AS INTEGER) by SQLite's rule (the leading digits, else 0); CAST(x AS TEXT) and AS REAL as each spells them.
 *   7. x COLLATE NOCASE in an ORDER BY as a binary order of lower(x) (refused anywhere else: there the column's own
 *      collation compares without case).
 *   8. INSERT OR IGNORE, INSERT OR REPLACE and SQLite's upsert (ON CONFLICT) as each dialect's.
 *   9. PostgreSQL: NULLS FIRST or NULLS LAST on every ORDER BY term without one, where SQLite puts NULLs.
 *  10. names: MySQL's reserved ones among the schema's (before, by, key, keys) in backticks and a double-quoted name in
 *      backticks; PostgreSQL's mixed-case ones (every such word in the code's SQL is a schema name) and a backticked one
 *      in double quotes.
 */

require_once __DIR__ . '/schema.php';

/* A statement the rewriter cannot render for a dialect: $why names the rule (pragma, ddl, upsert_where, ...). */
final class OdqSqlRefused extends RuntimeException
{
    // The rule's short name, the same in PHP and Python (the corpus records it).
    public string $why;

    public function __construct(string $why, string $dialect)
    {
        // The message says which rule and which dialect, for a log line.
        parent::__construct("the statement has no $dialect form ($why): give the call site a portable one");
        $this->why = $why;
    }
}

final class OdqSql
{
    // Token types: string literal, double-quoted name, backticked name, the code's {piece}, comment, parameter, word,
    // number, whitespace, any other character (an operator), and text a rule wrote (never touched again).
    public const STR = 'str', QID = 'qid', BQ = 'bq', PIECE = 'piece', CMT = 'cmt', PARAM = 'param', WORD = 'word',
        NUM = 'num', WS = 'ws', OP = 'op', GEN = 'gen';

    // The names MySQL and MariaDB refuse unquoted among the schema's 101 names and aliases (probe P1), as the code writes
    // them: in lower case (its keywords are in capitals).
    public const MYSQL_RESERVED = ['before', 'by', 'key', 'keys'];

    // The words that end an ORDER BY clause at its own depth (and a window's frame), besides a closing parenthesis.
    private const ORDER_END = ['LIMIT', 'OFFSET', 'FETCH', 'FOR', 'UNION', 'EXCEPT', 'INTERSECT', 'WINDOW', 'ROWS', 'RANGE',
        'GROUPS'];

    // Words after a derived table's closing parenthesis that are no name of it (the next clause or a join).
    private const NOT_ALIAS = ['WHERE', 'GROUP', 'ORDER', 'LIMIT', 'ON', 'USING', 'JOIN', 'LEFT', 'RIGHT', 'INNER', 'OUTER',
        'CROSS', 'NATURAL', 'FULL', 'UNION', 'EXCEPT', 'INTERSECT', 'HAVING', 'WINDOW', 'OFFSET', 'SET', 'VALUES', 'SELECT'];

    // Words before a "(" that make it a plain group, not a function's arguments (for the operand before IS or COLLATE).
    private const NOT_FUNCTION = ['AND', 'OR', 'NOT', 'WHERE', 'ON', 'WHEN', 'THEN', 'ELSE', 'IN', 'IS', 'SELECT', 'BY', 'SET',
        'AS', 'CASE', 'VALUES', 'FROM', 'JOIN', 'HAVING', 'BETWEEN', 'LIKE', 'EXISTS', 'USING', 'LIMIT', 'OFFSET', 'DISTINCT',
        'ALL', 'ANY', 'SOME', 'UNION', 'RETURN'];

    // Rendered statements by dialect and text: a statement is a constant or made of constants, rendered once per process.
    private static array $cache = [];

    /*
     * $sql as $dialect (mysql, mariadb, pgsql) runs it; SQLite's text is returned as it is. Throws OdqSqlRefused for a
     * form that has no rendering (the reason in ->why).
     */
    public static function render(string $sql, string $dialect): string
    {
        // SQLite runs the code's text byte for byte: nothing to render.
        if ($dialect === 'sqlite') {
            return $sql;
        }
        // Only the three dialects the layer knows (a typo must not render as one of them).
        if (!in_array($dialect, ['mysql', 'mariadb', 'pgsql'], true)) {
            throw new InvalidArgumentException("no such dialect: $dialect");
        }
        // Once per text and dialect; a refusal is remembered too, so a refused statement costs one look.
        $key = $dialect . "\0" . $sql;
        if (!array_key_exists($key, self::$cache)) {
            try {
                self::$cache[$key] = self::renderTokens(self::tokens($sql), $dialect);
            } catch (OdqSqlRefused $e) {
                self::$cache[$key] = $e;
            }
        }
        // A refusal is thrown again for every caller.
        if (self::$cache[$key] instanceof OdqSqlRefused) {
            throw new OdqSqlRefused(self::$cache[$key]->why, $dialect);
        }
        return self::$cache[$key];
    }

    /*
     * The statement's tokens as [type, text] pairs, whose texts joined are the statement exactly. A hand scanner, not a
     * pattern, so that the Python layer's tokens are the same, character for character: strings in single quotes with ''
     * inside, names in double quotes ("" inside) or backticks, {pieces} with their braces nested (the scanner's stand-in
     * for what the code puts in: one opaque token), -- and block comments, :name and ? parameters, words of ASCII
     * letters, digits and _, numbers, runs of the six ASCII spaces, then one character as an operator (<=, >=, <>, !=,
     * ==, ||, <<, >> as one).
     */
    public static function tokens(string $sql): array
    {
        $out = [];
        $n = strlen($sql);
        $i = 0;
        while ($i < $n) {
            $c = $sql[$i];
            // The next character, or '' at the end.
            $d = $i + 1 < $n ? $sql[$i + 1] : '';
            if ($c === "'" || $c === '"' || $c === '`') {
                // A quoted run: to the next lone quote of its kind (doubled is one inside), or to the end.
                $j = $i + 1;
                while ($j < $n) {
                    if ($sql[$j] === $c) {
                        // A doubled quote is part of the text; a single one closes it.
                        if ($j + 1 < $n && $sql[$j + 1] === $c) {
                            $j += 2;
                            continue;
                        }
                        $j++;
                        break;
                    }
                    $j++;
                }
                $out[] = [$c === "'" ? self::STR : ($c === '"' ? self::QID : self::BQ), substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif ($c === '{') {
                // A piece the code puts in ({$filter}, {PLAYER_ROWS}): to its closing brace, braces nested, or the end.
                $depth = 0;
                $j = $i;
                while ($j < $n) {
                    if ($sql[$j] === '{') {
                        $depth++;
                    } elseif ($sql[$j] === '}') {
                        $depth--;
                        if ($depth === 0) {
                            $j++;
                            break;
                        }
                    }
                    $j++;
                }
                $out[] = [self::PIECE, substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif ($c === '-' && $d === '-') {
                // A comment to the end of its line (the line's end is whitespace, not the comment's).
                $j = strpos($sql, "\n", $i);
                $j = $j === false ? $n : $j;
                $out[] = [self::CMT, substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif ($c === '/' && $d === '*') {
                // A block comment, to its end or the statement's.
                $j = strpos($sql, '*/', $i + 2);
                $j = $j === false ? $n : $j + 2;
                $out[] = [self::CMT, substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif ($c === ':' && $d !== '' && self::isWordStart($d)) {
                // :name, as PHP's PDO and the Python layer take it.
                $j = $i + 2;
                while ($j < $n && self::isWordChar($sql[$j])) {
                    $j++;
                }
                $out[] = [self::PARAM, substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif ($c === '?') {
                // ? (with SQLite's optional number after it).
                $j = $i + 1;
                while ($j < $n && ctype_digit($sql[$j])) {
                    $j++;
                }
                $out[] = [self::PARAM, substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif (self::isWordStart($c)) {
                // A word: a keyword, a name, a function.
                $j = $i + 1;
                while ($j < $n && self::isWordChar($sql[$j])) {
                    $j++;
                }
                $out[] = [self::WORD, substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif (ctype_digit($c)) {
                // A number: digits, a fraction, an exponent (only when digits follow its e).
                $j = $i + 1;
                while ($j < $n && ctype_digit($sql[$j])) {
                    $j++;
                }
                if ($j + 1 < $n && $sql[$j] === '.' && ctype_digit($sql[$j + 1])) {
                    $j += 2;
                    while ($j < $n && ctype_digit($sql[$j])) {
                        $j++;
                    }
                }
                if ($j < $n && ($sql[$j] === 'e' || $sql[$j] === 'E')) {
                    // The exponent's sign, then at least one digit; without them the e starts a word.
                    $k = $j + 1 < $n && ($sql[$j + 1] === '+' || $sql[$j + 1] === '-') ? $j + 2 : $j + 1;
                    if ($k < $n && ctype_digit($sql[$k])) {
                        $j = $k + 1;
                        while ($j < $n && ctype_digit($sql[$j])) {
                            $j++;
                        }
                    }
                }
                $out[] = [self::NUM, substr($sql, $i, $j - $i)];
                $i = $j;
            } elseif (self::isSpace($c)) {
                // A run of space, tab, newline, carriage return, form feed and vertical tab.
                $j = $i + 1;
                while ($j < $n && self::isSpace($sql[$j])) {
                    $j++;
                }
                $out[] = [self::WS, substr($sql, $i, $j - $i)];
                $i = $j;
            } else {
                // An operator: the two-character ones whole, anything else one byte (a byte of UTF-8 outside a string
                // goes through as it came).
                $two = $c . $d;
                $len = in_array($two, ['<=', '>=', '<>', '!=', '==', '||', '<<', '>>'], true) ? 2 : 1;
                $out[] = [self::OP, substr($sql, $i, $len)];
                $i += $len;
            }
        }
        return $out;
    }

    /* The first character of a word: an ASCII letter or _. */
    private static function isWordStart(string $c): bool
    {
        return ($c >= 'a' && $c <= 'z') || ($c >= 'A' && $c <= 'Z') || $c === '_';
    }

    /* A character inside a word: an ASCII letter, a digit or _. */
    private static function isWordChar(string $c): bool
    {
        return self::isWordStart($c) || ($c >= '0' && $c <= '9');
    }

    /* The six ASCII whitespace characters (never a Unicode space: the Python layer counts the same ones). */
    private static function isSpace(string $c): bool
    {
        return $c === ' ' || $c === "\t" || $c === "\n" || $c === "\r" || $c === "\f" || $c === "\v";
    }

    /*
     * A statement's verb (SELECT, INSERT, UPDATE, DELETE, REPLACE, ...) and where it is: its first word past whitespace and
     * comments, and after a WITH the first of those at the statement's own depth (the CTEs' own SELECTs are inside
     * parentheses). ['', -1] for none.
     */
    public static function verb(string $sql): array
    {
        // The usual statement, its verb its first word (no comment before it, no WITH), without a scan of the rest: every
        // statement goes through here. Its index is that of the tokens (the spaces before it are one token).
        if (preg_match('/^([ \t\n\r\f\x0B]*)([A-Za-z]+)(?![A-Za-z0-9_])/', $sql, $m) && strtoupper($m[2]) !== 'WITH') {
            return [strtoupper($m[2]), $m[1] === '' ? 0 : 1];
        }
        $t = self::tokens($sql);
        return self::verbAt($t);
    }

    /* The verb of tokens $t and its index, as verb() says. */
    private static function verbAt(array $t): array
    {
        $i = self::nextSig($t, 0);
        $verb = self::upper($t, $i);
        if ($verb !== 'WITH') {
            return [$verb, $verb === '' ? -1 : $i];
        }
        $depth = 0;
        for ($j = $i + 1; $j < count($t); $j++) {
            if (self::isOp($t, $j, '(')) {
                $depth++;
            } elseif (self::isOp($t, $j, ')')) {
                $depth--;
            } elseif ($depth === 0 && in_array(self::upper($t, $j), ['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'REPLACE'], true)) {
                return [self::upper($t, $j), $j];
            }
        }
        return ['WITH', $i];
    }

    /* True for a statement that writes (INSERT, UPDATE, DELETE, REPLACE), by its verb: a comment or a WITH before it too. */
    public static function isWrite(string $sql): bool
    {
        return in_array(self::verb($sql)[0], ['INSERT', 'UPDATE', 'DELETE', 'REPLACE'], true);
    }

    /*
     * How many rows an INSERT or REPLACE of VALUES inserts (its tuples at the statement's depth after VALUES), or null for
     * one that takes them from a SELECT, or no INSERT: what MySQL's counts of an upsert of several rows are read against.
     */
    public static function valuesRows(string $sql): ?int
    {
        $t = self::tokens($sql);
        [$verb, $i] = self::verbAt($t);
        if ($verb !== 'INSERT' && $verb !== 'REPLACE') {
            return null;
        }
        $depth = 0;
        for ($j = $i + 1; $j < count($t); $j++) {
            if (self::isOp($t, $j, '(')) {
                $depth++;
            } elseif (self::isOp($t, $j, ')')) {
                $depth--;
            } elseif ($depth === 0 && in_array(self::upper($t, $j), ['SELECT', 'WITH'], true)) {
                return null;
            } elseif ($depth === 0 && self::upper($t, $j) === 'VALUES') {
                // The tuples: each "(" at this depth, one after another, separated by commas.
                $rows = 0;
                $k = self::nextSig($t, $j + 1);
                while (self::isOp($t, $k, '(')) {
                    $rows++;
                    $k = self::nextSig($t, self::closing($t, $k) + 1);
                    if (!self::isOp($t, $k, ',')) {
                        break;
                    }
                    $k = self::nextSig($t, $k + 1);
                }
                return $rows;
            }
        }
        return null;
    }

    /* The tables a statement changes, for the rankings' change number: INSERT, UPDATE, DELETE, REPLACE and their table, or
       null for a statement that changes none (a SELECT, a statement in another shape). */
    public static function changedTable(string $sql): ?string
    {
        $t = self::tokens($sql);
        [$verb, $i] = self::verbAt($t);
        // INSERT [OR x] INTO t, REPLACE INTO t: the word after INTO.
        if ($verb === 'INSERT' || $verb === 'REPLACE') {
            for ($j = $i + 1; $j < count($t); $j++) {
                if (self::upper($t, $j) === 'INTO') {
                    return self::nameAt($t, self::nextSig($t, $j + 1));
                }
            }
            return null;
        }
        // UPDATE [OR x] t: the word after UPDATE (and its OR clause).
        if ($verb === 'UPDATE') {
            $j = self::nextSig($t, $i + 1);
            if (self::upper($t, $j) === 'OR') {
                $j = self::nextSig($t, self::nextSig($t, $j + 1) + 1);
            }
            return self::nameAt($t, $j);
        }
        // DELETE FROM t.
        if ($verb === 'DELETE') {
            $j = self::nextSig($t, $i + 1);
            return self::upper($t, $j) === 'FROM' ? self::nameAt($t, self::nextSig($t, $j + 1)) : null;
        }
        return null;
    }

    /* The name at token $i (a word, or a quoted one without its quotes), or null. */
    private static function nameAt(array $t, int $i): ?string
    {
        if (!isset($t[$i])) {
            return null;
        }
        [$type, $text] = $t[$i];
        if ($type === self::WORD) {
            return $text;
        }
        // "Play" or `Play`: the name inside.
        if ($type === self::QID || $type === self::BQ) {
            return substr($text, 1, -1);
        }
        return null;
    }

    /* Every rule in its order (see the file's head). */
    private static function renderTokens(array $t, string $dialect): string
    {
        $my = $dialect !== 'pgsql';
        self::refusals($t, $dialect);
        $t = self::upsertNames($t, $dialect);
        $t = self::tempTable($t, $my);
        $t = self::ifnull($t);
        $t = self::minMax($t, $my);
        $t = self::isValue($t, $my);
        $t = self::casts($t, $dialect);
        $t = self::nocase($t, $dialect);
        $t = self::insertForms($t, $dialect);
        if (!$my) {
            $t = self::nullsOrder($t);
        }
        $t = self::names($t, $my);
        return implode('', array_column($t, 1));
    }

    // ------------------------------------------------------------------------------------------------------- helpers

    /* The index of the first token at or after $i that is not whitespace or a comment (count($t) at the end). */
    private static function nextSig(array $t, int $i): int
    {
        $n = count($t);
        while ($i < $n && ($t[$i][0] === self::WS || $t[$i][0] === self::CMT)) {
            $i++;
        }
        return $i;
    }

    /* The index of the last token at or before $i that is not whitespace or a comment (-1 at the start). */
    private static function prevSig(array $t, int $i): int
    {
        while ($i >= 0 && ($t[$i][0] === self::WS || $t[$i][0] === self::CMT)) {
            $i--;
        }
        return $i;
    }

    /* Token $i's text in capitals when it is a word, else '' (keywords are matched by this, whatever their case). */
    private static function upper(array $t, int $i): string
    {
        return isset($t[$i]) && $t[$i][0] === self::WORD ? strtoupper($t[$i][1]) : '';
    }

    /* True when token $i is the operator $op. */
    private static function isOp(array $t, int $i, string $op): bool
    {
        return isset($t[$i]) && $t[$i][0] === self::OP && $t[$i][1] === $op;
    }

    /* The index of the ")" that closes the "(" at $open, or count($t) when nothing closes it. */
    private static function closing(array $t, int $open): int
    {
        $depth = 0;
        $n = count($t);
        for ($j = $open; $j < $n; $j++) {
            if (self::isOp($t, $j, '(')) {
                $depth++;
            } elseif (self::isOp($t, $j, ')')) {
                $depth--;
                if ($depth === 0) {
                    return $j;
                }
            }
        }
        return $n;
    }

    /* The index of the "(" that the ")" at $close closes, or -1. */
    private static function opening(array $t, int $close): int
    {
        $depth = 0;
        for ($j = $close; $j >= 0; $j--) {
            if (self::isOp($t, $j, ')')) {
                $depth++;
            } elseif (self::isOp($t, $j, '(')) {
                $depth--;
                if ($depth === 0) {
                    return $j;
                }
            }
        }
        return -1;
    }

    /* The statement's last token that is not whitespace, a comment or a closing ";" (a clause added goes after it). */
    private static function statementEnd(array $t): int
    {
        $end = self::prevSig($t, count($t) - 1);
        return self::isOp($t, $end, ';') ? self::prevSig($t, $end - 1) : $end;
    }

    /* True when token $i is an arithmetic operator or ||, which binds tighter than IS and looser than COLLATE. */
    private static function isArithmetic(array $t, int $i): bool
    {
        return isset($t[$i]) && $t[$i][0] === self::OP && in_array($t[$i][1], ['+', '-', '*', '/', '%', '||', '&', '|', '<<', '>>', '~'], true);
    }

    /* A token a rule writes: text no later rule reads or changes. */
    private static function gen(string $text): array
    {
        return [self::GEN, $text];
    }

    /* The tokens $a to $b (both included) with the whitespace and comments at both ends left out. */
    private static function trimmed(array $t, int $a, int $b): array
    {
        $a = self::nextSig($t, $a);
        $b = self::prevSig($t, $b);
        return $a <= $b ? array_slice($t, $a, $b - $a + 1) : [];
    }

    /*
     * The start of the operand that ends at token $end (going back): a parenthesised group with the function name before
     * it, or a word, quoted name, parameter, literal or piece with the names before it joined by dots (a.b.c).
     */
    private static function operandStart(array $t, int $end): int
    {
        if (self::isOp($t, $end, ')')) {
            // A group: its "(", and a function's name right before it (whitespace between allowed).
            $open = self::opening($t, $end);
            $before = self::prevSig($t, $open - 1);
            return $before >= 0 && $t[$before][0] === self::WORD
                && !in_array(strtoupper($t[$before][1]), self::NOT_FUNCTION, true) ? $before : $open;
        }
        // A name and the qualifiers before it: a.b is "a", ".", "b".
        $start = $end;
        while ($start >= 2 && self::isOp($t, $start - 1, '.')
               && in_array($t[$start - 2][0], [self::WORD, self::QID, self::BQ, self::PIECE], true)) {
            $start -= 2;
        }
        return $start;
    }

    /*
     * The end of the operand that starts at token $start (going forward): a group, a function call, a qualified name, a
     * signed number, or one token.
     */
    private static function operandEnd(array $t, int $start): int
    {
        if (self::isOp($t, $start, '(')) {
            return self::closing($t, $start);
        }
        // A minus or plus before a number or a parameter.
        if ((self::isOp($t, $start, '-') || self::isOp($t, $start, '+')) && isset($t[$start + 1])
            && in_array($t[$start + 1][0], [self::NUM, self::PARAM], true)) {
            return $start + 1;
        }
        if (isset($t[$start]) && in_array($t[$start][0], [self::WORD, self::QID, self::BQ, self::PIECE], true)) {
            // A function call: the name, then its parenthesised arguments (whitespace between allowed).
            $next = self::nextSig($t, $start + 1);
            if ($t[$start][0] === self::WORD && self::isOp($t, $next, '(')) {
                return self::closing($t, $next);
            }
            // a.b.c: the dotted names after it.
            $end = $start;
            while (self::isOp($t, $end + 1, '.') && isset($t[$end + 2])
                   && in_array($t[$end + 2][0], [self::WORD, self::QID, self::BQ, self::PIECE], true)) {
                $end += 2;
            }
            return $end;
        }
        return $start;
    }

    /*
     * For each token, the clause it is in at its own depth of parentheses: 'order' inside an ORDER BY's terms, else ''.
     * And the ORDER BY terms themselves, as [first, last] token ranges, for the NULLS rule.
     */
    private static function orderTerms(array $t): array
    {
        $n = count($t);
        $terms = [];
        for ($i = 0; $i < $n; $i++) {
            // ORDER BY: its terms start after BY.
            if (self::upper($t, $i) !== 'ORDER' || self::upper($t, self::nextSig($t, $i + 1)) !== 'BY') {
                continue;
            }
            $by = self::nextSig($t, $i + 1);
            $start = $by + 1;
            $depth = 0;
            for ($j = $by + 1; $j <= $n; $j++) {
                // The clause ends at the statement's end, at a ")" closing its own depth, at ";" or at its next clause.
                $end = $j === $n || ($depth === 0 && (self::isOp($t, $j, ')') || self::isOp($t, $j, ';')
                    || in_array(self::upper($t, $j), self::ORDER_END, true)));
                if ($end || ($depth === 0 && self::isOp($t, $j, ','))) {
                    // A term: from after BY or a comma to before this token.
                    $terms[] = [$start, $j - 1];
                    $start = $j + 1;
                    if ($end) {
                        break;
                    }
                    continue;
                }
                if (self::isOp($t, $j, '(')) {
                    $depth++;
                } elseif (self::isOp($t, $j, ')')) {
                    $depth--;
                }
            }
        }
        return $terms;
    }

    /* True when token $i is inside one of the ORDER BY terms. */
    private static function inOrder(array $terms, int $i): bool
    {
        foreach ($terms as [$a, $b]) {
            if ($i >= $a && $i <= $b) {
                return true;
            }
        }
        return false;
    }

    // ------------------------------------------------------------------------------------------------------- rule 1

    /* The forms no dialect but SQLite's runs, and the ones this rewriter cannot render: thrown as OdqSqlRefused. */
    private static function refusals(array $t, string $dialect): void
    {
        $my = $dialect !== 'pgsql';
        $first = self::nextSig($t, 0);
        $verb = self::upper($t, $first);
        // SQLite's own statements: its settings, its transactions written as SQL (the layer's write() takes their place),
        // its other files, its rebuild.
        if ($verb === 'PRAGMA') {
            throw new OdqSqlRefused('pragma', $dialect);
        }
        if (in_array($verb, ['BEGIN', 'COMMIT', 'END', 'ROLLBACK', 'SAVEPOINT', 'RELEASE'], true)) {
            throw new OdqSqlRefused('transaction', $dialect);
        }
        if ($verb === 'ATTACH' || $verb === 'DETACH') {
            throw new OdqSqlRefused('attach', $dialect);
        }
        if ($verb === 'VACUUM' || $verb === 'REINDEX') {
            throw new OdqSqlRefused('vacuum', $dialect);
        }
        // Schema statements belong to the migrations (MySQL commits a transaction at any of them): only a temporary table.
        if ($verb === 'CREATE') {
            $next = self::upper($t, self::nextSig($t, $first + 1));
            if ($next !== 'TEMP' && $next !== 'TEMPORARY') {
                throw new OdqSqlRefused('ddl', $dialect);
            }
        }
        if ($verb === 'ALTER' || $verb === 'DROP') {
            throw new OdqSqlRefused('ddl', $dialect);
        }
        $n = count($t);
        // The paren stack: for each open "(", whether it opens a derived table (a subquery in FROM or JOIN).
        $stack = [];
        // The clause at each depth: 'from' between FROM and the next clause, so that a comma there lists tables.
        $clause = [0 => ''];
        // The table an UPDATE or a DELETE writes, for MySQL's refusal of a subquery that reads it.
        $target = in_array($verb, ['UPDATE', 'DELETE'], true) ? self::changedTable(implode('', array_column($t, 1))) : null;
        $orderTerms = self::orderTerms($t);
        for ($i = 0; $i < $n; $i++) {
            [$type, $text] = $t[$i];
            $depth = count($stack);
            $word = $type === self::WORD ? strtoupper($text) : '';
            // SQLite's catalogue: the schema's version or list stands for it elsewhere.
            if (in_array(strtolower($text), ['sqlite_master', 'sqlite_schema', 'sqlite_temp_master', 'sqlite_sequence'], true)
                && $type === self::WORD) {
                throw new OdqSqlRefused('sqlite_master', $dialect);
            }
            // COLLATE NOCASE outside an ORDER BY: the column's own collation compares without case there.
            if ($word === 'COLLATE' && self::upper($t, self::nextSig($t, $i + 1)) === 'NOCASE' && !self::inOrder($orderTerms, $i)) {
                throw new OdqSqlRefused('nocase_compare', $dialect);
            }
            // The clause each depth is in.
            if ($word === 'FROM') {
                $clause[$depth] = 'from';
            } elseif (in_array($word, ['WHERE', 'GROUP', 'HAVING', 'ORDER', 'LIMIT', 'WINDOW', 'UNION', 'EXCEPT', 'INTERSECT',
                    'ON', 'USING', 'SET', 'VALUES', 'SELECT'], true)) {
                $clause[$depth] = '';
            }
            // MySQL: a subquery reading the table the statement writes, unless through a derived table (materialised).
            if ($my && $target !== null && $depth > 0 && ($word === 'FROM' || $word === 'JOIN')
                && self::nameAt($t, self::nextSig($t, $i + 1)) === $target && !in_array(true, $stack, true)) {
                throw new OdqSqlRefused('own_table', $dialect);
            }
            if (self::isOp($t, $i, '(')) {
                $before = self::prevSig($t, $i - 1);
                $inside = self::nextSig($t, $i + 1);
                $sub = in_array(self::upper($t, $inside), ['SELECT', 'WITH'], true) || ($t[$inside][0] ?? '') === self::PIECE;
                // A derived table: a subquery right after FROM or JOIN, or after a comma of a FROM list.
                $derived = $sub && (in_array(self::upper($t, $before), ['FROM', 'JOIN'], true)
                    || (self::isOp($t, $before, ',') && ($clause[$depth] ?? '') === 'from'));
                if ($derived) {
                    // Its name: AS name, or a name that is no next clause.
                    $after = self::nextSig($t, self::closing($t, $i) + 1);
                    $named = self::upper($t, $after) === 'AS'
                        || (isset($t[$after]) && in_array($t[$after][0], [self::WORD, self::QID, self::BQ], true)
                            && !in_array(self::upper($t, $after), self::NOT_ALIAS, true));
                    if (!$named) {
                        throw new OdqSqlRefused('derived_alias', $dialect);
                    }
                }
                // MySQL: LIMIT in a subquery of IN, ANY, ALL or SOME (error 1235), at the subquery's own depth.
                if ($my && $sub && in_array(self::upper($t, $before), ['IN', 'ANY', 'ALL', 'SOME'], true)) {
                    $close = self::closing($t, $i);
                    $d = 0;
                    for ($j = $i + 1; $j < $close; $j++) {
                        if (self::isOp($t, $j, '(')) {
                            $d++;
                        } elseif (self::isOp($t, $j, ')')) {
                            $d--;
                        } elseif ($d === 0 && self::upper($t, $j) === 'LIMIT') {
                            throw new OdqSqlRefused('limit_in', $dialect);
                        }
                    }
                }
                $stack[] = $derived;
                $clause[count($stack)] = '';
            } elseif (self::isOp($t, $i, ')')) {
                array_pop($stack);
            }
        }
        // MySQL: an upsert that updates only where something holds (ON DUPLICATE KEY UPDATE has no WHERE).
        if ($my && $verb === 'INSERT') {
            $conflict = self::conflictClause($t);
            if ($conflict !== null && $conflict['update'] && $conflict['where'] !== null) {
                throw new OdqSqlRefused('upsert_where', $dialect);
            }
        }
    }

    // ------------------------------------------------------------------------------------------------------ rule 1b

    /*
     * An upsert's DO UPDATE SET with the names of the table's row written as the table's. SQLite reads an unqualified
     * name there as the row that is there; MySQL's row alias (rule 8, one row of VALUES) holds the INSERT's columns, and
     * PostgreSQL's excluded every column of the table, so such a name is ambiguous on both (MySQL 1052, PostgreSQL 42702).
     * MariaDB and MySQL's VALUES(c) have no second row in scope. Untouched: an assignment's target (SET's targets are the
     * table's own), a name after or before a ".", a call (a name before "("), a subquery's names (its own tables first),
     * and what follows RETURNING.
     */
    private static function upsertNames(array $t, string $dialect): array
    {
        if ($dialect === 'mariadb') {
            return $t;
        }
        $shape = self::insertShape($t);
        $conflict = $shape !== null ? self::conflictClause($t) : null;
        // An upsert that updates, and on MySQL one with the alias.
        if ($conflict === null || !$conflict['update'] || ($dialect === 'mysql' && !$shape['one'])) {
            return $t;
        }
        // The new row's names: the INSERT's columns, and every column of the table where the new row has them all
        // (PostgreSQL's excluded; MySQL's alias of an INSERT that lists none), as the schema knows the table.
        $names = [];
        if ($shape['cols'] !== null) {
            for ($k = $shape['cols'][0] + 1; $k < $shape['cols'][1]; $k++) {
                if (in_array($t[$k][0], [self::WORD, self::QID, self::BQ], true)) {
                    $names[] = strtolower((string)self::nameAt($t, $k));
                }
            }
        }
        $table = $shape['table'] !== null ? OdqSchema::main()->table($shape['table']) : null;
        if ($table !== null && ($dialect === 'pgsql' || $shape['cols'] === null)) {
            foreach ($table['columns'] as $col) {
                if (OdqSchema::onDialect($col, $dialect)) {
                    $names[] = strtolower($col['name']);
                }
            }
        }
        $out = [];
        $n = count($t);
        // The depth of parentheses after SET, the depths a subquery opened, and whether the next name is an assignment's
        // target (after SET, and after each comma at the clause's own depth).
        $depth = 0;
        $sub = [];
        $target = true;
        for ($k = 0; $k < $n; $k++) {
            $tok = $t[$k];
            if ($k <= $conflict['set'] || $tok[0] === self::WS || $tok[0] === self::CMT) {
                $out[] = $tok;
                continue;
            }
            if ($depth === 0 && self::upper($t, $k) === 'RETURNING') {
                // RETURNING's names are the table's alone: the rest as written.
                return array_merge($out, array_slice($t, $k));
            }
            if (self::isOp($t, $k, '(')) {
                if ($target) {
                    // SET (a, b) = ...: the targets' list, as written.
                    $close = self::closing($t, $k);
                    array_push($out, ...array_slice($t, $k, $close - $k + 1));
                    $k = $close;
                    $target = false;
                    continue;
                }
                $depth++;
                // A "(" that a SELECT or a WITH follows opens a subquery.
                if (in_array(self::upper($t, self::nextSig($t, $k + 1)), ['SELECT', 'WITH'], true)) {
                    $sub[$depth] = true;
                }
            } elseif (self::isOp($t, $k, ')')) {
                unset($sub[$depth]);
                $depth--;
            } elseif ($depth === 0 && self::isOp($t, $k, ',')) {
                $target = true;
            } elseif (in_array($tok[0], [self::WORD, self::QID, self::BQ], true)) {
                if ($target) {
                    $target = false;
                } elseif (!$sub && in_array(strtolower((string)self::nameAt($t, $k)), $names, true)
                    && !self::isOp($t, self::prevSig($t, $k - 1), '.') && !self::isOp($t, self::nextSig($t, $k + 1), '.')
                    && !self::isOp($t, self::nextSig($t, $k + 1), '(')) {
                    // The table as the INSERT names it, then the name.
                    array_push($out, $t[$shape['tableAt']], [self::OP, '.'], $tok);
                    continue;
                }
            }
            $out[] = $tok;
        }
        return $out;
    }

    // ------------------------------------------------------------------------------------------------------- rule 2

    /* CREATE TEMP TABLE: MySQL and MariaDB spell it TEMPORARY. */
    private static function tempTable(array $t, bool $my): array
    {
        $first = self::nextSig($t, 0);
        $next = self::nextSig($t, $first + 1);
        if ($my && self::upper($t, $first) === 'CREATE' && self::upper($t, $next) === 'TEMP') {
            $t[$next] = self::gen('TEMPORARY');
        }
        return $t;
    }

    // ------------------------------------------------------------------------------------------------------- rule 3

    /* ifnull(a, b): COALESCE(a, b) everywhere (PostgreSQL has no ifnull). */
    private static function ifnull(array $t): array
    {
        foreach ($t as $i => $tok) {
            if ($tok[0] === self::WORD && strtolower($tok[1]) === 'ifnull' && self::isOp($t, self::nextSig($t, $i + 1), '(')) {
                // A word still (no later rule changes it): an operand before IS or COLLATE takes the call whole.
                $t[$i] = [self::WORD, 'COALESCE'];
            }
        }
        return $t;
    }

    // ------------------------------------------------------------------------------------------------------- rule 4

    /*
     * Scalar max(a, b, ...) and min(...) (two values or more; the aggregate takes one): GREATEST and LEAST on MySQL and
     * MariaDB, odq_greatest and odq_least on PostgreSQL, nested for more than two (max(a, b, c) is
     * odq_greatest(odq_greatest(a, b), c)).
     */
    private static function minMax(array $t, bool $my): array
    {
        $out = [];
        $n = count($t);
        for ($i = 0; $i < $n; $i++) {
            $lower = $t[$i][0] === self::WORD ? strtolower($t[$i][1]) : '';
            $open = self::nextSig($t, $i + 1);
            if (($lower !== 'max' && $lower !== 'min') || !self::isOp($t, $open, '(')) {
                $out[] = $t[$i];
                continue;
            }
            // The arguments: token ranges between the commas at the call's own depth.
            $close = self::closing($t, $open);
            $args = [];
            $from = $open + 1;
            $depth = 0;
            for ($j = $open + 1; $j < $close; $j++) {
                if (self::isOp($t, $j, '(')) {
                    $depth++;
                } elseif (self::isOp($t, $j, ')')) {
                    $depth--;
                } elseif ($depth === 0 && self::isOp($t, $j, ',')) {
                    $args[] = array_slice($t, $from, $j - $from);
                    $from = $j + 1;
                }
            }
            $args[] = array_slice($t, $from, $close - $from);
            // One argument: the aggregate, as written (its arguments still go through the rules).
            if (count($args) < 2) {
                $out[] = $t[$i];
                continue;
            }
            // The arguments themselves may hold another max or min.
            $args = array_map(fn($a) => self::minMax($a, $my), $args);
            if ($my) {
                // GREATEST(a, b, ...) takes them all; the whitespace before "(" goes with the name.
                // Words, as COALESCE is (rule 3).
                $out[] = [self::WORD, $lower === 'max' ? 'GREATEST' : 'LEAST'];
                $out[] = [self::OP, '('];
                foreach ($args as $k => $a) {
                    if ($k > 0) {
                        $out[] = [self::OP, ','];
                    }
                    array_push($out, ...$a);
                }
                $out[] = [self::OP, ')'];
            } else {
                // odq_greatest of two, nested: the function's "(" once per argument after the first.
                $name = $lower === 'max' ? 'odq_greatest' : 'odq_least';
                for ($k = 1; $k < count($args); $k++) {
                    $out[] = [self::WORD, $name];
                    $out[] = [self::OP, '('];
                }
                array_push($out, ...$args[0]);
                for ($k = 1; $k < count($args); $k++) {
                    $out[] = [self::OP, ','];
                    array_push($out, ...$args[$k]);
                    $out[] = [self::OP, ')'];
                }
            }
            $i = $close;
        }
        return $out;
    }

    // ------------------------------------------------------------------------------------------------------- rule 5

    /*
     * x IS NOT y and x IS y where y is a value (not NULL, TRUE, FALSE, nor DISTINCT FROM): NULL-safe comparisons.
     * MySQL and MariaDB: NOT (x <=> y) and (x <=> y); PostgreSQL: IS DISTINCT FROM and IS NOT DISTINCT FROM.
     */
    private static function isValue(array $t, bool $my): array
    {
        for ($i = 0; $i < count($t); $i++) {
            if (self::upper($t, $i) !== 'IS') {
                continue;
            }
            $j = self::nextSig($t, $i + 1);
            $not = self::upper($t, $j) === 'NOT';
            $k = $not ? self::nextSig($t, $j + 1) : $j;
            // IS NULL, IS NOT NULL, IS TRUE, IS DISTINCT FROM: as written everywhere.
            if (in_array(self::upper($t, $k), ['NULL', 'TRUE', 'FALSE', 'DISTINCT'], true) || !isset($t[$k])) {
                continue;
            }
            if (!$my) {
                // From IS to NOT (or IS alone): PostgreSQL's own words; the operands stay where they are.
                $last = $not ? $j : $i;
                array_splice($t, $i, $last - $i + 1, [self::gen($not ? 'IS DISTINCT FROM' : 'IS NOT DISTINCT FROM')]);
                continue;
            }
            // MySQL: the operands on both sides, then NOT (x <=> y) in their place. An operand with an arithmetic operator
            // or || beside it (x IS NOT y + 1: SQLite reads y + 1) would change what the statement means: refused.
            $leftEnd = self::prevSig($t, $i - 1);
            $leftStart = self::operandStart($t, $leftEnd);
            $rightEnd = self::operandEnd($t, $k);
            if (self::isArithmetic($t, self::prevSig($t, $leftStart - 1)) || self::isArithmetic($t, self::nextSig($t, $rightEnd + 1))) {
                throw new OdqSqlRefused('is_operand', $my ? 'mysql' : 'pgsql');
            }
            $left = array_slice($t, $leftStart, $leftEnd - $leftStart + 1);
            $right = array_slice($t, $k, $rightEnd - $k + 1);
            $new = array_merge([self::gen($not ? 'NOT (' : '(')], $left, [self::gen(' <=> ')], $right, [self::gen(')')]);
            array_splice($t, $leftStart, $rightEnd - $leftStart + 1, $new);
            // Past what was written (its own tokens are done).
            $i = $leftStart + count($new) - 1;
        }
        return $t;
    }

    // ------------------------------------------------------------------------------------------------------- rule 6

    /*
     * CAST(x AS INTEGER) by SQLite's rule for text (the leading digits, else 0; NULL stays NULL), which MySQL's own cast
     * refuses in strict mode and PostgreSQL's refuses for any text that is no whole number: on MySQL and MariaDB a CASE that
     * takes the leading digits by a pattern (MariaDB's REGEXP_SUBSTR gives '' where MySQL's gives NULL: both become '0'),
     * on PostgreSQL odq_int(x). CAST(x AS TEXT) is AS CHAR on MySQL; AS REAL is DOUBLE there and DOUBLE PRECISION on
     * PostgreSQL (whose REAL has 4 bytes).
     */
    private static function casts(array $t, string $dialect): array
    {
        $my = $dialect !== 'pgsql';
        for ($i = 0; $i < count($t); $i++) {
            if (self::upper($t, $i) !== 'CAST') {
                continue;
            }
            $open = self::nextSig($t, $i + 1);
            if (!self::isOp($t, $open, '(')) {
                continue;
            }
            $close = self::closing($t, $open);
            // The AS at the cast's own depth, and the type after it.
            $as = -1;
            $depth = 0;
            for ($j = $open + 1; $j < $close; $j++) {
                if (self::isOp($t, $j, '(')) {
                    $depth++;
                } elseif (self::isOp($t, $j, ')')) {
                    $depth--;
                } elseif ($depth === 0 && self::upper($t, $j) === 'AS') {
                    $as = $j;
                }
            }
            $type = $as < 0 ? -1 : self::nextSig($t, $as + 1);
            $name = $type < 0 ? '' : self::upper($t, $type);
            if ($name === 'TEXT' && $my) {
                $t[$type] = self::gen('CHAR');
                continue;
            }
            if ($name === 'REAL') {
                $t[$type] = self::gen($my ? 'DOUBLE' : 'DOUBLE PRECISION');
                continue;
            }
            // Only one word after AS and nothing else before the ")" (CAST(x AS INTEGER)).
            if ($name !== 'INTEGER' || self::nextSig($t, $type + 1) !== $close) {
                continue;
            }
            // The operand, its own casts rendered first (CAST(CAST(x AS INTEGER) AS INTEGER)).
            $x = self::casts(self::trimmed($t, $open + 1, $as - 1), $dialect);
            if ($my) {
                // The operand is written twice: a ? parameter would then take two values.
                foreach ($x as $tok) {
                    if ($tok[0] === self::PARAM && $tok[1][0] === '?') {
                        throw new OdqSqlRefused('cast_param', $dialect);
                    }
                }
                $new = array_merge([self::gen('(CASE WHEN (')], $x, [self::gen(') IS NULL THEN NULL ELSE CAST(COALESCE(NULLIF(REGEXP_SUBSTR(')],
                    $x, [self::gen(", '^[[:space:]]*[-+]?[0-9]+'), ''), '0') AS SIGNED) END)")]);
            } else {
                $new = array_merge([self::gen('odq_int(')], $x, [self::gen(')')]);
            }
            array_splice($t, $i, $close - $i + 1, $new);
            $i += count($new) - 1;
        }
        return $t;
    }

    // ------------------------------------------------------------------------------------------------------- rule 7

    /*
     * x COLLATE NOCASE as an ORDER BY term's collation: SQLite folds ASCII letters to lower case and compares bytes, which
     * a binary order of lower(x) is for the ASCII names these columns hold (accounts' IDs).
     */
    private static function nocase(array $t, string $dialect): array
    {
        $bin = ['mysql' => 'utf8mb4_0900_bin', 'mariadb' => 'utf8mb4_nopad_bin', 'pgsql' => '"C"'][$dialect];
        for ($i = 0; $i < count($t); $i++) {
            $k = self::nextSig($t, $i + 1);
            if (self::upper($t, $i) !== 'COLLATE' || self::upper($t, $k) !== 'NOCASE') {
                continue;
            }
            // The operand before COLLATE (rule 1 refused one outside an ORDER BY); one with an arithmetic operator before it
            // (a || b COLLATE NOCASE: SQLite collates b alone) refused.
            $end = self::prevSig($t, $i - 1);
            $start = self::operandStart($t, $end);
            if (self::isArithmetic($t, self::prevSig($t, $start - 1))) {
                throw new OdqSqlRefused('is_operand', $dialect);
            }
            $new = array_merge([self::gen($dialect === 'pgsql' ? 'lower(' : 'LOWER(')], array_slice($t, $start, $end - $start + 1),
                [self::gen(') COLLATE ' . $bin)]);
            array_splice($t, $start, $k - $start + 1, $new);
            $i = $start + count($new) - 1;
        }
        return $t;
    }

    // ------------------------------------------------------------------------------------------------------- rule 8

    /*
     * The ON CONFLICT clause of an INSERT at the statement's own depth: where it starts (its ON) and ends, its target's
     * columns, whether it updates, where its SET's assignments start and its WHERE after DO UPDATE starts; null without
     * one.
     */
    private static function conflictClause(array $t): ?array
    {
        $n = count($t);
        $depth = 0;
        for ($i = 0; $i < $n; $i++) {
            if (self::isOp($t, $i, '(')) {
                $depth++;
            } elseif (self::isOp($t, $i, ')')) {
                $depth--;
            }
            $conflict = self::nextSig($t, $i + 1);
            if ($depth !== 0 || self::upper($t, $i) !== 'ON' || self::upper($t, $conflict) !== 'CONFLICT') {
                continue;
            }
            // ON CONFLICT [(target)] DO NOTHING | DO UPDATE SET ... [WHERE ...]
            $j = self::nextSig($t, $conflict + 1);
            $target = null;
            if (self::isOp($t, $j, '(')) {
                $close = self::closing($t, $j);
                $target = [$j, $close];
                $j = self::nextSig($t, $close + 1);
            }
            // DO, then NOTHING or UPDATE SET.
            $what = self::nextSig($t, $j + 1);
            $update = self::upper($t, $what) === 'UPDATE';
            $set = $update ? self::nextSig($t, $what + 1) : -1;
            // The WHERE after DO UPDATE, at the statement's depth.
            $where = null;
            if ($update) {
                $d = 0;
                for ($k = $set + 1; $k < $n; $k++) {
                    if (self::isOp($t, $k, '(')) {
                        $d++;
                    } elseif (self::isOp($t, $k, ')')) {
                        $d--;
                    } elseif ($d === 0 && self::upper($t, $k) === 'WHERE') {
                        $where = $k;
                        break;
                    }
                }
            }
            return ['on' => $i, 'target' => $target, 'do' => $j, 'what' => $what, 'update' => $update, 'set' => $set,
                    'where' => $where, 'end' => self::prevSig($t, $n - 1)];
        }
        return null;
    }

    /*
     * The INSERT's shape: its verb's index, whether it says OR IGNORE or OR REPLACE (or is REPLACE INTO), its table, its
     * column list's range, and whether it inserts one row of VALUES (else several rows or a SELECT).
     */
    private static function insertShape(array $t): ?array
    {
        $verbAt = self::nextSig($t, 0);
        $verb = self::upper($t, $verbAt);
        if ($verb !== 'INSERT' && $verb !== 'REPLACE') {
            return null;
        }
        $or = '';
        $orAt = -1;
        $j = self::nextSig($t, $verbAt + 1);
        // INSERT OR IGNORE / OR REPLACE: the two words after INSERT.
        if ($verb === 'INSERT' && self::upper($t, $j) === 'OR') {
            $orAt = $j;
            $j = self::nextSig($t, $j + 1);
            $or = self::upper($t, $j);
            $j = self::nextSig($t, $j + 1);
        } elseif ($verb === 'REPLACE') {
            $or = 'REPLACE';
        }
        if (self::upper($t, $j) !== 'INTO') {
            return null;
        }
        $tableAt = self::nextSig($t, $j + 1);
        $cols = null;
        $k = self::nextSig($t, $tableAt + 1);
        if (self::isOp($t, $k, '(')) {
            $cols = [$k, self::closing($t, $k)];
            $k = self::nextSig($t, $cols[1] + 1);
        }
        // One row: VALUES (...) and no comma after its ")" before the statement's next clause.
        $one = false;
        $valuesEnd = -1;
        if (self::upper($t, $k) === 'VALUES') {
            $open = self::nextSig($t, $k + 1);
            $valuesEnd = self::closing($t, $open);
            $one = !self::isOp($t, self::nextSig($t, $valuesEnd + 1), ',');
        }
        return ['verb' => $verbAt, 'or' => $or, 'orAt' => $orAt, 'table' => self::nameAt($t, $tableAt), 'tableAt' => $tableAt,
                'cols' => $cols, 'one' => $one, 'valuesEnd' => $valuesEnd];
    }

    /*
     * INSERT OR IGNORE, INSERT OR REPLACE, REPLACE INTO and SQLite's upsert, as each dialect has them.
     *   MySQL, MariaDB: insert-if-absent of one row is the plain INSERT marked /* odq-ignore *\/ (the layer takes a
     *   duplicate key as the ignored row, 0 changed, as SQLite counts it: ON DUPLICATE KEY UPDATE k = k counts 1, and
     *   INSERT IGNORE swallows other errors too); of several rows INSERT IGNORE marked /* odq-ignore-many *\/ (the layer
     *   refuses it when a warning other than a duplicate came); OR REPLACE is REPLACE; DO UPDATE SET is ON DUPLICATE KEY
     *   UPDATE with the new row as odq_new (MySQL's row alias, one row of VALUES) or VALUES(c) (MariaDB, and a SELECT).
     *   PostgreSQL: OR IGNORE is ON CONFLICT DO NOTHING; OR REPLACE is ON CONFLICT on the table's key DO UPDATE SET every
     *   other column (the listed ones to the new row's values, the rest to their defaults, as SQLite's new row has them).
     */
    private static function insertForms(array $t, string $dialect): array
    {
        $shape = self::insertShape($t);
        if ($shape === null) {
            return $t;
        }
        $my = $dialect !== 'pgsql';
        $conflict = self::conflictClause($t);
        $ignore = $shape['or'] === 'IGNORE' || ($conflict !== null && !$conflict['update']);
        if ($my) {
            if ($shape['or'] === 'REPLACE') {
                // INSERT OR REPLACE INTO: REPLACE INTO, the same delete and insert.
                if ($shape['orAt'] >= 0) {
                    $replaceAt = self::nextSig($t, $shape['orAt'] + 1);
                    array_splice($t, $shape['verb'], $replaceAt - $shape['verb'] + 1, [self::gen('REPLACE')]);
                }
                return $t;
            }
            if ($conflict !== null && $conflict['update']) {
                // DO UPDATE SET a = excluded.a: the new row by its alias (MySQL, one row of VALUES) or VALUES(a).
                $alias = $dialect === 'mysql' && $shape['one'];
                $out = [];
                $n = count($t);
                for ($i = 0; $i < $n; $i++) {
                    // excluded.c after the SET: odq_new.c, or VALUES(c); c stays a name (rule 10 quotes a reserved one).
                    if ($i > $conflict['set'] && $t[$i][0] === self::WORD && strtolower($t[$i][1]) === 'excluded'
                        && self::isOp($t, $i + 1, '.') && isset($t[$i + 2])
                        && in_array($t[$i + 2][0], [self::WORD, self::QID, self::BQ], true)) {
                        if ($alias) {
                            array_push($out, self::gen('odq_new'), $t[$i + 1], $t[$i + 2]);
                        } else {
                            array_push($out, self::gen('VALUES('), $t[$i + 2], self::gen(')'));
                        }
                        $i += 2;
                        continue;
                    }
                    $out[] = $t[$i];
                }
                // ON CONFLICT (k) DO UPDATE SET becomes ON DUPLICATE KEY UPDATE (the whitespace before ON stays); the
                // clause starts where it did, after the row of VALUES, so that index still holds for the alias.
                array_splice($out, $conflict['on'], $conflict['set'] - $conflict['on'] + 1, [self::gen('ON DUPLICATE KEY UPDATE')]);
                if ($alias) {
                    // The alias right after the row of VALUES.
                    array_splice($out, $shape['valuesEnd'] + 1, 0, [self::gen(' AS odq_new')]);
                }
                return $out;
            }
            if ($ignore) {
                if ($conflict !== null) {
                    // ON CONFLICT ... DO NOTHING goes, with the whitespace before it.
                    $from = self::prevSig($t, $conflict['on'] - 1) + 1;
                    array_splice($t, $from, $conflict['end'] - $from + 1);
                }
                if ($shape['orAt'] >= 0) {
                    // OR IGNORE goes, with the whitespace before it.
                    $ignoreAt = self::nextSig($t, $shape['orAt'] + 1);
                    array_splice($t, $shape['verb'] + 1, $ignoreAt - $shape['verb']);
                }
                // The mark after the statement's last word (no colon in it: a parser that does not skip comments would
                // take ":ignore" for a parameter).
                if ($shape['one']) {
                    // One row: the plain INSERT, a duplicate key taken by the layer.
                    array_splice($t, self::statementEnd($t) + 1, 0, [self::gen(' /* odq-ignore */')]);
                } else {
                    // Several rows: INSERT IGNORE, its warnings read by the layer.
                    array_splice($t, $shape['verb'] + 1, 0, [self::gen(' IGNORE')]);
                    array_splice($t, self::statementEnd($t) + 1, 0, [self::gen(' /* odq-ignore-many */')]);
                }
            }
            return $t;
        }
        // PostgreSQL.
        if ($shape['or'] === 'IGNORE') {
            // INSERT OR IGNORE INTO: INSERT INTO ... ON CONFLICT DO NOTHING at the end.
            $ignoreAt = self::nextSig($t, $shape['orAt'] + 1);
            array_splice($t, $shape['verb'] + 1, $ignoreAt - $shape['verb']);
            array_splice($t, self::statementEnd($t) + 1, 0, [self::gen(' ON CONFLICT DO NOTHING')]);
            return $t;
        }
        if ($shape['or'] === 'REPLACE') {
            // The table's key from the schema, and the columns listed.
            $table = $shape['table'] !== null ? OdqSchema::main()->table($shape['table']) : null;
            if ($table === null || !$table['primary'] || $shape['cols'] === null || $conflict !== null) {
                throw new OdqSqlRefused('replace_table', $dialect);
            }
            [$a, $b] = $shape['cols'];
            $listed = [];
            for ($k = $a + 1; $k < $b; $k++) {
                if (in_array($t[$k][0], [self::WORD, self::QID, self::BQ], true)) {
                    $listed[] = self::nameAt($t, $k);
                }
            }
            // The key's own columns are not set; every other column is: the listed ones to the new row's, the rest to
            // their defaults (the rowid of the other databases and the MySQL-only columns are no column of SQLite's row).
            $sets = [];
            foreach ($table['columns'] as $col) {
                if (in_array($col['name'], $table['primary'], true) || !OdqSchema::onDialect($col, 'pgsql')
                    || $col['type'] === 'rowid') {
                    continue;
                }
                $sets[] = in_array($col['name'], $listed, true) ? [$col['name'], 'excluded'] : [$col['name'], 'DEFAULT'];
            }
            $tail = [self::gen(' ON CONFLICT (')];
            foreach ($table['primary'] as $k => $p) {
                if ($k > 0) {
                    $tail[] = self::gen(', ');
                }
                // The names as words: rule 10 quotes a mixed-case one.
                $tail[] = [self::WORD, $p];
            }
            if (!$sets) {
                $tail[] = self::gen(') DO NOTHING');
            } else {
                $tail[] = self::gen(') DO UPDATE SET ');
                foreach ($sets as $k => [$c, $v]) {
                    if ($k > 0) {
                        $tail[] = self::gen(', ');
                    }
                    $tail[] = [self::WORD, $c];
                    $tail[] = self::gen(' = ');
                    if ($v === 'excluded') {
                        $tail[] = self::gen('excluded.');
                        $tail[] = [self::WORD, $c];
                    } else {
                        $tail[] = self::gen('DEFAULT');
                    }
                }
            }
            // INSERT OR REPLACE (or REPLACE) INTO: INSERT INTO, the clause at the end.
            if ($shape['orAt'] >= 0) {
                $replaceAt = self::nextSig($t, $shape['orAt'] + 1);
                array_splice($t, $shape['verb'] + 1, $replaceAt - $shape['verb']);
            } else {
                $t[$shape['verb']] = self::gen('INSERT');
            }
            array_splice($t, self::statementEnd($t) + 1, 0, $tail);
            return $t;
        }
        // SQLite's upsert is PostgreSQL's: as written.
        return $t;
    }

    // ------------------------------------------------------------------------------------------------------- rule 9

    /*
     * PostgreSQL puts NULLs last going up and first going down; SQLite the other way: every ORDER BY term that does not
     * say gets SQLite's place for them (NULLS LAST after DESC, else NULLS FIRST), right after its last word. The indexes
     * are made NULLS FIRST, so that both directions still read them.
     */
    private static function nullsOrder(array $t): array
    {
        // From the term that ends last back, so that every other range stays right (a term may hold a subquery's terms).
        $terms = self::orderTerms($t);
        usort($terms, fn($x, $y) => $y[1] <=> $x[1]);
        foreach ($terms as [$a, $b]) {
            $last = self::prevSig($t, $b);
            if ($last < $a) {
                continue;
            }
            // A term that says where its NULLs go keeps it.
            $says = false;
            for ($k = $a; $k <= $last; $k++) {
                if (self::upper($t, $k) === 'NULLS') {
                    $says = true;
                }
            }
            if ($says) {
                continue;
            }
            array_splice($t, $last + 1, 0, [self::gen(self::upper($t, $last) === 'DESC' ? ' NULLS LAST' : ' NULLS FIRST')]);
        }
        return $t;
    }

    // ------------------------------------------------------------------------------------------------------ rule 10

    /*
     * Names: on MySQL and MariaDB the reserved ones among the schema's, as the code writes them (lower case), in backticks,
     * and a name in double quotes in backticks (without ANSI_QUOTES "x" is a string there); on PostgreSQL every word with
     * both small and capital letters in double quotes (it folds unquoted names to lower case; the schema keeps the code's
     * case), and a backticked name in double quotes.
     */
    private static function names(array $t, bool $my): array
    {
        foreach ($t as $i => [$type, $text]) {
            if ($my && $type === self::WORD && in_array($text, self::MYSQL_RESERVED, true)) {
                $t[$i] = [self::GEN, '`' . $text . '`'];
            } elseif ($my && $type === self::QID) {
                // "a""b" is the name a"b: in backticks, a backtick in it doubled.
                $name = str_replace('""', '"', substr($text, 1, -1));
                $t[$i] = [self::GEN, '`' . str_replace('`', '``', $name) . '`'];
            } elseif (!$my && $type === self::WORD && preg_match('/[a-z]/', $text) && preg_match('/[A-Z]/', $text)) {
                $t[$i] = [self::GEN, '"' . $text . '"'];
            } elseif (!$my && $type === self::BQ) {
                $name = str_replace('``', '`', substr($text, 1, -1));
                $t[$i] = [self::GEN, '"' . str_replace('"', '""', $name) . '"'];
            }
        }
        return $t;
    }
}
