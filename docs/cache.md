# The cache

For the server's owner: a Valkey or Redis store the server's parts can share, beside the [database](database.md). A
server has none unless `CACHE_URL` names one, and then works as it always did: each copy of the server works out its own
rankings and keeps them in its own run folder. With a cache, where the game and the site run as several copies (the
[Helm chart](kubernetes.md#with-a-database-server) with a database server), one copy works each ranking out and the
others take it from the store.

| Store | Versions |
| :--- | :--- |
| Valkey | 7.2 and later (tested: 7.2 and 8.1) |
| Redis | 7 and later (tested: 7.2 and 8) |

Memcached, which speaks another protocol, is not supported.

## What it holds

- The month's boards (the total and each line's) and the players' site's totals, figures, keyboard counts and records
  by chart, each with the rankings' change number it was worked out at. A copy takes one from the store only while that
  number is not below the one it read from the database, so a look after a save always sees the save; while one copy
  works a board out, the others wait for it (at most 5 seconds) instead of working it out too.
- Who is on air or in a song, marked for 15 seconds at each broadcast segment and each song's start (the database's
  own record stays what the pages go by).

It never holds a score, a currency, an item, an account, a session, a setting or anything a backup carries: the
database stays the only copy of them. Emptying the cache, or losing it, costs the time to work things out again and
nothing else.

## CACHE_URL

```sh
CACHE_URL=redis://opendmtq@192.168.1.30:6379/0?prefix=opendmtq:
CACHE_PASSWORD_FILE=/srv/opendmtq/cache-password
```

| `CACHE_URL` | The store |
| :--- | :--- |
| unset or empty | none |
| `redis://[<user>@]<host>[:6379][/<number>]` | plain TCP; the store's database number (0 when unset) |
| `rediss://[<user>@]<host>[:6379][/<number>]` | TLS, the store's certificate checked against `ca` (or the system's authorities) and its name |

The user is an ACL user of the store (none: the store's default user). The password comes from the first line of the
file `CACHE_PASSWORD_FILE` names, else from `CACHE_PASSWORD`, else from the address itself, percent-encoded. Options go
after `?`, joined by `&`:

| Option | Takes | Unset |
| :--- | :--- | :--- |
| `prefix` | the start of every key: letters, digits and `.`, `_`, `:`, `-` | `opendmtq:` (the Helm chart's: `<release>:`) |
| `tls` | `off`, `on` (encrypted, the certificate not checked) or `verify` | `off` for `redis://`, `verify` for `rediss://` |
| `ca` | the authority that signs the store's certificate: a PEM file, one certificate or a bundle | the system's authorities |
| `cert`, `key` | a client certificate and its key, for a store with `tls-auth-clients` | none |
| `connect_timeout` | seconds to connect, TLS's handshake included (0.001 to 60) | 0.05 |
| `timeout` | seconds for each read and write after it (0.001 to 60) | 0.1 |

An encrypted client key's password comes from the first line of `CACHE_KEY_PASSWORD_FILE`, else `CACHE_KEY_PASSWORD`,
never from the address. On Docker Compose the authority, the certificate and the key go in `data/secrets`, named by
their path there, as the database's do.

Every key is `<prefix><the database's id>:<what>`: two servers share one store under two prefixes, and a database made
anew never takes the boards of the one before. An ACL user may be held to its prefix; the server needs every command but
the dangerous ones, and `INFO` and `SELECT`. As a line of the store's ACL file (or after `ACL SETUSER`):

```
user opendmtq on ><password> ~opendmtq:* +@all -@dangerous +info +select
```

## Using one

On the server PC, in the install's folder (`OpenDMTQ.exe cache ...` on Windows):

```sh
./opendmtq cache                                   # Not used, or the store, its version, state, memory and keys
./opendmtq cache test redis://opendmtq@192.168.1.30:6379/0 --password-file ~/cache-password
./opendmtq cache use redis://opendmtq@192.168.1.30:6379/0 --password-file ~/cache-password
./opendmtq cache empty                             # every key under the prefix
./opendmtq cache off
```

`cache use` tests the store first, then writes `CACHE_URL` into `.env` and starts the server again, the password from
`--password-file` kept in `data/secrets/cache-password`, which `.env` names; `cache off` takes it out and starts the
server again. On Windows and a host install the Cache tile's **Turn on a cache**, on the admin pages'
Server page, does the same step by step, and its **Details** have the test and **Empty the cache**
([the server's settings](admin.md#the-servers-settings)). On Kubernetes the chart's `cache` values set it
([Kubernetes](kubernetes.md#with-a-database-server)).

With Docker Compose, `./opendmtq cache use valkey` starts a Valkey 8.1.12 of this server's own on this PC: the `valkey`
profile in `COMPOSE_PROFILES`, a random password in `data/secrets/cache-password`, one ACL user, `opendmtq`, on the keys
under `opendmtq:` alone, the store's default user off, no port on this PC. It keeps everything in memory (at most 256
MB, nothing evicted: a write it has no room for is refused, and the server works from the database), so a restart of it
empties it. `./opendmtq cache off` stops it.

## When the store does not answer

Every failure of the store is a miss: the part works from the database and its run folder, counts the failure among the
figures and says it in its log at most once a minute. A store that failed is left alone for 10 seconds, so an address
that stopped answering costs each process one wait of `connect_timeout` every 10 seconds. The server's readiness says
`"cache": "down"` with the reason and stays ready ([monitoring](monitoring.md#health-and-readiness)), and the admin
pages' Cache tile says "Cannot connect: `<why>`. The server works without it."

The figures `opendmtq_cache_requests_total` (hits, misses, errors), `opendmtq_cache_up`, `opendmtq_cache_memory_bytes`
and `opendmtq_cache_keys` follow it ([monitoring](monitoring.md#the-figures)).
