#!/usr/bin/env bash
# Start (or reuse) the minikube cluster TelcoNova runs on. Idempotent.
#
#   K8S_ENV        mock (default) or gpu
#   MINIKUBE_CPUS / MINIKUBE_MEMORY / MINIKUBE_DISK   resources (default 8 / 24g / 60g)
#   HF_CACHE_DIR   host Hugging Face cache mounted at /hf-cache (default ~/.cache/huggingface)
#   MINIKUBE_DNS   optional DNS server for the node. Needed when the host's resolver does not answer
#                  on minikube's network gateway, so the node cannot pull images (e.g. your router).
set -euo pipefail

K8S_ENV=${K8S_ENV:-mock}
HF_CACHE_DIR=${HF_CACHE_DIR:-$HOME/.cache/huggingface}

if minikube status --format '{{.Host}}' 2>/dev/null | grep -q Running; then
  echo "minikube is already running"
else
  # --gpus needs the docker driver and runtime; Calico enforces the NetworkPolicies.
  minikube start \
    --driver=docker --container-runtime=docker --gpus=all \
    --cni=calico \
    --cpus="${MINIKUBE_CPUS:-8}" --memory="${MINIKUBE_MEMORY:-24g}" --disk-size="${MINIKUBE_DISK:-60g}" \
    --mount --mount-string="${HF_CACHE_DIR}:/hf-cache"
fi

if [[ -n "${MINIKUBE_DNS:-}" ]]; then
  # resolv.conf is bind-mounted into the node: rewrite it in place instead of replacing the file.
  minikube ssh -- "sed 's/^nameserver .*/nameserver ${MINIKUBE_DNS}/' /etc/resolv.conf > /tmp/resolv.conf && sudo tee /etc/resolv.conf < /tmp/resolv.conf >/dev/null"
  echo "node DNS set to ${MINIKUBE_DNS}"
fi

kubectl wait --for=condition=Ready node --all --timeout=600s
minikube addons enable ingress >/dev/null
kubectl -n ingress-nginx rollout status deploy/ingress-nginx-controller --timeout=600s

if [[ "$K8S_ENV" == "gpu" ]]; then
  # The helmfile installs NVIDIA's device plugin with time-slicing (two pods share the GPU);
  # minikube's addon would register the same resource without sharing.
  minikube addons disable nvidia-device-plugin >/dev/null || true
  # NVIDIA's chart only schedules on nodes labelled as having a GPU. On a real cluster GPU feature
  # discovery adds this label; minikube's single node gets it here.
  kubectl label node --all nvidia.com/gpu.present=true --overwrite >/dev/null
fi

echo "minikube ready (ingress at $(minikube ip))"
