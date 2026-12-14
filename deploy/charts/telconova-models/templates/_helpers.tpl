{{- define "telconova.labels" -}}
app.kubernetes.io/part-of: telconova
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{- define "telconova.selector" -}}
app.kubernetes.io/name: {{ .name }}
app.kubernetes.io/instance: telconova
{{- end }}

{{/* Service names LiteLLM uses for each tier, by mode. */}}
{{- define "telconova.tierHost" -}}
{{- if eq .root.Values.mode "vllm" -}}vllm-{{ .tier }}{{- else -}}mock-llm-{{ .tier }}{{- end -}}
{{- end }}

{{- define "telconova.restricted" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end }}
