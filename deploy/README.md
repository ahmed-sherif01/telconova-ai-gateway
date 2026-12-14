# TelcoNova on Kubernetes (minikube + Helm)

The same platform as the Docker Compose stack, deployed with Helm onto a local minikube cluster.
Docker Compose stays the quickest way to run it; this is the Kubernetes deployment path.

## Layout

Three namespaces, one per concern, each installed as its own Helm release(s) by
[`helmfile.yaml.gotmpl`](helmfile.yaml.gotmpl):

| Namespace | Releases | Runs |
| --- | --- | --- |
| `telconova-app` | [`charts/telconova-app`](charts/telconova-app) | chat UI, orchestrator, tools API, **policy gateway** |
| `telconova-models` | [`charts/telconova-models`](charts/telconova-models) | LiteLLM, its Postgres, and either the two **vLLM** servers (`gpu`) or the two **mock** models (`mock`) |
| `telconova-observability` | `kube-prometheus-stack`, `loki`, `tempo`, `alloy`, `prometheus-blackbox-exporter` (upstream charts) + [`charts/telconova-observability`](charts/telconova-observability) | Prometheus Operator, Prometheus, Grafana, Loki, Tempo, Alloy, health probes; our dashboards, alert rules and probes |

Configuration has one source of truth for both Compose and Kubernetes: the helmfile reads
`infra/litellm/config.yaml`, `infra/model_garden.yaml`, `infra/alloy/config.alloy`,
`infra/grafana/dashboards/*.json`, `infra/prometheus/rules/telconova.yml` and
`infra/blackbox/blackbox.yml` straight from the repository.

## Prerequisites

- Docker, and the NVIDIA Container Toolkit for GPU mode.
- The tools pinned in [`mise.toml`](../mise.toml): minikube, helm, helmfile, kubectl, kind and
  kubeconform. With [mise](https://mise.jdx.dev): `mise install` in the repository.
- `.env` with secrets: `make env` (the same file the Compose stack uses).
- For GPU mode, the model weights in `~/.cache/huggingface` (see the main README's
  "Where vLLM plugs in").

## Run it

```bash
make k8s-up                    # mock models: cluster, images, namespaces, secrets, every release
make k8s-up K8S_ENV=gpu        # real vLLM on the GPU (stop the Compose vLLM servers first)
make k8s-status                # pods per namespace and the ingress hosts
make k8s-test-leak             # the leak test suite, against the cluster (mock mode)
make k8s-down                  # uninstall the releases; make k8s-delete removes the cluster
```

`make k8s-up` is idempotent: it reuses a running cluster, rebuilds and reloads the images, and
upgrades the releases.

| Step | Target | What it does |
| --- | --- | --- |
| 1 | `k8s-cluster` | `minikube start` with the Docker driver, `--gpus=all`, Calico, 8 CPUs, 24 GB, and `~/.cache/huggingface` mounted at `/hf-cache`; enables the NGINX ingress |
| 2 | `k8s-images` | builds the service images and `minikube image load`s them; nothing is pushed anywhere |
| 3 | `k8s-secrets` | applies [`namespaces.yaml`](namespaces.yaml), then turns `.env` into Secrets ([`scripts/k8s_secrets.py`](../scripts/k8s_secrets.py)) |
| 4 | `k8s-sync` | `helmfile -e <env> sync`: observability first, then models, then the app, each waiting until healthy |

**GPU mode** uses the same 4-bit AWQ models and flags as Compose, including `--max-num-seqs=8`. The GPU
has 12 GB and Compose's vLLM servers use about 10 GB of it, so stop those first
(`docker compose stop vllm-trusted vllm-external`). The two vLLM pods share the one GPU through
the NVIDIA device plugin's **time-slicing** (installed by the helmfile in place of minikube's
addon, and scheduled through the `nvidia.com/gpu.present=true` node label the cluster script
adds); the node then advertises 2 GPUs. Their memory split is still set by
`--gpu-memory-utilization` (0.5 / 0.35).

minikube runs its own Docker daemon, so it cannot see the host's images. `make k8s-images
K8S_ENV=gpu` copies the host's `vllm/vllm-openai` image (about 36 GB) into minikube with
`minikube image load` instead of downloading it again, and the vLLM pods never pull an image that
is already present. If the host does not have it, the cluster pulls it from Docker Hub.

Measured on the RTX 3060 (14 December 2026): trusted ready in 85 s and external in 205 s (it waits
for trusted), KV cache about 41,600 and 97,900 tokens, 10.2 of 12 GB in use. Through the ingress
the bill question took 1.8 s on trusted with the IBAN masked, roaming 1.8 s on external, salary
blocked in 4 ms; the live leak tests passed, and a k6 smoke run had 0 routing violations with p95
1.2 s (general) and 1.4 s (customer), the same as Compose.

## Access

| Host | What |
| --- | --- |
| `http://chat.telconova.local` | Chat UI |
| `http://grafana.telconova.local` | Grafana (`admin`, `GRAFANA_ADMIN_PASSWORD` from `.env`) |
| `http://gateway.telconova.local` | Policy gateway API (needs `CHAT_APP_API_KEY`) |

All three go through the ingress controller at `minikube ip` (usually `192.168.49.2`), port 80.

- **On this machine:** add the hosts to `/etc/hosts` pointing at `minikube ip`, or without root:
  `curl --resolve chat.telconova.local:80:$(minikube ip) http://chat.telconova.local`.
- **From another machine over SSH** (e.g. a Mac on Tailscale): forward a local port to the
  ingress, and point the hostnames at localhost:

  ```bash
  ssh -N -L 8088:192.168.49.2:80 <user>@<server>
  # /etc/hosts on the Mac:  127.0.0.1 chat.telconova.local grafana.telconova.local gateway.telconova.local
  # then open http://chat.telconova.local:8088 and http://grafana.telconova.local:8088
  ```

- **For tests and tools:** `make k8s-forward` port-forwards the gateway (8080), orchestrator
  (8081), tools API (8090), Tempo (3200) and the mocks (8010/8011): the same ports as Compose, so
  `make load-test` and the leak tests work unchanged.

## Security

**Pod Security Standards** per namespace ([`namespaces.yaml`](namespaces.yaml)): `telconova-app`
enforces `restricted`; `telconova-models` and `telconova-observability` are `privileged` because
vLLM needs the GPU and a hostPath mount of the model cache, and node-exporter reads host metrics.

Every TelcoNova workload runs with a read-only root filesystem, all capabilities dropped, no
privilege escalation, the runtime's default seccomp profile, no service account token, resource
requests and limits, and readiness and liveness probes. The app tier also runs as non-root
(uid 10001), and Postgres as its own user.

**NetworkPolicies** (enforced by Calico) mirror the Compose stack's internal networks: each
TelcoNova namespace starts from **default deny** for ingress and egress, then allows only:

| From | To | Port |
| --- | --- | --- |
| ingress controller | UI, gateway, Grafana | 8000, 3000 |
| UI | orchestrator | 8000 |
| orchestrator | gateway, tools API | 8000 |
| **gateway** (the only bridge) | **LiteLLM** in `telconova-models` | 4000 |
| LiteLLM | model servers, Postgres | 8000, 5432 |
| app pods, mock models | Alloy | 4318 (OTLP) |
| Prometheus, blackbox exporter | app and model pods | 8000, 4000, 5432 |
| every pod | kube-dns | 53 |

The model namespace has no egress beyond that: vLLM runs offline (`HF_HUB_OFFLINE=1`) and LiteLLM
uses its bundled cost map. The observability namespace denies ingress from outside except OTLP to
Alloy and the ingress to Grafana; its egress stays open, because the operator,
kube-state-metrics and Alloy talk to the Kubernetes API and Prometheus scrapes the other tiers.

**Secrets** never go into values files or git: `scripts/k8s_secrets.py` builds one Secret per
consumer, in its namespace, with only the keys that consumer needs (`gateway-secrets`,
`orchestrator-secrets`, `tools-api-secrets`, `litellm-secrets`, `litellm-db`, `vllm-secrets`,
`grafana-admin`).

## Observability

- **Metrics:** Prometheus (operator-managed) scrapes the gateway and vLLM through
  ServiceMonitors, Alloy through its chart's ServiceMonitor, and every service's health through
  the blackbox exporter `Probe`s `health-app` and `health-models`, keeping the `job` and `service`
  labels the dashboards and alerts expect. Alloy remote-writes span metrics and the service graph.
- **Alerts:** `infra/prometheus/rules/telconova.yml` becomes a `PrometheusRule`, alongside
  kube-prometheus-stack's Kubernetes alerts (minus the control-plane ones that only make noise on
  minikube, and Watchdog). Alertmanager stays off, as in Compose.
- **Dashboards:** the three dashboards load through Grafana's sidecar into a TelcoNova folder,
  with the same datasource UIDs (`prometheus`, `loki`, `tempo`) as Compose.

## CI

The `Helm charts and kind smoke test` job in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)
lints the charts, validates every rendered manifest with kubeconform (including the Prometheus
Operator CRDs), creates a kind cluster, and installs the app and the mock models. It does not
install the observability stack: a GitHub-hosted kind node runs out of CPU once Prometheus,
Grafana, Loki, Tempo and Alloy are up, and the gateway and orchestrator stay Pending. The
Compose job still checks that traces hold no raw values. The leak tests against the cluster
cover masking, routing and logs.

## Compared with Docker Compose

| | Compose | Kubernetes |
| --- | --- | --- |
| Isolation | internal Docker networks | namespaces + default-deny NetworkPolicies |
| Start order | `depends_on: service_healthy` | readiness probes + helmfile `needs` |
| Config | bind-mounted files | ConfigMaps rendered from the same files |
| Secrets | `.env`, per-container env lists | per-consumer Secrets from `.env` |
| Metrics discovery | static scrape config | ServiceMonitors and Probes |
| Langfuse | optional profile | not included |

## Troubleshooting

- **Pods stuck in `ImagePullBackOff` with `lookup … server misbehaving`:** the node cannot
  resolve names. This happens when the host's DNS resolver only answers on Docker's default bridge
  (e.g. `"dns": ["172.17.0.1"]` in `/etc/docker/daemon.json`). Pass a DNS server the node can
  reach, such as your router: `make k8s-cluster MINIKUBE_DNS=192.168.1.1`.
- **vLLM pod `Pending` with `Insufficient nvidia.com/gpu`:** GPU mode needs the time-slicing
  device plugin (`make k8s-up K8S_ENV=gpu` installs it) and Compose's vLLM servers stopped.
- **vLLM pod restarts while loading:** the startup probe allows ten minutes; check
  `kubectl -n telconova-models logs deploy/vllm-trusted` for memory errors.
