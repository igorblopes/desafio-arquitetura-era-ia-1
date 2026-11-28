"""Recusas de governança na F2 em streaming (app real em processo, gateway real; Passo 14).

Streaming não pode contornar orçamento nem RPM: a recusa acontece no gateway ANTES do
roteamento, então chega à app antes de qualquer trecho e vira o mesmo JSON de erro das
outras features (503/502 com `code`), sem `200`, sem evento `end`, sem conteúdo fictício,
sem retry, sem fallback e sem chamada ao provider. Cada teste cria a sua chave efêmera
(com a master key, papel do provisionamento) e a apaga no fim; a chave do helpdesk nunca é
consumida. O mesmo cenário pela borda está em docs/streaming/evidencias/21-governanca-*.json.
"""

import os
import pathlib
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import CLA_L, F2_PATH, T42

ROOT = pathlib.Path(__file__).resolve().parents[2]
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://localhost:4000")
CAPABILITIES = ["reply-suggestion", "ticket-classification"]


def _master_key() -> str:
    path = ROOT / ".env" if (ROOT / ".env").exists() else ROOT / ".env.example"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("GATEWAY_MASTER_KEY="):
            return os.environ.get("GATEWAY_MASTER_KEY", line.split("=", 1)[1].strip())
    raise RuntimeError("GATEWAY_MASTER_KEY não encontrada")


@pytest.fixture
def keys():
    admin = httpx.Client(base_url=GATEWAY_URL, timeout=30.0,
                         headers={"Authorization": f"Bearer {_master_key()}"})
    created: list[str] = []

    def new(**policy) -> str:
        key = f"sk-test-streaming-{uuid.uuid4().hex[:12]}"
        response = admin.post("/key/generate", json={
            "key": key, "key_alias": f"test-streaming-{key[-12:]}", "models": CAPABILITIES, **policy})
        assert response.status_code == 200, response.text
        created.append(key)
        return key

    yield new
    admin.post("/key/delete", json={"keys": created})
    admin.close()


def _classify(key: str) -> int:
    """Chamada barata (F1, ~11 tokens) direto no gateway para consumir orçamento ou RPM."""
    return httpx.post(f"{GATEWAY_URL}/v1/chat/completions", timeout=30.0,
                      headers={"Authorization": f"Bearer {key}"},
                      json={"model": "ticket-classification",
                            "messages": [{"role": "user", "content": "TASK: classify\n" + T42}]}
                      ).status_code


def _exhaust_budget(key: str) -> None:
    for _ in range(8):
        time.sleep(1.0)
        if _classify(key) != 200:
            time.sleep(1.0)
            if _classify(key) != 200:
                return
    raise AssertionError("o orçamento não esgotou")


def _stream_through_app(helpdesk, monkeypatch, key: str, edge):
    from helpdesk import config
    from helpdesk.adapters.gateway import GatewayLanguageModel
    monkeypatch.setattr(config, "GATEWAY_API_KEY", key)
    monkeypatch.setattr(helpdesk, "language_model", GatewayLanguageModel())
    before = edge.all_calls()
    start = time.perf_counter()
    with TestClient(helpdesk.app).stream("POST", F2_PATH,
                                         json={"ticket_id": "TK-1", "text": T42}) as response:
        body = response.read().decode("utf-8")
    elapsed = time.perf_counter() - start
    time.sleep(0.5)
    return response, body, elapsed, edge.all_calls() - before


@pytest.fixture
def app_on_gateway(monkeypatch):
    monkeypatch.setenv("EXEC_TEST_GATEWAY_URL", GATEWAY_URL)


def _explicit_refusal(response, body: str, status: int, code: str) -> None:
    assert response.status_code == status, body
    assert response.headers["content-type"] == "application/json"   # não é um fluxo
    assert "event:" not in body and "chunk" not in body               # nada de end nem texto
    assert f'"code":"{code}"' in body


def test_orcamento_esgotado_recusa_o_fluxo_antes_do_provider(app_on_gateway, helpdesk, monkeypatch,
                                                             edge, keys):
    key = keys(max_budget=0.0004)
    _exhaust_budget(key)
    edge.fail(CLA_L, "error_500")   # nem com o primário em falha há fallback que contorne

    response, body, elapsed, new_calls = _stream_through_app(helpdesk, monkeypatch, key, edge)

    _explicit_refusal(response, body, 503, "model_budget_exceeded")
    assert new_calls == 0
    assert elapsed < 1.0


def test_rpm_esgotado_recusa_o_fluxo_com_retry_after(app_on_gateway, helpdesk, monkeypatch, edge, keys):
    key = keys(max_budget=1.0, rpm_limit=2)
    assert [_classify(key) for _ in range(2)] == [200, 200]

    response, body, elapsed, new_calls = _stream_through_app(helpdesk, monkeypatch, key, edge)

    _explicit_refusal(response, body, 503, "model_throttled")
    assert response.headers["retry-after"] == "60"
    assert new_calls == 0
    assert elapsed < 1.0


def test_fluxo_do_equivalente_e_cobrado_pelo_consumo_que_o_provider_informou(
        app_on_gateway, helpdesk, monkeypatch, edge, keys):
    """Fallback para o `gpt-fake-large` em streaming: a chave paga 19 tokens de entrada e 606
    de saída pelo preço do modelo que respondeu (US$ 0,0061075). Sem `include_usage` o
    gateway estimava os tokens com o próprio tokenizador e cobrava US$ 0,006815."""
    key = keys(max_budget=1.0)
    edge.fail(CLA_L, "error_500")

    response, body, _, _ = _stream_through_app(helpdesk, monkeypatch, key, edge)
    assert response.status_code == 200 and "event: end" in body

    admin = {"Authorization": f"Bearer {_master_key()}"}
    deadline, spend = time.monotonic() + 45, 0.0
    while time.monotonic() < deadline and spend == 0.0:   # o gasto vai ao banco em lote
        time.sleep(3.0)
        spend = httpx.get(f"{GATEWAY_URL}/key/info", params={"key": key}, headers=admin,
                          timeout=10.0).json()["info"]["spend"] or 0.0
    assert spend == pytest.approx(19 * 2.5e-6 + 606 * 10e-6, rel=1e-6)


def test_credencial_invalida_recusa_o_fluxo_sem_trocar_de_chave(app_on_gateway, helpdesk, monkeypatch, edge):
    response, body, _, new_calls = _stream_through_app(helpdesk, monkeypatch,
                                                       "sk-chave-inexistente-0000", edge)

    _explicit_refusal(response, body, 502, "model_rejected")
    assert "sk-" not in body
    assert new_calls == 0
