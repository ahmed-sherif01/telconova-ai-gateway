{{- define "telconova.labels" -}}
app.kubernetes.io/part-of: telconova
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}
