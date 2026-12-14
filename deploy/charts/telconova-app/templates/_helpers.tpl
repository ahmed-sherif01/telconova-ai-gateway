{{/* Common labels for every object. */}}
{{- define "telconova.labels" -}}
app.kubernetes.io/part-of: telconova
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{/* Selector labels for one component. Call with (dict "name" "gateway"). */}}
{{- define "telconova.selector" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: telconova
{{- end }}

{{- define "telconova.image" -}}
{{- $reg := .root.Values.image.registry -}}
{{- if $reg }}{{ $reg }}/{{ end }}{{ .image }}:{{ .root.Values.image.tag }}
{{- end }}

{{/*
One hardened Deployment + Service for a Python service listening on 8000.
Call with (dict "root" $ "name" "gateway" "cfg" .Values.gateway "health" "/healthz" "env" (list ...) "extra" ...).
*/}}
{{- define "telconova.workload" -}}
{{- $root := .root -}}
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ .name }}
  labels:
    {{- include "telconova.labels" $root | nindent 4 }}
    {{- include "telconova.selector" (dict "name" .name) | nindent 4 }}
    app.kubernetes.io/component: {{ .component }}
spec:
  replicas: {{ .cfg.replicas }}
  revisionHistoryLimit: 3
  selector:
    matchLabels:
      {{- include "telconova.selector" (dict "name" .name) | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "telconova.labels" $root | nindent 8 }}
        {{- include "telconova.selector" (dict "name" .name) | nindent 8 }}
        app.kubernetes.io/component: {{ .component }}
      {{- with .podAnnotations }}
      annotations:
        {{- toYaml . | nindent 8 }}
      {{- end }}
    spec:
      serviceAccountName: telconova-app
      automountServiceAccountToken: false
      securityContext:
        {{- toYaml $root.Values.podSecurityContext | nindent 8 }}
      containers:
        - name: {{ .name }}
          image: {{ include "telconova.image" (dict "root" $root "image" .cfg.image) }}
          imagePullPolicy: {{ $root.Values.image.pullPolicy }}
          {{- with .command }}
          command:
            {{- toYaml . | nindent 12 }}
          {{- end }}
          ports:
            - name: http
              containerPort: 8000
              protocol: TCP
          env:
            - name: LOG_LEVEL
              value: {{ $root.Values.logLevel | quote }}
            {{- with .env }}
            {{- toYaml . | nindent 12 }}
            {{- end }}
          {{- with .secretName }}
          envFrom:
            - secretRef:
                name: {{ . }}
          {{- end }}
          readinessProbe:
            httpGet: {path: {{ .health }}, port: http}
            periodSeconds: 10
            timeoutSeconds: 3
            failureThreshold: 3
          livenessProbe:
            httpGet: {path: {{ .health }}, port: http}
            initialDelaySeconds: 20
            periodSeconds: 20
            timeoutSeconds: 3
            failureThreshold: 3
          resources:
            {{- toYaml .cfg.resources | nindent 12 }}
          securityContext:
            {{- toYaml $root.Values.securityContext | nindent 12 }}
          volumeMounts:
            - name: tmp
              mountPath: /tmp
            {{- with .mounts }}
            {{- toYaml . | nindent 12 }}
            {{- end }}
      volumes:
        - name: tmp
          emptyDir: {}
        {{- with .volumes }}
        {{- toYaml . | nindent 8 }}
        {{- end }}
---
apiVersion: v1
kind: Service
metadata:
  name: {{ .name }}
  labels:
    {{- include "telconova.labels" $root | nindent 4 }}
    {{- include "telconova.selector" (dict "name" .name) | nindent 4 }}
spec:
  selector:
    {{- include "telconova.selector" (dict "name" .name) | nindent 4 }}
  ports:
    - name: http
      port: 8000
      targetPort: http
{{- end }}
