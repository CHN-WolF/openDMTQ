{{/*
The database, the cache, the figures and the logs, as the chart hands them to the server's parts (server/schema/
settings.json names each setting): DATABASE_URL and CACHE_URL made from the values, their passwords, authorities,
client certificates and keys as files of one projected volume at /run/secrets/opendmtq (never in a variable), and the
behaviour settings only where the values fix them (else the admin pages set them).
*/}}

{{/* "yes" when the data is on a database server of its own (database.driver mysql, mariadb or postgres), empty with
     SQLite; any other driver stops the install with what it may be. */}}
{{- define "opendmtq.networkDatabase" -}}
{{- $d := toString (.Values.database.driver | default "sqlite") -}}
{{- if not (has $d (list "sqlite" "mysql" "mariadb" "postgres")) -}}
{{- fail (printf "database.driver %q must be sqlite, mysql, mariadb or postgres" $d) -}}
{{- end -}}
{{- if ne $d "sqlite" -}}yes{{- end -}}
{{- end -}}

{{/* A value as the settings take it, for one a values file may hold unquoted: YAML 1.1 reads on, off, yes and no as
     booleans, which would arrive as true and false. Pass (dict "v" value "true" "on" "false" "off"). */}}
{{- define "opendmtq.word" -}}
{{- if kindIs "bool" .v -}}
{{- ternary (index . "true") (index . "false") .v -}}
{{- else if kindIs "invalid" .v -}}
{{- else -}}
{{- toString .v -}}
{{- end -}}
{{- end -}}

{{/* A part of an address, percent-encoded as the settings' parser decodes it (an account's or a database's name with an @,
     a : or a space). urlquery writes a space as +, which a URL's path and user take as a +. */}}
{{- define "opendmtq.urlPart" -}}
{{- urlquery (toString .) | replace "+" "%20" -}}
{{- end -}}

{{/* "yes" for a server's address outside the cluster that is not private: a name with a dot that is not the cluster's,
     or an IP address outside the private ranges. A name without a dot, a Service's (.svc, .cluster.local) and a private
     address are inside. */}}
{{- define "opendmtq.publicAddress" -}}
{{- $h := lower (toString .) | trimPrefix "[" | trimSuffix "]" -}}
{{- $private4 := regexMatch "^(10\\.|192\\.168\\.|172\\.(1[6-9]|2[0-9]|3[01])\\.|127\\.|169\\.254\\.)" $h -}}
{{- $private6 := regexMatch "^(fc|fd|fe80:|::1$)" $h -}}
{{- $inside := or (regexMatch "\\.(svc|cluster\\.local|local|internal)$" $h) (eq $h "localhost") -}}
{{- if contains ":" $h -}}
{{- if not $private6 -}}yes{{- end -}}
{{- else if and (contains "." $h) (not $private4) (not $inside) -}}
yes
{{- end -}}
{{- end -}}

{{/* The Secret that holds the database account's password (key DATABASE_PASSWORD): database.existingSecret, else the
     chart's own "<release>-opendmtq-database" for database.password or one kept from before; empty for an account that
     signs in by its client certificate alone. Neither stops the install with what is needed. */}}
{{- define "opendmtq.databasePasswordSecret" -}}
{{- $db := .Values.database -}}
{{- $own := printf "%s-database" (include "opendmtq.fullname" .) -}}
{{- if $db.existingSecret -}}
{{- $db.existingSecret -}}
{{- else if or $db.password (lookup "v1" "Secret" .Release.Namespace $own) -}}
{{- $own -}}
{{- else if not $db.tls.clientSecret -}}
{{- fail "database.password or database.existingSecret is required with a database server (or database.tls.clientSecret, for an account that signs in by its client certificate)" -}}
{{- end -}}
{{- end -}}

{{/* The Secret that holds the cache's password (key CACHE_PASSWORD): cache.existingSecret, else the chart's own
     "<release>-opendmtq-cache" for cache.password or one kept from before; empty for a store without one. */}}
{{- define "opendmtq.cachePasswordSecret" -}}
{{- $c := .Values.cache -}}
{{- $own := printf "%s-cache" (include "opendmtq.fullname" .) -}}
{{- if $c.existingSecret -}}
{{- $c.existingSecret -}}
{{- else if or $c.password (lookup "v1" "Secret" .Release.Namespace $own) -}}
{{- $own -}}
{{- end -}}
{{- end -}}

{{/* Where the projected volume puts each file (the URLs and the _FILE settings name them by these paths). */}}
{{- define "opendmtq.secretsDir" -}}/run/secrets/opendmtq{{- end -}}

{{/* DATABASE_URL for a database server: driver://user@host:port/name with TLS's mode and files and the other options.
     The password is never in it (DATABASE_PASSWORD_FILE). */}}
{{- define "opendmtq.databaseUrl" -}}
{{- $db := .Values.database -}}
{{- $dir := include "opendmtq.secretsDir" . -}}
{{- $host := toString (required "database.host is required with a database server (database.driver mysql, mariadb or postgres)" $db.host) -}}
{{- if not (regexMatch "^([A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?|\\[[0-9A-Fa-f:.]+\\])$" $host) -}}
{{- fail (printf "database.host %q must be a host name or an IP address (an IPv6 address in brackets)" $host) -}}
{{- end -}}
{{- $port := $db.port | default (ternary 5432 3306 (eq (toString $db.driver) "postgres")) -}}
{{- $opts := list -}}
{{- $mode := include "opendmtq.word" (dict "v" $db.tls.mode "true" "on" "false" "off") -}}
{{- if and (eq $mode "") (include "opendmtq.publicAddress" $host) -}}
{{- $mode = "on" -}}
{{- end -}}
{{- if and $mode (not (has $mode (list "off" "on" "verify" "prefer"))) -}}
{{- fail (printf "database.tls.mode %q must be off, on, verify or empty" $mode) -}}
{{- end -}}
{{- if and (eq $mode "off") (or $db.tls.clientSecret $db.tls.caSecret) -}}
{{- fail "database.tls.caSecret and database.tls.clientSecret need encryption: database.tls.mode cannot be off" -}}
{{- end -}}
{{- with $mode -}}{{- $opts = append $opts (printf "tls=%s" .) -}}{{- end -}}
{{- if $db.tls.caSecret -}}{{- $opts = append $opts (printf "ca=%s/database/ca.crt" $dir) -}}{{- end -}}
{{- if $db.tls.clientSecret -}}
{{- $opts = append $opts (printf "cert=%s/database/tls.crt" $dir) -}}
{{- $opts = append $opts (printf "key=%s/database/tls.key" $dir) -}}
{{- end -}}
{{- $known := list "connect_timeout" "lock_timeout" "statement_timeout" "schema" "persistent" -}}
{{- range $name := keys ($db.options | default dict) | sortAlpha -}}
{{- if not (has $name $known) -}}
{{- fail (printf "database.options.%s is no option of DATABASE_URL's (connect_timeout, lock_timeout, statement_timeout, schema, persistent)" $name) -}}
{{- end -}}
{{- $v := include "opendmtq.word" (dict "v" (index $db.options $name) "true" "yes" "false" "no") -}}
{{- $opts = append $opts (printf "%s=%s" $name (include "opendmtq.urlPart" $v)) -}}
{{- end -}}
{{- printf "%s://%s@%s:%v/%s" (toString $db.driver) (include "opendmtq.urlPart" $db.user) $host $port (include "opendmtq.urlPart" $db.name) -}}
{{- with $opts -}}?{{ join "&" . }}{{- end -}}
{{- end -}}

{{/* CACHE_URL: cache.url with this release's key prefix (cache.prefix, else "<release>:", unless the address names one)
     and the files of cache.tls. */}}
{{- define "opendmtq.cacheUrl" -}}
{{- $c := .Values.cache -}}
{{- $dir := include "opendmtq.secretsDir" . -}}
{{- $url := toString $c.url -}}
{{- if not (regexMatch "^rediss?://[^ ]+$" $url) -}}
{{- fail (printf "cache.url %q must be redis://host:6379/0 or rediss://host:6380/0" $url) -}}
{{- end -}}
{{- $opts := list -}}
{{- if not (regexMatch "[?&]prefix=" $url) -}}
{{- $prefix := $c.prefix | default (printf "%s:" .Release.Name) -}}
{{- if not (regexMatch "^[A-Za-z0-9._:-]+$" $prefix) -}}
{{- fail (printf "cache.prefix %q may only hold letters, digits and . _ : -" $prefix) -}}
{{- end -}}
{{- $opts = append $opts (printf "prefix=%s" $prefix) -}}
{{- end -}}
{{- if $c.tls.caSecret -}}{{- $opts = append $opts (printf "ca=%s/cache/ca.crt" $dir) -}}{{- end -}}
{{- if $c.tls.clientSecret -}}
{{- $opts = append $opts (printf "cert=%s/cache/tls.crt" $dir) -}}
{{- $opts = append $opts (printf "key=%s/cache/tls.key" $dir) -}}
{{- end -}}
{{- $url -}}
{{- with $opts -}}{{ ternary "&" "?" (contains "?" $url) }}{{ join "&" . }}{{- end -}}
{{- end -}}

{{/* The settings for a container, as env entries: pass (dict "ctx" $ "database" true "cache" true "monitoring" true).
     The database's only with a database server (SQLite is the image's own file), the cache's only with cache.url, the
     behaviour settings only those the values fix. */}}
{{- define "opendmtq.dataEnv" -}}
{{- $c := .ctx -}}
{{- $dir := include "opendmtq.secretsDir" $c -}}
{{- if and .database (include "opendmtq.networkDatabase" $c) }}
- {name: DATABASE_URL, value: {{ include "opendmtq.databaseUrl" $c | quote }}}
{{- if include "opendmtq.databasePasswordSecret" $c }}
- {name: DATABASE_PASSWORD_FILE, value: {{ printf "%s/database/DATABASE_PASSWORD" $dir }}}
{{- end }}
{{- if $c.Values.database.tls.keyPasswordSecret }}
- {name: DATABASE_KEY_PASSWORD_FILE, value: {{ printf "%s/database/key-password" $dir }}}
{{- end }}
{{- end }}
{{- if and .cache $c.Values.cache.url }}
- {name: CACHE_URL, value: {{ include "opendmtq.cacheUrl" $c | quote }}}
{{- if include "opendmtq.cachePasswordSecret" $c }}
- {name: CACHE_PASSWORD_FILE, value: {{ printf "%s/cache/CACHE_PASSWORD" $dir }}}
{{- end }}
{{- if $c.Values.cache.tls.keyPasswordSecret }}
- {name: CACHE_KEY_PASSWORD_FILE, value: {{ printf "%s/cache/key-password" $dir }}}
{{- end }}
{{- end }}
{{- if .monitoring }}
{{- $on := include "opendmtq.word" (dict "v" $c.Values.metrics.enabled "true" "on" "false" "off") }}
{{- if not (has $on (list "on" "off" "true" "false")) }}
{{- fail (printf "metrics.enabled %q must be true or false" $on) }}
{{- end }}
{{- if has $on (list "off" "false") }}
- {name: METRICS, value: "off"}
{{- end }}
{{- with $c.Values.metrics.from }}
{{- if not (has (toString .) (list "local" "lan" "token")) }}
{{- fail (printf "metrics.from %q must be local, lan, token or empty" (toString .)) }}
{{- end }}
- {name: METRICS_FROM, value: {{ . | quote }}}
{{- end }}
{{- with $c.Values.logs.format }}
{{- if not (has (toString .) (list "text" "json")) }}
{{- fail (printf "logs.format %q must be text, json or empty" (toString .)) }}
{{- end }}
- {name: LOG_FORMAT, value: {{ . | quote }}}
{{- end }}
{{- with $c.Values.logs.level }}
{{- if not (has (toString .) (list "info" "debug" "warning")) }}
{{- fail (printf "logs.level %q must be info, debug, warning or empty" (toString .)) }}
{{- end }}
- {name: LOG_LEVEL, value: {{ . | quote }}}
{{- end }}
{{- end }}
{{- end -}}

{{/* The files of the database's and the cache's Secrets, for a projected volume's sources: pass (dict "ctx" $ "database"
     true "cache" true). Empty when no setting names one. */}}
{{- define "opendmtq.secretSources" -}}
{{- $c := .ctx -}}
{{- if and .database (include "opendmtq.networkDatabase" $c) }}
{{- with include "opendmtq.databasePasswordSecret" $c }}
- secret: {name: {{ . }}, items: [{key: DATABASE_PASSWORD, path: database/DATABASE_PASSWORD}]}
{{- end }}
{{- with $c.Values.database.tls.caSecret }}
- secret: {name: {{ . }}, items: [{key: ca.crt, path: database/ca.crt}]}
{{- end }}
{{- with $c.Values.database.tls.clientSecret }}
- secret: {name: {{ . }}, items: [{key: tls.crt, path: database/tls.crt}, {key: tls.key, path: database/tls.key}]}
{{- end }}
{{- with $c.Values.database.tls.keyPasswordSecret }}
- secret: {name: {{ . }}, items: [{key: password, path: database/key-password}]}
{{- end }}
{{- end }}
{{- if and .cache $c.Values.cache.url }}
{{- with include "opendmtq.cachePasswordSecret" $c }}
- secret: {name: {{ . }}, items: [{key: CACHE_PASSWORD, path: cache/CACHE_PASSWORD}]}
{{- end }}
{{- with $c.Values.cache.tls.caSecret }}
- secret: {name: {{ . }}, items: [{key: ca.crt, path: cache/ca.crt}]}
{{- end }}
{{- with $c.Values.cache.tls.clientSecret }}
- secret: {name: {{ . }}, items: [{key: tls.crt, path: cache/tls.crt}, {key: tls.key, path: cache/tls.key}]}
{{- end }}
{{- with $c.Values.cache.tls.keyPasswordSecret }}
- secret: {name: {{ . }}, items: [{key: password, path: cache/key-password}]}
{{- end }}
{{- end }}
{{- end -}}

{{/* The projected volume of those files, readable by the pod's group alone (fsGroup); nothing when there is none. Pass
     what opendmtq.secretSources takes. */}}
{{- define "opendmtq.secretsVolume" -}}
{{- $sources := include "opendmtq.secretSources" . -}}
{{- if trim $sources }}
- name: secrets
  projected:
    defaultMode: 0440
    sources: {{- $sources | nindent 6 }}
{{- end }}
{{- end -}}

{{/* Its mount, where the settings name the files; nothing when there is none. */}}
{{- define "opendmtq.secretsMount" -}}
{{- if trim (include "opendmtq.secretSources" .) }}
- {name: secrets, mountPath: {{ include "opendmtq.secretsDir" .ctx }}, readOnly: true}
{{- end }}
{{- end -}}

{{/* Prometheus' scrape annotations for a pod (metrics.podAnnotations): pass (dict "ctx" $ "port" 8080 "path" "/..."). */}}
{{- define "opendmtq.scrapeAnnotations" -}}
{{- if .ctx.Values.metrics.podAnnotations }}
prometheus.io/scrape: "true"
prometheus.io/port: {{ .port | quote }}
prometheus.io/path: {{ .path | quote }}
{{- end }}
{{- end -}}

{{/* What every server part's container is told, beside its role and its data: pass (dict "ctx" $ "role" "game"). */}}
{{- define "opendmtq.serverEnv" -}}
{{- $c := .ctx }}
- {name: PUBLIC_HOST, value: {{ include "opendmtq.publicHost" $c | quote }}}
# The server's own port, the router Service's: publicHost's may be another that is forwarded to it, and the server's own
# refusals name this one where they say where the admin pages and the API open.
- {name: LISTEN_PORT, value: {{ include "opendmtq.routerPort" $c | quote }}}
- {name: OPENDMTQ_VERSION, value: {{ $c.Chart.AppVersion | quote }}}
- {name: SERVER_NAME, value: {{ $c.Values.serverName | quote }}}
- {name: OPENDMTQ_APK_OUT, value: /srv/apk-all/out}
- {name: ROLE, value: {{ .role }}}
# No edge proxy here: only the 8080 door, which the router uses (opendmtq.conf).
- {name: EDGE_DOORS, value: "no"}
{{- if $c.Values.router.tls.secretName }}
# The router ends HTTPS and says how each visit came (opendmtq.conf).
- {name: ROUTER_TLS, value: "yes"}
{{- end }}
{{- with $c.Values.timeZone }}
- {name: TZ, value: {{ . | quote }}}
{{- end }}
# on: a new player's broadcast starts on, until the owner chooses on the Broadcasts page (docs/live.md).
- {name: LIVE_DEFAULT, value: {{ include "opendmtq.liveDefault" $c | quote }}}
{{- end -}}
