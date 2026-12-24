{{- define "slug" -}}
{{ . | trimSuffix ".lab.mateuseap.com" | replace "." "-" | trunc 50 | trimSuffix "-" }}
{{- end }}
{{- define "size" -}}
{{- $sizes := dict "small" (list "10m" "32Mi" "96Mi") "medium" (list "20m" "96Mi" "256Mi") "large" (list "50m" "192Mi" "512Mi") -}}
{{- $s := index $sizes .Values.size -}}
requests: { cpu: {{ index $s 0 }}, memory: {{ index $s 1 }} }
limits: { memory: {{ index $s 2 }} }
{{- end }}
