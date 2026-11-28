"""Governança na F3 assíncrona: app real EM PROCESSO, gateway e provider-fake reais (Passo 15).

Um relatório é uma solicitação HTTP ao helpdesk e N requisições ao gateway (uma por lote,
mais retries e fallbacks lá dentro). Cada requisição passa pela chave virtual: orçamento e
RPM podem recusar o 1º lote ou um lote do meio. A recusa é decidida pelo gateway ANTES do
roteamento: não chega ao provider, não dispara retry nem fallback, e o job termina em
`failed` com o motivo, sem relatório parcial e sem trocar de chave.

Cada teste cria a sua chave efêmera (master key = papel do provisionamento) e a apaga no
fim; a chave do helpdesk nunca é consumida aqui.
"""

import os
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from conftest import CLA_L, DAY1, DAYS3, ROOT, T42

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://localhost:4000")
CAPABILITIES = ["topics-report", "ticket-classification"]
DAYS5 = {"start": "2026-08-01", "end": "2026-08-05"}   # 5 lotes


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
        key = f"sk-test-report-{uuid.uuid4().hex[:12]}"
        response = admin.post("/key/generate", json={
            "key": key, "key_alias": f"test-report-{key[-12:]}", "models": CAPABILITIES, **policy})
        assert response.status_code == 200, response.text
        created.append(key)
        return key

    yield new
    admin.post("/key/delete", json={"keys": created})
    admin.close()


@pytest.fixture
def report_app(monkeypatch, edge):
    """Devolve run(key, period): o relatório pela app real com a chave dada, até o terminal."""
    monkeypatch.setenv("EXEC_TEST_GATEWAY_URL", GATEWAY_URL)

    def run(helpdesk, key: str, period: dict) -> tuple[dict, int, list[tuple[str, int]]]:
        from helpdesk import config
        from helpdesk.adapters.gateway import GatewayLanguageModel
        monkeypatch.setattr(config, "TICKETS_FILE", str(ROOT / "data" / "tickets.jsonl"))
        monkeypatch.setattr(config, "GATEWAY_API_KEY", key)
        monkeypatch.setattr(helpdesk, "language_model", GatewayLanguageModel())
        before = {c["id"] for c in edge.provider.get("/admin/calls", params={"last": 500}).json()}
        with TestClient(helpdesk.app) as client:
            accepted = client.post("/reports/topics", json=period)
            assert accepted.status_code == 202
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                status = client.get(accepted.headers["location"], follow_redirects=False)
                body = status.json() if status.status_code != 303 else {"state": "done"}
                if body["state"] in ("done", "failed"):
                    break
                time.sleep(0.25)
            result = client.get(f"/reports/topics/{accepted.json()['job_id']}")
        time.sleep(1.0)
        new = [c for c in edge.provider.get("/admin/calls", params={"last": 500}).json() if c["id"] not in before]
        new.sort(key=lambda c: c["ts"])
        return body, result.status_code, [(c["model"], c["status"]) for c in new if c["task"] == "topics"]

    return run


def _classify(key: str) -> int:
    return httpx.post(f"{GATEWAY_URL}/v1/chat/completions", timeout=30.0,
                      headers={"Authorization": f"Bearer {key}"},
                      json={"model": "ticket-classification",
                            "messages": [{"role": "user", "content": "TASK: classify\n" + T42}]}).status_code


def _exhaust_budget(key: str) -> None:
    for _ in range(8):
        time.sleep(1.0)
        if _classify(key) != 200:
            time.sleep(1.0)
            if _classify(key) != 200:
                return
    raise AssertionError("o orçamento não esgotou")


def test_orcamento_esgotado_antes_falha_sem_chamar_o_provider(report_app, helpdesk, edge, keys):
    key = keys(max_budget=0.0004)
    _exhaust_budget(key)
    edge.fail(CLA_L, "error_500")    # nem com o primário em falha há fallback que contorne

    status, result, calls = report_app(helpdesk, key, DAY1)

    assert status["state"] == "failed" and status["code"] == "model_budget_exceeded"
    assert status["progress"] == "0/137" and result == 409
    assert calls == []


def test_rpm_esgotado_no_meio_encerra_no_lote_recusado(report_app, helpdesk, edge, keys):
    key = keys(max_budget=1.0, rpm_limit=2)    # 2 lotes por janela de 60 s; o 3º é recusado

    status, result, calls = report_app(helpdesk, key, DAYS3)

    assert status["state"] == "failed" and status["code"] == "model_throttled"
    assert status["progress"] == "300/443" and result == 409
    assert calls == [(CLA_L, 200), (CLA_L, 200)]   # o lote recusado não chegou ao provider


def test_orcamento_que_acaba_durante_o_processamento_encerra_sem_relatorio(report_app, helpdesk, edge, keys):
    """Orçamento para ~1 lote (US$ 0,025 cada). O gasto vai ao banco em lote (10 a 15 s), então
    o gateway pode deixar passar mais um lote antes de recusar: o teste não fixa em qual lote
    a recusa acontece, só que ela acontece, sem fallback, sem relatório e sem os 5 lotes."""
    key = keys(max_budget=0.03)

    status, result, calls = report_app(helpdesk, key, DAYS5)

    assert status["state"] == "failed" and status["code"] == "model_budget_exceeded"
    done, total = (int(x) for x in status["progress"].split("/"))
    assert 150 <= done < total and result == 409
    assert calls == [(CLA_L, 200)] * (done // 150)  # só lotes autorizados chegaram ao provider


def test_credencial_invalida_falha_sem_trocar_de_chave(report_app, helpdesk, edge):
    status, result, calls = report_app(helpdesk, "sk-chave-inexistente-0000", DAY1)

    assert status["state"] == "failed" and status["code"] == "model_rejected"
    assert "sk-" not in status["reason"] and result == 409
    assert calls == []
