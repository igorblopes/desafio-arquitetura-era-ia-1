"""Resiliência da F3 assíncrona pela BORDA (Passo 15): retry e fallback por chamada no gateway,
falha definitiva por lote encerra o job, nenhum relatório parcial, nenhum job preso.

O critério obrigatório do enunciado é o primeiro teste: os dois providers INTEIROS em
error_500 (sem `model`), relatório do mês, `failed` com motivo em até 60 s contados de
antes do POST, sem 504 da borda e sem iniciar os demais lotes.
"""

import threading
import time
from datetime import datetime, timezone

import pytest

from conftest import (CLA_L, DAY1, DAYS2, DAYS3, F3_ACCEPT_LIMIT, F3_FAILURE_LIMIT, GPT_L, MINI, MONTH,
                      REPORTS)


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def sequence(edge, since: str) -> list[tuple[str, int]]:
    return [(c["model"], c["status"]) for c in edge.calls("topics") if c["ts"] >= since]


def test_dois_providers_inteiros_em_500_falham_o_mes_em_ate_60s(edge):
    edge.fail(None, "error_500", provider="openai")
    edge.fail(None, "error_500", provider="anthropic")
    since = utc()

    run = edge.report(MONTH)

    assert run.accepted.status_code == 202 and run.accept_s <= F3_ACCEPT_LIMIT
    assert run.state == "failed" and run.terminal_s <= F3_FAILURE_LIMIT
    assert run.status["reason"] and run.status["code"] == "model_unavailable"
    assert run.status["progress"] == "0/5000"
    assert all(code != 504 for _, code, _ in run.polls)
    time.sleep(3)  # janela para um lote que começasse depois da falha
    # 1º lote: primário 2x (retry) + equivalente 1x; os outros 33 lotes nunca começam
    assert sequence(edge, since) == [(CLA_L, 500), (CLA_L, 500), (GPT_L, 500)]
    result = edge.client.get(f"{REPORTS}/{run.job_id}")
    assert result.status_code == 409 and "topics" not in result.json()


def test_primario_em_500_cada_lote_recupera_no_equivalente(edge):
    normal = edge.report(DAYS2).result.json()
    edge.reset()
    edge.fail(CLA_L, "error_500")
    since = utc()

    run = edge.report(DAYS2)

    assert run.state == "done" and run.result.json() == normal          # mesmo relatório
    assert sequence(edge, since) == [(CLA_L, 500), (CLA_L, 500), (GPT_L, 200)] * 2


def test_falha_definitiva_no_meio_preserva_o_progresso_e_nao_publica(edge):
    """O 1º lote chega ao provider no modo normal; depois os dois providers caem."""
    since = utc()
    result: list = []
    worker = threading.Thread(target=lambda: result.append(edge.report(DAYS3)))
    worker.start()
    limit = time.monotonic() + 15
    while not sequence(edge, since) and time.monotonic() < limit:
        time.sleep(0.05)
    edge.fail(None, "error_500", provider="openai")
    edge.fail(None, "error_500", provider="anthropic")
    worker.join()
    run = result[0]

    assert run.state == "failed" and run.status["progress"] == "150/443"
    assert run.status["code"] == "model_unavailable"
    time.sleep(3)
    # lote 1 uma vez (não repetido), lote 2 com a política inteira, lote 3 nunca
    assert sequence(edge, since) == [(CLA_L, 200), (CLA_L, 500), (CLA_L, 500), (GPT_L, 500)]
    assert edge.client.get(f"{REPORTS}/{run.job_id}").status_code == 409


def test_dois_large_fora_falha_sem_chamar_mini(edge):
    edge.fail(CLA_L, "error_500")
    edge.fail(GPT_L, "error_500")
    since = utc()

    run = edge.report(DAY1)

    assert run.state == "failed" and run.status["code"] == "model_unavailable"
    assert sequence(edge, since) == [(CLA_L, 500), (CLA_L, 500), (GPT_L, 500)]
    assert not {c["model"] for c in edge.calls("topics") if c["ts"] >= since} & MINI


def test_primario_travado_lote_recupera_no_equivalente(edge):
    edge.fail(CLA_L, "timeout")
    since = utc()

    run = edge.report(DAY1, limit=60)

    assert run.state == "done" and run.result.json()["total_tickets"] == 137
    assert sequence(edge, since) == [(CLA_L, 504), (GPT_L, 200)]
    assert 20 <= run.terminal_s <= 26     # 12 s de timeout + ~10 s do equivalente


def test_tudo_travado_termina_em_failed_sem_ficar_running(edge):
    edge.fail(None, "timeout", provider="openai")
    edge.fail(None, "timeout", provider="anthropic")

    run = edge.report(DAY1, limit=60)

    assert run.state == "failed" and run.status["code"] == "model_timeout"
    assert run.terminal_s <= 27            # 12 + 12 s no gateway, dentro do deadline de 25 s por lote
    assert all(code == 200 for _, code, _ in run.polls)   # nunca um 504 da borda


@pytest.mark.parametrize("mode", ["error_500"])
def test_capacidade_esgotada_recusa_com_503_e_sem_tarefa(edge, mode):
    edge.fail(None, mode, provider="openai")
    edge.fail(None, mode, provider="anthropic")
    answers = [edge.client.post(REPORTS, json=DAY1) for _ in range(7)]

    assert [a.status_code for a in answers] == [202] * 6 + [503]
    assert answers[-1].json()["code"] == "report_capacity_exceeded"
    assert answers[-1].headers["retry-after"] == "30" and "location" not in answers[-1].headers
    deadline = time.monotonic() + 60
    for a in answers[:6]:
        while time.monotonic() < deadline:
            body = edge.client.get(a.headers["location"]).json()
            if body["state"] == "failed":
                break
            time.sleep(0.25)
        assert body["state"] == "failed"
