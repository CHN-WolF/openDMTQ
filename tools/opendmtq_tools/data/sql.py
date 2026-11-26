"""The statement rewriter: the code keeps writing SQLite's SQL, and on MySQL, MariaDB and PostgreSQL the data layer runs
each statement through render() first, which turns the handful of SQLite forms that have no portable spelling into the
dialect's own. On SQLite nothing is rendered: the layer runs the text as written.

The PHP layer's OdqSql (server/game/src/data/sql.php) rule for rule, token for token: server/schema/corpus.json holds
what both must render for every statement of the code and for the rules' edges, and both languages' tests compare with
it byte for byte. A change here is a change there, then the corpus made again (python3 .github/sqlscan.py --write).

It works on tokens (string literals, quoted names, parameters, words, numbers, the code's {pieces}), never on a
statement's meaning: the forms that need a column's type or a statement's purpose are written portably by hand at the
call site, and the ones it cannot render it refuses (Refused, with the rule's short name), so that a test sees them.

The rules, in the order they run (each a pass over the tokens; text a rule writes is never read again by a later one,
but the function names rules 3 and 4 write, which stay words: an operand of rules 5 and 7 takes such a call whole):
  1. refusals: PRAGMA, sqlite_master, transactions written as SQL, schema statements (but a temporary table), ATTACH,
     VACUUM, COLLATE NOCASE outside an ORDER BY; a derived table without a name (all three); on MySQL and MariaDB a
     LIMIT inside IN (...), an UPDATE or DELETE whose subquery reads its own table outside a derived table, and an
     upsert's DO UPDATE ... WHERE.
 1b. an upsert's DO UPDATE SET: a name of the new row there qualified by the table (MySQL with one row of VALUES,
     PostgreSQL), where the new row's names make it ambiguous; on the code's own tokens, before any rule writes.
  2. CREATE TEMP TABLE: TEMPORARY on MySQL and MariaDB.
  3. ifnull( as COALESCE(.
  4. max(a, b) and min(a, b) of two values or more: GREATEST and LEAST on MySQL and MariaDB (NULL when one is NULL, as
     SQLite's), odq_greatest and odq_least on PostgreSQL (functions of the schema: its own GREATEST skips NULLs).
  5. x IS [NOT] y, y no NULL, TRUE, FALSE or DISTINCT: (x <=> y) and NOT (x <=> y) on MySQL and MariaDB (refused when
     an arithmetic operator or || stands beside x or y), IS NOT DISTINCT FROM and IS DISTINCT FROM on PostgreSQL.
  6. CAST(x AS INTEGER) by SQLite's rule (the leading digits, else 0); CAST(x AS TEXT) and AS REAL as each spells them.
  7. x COLLATE NOCASE in an ORDER BY as a binary order of lower(x) (refused after an arithmetic operator or ||).
  8. INSERT OR IGNORE, INSERT OR REPLACE and SQLite's upsert (ON CONFLICT) as each dialect's.
  9. PostgreSQL: NULLS FIRST or NULLS LAST on every ORDER BY term without one, where SQLite puts NULLs.
 10. names: MySQL's reserved ones among the schema's (before, by, key, keys) and a double-quoted name in backticks;
     PostgreSQL's mixed-case ones (every such word in the code's SQL is a schema name) and a backticked one in double
     quotes.
"""

import functools

# The dialects the rewriter knows (SQLite is never rewritten).
DIALECTS = ("sqlite", "mysql", "mariadb", "pgsql")

# Token kinds: string literal, double-quoted name, backticked name, the code's {piece}, comment, parameter, word, number,
# whitespace, any other character (an operator), and text a rule wrote (never touched again).
STR, QID, BQ, PIECE, CMT, PARAM, WORD, NUM, WS, OP, GEN = ("str", "qid", "bq", "piece", "cmt", "param", "word", "num",
                                                           "ws", "op", "gen")

# The names MySQL and MariaDB refuse unquoted among the schema's 101 names and aliases, as the code writes
# them: in lower case (its keywords are in capitals).
MYSQL_RESERVED = ("before", "by", "key", "keys")

# The binary collations that compare text byte for byte with no padding, as SQLite's NOCASE compares its folded letters.
BINARY_COLLATION = {"mysql": "utf8mb4_0900_bin", "mariadb": "utf8mb4_nopad_bin", "pgsql": '"C"'}

# The words that end an ORDER BY clause at its own depth (and a window's frame), besides a closing parenthesis.
ORDER_END = ("LIMIT", "OFFSET", "FETCH", "FOR", "UNION", "EXCEPT", "INTERSECT", "WINDOW", "ROWS", "RANGE", "GROUPS")

# Words after a derived table's closing parenthesis that are no name of it (the next clause or a join).
NOT_ALIAS = ("WHERE", "GROUP", "ORDER", "LIMIT", "ON", "USING", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "CROSS",
             "NATURAL", "FULL", "UNION", "EXCEPT", "INTERSECT", "HAVING", "WINDOW", "OFFSET", "SET", "VALUES", "SELECT")

# Words before a "(" that make it a plain group, not a function's arguments (for the operand before IS or COLLATE).
NOT_FUNCTION = ("AND", "OR", "NOT", "WHERE", "ON", "WHEN", "THEN", "ELSE", "IN", "IS", "SELECT", "BY", "SET", "AS", "CASE",
                "VALUES", "FROM", "JOIN", "HAVING", "BETWEEN", "LIKE", "EXISTS", "USING", "LIMIT", "OFFSET", "DISTINCT",
                "ALL", "ANY", "SOME", "UNION", "RETURN")

# The words that set the clause a depth is in back to none (a comma after them lists no tables).
CLAUSE_ENDS = ("WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "WINDOW", "UNION", "EXCEPT", "INTERSECT", "ON", "USING", "SET",
               "VALUES", "SELECT")

# ASCII's capitals to small letters and nothing else (PHP's strtolower: a name's other letters stay as they are).
ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

# The two-character operators the tokenizer keeps whole.
TWO_CHAR_OPS = ("<=", ">=", "<>", "!=", "==", "||", "<<", ">>")

# The operators that bind tighter than IS and looser than COLLATE: an operand beside one is no operand a rule may move
# alone (x IS NOT y + 1 is x IS NOT (y + 1) to SQLite; a || b COLLATE NOCASE collates b alone).
ARITHMETIC = ("+", "-", "*", "/", "%", "||", "&", "|", "<<", ">>", "~")

# The six ASCII whitespace characters (never a Unicode space: the PHP layer counts the same ones).
SPACES = " \t\n\r\f\v"

# MySQL's insert-if-absent marks, right after the statement's last word, which the data layer reads (db.py) and takes
# off before it sends the statement: one row, a plain INSERT whose duplicate key (1062) is the ignored row; several
# rows, INSERT IGNORE whose warnings other than 1062 fail the statement. No colon in them: a parameter parser that does
# not skip comments would take ":ignore" for a parameter.
IGNORE_ONE = " /* odq-ignore */"
IGNORE_MANY = " /* odq-ignore-many */"

# MySQL's form of SQLite's integer cast, around the operand written twice: the leading digits of the text (after any
# whitespace and a sign), else '0', made SIGNED, and NULL kept (never an error in strict mode; MariaDB's
# REGEXP_SUBSTR gives '' where nothing matches and MySQL's NULL: both become '0').
MYSQL_CAST = ("(CASE WHEN (", ") IS NULL THEN NULL ELSE CAST(COALESCE(NULLIF(REGEXP_SUBSTR(",
              ", '^[[:space:]]*[-+]?[0-9]+'), ''), '0') AS SIGNED) END)")


class Refused(ValueError):
    """A statement the rewriter cannot render for a dialect: why names the rule (pragma, ddl, upsert_where, ...), the
    same name in PHP and Python (the corpus records it)."""

    def __init__(self, why, dialect):
        # The message says which rule and which dialect, for a log line.
        super().__init__(f"the statement has no {dialect} form ({why}): give the call site a portable one")
        self.why = why
        self.code = why
        self.dialect = dialect


# ------------------------------------------------------------------------------------------------------------ tokens

def word_start(c):
    """The first character of a word: an ASCII letter or _."""
    return "a" <= c <= "z" or "A" <= c <= "Z" or c == "_"


def word_char(c):
    """A character inside a word: an ASCII letter, a digit or _."""
    return word_start(c) or "0" <= c <= "9"


def digit(c):
    """An ASCII digit (never another script's: PHP's ctype_digit reads bytes)."""
    return "0" <= c <= "9"


def tokens(text):
    """The statement's tokens as (kind, text) pairs, whose texts joined are the statement exactly: strings in single
    quotes with '' inside, names in double quotes ("" inside) or backticks, {pieces} with their braces nested (the
    scanner's stand-in for what the code puts in: one opaque token), -- and block comments, :name and ? parameters, words
    of ASCII letters, digits and _, numbers, runs of the six ASCII spaces, then one character as an operator (<=, >=,
    <>, !=, ==, ||, <<, >> as one)."""
    out = []
    n = len(text)
    # The scan's place: each branch below takes one token from here and moves past it.
    i = 0
    while i < n:
        c = text[i]
        # The next character, or '' at the end.
        d = text[i + 1] if i + 1 < n else ""
        if c in "'\"`":
            # A quoted run: to the next lone quote of its kind (doubled is one inside), or to the end.
            j = i + 1
            while j < n:
                if text[j] == c:
                    # A doubled quote is part of the text; a single one closes it.
                    if j + 1 < n and text[j + 1] == c:
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            # The quote's kind says the token's: a text, a quoted name, a backticked name.
            out.append((STR if c == "'" else QID if c == '"' else BQ, text[i:j]))
            i = j
        elif c == "{":
            # A piece the code puts in ({$filter}, {PLAYER_ROWS}): to its closing brace, braces nested, or the end.
            depth = 0
            j = i
            while j < n:
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            out.append((PIECE, text[i:j]))
            i = j
        elif c == "-" and d == "-":
            # A comment to the end of its line (the line's end is whitespace, not the comment's).
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append((CMT, text[i:j]))
            i = j
        elif c == "/" and d == "*":
            # A block comment, to its end or the statement's.
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append((CMT, text[i:j]))
            i = j
        elif c == ":" and d != "" and word_start(d):
            # :name, as PDO and the Python layer take it.
            j = i + 2
            while j < n and word_char(text[j]):
                j += 1
            out.append((PARAM, text[i:j]))
            i = j
        elif c == "?":
            # ? (with SQLite's optional number after it).
            j = i + 1
            while j < n and digit(text[j]):
                j += 1
            out.append((PARAM, text[i:j]))
            i = j
        elif word_start(c):
            # A word: a keyword, a name, a function.
            j = i + 1
            while j < n and word_char(text[j]):
                j += 1
            out.append((WORD, text[i:j]))
            i = j
        elif digit(c):
            # A number: digits, a fraction, an exponent (only when digits follow its e).
            j = i + 1
            while j < n and digit(text[j]):
                j += 1
            if j + 1 < n and text[j] == "." and digit(text[j + 1]):
                j += 2
                while j < n and digit(text[j]):
                    j += 1
            if j < n and text[j] in "eE":
                # The exponent's sign, then at least one digit; without them the e starts a word.
                k = j + 2 if j + 1 < n and text[j + 1] in "+-" else j + 1
                if k < n and digit(text[k]):
                    j = k + 1
                    while j < n and digit(text[j]):
                        j += 1
            out.append((NUM, text[i:j]))
            i = j
        elif c in SPACES:
            # A run of space, tab, newline, carriage return, form feed and vertical tab.
            j = i + 1
            while j < n and text[j] in SPACES:
                j += 1
            out.append((WS, text[i:j]))
            i = j
        else:
            # An operator: the two-character ones whole, anything else one character.
            size = 2 if c + d in TWO_CHAR_OPS else 1
            out.append((OP, text[i:i + size]))
            i += size
    return out


# ------------------------------------------------------------------------------------------------------------ helpers

def next_sig(t, i):
    """The index of the first token at or after i that is not whitespace or a comment (len(t) at the end)."""
    while i < len(t) and t[i][0] in (WS, CMT):
        i += 1
    return i


def prev_sig(t, i):
    """The index of the last token at or before i that is not whitespace or a comment (-1 at the start)."""
    while i >= 0 and t[i][0] in (WS, CMT):
        i -= 1
    return i


def upper(t, i):
    """Token i's text in capitals when it is a word, else '' (keywords are matched by this, whatever their case)."""
    return t[i][1].upper() if 0 <= i < len(t) and t[i][0] == WORD else ""


def is_op(t, i, op):
    """True when token i is the operator op."""
    return 0 <= i < len(t) and t[i][0] == OP and t[i][1] == op


def closing(t, open_at):
    """The index of the ")" that closes the "(" at open_at, or len(t) when nothing closes it."""
    depth = 0
    for j in range(open_at, len(t)):
        if is_op(t, j, "("):
            depth += 1
        elif is_op(t, j, ")"):
            depth -= 1
            if depth == 0:
                return j
    return len(t)


def opening(t, close_at):
    """The index of the "(" that the ")" at close_at closes, or -1."""
    depth = 0
    for j in range(close_at, -1, -1):
        if is_op(t, j, ")"):
            depth += 1
        elif is_op(t, j, "("):
            depth -= 1
            if depth == 0:
                return j
    return -1


def statement_end(t):
    """The statement's last token that is not whitespace, a comment or a closing ";" (a clause added goes after it)."""
    end = prev_sig(t, len(t) - 1)
    return prev_sig(t, end - 1) if is_op(t, end, ";") else end


def is_arithmetic(t, i):
    """True when token i is an arithmetic operator or ||, which binds tighter than IS and looser than COLLATE."""
    # i is -1 where nothing comes before (prev_sig): no token, no operator (a list's t[-1] would be its last).
    return 0 <= i < len(t) and t[i][0] == OP and t[i][1] in ARITHMETIC


def gen(text):
    """A token a rule writes: text no later rule reads or changes."""
    return (GEN, text)


def trimmed(t, a, b):
    """The tokens a to b (both included) with the whitespace and comments at both ends left out."""
    a = next_sig(t, a)
    b = prev_sig(t, b)
    return t[a:b + 1] if a <= b else []


def name_at(t, i):
    """The name at token i (a word, or a quoted one without its quotes), or None."""
    if not 0 <= i < len(t):
        return None
    kind, text = t[i]
    if kind == WORD:
        return text
    # "Play" or `Play`: the name inside.
    if kind in (QID, BQ):
        return text[1:-1]
    return None


def operand_start(t, end):
    """The start of the operand that ends at token end (going back): a parenthesised group with the function name before
    it, or a word, quoted name, parameter, literal or piece with the names before it joined by dots (a.b.c)."""
    if is_op(t, end, ")"):
        # A group: its "(", and a function's name right before it (whitespace between allowed).
        open_at = opening(t, end)
        before = prev_sig(t, open_at - 1)
        if before >= 0 and t[before][0] == WORD and t[before][1].upper() not in NOT_FUNCTION:
            return before
        return open_at
    # A name and the qualifiers before it: a.b is "a", ".", "b".
    start = end
    while start >= 2 and is_op(t, start - 1, ".") and t[start - 2][0] in (WORD, QID, BQ, PIECE):
        start -= 2
    return start


def operand_end(t, start):
    """The end of the operand that starts at token start (going forward): a group, a function call, a qualified name, a
    signed number, or one token."""
    if is_op(t, start, "("):
        return closing(t, start)
    # A minus or plus before a number or a parameter.
    if (is_op(t, start, "-") or is_op(t, start, "+")) and start + 1 < len(t) and t[start + 1][0] in (NUM, PARAM):
        return start + 1
    if start < len(t) and t[start][0] in (WORD, QID, BQ, PIECE):
        # A function call: the name, then its parenthesised arguments (whitespace between allowed).
        after = next_sig(t, start + 1)
        if t[start][0] == WORD and is_op(t, after, "("):
            return closing(t, after)
        # a.b.c: the dotted names after it.
        end = start
        while is_op(t, end + 1, ".") and end + 2 < len(t) and t[end + 2][0] in (WORD, QID, BQ, PIECE):
            end += 2
        return end
    return start


def order_terms(t):
    """The ORDER BY terms of the statement, as (first, last) token ranges: after ORDER BY, split by commas at the clause's
    depth, to a ")" closing that depth, a ";", the statement's end, or a word that ends the clause."""
    n = len(t)
    terms = []
    for i in range(n):
        # ORDER BY: its terms start after BY.
        if upper(t, i) != "ORDER" or upper(t, next_sig(t, i + 1)) != "BY":
            continue
        by = next_sig(t, i + 1)
        # The first term starts right after BY; depth counts the term's own parentheses.
        start = by + 1
        depth = 0
        for j in range(by + 1, n + 1):
            # The clause ends at the statement's end, at a ")" closing its own depth, at ";" or at its next clause.
            end = j == n or (depth == 0 and (is_op(t, j, ")") or is_op(t, j, ";") or upper(t, j) in ORDER_END))
            if end or (depth == 0 and is_op(t, j, ",")):
                # A term: from after BY or a comma to before this token.
                terms.append((start, j - 1))
                start = j + 1
                if end:
                    break
                continue
            if is_op(t, j, "("):
                depth += 1
            elif is_op(t, j, ")"):
                depth -= 1
    return terms


def in_order(terms, i):
    """True when token i is inside one of the ORDER BY terms."""
    return any(a <= i <= b for a, b in terms)


def verb_at(t):
    """The verb of tokens t (SELECT, INSERT, UPDATE, DELETE, REPLACE, ...) and its index: the first word past whitespace
    and comments, and after a WITH the first of those at the statement's own depth (the CTEs' own SELECTs are inside
    parentheses). ("", -1) for none."""
    i = next_sig(t, 0)
    word = upper(t, i)
    if word != "WITH":
        return word, (i if word else -1)
    depth = 0
    for j in range(i + 1, len(t)):
        if is_op(t, j, "("):
            depth += 1
        elif is_op(t, j, ")"):
            depth -= 1
        elif depth == 0 and upper(t, j) in ("SELECT", "INSERT", "UPDATE", "DELETE", "REPLACE"):
            return upper(t, j), j
    # A WITH that leads to no verb of these (a fragment): WITH itself.
    return "WITH", i


@functools.lru_cache(maxsize=4096)
def verb(text):
    """A statement's verb, as verb_at() reads it (a comment or a WITH before it too), and its token's index. The code's
    statements are constants: each is read once."""
    return verb_at(tokens(text))


def is_write(text):
    """True for a statement that writes (INSERT, UPDATE, DELETE, REPLACE), by its verb: a lone one runs under the global
    guard on a network database, and changes() counts it (the PHP layer's OdqSql::isWrite)."""
    return verb(text)[0] in ("INSERT", "UPDATE", "DELETE", "REPLACE")


@functools.lru_cache(maxsize=4096)
def values_rows(text):
    """How many rows an INSERT or REPLACE of VALUES inserts (its tuples at the statement's depth after VALUES), or None
    for one that takes them from a SELECT, or for no INSERT: what MySQL's counts of an upsert of several rows, and the
    id of an INSERT of several, are read against."""
    t = tokens(text)
    word, i = verb_at(t)
    if word not in ("INSERT", "REPLACE"):
        return None
    depth = 0
    for j in range(i + 1, len(t)):
        if is_op(t, j, "("):
            depth += 1
        elif is_op(t, j, ")"):
            depth -= 1
        elif depth == 0 and upper(t, j) in ("SELECT", "WITH"):
            return None
        elif depth == 0 and upper(t, j) == "VALUES":
            # The tuples: each "(" at this depth, one after another, separated by commas.
            rows = 0
            k = next_sig(t, j + 1)
            while is_op(t, k, "("):
                rows += 1
                k = next_sig(t, closing(t, k) + 1)
                if not is_op(t, k, ","):
                    break
                k = next_sig(t, k + 1)
            return rows
    return None


def changed_table(text):
    """The table a statement changes (INSERT, UPDATE, DELETE, REPLACE and their table), or None for a statement that
    changes none: the rankings' change number rises after a change of PlayLog, Play or Member (db.py)."""
    t = tokens(text)
    # Its verb, after a WITH too (WITH k AS (...) DELETE FROM Play ...).
    word, i = verb_at(t)
    # INSERT [OR x] INTO t, REPLACE INTO t: the word after INTO.
    if word in ("INSERT", "REPLACE"):
        for j in range(i + 1, len(t)):
            if upper(t, j) == "INTO":
                return name_at(t, next_sig(t, j + 1))
        return None
    # UPDATE [OR x] t: the word after UPDATE (and its OR clause).
    if word == "UPDATE":
        j = next_sig(t, i + 1)
        if upper(t, j) == "OR":
            j = next_sig(t, next_sig(t, j + 1) + 1)
        return name_at(t, j)
    # DELETE FROM t.
    if word == "DELETE":
        j = next_sig(t, i + 1)
        return name_at(t, next_sig(t, j + 1)) if upper(t, j) == "FROM" else None
    return None


# ------------------------------------------------------------------------------------------------------------ rule 1

def refusals(t, dialect):
    """The forms no dialect but SQLite's runs, and the ones this rewriter cannot render: raised as Refused."""
    my = dialect != "pgsql"
    first = next_sig(t, 0)
    verb = upper(t, first)
    # SQLite's own statements: its settings, its transactions written as SQL (the layer's write() takes their place), its
    # other files, its rebuild.
    if verb == "PRAGMA":
        raise Refused("pragma", dialect)
    if verb in ("BEGIN", "COMMIT", "END", "ROLLBACK", "SAVEPOINT", "RELEASE"):
        raise Refused("transaction", dialect)
    if verb in ("ATTACH", "DETACH"):
        raise Refused("attach", dialect)
    if verb in ("VACUUM", "REINDEX"):
        raise Refused("vacuum", dialect)
    # Schema statements belong to the migrations (MySQL commits a transaction at any of them): only a temporary table.
    if verb == "CREATE" and upper(t, next_sig(t, first + 1)) not in ("TEMP", "TEMPORARY"):
        raise Refused("ddl", dialect)
    if verb in ("ALTER", "DROP"):
        raise Refused("ddl", dialect)
    n = len(t)
    # The paren stack: for each open "(", whether it opens a derived table (a subquery in FROM or JOIN).
    stack = []
    # The clause at each depth: 'from' between FROM and the next clause, so that a comma there lists tables.
    clause = {0: ""}
    # The table an UPDATE or a DELETE writes, for MySQL's refusal of a subquery that reads it.
    target = changed_table("".join(x[1] for x in t)) if verb in ("UPDATE", "DELETE") else None
    terms = order_terms(t)
    for i in range(n):
        kind, text = t[i]
        depth = len(stack)
        word = text.upper() if kind == WORD else ""
        # SQLite's catalogue: the schema's version or list stands for it elsewhere.
        if kind == WORD and text.lower() in ("sqlite_master", "sqlite_schema", "sqlite_temp_master", "sqlite_sequence"):
            raise Refused("sqlite_master", dialect)
        # COLLATE NOCASE outside an ORDER BY: the column's own collation compares without case there.
        if word == "COLLATE" and upper(t, next_sig(t, i + 1)) == "NOCASE" and not in_order(terms, i):
            raise Refused("nocase_compare", dialect)
        # The clause each depth is in.
        if word == "FROM":
            clause[depth] = "from"
        elif word in CLAUSE_ENDS:
            clause[depth] = ""
        # MySQL: a subquery reading the table the statement writes, unless through a derived table (materialised).
        if (my and target is not None and depth > 0 and word in ("FROM", "JOIN")
                and name_at(t, next_sig(t, i + 1)) == target and True not in stack):
            raise Refused("own_table", dialect)
        if is_op(t, i, "("):
            before = prev_sig(t, i - 1)
            inside = next_sig(t, i + 1)
            sub = upper(t, inside) in ("SELECT", "WITH") or (inside < n and t[inside][0] == PIECE)
            # A derived table: a subquery right after FROM or JOIN, or after a comma of a FROM list.
            derived = sub and (upper(t, before) in ("FROM", "JOIN")
                               or (is_op(t, before, ",") and clause.get(depth, "") == "from"))
            if derived:
                # Its name: AS name, or a name that is no next clause.
                after = next_sig(t, closing(t, i) + 1)
                named = upper(t, after) == "AS" or (
                    after < n and t[after][0] in (WORD, QID, BQ) and upper(t, after) not in NOT_ALIAS)
                if not named:
                    raise Refused("derived_alias", dialect)
            # MySQL: LIMIT in a subquery of IN, ANY, ALL or SOME (error 1235), at the subquery's own depth.
            if my and sub and upper(t, before) in ("IN", "ANY", "ALL", "SOME"):
                close = closing(t, i)
                d = 0
                for j in range(i + 1, close):
                    if is_op(t, j, "("):
                        d += 1
                    elif is_op(t, j, ")"):
                        d -= 1
                    elif d == 0 and upper(t, j) == "LIMIT":
                        raise Refused("limit_in", dialect)
            stack.append(derived)
            clause[len(stack)] = ""
        elif is_op(t, i, ")"):
            if stack:
                stack.pop()
    # MySQL: an upsert that updates only where something holds (ON DUPLICATE KEY UPDATE has no WHERE).
    if my and verb == "INSERT":
        conflict = conflict_clause(t)
        if conflict is not None and conflict["update"] and conflict["where"] is not None:
            raise Refused("upsert_where", dialect)


# ----------------------------------------------------------------------------------------------------------- rule 1b

def ascii_lower(text):
    """text with its ASCII capitals in small letters and nothing else changed (PHP's strtolower)."""
    return text.translate(ASCII_LOWER)


def upsert_names(t, dialect, schema):
    """An upsert's DO UPDATE SET with the names of the table's row written as the table's. SQLite reads an unqualified
    name there as the row that is there; MySQL's row alias (rule 8, one row of VALUES) holds the INSERT's columns, and
    PostgreSQL's excluded every column of the table, so such a name is ambiguous on both (MySQL 1052, PostgreSQL 42702).
    MariaDB's and MySQL's VALUES(c) have no second row in scope. Untouched: an assignment's target (SET's targets are
    the table's own), a name after or before a ".", a call (a name before "("), a subquery's names (its own tables
    first), and what follows RETURNING."""
    if dialect == "mariadb":
        return t
    shape = insert_shape(t)
    conflict = conflict_clause(t) if shape is not None else None
    # An upsert that updates, and on MySQL one with the alias.
    if conflict is None or not conflict["update"] or (dialect == "mysql" and not shape["one"]):
        return t
    # The new row's names: the INSERT's columns, and every column of the table where the new row has them all
    # (PostgreSQL's excluded; MySQL's alias of an INSERT that lists none), as the schema knows the table.
    names = set()
    if shape["cols"] is not None:
        for k in range(shape["cols"][0] + 1, shape["cols"][1]):
            if t[k][0] in (WORD, QID, BQ):
                names.add(ascii_lower(name_at(t, k)))
    table = schema.table(shape["table"]) if schema is not None and shape["table"] is not None else None
    if table is not None and (dialect == "pgsql" or shape["cols"] is None):
        names.update(ascii_lower(c.name) for c in table.columns if c.on(dialect))
    out = []
    n = len(t)
    # The depth of parentheses after SET, the depths a subquery opened, and whether the next name is an assignment's
    # target (after SET, and after each comma at the clause's own depth).
    depth = 0
    sub = set()
    target = True
    k = 0
    while k < n:
        kind = t[k][0]
        if k <= conflict["set"] or kind in (WS, CMT):
            out.append(t[k])
            k += 1
            continue
        if depth == 0 and upper(t, k) == "RETURNING":
            # RETURNING's names are the table's alone: the rest as written.
            return out + t[k:]
        if is_op(t, k, "("):
            if target:
                # SET (a, b) = ...: the targets' list, as written.
                close = closing(t, k)
                out += t[k:close + 1]
                k = close + 1
                target = False
                continue
            depth += 1
            # A "(" that a SELECT or a WITH follows opens a subquery.
            if upper(t, next_sig(t, k + 1)) in ("SELECT", "WITH"):
                sub.add(depth)
        elif is_op(t, k, ")"):
            sub.discard(depth)
            depth -= 1
        elif depth == 0 and is_op(t, k, ","):
            target = True
        elif kind in (WORD, QID, BQ):
            if target:
                target = False
            elif (not sub and ascii_lower(name_at(t, k)) in names and not is_op(t, prev_sig(t, k - 1), ".")
                  and not is_op(t, next_sig(t, k + 1), ".") and not is_op(t, next_sig(t, k + 1), "(")):
                # The table as the INSERT names it, then the name.
                out += [t[shape["table_at"]], (OP, "."), t[k]]
                k += 1
                continue
        out.append(t[k])
        k += 1
    return out


# ------------------------------------------------------------------------------------------------------------ rule 2

def temp_table(t, my):
    """CREATE TEMP TABLE: MySQL and MariaDB spell it TEMPORARY."""
    first = next_sig(t, 0)
    nxt = next_sig(t, first + 1)
    if my and upper(t, first) == "CREATE" and upper(t, nxt) == "TEMP":
        t[nxt] = gen("TEMPORARY")
    return t


# ------------------------------------------------------------------------------------------------------------ rule 3

def ifnull(t):
    """ifnull(a, b): COALESCE(a, b) everywhere (PostgreSQL has no ifnull)."""
    for i, tok in enumerate(t):
        if tok[0] == WORD and tok[1].lower() == "ifnull" and is_op(t, next_sig(t, i + 1), "("):
            # A word still (no later rule changes it): an operand before IS or COLLATE takes the call whole.
            t[i] = (WORD, "COALESCE")
    return t


# ------------------------------------------------------------------------------------------------------------ rule 4

def min_max(t, my):
    """Scalar max(a, b, ...) and min(...) (two values or more; the aggregate takes one): GREATEST and LEAST on MySQL and
    MariaDB, odq_greatest and odq_least on PostgreSQL, nested for more than two (max(a, b, c) is
    odq_greatest(odq_greatest(a, b), c))."""
    out = []
    n = len(t)
    i = 0
    while i < n:
        lower = t[i][1].lower() if t[i][0] == WORD else ""
        open_at = next_sig(t, i + 1)
        if lower not in ("max", "min") or not is_op(t, open_at, "("):
            out.append(t[i])
            i += 1
            continue
        # The arguments: token ranges between the commas at the call's own depth.
        close = closing(t, open_at)
        # Each argument's tokens, from after the "(" or a comma to before the next comma at the call's depth.
        args = []
        start = open_at + 1
        depth = 0
        for j in range(open_at + 1, close):
            if is_op(t, j, "("):
                depth += 1
            elif is_op(t, j, ")"):
                depth -= 1
            elif depth == 0 and is_op(t, j, ","):
                args.append(t[start:j])
                start = j + 1
        args.append(t[start:close])
        # One argument: the aggregate, as written (its arguments still go through the rules).
        if len(args) < 2:
            out.append(t[i])
            i += 1
            continue
        # The arguments themselves may hold another max or min.
        args = [min_max(a, my) for a in args]
        if my:
            # GREATEST(a, b, ...) takes them all; the whitespace before "(" goes with the name. Words, as COALESCE is
            # (rule 3): an operand before IS or COLLATE takes the call whole.
            out.append((WORD, "GREATEST" if lower == "max" else "LEAST"))
            out.append((OP, "("))
            for k, a in enumerate(args):
                if k > 0:
                    out.append((OP, ","))
                out += a
            out.append((OP, ")"))
        else:
            # odq_greatest of two, nested: the function's "(" once per argument after the first.
            name = "odq_greatest" if lower == "max" else "odq_least"
            for _ in range(1, len(args)):
                # A word too, as on MySQL.
                out.append((WORD, name))
                out.append((OP, "("))
            out += args[0]
            for k in range(1, len(args)):
                out.append((OP, ","))
                out += args[k]
                out.append((OP, ")"))
        i = close + 1
    return out


# ------------------------------------------------------------------------------------------------------------ rule 5

def is_value(t, my):
    """x IS NOT y and x IS y where y is a value (not NULL, TRUE, FALSE, nor DISTINCT FROM): NULL-safe comparisons. MySQL
    and MariaDB: NOT (x <=> y) and (x <=> y); PostgreSQL: IS DISTINCT FROM and IS NOT DISTINCT FROM."""
    i = 0
    while i < len(t):
        if upper(t, i) != "IS":
            i += 1
            continue
        j = next_sig(t, i + 1)
        negated = upper(t, j) == "NOT"
        k = next_sig(t, j + 1) if negated else j
        # IS NULL, IS NOT NULL, IS TRUE, IS DISTINCT FROM: as written everywhere.
        if upper(t, k) in ("NULL", "TRUE", "FALSE", "DISTINCT") or k >= len(t):
            i += 1
            continue
        if not my:
            # From IS to NOT (or IS alone): PostgreSQL's own words; the operands stay where they are.
            last = j if negated else i
            t[i:last + 1] = [gen("IS DISTINCT FROM" if negated else "IS NOT DISTINCT FROM")]
            i += 1
            continue
        # MySQL: the operands on both sides, then NOT (x <=> y) in their place.
        left_end = prev_sig(t, i - 1)
        left_start = operand_start(t, left_end)
        right_end = operand_end(t, k)
        # An operand with an arithmetic operator or || beside it (x IS NOT y + 1: SQLite reads y + 1) would change what
        # the statement means: refused (by the PHP layer's name of the dialect: mysql for MariaDB too).
        if is_arithmetic(t, prev_sig(t, left_start - 1)) or is_arithmetic(t, next_sig(t, right_end + 1)):
            raise Refused("is_operand", "mysql" if my else "pgsql")
        made = ([gen("NOT (" if negated else "(")] + t[left_start:left_end + 1] + [gen(" <=> ")] +
                t[k:right_end + 1] + [gen(")")])
        t[left_start:right_end + 1] = made
        # Past what was written (its own tokens are done).
        i = left_start + len(made)
    return t


# ------------------------------------------------------------------------------------------------------------ rule 6

def casts(t, dialect):
    """CAST(x AS INTEGER) by SQLite's rule for text (the leading digits, else 0; NULL stays NULL), which MySQL's own cast
    refuses in strict mode and PostgreSQL's refuses for any text that is no whole number: on MySQL and MariaDB a CASE that
    takes the leading digits by a pattern, on PostgreSQL odq_int(x). CAST(x AS TEXT) is AS CHAR on MySQL; AS REAL is
    DOUBLE there and DOUBLE PRECISION on PostgreSQL (whose REAL has 4 bytes)."""
    my = dialect != "pgsql"
    i = 0
    while i < len(t):
        if upper(t, i) != "CAST":
            i += 1
            continue
        open_at = next_sig(t, i + 1)
        if not is_op(t, open_at, "("):
            i += 1
            continue
        close = closing(t, open_at)
        # The AS at the cast's own depth (the last of them), and the type after it.
        as_at = -1
        depth = 0
        for j in range(open_at + 1, close):
            if is_op(t, j, "("):
                depth += 1
            elif is_op(t, j, ")"):
                depth -= 1
            elif depth == 0 and upper(t, j) == "AS":
                as_at = j
        type_at = -1 if as_at < 0 else next_sig(t, as_at + 1)
        name = "" if type_at < 0 else upper(t, type_at)
        if name == "TEXT" and my:
            t[type_at] = gen("CHAR")
            i += 1
            continue
        if name == "REAL":
            t[type_at] = gen("DOUBLE" if my else "DOUBLE PRECISION")
            i += 1
            continue
        # Only one word after AS and nothing else before the ")" (CAST(x AS INTEGER)).
        if name != "INTEGER" or next_sig(t, type_at + 1) != close:
            i += 1
            continue
        # The operand, its own casts rendered first (CAST(CAST(x AS INTEGER) AS INTEGER)).
        x = casts(trimmed(t, open_at + 1, as_at - 1), dialect)
        if my:
            # The operand is written twice: a ? parameter would then take two values.
            if any(tok[0] == PARAM and tok[1][0] == "?" for tok in x):
                raise Refused("cast_param", dialect)
            made = [gen(MYSQL_CAST[0])] + x + [gen(MYSQL_CAST[1])] + x + [gen(MYSQL_CAST[2])]
        else:
            made = [gen("odq_int(")] + x + [gen(")")]
        t[i:close + 1] = made
        i += len(made)
    return t


# ------------------------------------------------------------------------------------------------------------ rule 7

def nocase(t, dialect):
    """x COLLATE NOCASE as an ORDER BY term's collation: SQLite folds ASCII letters to lower case and compares bytes, which
    a binary order of lower(x) is for the ASCII names these columns hold (accounts' IDs)."""
    i = 0
    while i < len(t):
        k = next_sig(t, i + 1)
        if upper(t, i) != "COLLATE" or upper(t, k) != "NOCASE":
            i += 1
            continue
        # The operand before COLLATE (rule 1 refused one outside an ORDER BY); one with an arithmetic operator before it
        # (a || b COLLATE NOCASE: SQLite collates b alone) refused.
        end = prev_sig(t, i - 1)
        start = operand_start(t, end)
        if is_arithmetic(t, prev_sig(t, start - 1)):
            raise Refused("is_operand", dialect)
        made = ([gen("lower(" if dialect == "pgsql" else "LOWER(")] + t[start:end + 1] +
                [gen(") COLLATE " + BINARY_COLLATION[dialect])])
        t[start:k + 1] = made
        i = start + len(made)
    return t


# ------------------------------------------------------------------------------------------------------------ rule 8

def conflict_clause(t):
    """The ON CONFLICT clause of an INSERT at the statement's own depth: where it starts (its ON) and ends, its target's
    range, whether it updates, where its SET is, and its WHERE after DO UPDATE; None without one."""
    n = len(t)
    depth = 0
    for i in range(n):
        if is_op(t, i, "("):
            depth += 1
        elif is_op(t, i, ")"):
            depth -= 1
        conflict = next_sig(t, i + 1)
        if depth != 0 or upper(t, i) != "ON" or upper(t, conflict) != "CONFLICT":
            continue
        # ON CONFLICT [(target)] DO NOTHING | DO UPDATE SET ... [WHERE ...]
        j = next_sig(t, conflict + 1)
        target = None
        if is_op(t, j, "("):
            close = closing(t, j)
            target = (j, close)
            j = next_sig(t, close + 1)
        # DO, then NOTHING or UPDATE SET.
        what = next_sig(t, j + 1)
        update = upper(t, what) == "UPDATE"
        set_at = next_sig(t, what + 1) if update else -1
        # The WHERE after DO UPDATE, at the statement's depth.
        where = None
        if update:
            d = 0
            for k in range(set_at + 1, n):
                if is_op(t, k, "("):
                    d += 1
                elif is_op(t, k, ")"):
                    d -= 1
                elif d == 0 and upper(t, k) == "WHERE":
                    where = k
                    break
        return {"on": i, "target": target, "do": j, "what": what, "update": update, "set": set_at, "where": where,
                "end": prev_sig(t, n - 1)}
    return None


def insert_shape(t):
    """The INSERT's shape: its verb's index, whether it says OR IGNORE or OR REPLACE (or is REPLACE INTO), its table, its
    column list's range, and whether it inserts one row of VALUES (else several rows or a SELECT)."""
    verb_at = next_sig(t, 0)
    verb = upper(t, verb_at)
    if verb not in ("INSERT", "REPLACE"):
        return None
    how, or_at = "", -1
    j = next_sig(t, verb_at + 1)
    # INSERT OR IGNORE / OR REPLACE: the two words after INSERT.
    if verb == "INSERT" and upper(t, j) == "OR":
        or_at = j
        j = next_sig(t, j + 1)
        how = upper(t, j)
        j = next_sig(t, j + 1)
    elif verb == "REPLACE":
        how = "REPLACE"
    if upper(t, j) != "INTO":
        return None
    table_at = next_sig(t, j + 1)
    cols = None
    k = next_sig(t, table_at + 1)
    if is_op(t, k, "("):
        cols = (k, closing(t, k))
        k = next_sig(t, cols[1] + 1)
    # One row: VALUES (...) and no comma after its ")" before the statement's next clause.
    one, values_end = False, -1
    if upper(t, k) == "VALUES":
        open_at = next_sig(t, k + 1)
        values_end = closing(t, open_at)
        one = not is_op(t, next_sig(t, values_end + 1), ",")
    return {"verb": verb_at, "or": how, "or_at": or_at, "table": name_at(t, table_at), "table_at": table_at,
            "cols": cols, "one": one, "values_end": values_end}


def insert_forms(t, dialect, schema):
    """INSERT OR IGNORE, INSERT OR REPLACE, REPLACE INTO and SQLite's upsert, as each dialect has them.
    MySQL, MariaDB: insert-if-absent of one row is the plain INSERT marked /* odq:ignore */ (the layer takes a duplicate
    key as the ignored row, 0 changed, as SQLite counts it: ON DUPLICATE KEY UPDATE k = k counts 1, and INSERT IGNORE
    swallows other errors too); of several rows INSERT IGNORE marked /* odq:ignore-many */ (the layer refuses it when a
    warning other than a duplicate came); OR REPLACE is REPLACE; DO UPDATE SET is ON DUPLICATE KEY UPDATE with the new row
    as odq_new (MySQL's row alias, one row of VALUES) or VALUES(c) (MariaDB, and a SELECT).
    PostgreSQL: OR IGNORE is ON CONFLICT DO NOTHING; OR REPLACE is ON CONFLICT on the table's key DO UPDATE SET every
    other column (the listed ones to the new row's values, the rest to their defaults, as SQLite's new row has them)."""
    shape = insert_shape(t)
    if shape is None:
        return t
    my = dialect != "pgsql"
    conflict = conflict_clause(t)
    ignore = shape["or"] == "IGNORE" or (conflict is not None and not conflict["update"])
    if my:
        if shape["or"] == "REPLACE":
            # INSERT OR REPLACE INTO: REPLACE INTO, the same delete and insert.
            if shape["or_at"] >= 0:
                replace_at = next_sig(t, shape["or_at"] + 1)
                t[shape["verb"]:replace_at + 1] = [gen("REPLACE")]
            return t
        if conflict is not None and conflict["update"]:
            # DO UPDATE SET a = excluded.a: the new row by its alias (MySQL, one row of VALUES) or VALUES(a).
            alias = dialect == "mysql" and shape["one"]
            out = []
            n = len(t)
            i = 0
            while i < n:
                # excluded.c after the SET: odq_new.c, or VALUES(c); c stays a name (rule 10 quotes a reserved one).
                if (i > conflict["set"] and t[i][0] == WORD and t[i][1].lower() == "excluded" and is_op(t, i + 1, ".")
                        and i + 2 < n and t[i + 2][0] in (WORD, QID, BQ)):
                    if alias:
                        out += [gen("odq_new"), t[i + 1], t[i + 2]]
                    else:
                        out += [gen("VALUES("), t[i + 2], gen(")")]
                    i += 3
                    continue
                out.append(t[i])
                i += 1
            # ON CONFLICT (k) DO UPDATE SET becomes ON DUPLICATE KEY UPDATE (the whitespace before ON stays); the clause
            # starts where it did, after the row of VALUES, so that index still holds for the alias.
            out[conflict["on"]:conflict["set"] + 1] = [gen("ON DUPLICATE KEY UPDATE")]
            if alias:
                # The alias right after the row of VALUES.
                out[shape["values_end"] + 1:shape["values_end"] + 1] = [gen(" AS odq_new")]
            return out
        if ignore:
            if conflict is not None:
                # ON CONFLICT ... DO NOTHING goes, with the whitespace before it.
                start = prev_sig(t, conflict["on"] - 1) + 1
                del t[start:conflict["end"] + 1]
            if shape["or_at"] >= 0:
                # OR IGNORE goes, with the whitespace before it.
                ignore_at = next_sig(t, shape["or_at"] + 1)
                del t[shape["verb"] + 1:ignore_at + 1]
            # The mark after the statement's last word (before what ends it: whitespace, a comment, a ";").
            if shape["one"]:
                # One row: the plain INSERT, a duplicate key taken by the layer.
                end = statement_end(t)
                t[end + 1:end + 1] = [gen(IGNORE_ONE)]
            else:
                # Several rows: INSERT IGNORE, its warnings read by the layer.
                t[shape["verb"] + 1:shape["verb"] + 1] = [gen(" IGNORE")]
                end = statement_end(t)
                t[end + 1:end + 1] = [gen(IGNORE_MANY)]
        return t
    # PostgreSQL.
    if shape["or"] == "IGNORE":
        # INSERT OR IGNORE INTO: INSERT INTO ... ON CONFLICT DO NOTHING at the end.
        ignore_at = next_sig(t, shape["or_at"] + 1)
        del t[shape["verb"] + 1:ignore_at + 1]
        end = statement_end(t)
        t[end + 1:end + 1] = [gen(" ON CONFLICT DO NOTHING")]
        return t
    if shape["or"] == "REPLACE":
        # The table's key from the schema, and the columns listed.
        table = schema.table(shape["table"]) if schema is not None and shape["table"] is not None else None
        if table is None or not table.primary or shape["cols"] is None or conflict is not None:
            raise Refused("replace_table", dialect)
        a, b = shape["cols"]
        listed = [name_at(t, k) for k in range(a + 1, b) if t[k][0] in (WORD, QID, BQ)]
        # The key's own columns are not set; every other column is: the listed ones to the new row's, the rest to their
        # defaults (the MySQL-only columns are no column of SQLite's row).
        sets = [(c.name, "excluded" if c.name in listed else "DEFAULT") for c in table.columns
                if c.name not in table.primary and c.on("pgsql")]
        tail = [gen(" ON CONFLICT (")]
        for k, p in enumerate(table.primary):
            if k > 0:
                tail.append(gen(", "))
            # The names as words: rule 10 quotes a mixed-case one.
            tail.append((WORD, p))
        if not sets:
            tail.append(gen(") DO NOTHING"))
        else:
            tail.append(gen(") DO UPDATE SET "))
            for k, (c, v) in enumerate(sets):
                if k > 0:
                    tail.append(gen(", "))
                tail += [(WORD, c), gen(" = ")]
                tail += [gen("excluded."), (WORD, c)] if v == "excluded" else [gen("DEFAULT")]
        # INSERT OR REPLACE (or REPLACE) INTO: INSERT INTO, the clause at the end.
        if shape["or_at"] >= 0:
            replace_at = next_sig(t, shape["or_at"] + 1)
            del t[shape["verb"] + 1:replace_at + 1]
        else:
            t[shape["verb"]] = gen("INSERT")
        end = statement_end(t)
        t[end + 1:end + 1] = tail
        return t
    # SQLite's upsert is PostgreSQL's: as written.
    return t


# ------------------------------------------------------------------------------------------------------------ rule 9

def nulls_order(t):
    """PostgreSQL puts NULLs last going up and first going down; SQLite the other way: every ORDER BY term that does not
    say gets SQLite's place for them (NULLS LAST after DESC, else NULLS FIRST), right after its last word. The indexes are
    made NULLS FIRST, so that both directions still read them."""
    # From the term that ends last back, so that every other range stays right (a term may hold a subquery's terms).
    for a, b in sorted(order_terms(t), key=lambda r: r[1], reverse=True):
        last = prev_sig(t, b)
        if last < a:
            continue
        # A term that says where its NULLs go keeps it.
        if any(upper(t, k) == "NULLS" for k in range(a, last + 1)):
            continue
        t[last + 1:last + 1] = [gen(" NULLS LAST" if upper(t, last) == "DESC" else " NULLS FIRST")]
    return t


# ------------------------------------------------------------------------------------------------------------ rule 10

def names(t, my):
    """Names: on MySQL and MariaDB the reserved ones among the schema's, as the code writes them (lower case), in
    backticks, and a name in double quotes in backticks (without ANSI_QUOTES "x" is a string there); on PostgreSQL every
    word with both small and capital letters in double quotes (it folds unquoted names to lower case; the schema keeps the
    code's case), and a backticked name in double quotes."""
    for i, (kind, text) in enumerate(t):
        if my and kind == WORD and text in MYSQL_RESERVED:
            t[i] = gen("`" + text + "`")
        elif my and kind == QID:
            # "a""b" is the name a"b: in backticks, a backtick in it doubled.
            name = text[1:-1].replace('""', '"')
            t[i] = gen("`" + name.replace("`", "``") + "`")
        elif not my and kind == WORD and any("a" <= ch <= "z" for ch in text) and any("A" <= ch <= "Z" for ch in text):
            t[i] = gen('"' + text + '"')
        elif not my and kind == BQ:
            name = text[1:-1].replace("``", "`")
            t[i] = gen('"' + name.replace('"', '""') + '"')
    return t


def pg_name(name):
    """A schema name as PostgreSQL's statements write it: in double quotes when its case is mixed (rule 10)."""
    return names([(WORD, name)], False)[0][1]


# ------------------------------------------------------------------------------------------------------------ render

def render_tokens(t, dialect, schema):
    """Every rule in its order (the module's docstring)."""
    my = dialect != "pgsql"
    # Rule 1 changes nothing: it raises Refused or lets the statement through.
    refusals(t, dialect)
    # Rule 1b on the code's own tokens, before any rule writes.
    t = upsert_names(t, dialect, schema)
    # Rules 2 to 8, each on what the one before left (rule 5's operands may hold rule 4's calls).
    t = temp_table(t, my)
    t = ifnull(t)
    t = min_max(t, my)
    t = is_value(t, my)
    t = casts(t, dialect)
    t = nocase(t, dialect)
    t = insert_forms(t, dialect, schema)
    # Rule 9, PostgreSQL's alone (MySQL and MariaDB put NULLs where SQLite does).
    if not my:
        t = nulls_order(t)
    # Rule 10 last: every word the rules kept is a name or a keyword, and only names get quoted.
    t = names(t, my)
    return "".join(x[1] for x in t)


def render(text, dialect, schema=None):
    """text as dialect (mysql, mariadb, pgsql) runs it; SQLite's text is given back as it is. schema (schema.Schema) gives
    INSERT OR REPLACE on PostgreSQL its table's key and columns. Raises Refused for a form that has no rendering (the
    rule in .why)."""
    # SQLite runs the code's text byte for byte: nothing to render.
    if dialect == "sqlite":
        return text
    # Only the three dialects the layer knows (a typo must not render as one of them).
    if dialect not in ("mysql", "mariadb", "pgsql"):
        raise ValueError(f"no such dialect: {dialect}")
    return render_tokens(tokens(text), dialect, schema)
