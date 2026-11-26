{{/*
What the server's parts share with a database server (database.driver mysql, mariadb or postgres): the game, the site
and the live view run the server image with a role each (ROLE, server/entrypoint.sh), the admin pages and the worker the
tools image. Each pod is written out in its own file; these are the pieces they have in common.
*/}}

{{/* The folders the containers mount by subPath, made before they start and owned by uid 33: left to the kubelet they
     would be made as root on a fresh volume, before the admin pages (uid 33) could write there. */}}
{{- define "opendmtq.prepareInit" -}}
- name: prepare
  image: {{ include "opendmtq.image" (dict "img" .Values.image.server "ctx" .) }}
  imagePullPolicy: {{ .Values.image.pullPolicy }}
  command: ["sh", "-c", "mkdir -p /d/custom /d/backups /d/apk/out"]
  {{- include "opendmtq.containerSecurity" . | nindent 2 }}
  volumeMounts:
    - {name: data, mountPath: /d}
{{- end -}}

{{/* A server part's mounts: the game files read-only, its own state and scratch folders, the database's and the cache's
     files. Pass (dict "ctx" $ "parts" <what opendmtq.secretSources takes>). */}}
{{- define "opendmtq.serverMounts" -}}
- {name: data, mountPath: /srv/content, subPath: content, readOnly: true}
# The whole apk/ folder: mounting apk/out directly would make the kubelet create it as root on a fresh volume, before
# the builder (uid 33) could.
- {name: data, mountPath: /srv/apk-all, subPath: apk, readOnly: true}
- {name: data, mountPath: /srv/custom, subPath: custom, readOnly: true}
- {name: state, mountPath: /data}
- {name: scratch, mountPath: /var/opendmtq}
- {name: tmp, mountPath: /tmp}
{{- with include "opendmtq.secretsMount" .parts | trim }}
{{ . }}
{{- end }}
{{- end -}}

{{/* A server part's volumes, beside the ones it adds. Its state folder holds nothing the database keeps (the server's
     access log copy, rotated at 3 x 10 MB; the live view's window). Pass what opendmtq.serverMounts takes. */}}
{{- define "opendmtq.serverVolumes" -}}
{{ include "opendmtq.dataVolume" .ctx }}
- name: state
  emptyDir: {sizeLimit: 64Mi}
- name: scratch
  emptyDir: {sizeLimit: 512Mi}
- name: tmp
  emptyDir: {sizeLimit: 64Mi}
{{- with include "opendmtq.secretsVolume" .parts | trim }}
{{ . }}
{{- end }}
{{- end -}}

{{/* A server part's probes: started and ready once the database answers at this release's schema and takes writes and
     the part has what it needs (/opendmtq/ready, which waits for the migration Job on an upgrade); alive while Apache
     answers at all, without asking the database (/opendmtq/health): a database away takes the pods out of service, it
     does not restart them. */}}
{{- define "opendmtq.serverProbes" -}}
startupProbe:
  httpGet: {path: /opendmtq/ready, port: http}
  timeoutSeconds: 3
  periodSeconds: 2
  # Ten minutes: a first start waits for the migration Job's lock as long as setup-db.php does (--wait 600).
  failureThreshold: 300
readinessProbe:
  httpGet: {path: /opendmtq/ready, port: http}
  timeoutSeconds: 3
  periodSeconds: 5
livenessProbe:
  httpGet: {path: /opendmtq/health, port: http}
  timeoutSeconds: 3
  periodSeconds: 10
  failureThreshold: 6
{{- end -}}

{{/* The pod's placement, as every part has it: the node selector and the tolerations of the values. */}}
{{- define "opendmtq.placement" -}}
{{- with .Values.nodeSelector }}
nodeSelector: {{- toYaml . | nindent 2 }}
{{- end }}
{{- with .Values.tolerations }}
tolerations: {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{/* Pods of a part spread across nodes: two on one node would make that node a single point of failure. Pass
     (dict "ctx" $ "component" "game"). */}}
{{- define "opendmtq.spread" -}}
topologySpreadConstraints:
  - maxSkew: 1
    topologyKey: kubernetes.io/hostname
    # Soft for the parts that scale with a database server: a cluster with fewer nodes than replicas still runs them all.
    whenUnsatisfiable: ScheduleAnyway
    # Only nodes these pods may run on count (a tainted control plane would block rollouts).
    nodeTaintsPolicy: Honor
    # Count only pods of the same revision, so a rolling update spreads the new pods too.
    matchLabelKeys: [pod-template-hash]
    labelSelector:
      matchLabels: {{- include "opendmtq.selector" (dict "ctx" .ctx "component" .component) | nindent 8 }}
{{- end -}}

{{/* A PodDisruptionBudget that keeps one pod of a part with more than one: pass (dict "ctx" $ "component" "game"
     "replicas" 2). */}}
{{- define "opendmtq.disruptionBudget" -}}
{{- if gt (int .replicas) 1 }}
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: {{ include "opendmtq.fullname" .ctx }}-{{ .component }}
  labels: {{- include "opendmtq.labels" (dict "ctx" .ctx "component" .component) | nindent 4 }}
spec:
  minAvailable: 1
  selector:
    matchLabels: {{- include "opendmtq.selector" (dict "ctx" .ctx "component" .component) | nindent 6 }}
{{- end }}
{{- end -}}

{{/* The admin pages' Service's address, which the site's pods pass the admin pages and the API to. */}}
{{- define "opendmtq.adminUrl" -}}
{{- printf "http://%s-admin.%s.svc.cluster.local:8000" (include "opendmtq.fullname" .) .Release.Namespace -}}
{{- end -}}

{{/* The site's pods, each by its own address (a headless Service): the admin pages fetch the site's files there and take
     a visitor's address only from a request that comes from one of them (X-Real-IP, which the site's Apache sets). */}}
{{- define "opendmtq.siteUrl" -}}
{{- printf "http://%s-site-pods.%s.svc.cluster.local:8080" (include "opendmtq.fullname" .) .Release.Namespace -}}
{{- end -}}

{{/* What the admin pages' containers are told (the sidecar on SQLite, their own Deployment and the worker with a
     database server), beside their data: pass (dict "ctx" $ "server" <the server's address>). */}}
{{- define "opendmtq.adminEnv" -}}
{{- $c := .ctx }}
- {name: PUBLIC_HOST, value: {{ include "opendmtq.publicHost" $c | quote }}}
# The server's own port, the router Service's, which the Server page's port card names and its command moves
# (publicHost's may be another, forwarded to it: a router's or a load balancer's).
- {name: LISTEN_PORT, value: {{ include "opendmtq.routerPort" $c | quote }}}
- {name: OPENDMTQ_VERSION, value: {{ $c.Chart.AppVersion | quote }}}
- {name: SERVER_NAME, value: {{ $c.Values.serverName | quote }}}
- {name: SERVER_URL, value: {{ .server | quote }}}
# Where these pages open, which the Server page names: as the server passes them on.
- {name: ADMIN_ON_PUBLIC_PORT, value: {{ include "opendmtq.adminOnPublicPort" $c | quote }}}
- {name: HOME, value: /tmp}
# What new players start with until the owner chooses, as the server reads it.
- {name: LIVE_DEFAULT, value: {{ include "opendmtq.liveDefault" $c | quote }}}
{{- with $c.Values.baseApk }}
- {name: BASE_APK, value: {{ . | quote }}}
{{- end }}
{{- with $c.Values.timeZone }}
- {name: TZ, value: {{ . | quote }}}
{{- end }}
- {name: ADMIN_USER, value: {{ $c.Values.admin.user | default "admin" | quote }}}
# The release and its namespace, for the commands the Server page names (it cannot stop or remove the cluster's parts
# from inside them).
- {name: OPENDMTQ_RELEASE, value: {{ $c.Release.Name | quote }}}
- name: POD_NAMESPACE
  valueFrom: {fieldRef: {fieldPath: metadata.namespace}}
# The Secret with the owner's password, for the commands the Server page names to change it.
- {name: OPENDMTQ_ADMIN_SECRET, value: {{ default (printf "%s-admin" (include "opendmtq.fullname" $c)) $c.Values.admin.existingSecret | quote }}}
- name: ADMIN_PASSWORD
  valueFrom:
    secretKeyRef: {name: {{ default (printf "%s-admin" (include "opendmtq.fullname" $c)) $c.Values.admin.existingSecret }}, key: ADMIN_PASSWORD}
{{- end -}}

{{/* A block of lines indented by n under its key, or nothing at all when it is empty (no line of spaces left behind):
     pass (dict "n" 12 "text" (include ...)). */}}
{{- define "opendmtq.block" -}}
{{- with trim .text }}{{ . | nindent (int $.n) }}{{ end }}
{{- end -}}
