#!/usr/bin/env bash
# Roda TODAS as suítes de teste, uma depois da outra, contra o ambiente no ar (Passo 16).
#
# Uso, na raiz do repositório, com `docker compose up -d --build --wait` já executado:
#
#     bash docs/homologacao/rodar_suites.sh [arquivo-de-saida]
#
# Cada suíte roda num container python:3.12-slim descartável (nada é instalado no host) e fala
# com a borda (8000), o admin do provider-fake (8090) e o gateway (4000) pelo host. Em sequência,
# nunca em paralelo: as suítes mudam o modo de falha do provider, que é estado global. Leva
# ~25 min. O relatório do mês inteiro (~6 min) só roda com RUN_MONTHLY_REPORT=1 no ambiente.
set -u
OUT="${1:-suites.txt}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
MOUNT="$ROOT"
case "$(uname -s)" in MINGW*|MSYS*) export MSYS_NO_PATHCONV=1; MOUNT="$(cd "$ROOT" && pwd -W)";; esac
ENVS=(-e PYTHONDONTWRITEBYTECODE=1 -e HELPDESK_BASE_URL=http://host.docker.internal:8000
      -e PROVIDER_ADMIN_URL=http://host.docker.internal:8090 -e GATEWAY_URL=http://host.docker.internal:4000
      -e RUN_MONTHLY_REPORT="${RUN_MONTHLY_REPORT:-0}")

run() {  # nome, requirements, alvo do pytest
  local name="$1" req="$2" target="$3" start end
  start=$(date +%s)
  echo "===== $name ($(date -u +%FT%TZ))" | tee -a "$OUT"
  docker run --rm --add-host=host.docker.internal:host-gateway -v "$MOUNT:/w" -w /w "${ENVS[@]}" python:3.12-slim \
    sh -c "pip install -q --root-user-action=ignore -r $req >/dev/null 2>&1 && python -m pytest $target -q -rs -p no:cacheprovider" \
    2>&1 | tail -8 | tee -a "$OUT"
  end=$(date +%s)
  echo "----- $name: $((end - start)) s" | tee -a "$OUT"
}

: > "$OUT"
curl -s -X POST localhost:8090/admin/reset > /dev/null
run metricas         "metrics/requirements.txt -r tests/requirements.txt" tests/metrics
run caracterizacao   tests/requirements.txt              tests/characterization
run resiliencia      tests/resilience/requirements.txt   tests/resilience
run fallback         tests/fallback/requirements.txt     tests/fallback
run governanca       tests/governance/requirements.txt   tests/governance
run execucao         tests/execution/requirements.txt    tests/execution
curl -s -X POST localhost:8090/admin/reset > /dev/null
echo "Resumo em $OUT"
