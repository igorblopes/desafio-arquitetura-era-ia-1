"""Tempos da F3 assíncrona pela BORDA (Passo 15): aceite em até 1 s e o relatório do mês.

Os testes rápidos medem o aceite e mostram que ele não depende do processamento. O do mês
inteiro (5.000 tickets, 34 lotes, ~5,6 min e ~US$ 0,85 do orçamento da chave do helpdesk)
só roda quando pedido:

    RUN_MONTHLY_REPORT=1 python -m pytest tests/execution/test_report_latency.py -v

(o mesmo roteiro, com evidência em JSON: docs/assincrono/validar_relatorio.py mensal)
"""

import os
import time
from datetime import datetime, timezone

import pytest

from conftest import CLA_L, DAY1, F3_ACCEPT_LIMIT, MONTH, REPORTS


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def test_aceite_de_um_dia_em_ate_1s_com_provider_normal(edge):
    times = []
    for _ in range(5):
        run = edge.report(DAY1)
        assert run.accepted.status_code == 202 and run.state == "done"
        times.append(run.accept_s)
    assert max(times) <= F3_ACCEPT_LIMIT


def test_aceite_do_mes_nao_espera_o_processamento(edge):
    """Com os providers em erro o job falha em segundos; o aceite é o mesmo de sempre, porque
    o POST só valida, registra e entrega ao executor (nem lê os 5.000 tickets)."""
    edge.fail(None, "error_500", provider="openai")
    edge.fail(None, "error_500", provider="anthropic")
    start = time.perf_counter()
    accepted = edge.client.post(REPORTS, json=MONTH)
    assert accepted.status_code == 202 and time.perf_counter() - start <= F3_ACCEPT_LIMIT
    run_end = time.monotonic() + 30
    while time.monotonic() < run_end and edge.client.get(accepted.headers["location"]).json()["state"] != "failed":
        time.sleep(0.25)


def test_status_responde_rapido_durante_o_processamento(edge):
    accepted = edge.client.post(REPORTS, json=DAY1)
    times = []
    for _ in range(10):
        start = time.perf_counter()
        response = edge.client.get(accepted.headers["location"], follow_redirects=False)
        times.append(time.perf_counter() - start)
        assert response.status_code in (200, 303)
        time.sleep(0.2)
    assert max(times) < 0.5
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if edge.client.get(accepted.headers["location"], follow_redirects=False).status_code == 303:
            break
        time.sleep(0.5)


@pytest.mark.skipif(os.environ.get("RUN_MONTHLY_REPORT") != "1",
                    reason="relatório do mês: ~5,6 min; rode com RUN_MONTHLY_REPORT=1")
def test_relatorio_do_mes_5000_tickets_em_34_lotes(edge):
    since = utc()
    run = edge.report(MONTH, interval=5.0, limit=30 * 60)

    assert run.accepted.status_code == 202 and run.accept_s <= F3_ACCEPT_LIMIT
    assert run.state == "done", run.status
    report = run.result.json()
    assert run.result.status_code == 200
    assert (report["start"], report["end"], report["total_tickets"]) == ("2026-08-01", "2026-08-31", 5000)
    assert report["topics"] and all(t["count"] > 0 and 1 <= len(t["examples"]) <= 3 for t in report["topics"])
    calls = [c for c in edge.calls("topics") if c["ts"] >= since]
    assert len(calls) == 34 and {(c["model"], c["status"]) for c in calls} == {(CLA_L, 200)}
    done = [int(body["progress"].split("/")[0]) for _, _, body in run.polls if "progress" in body]
    assert done == sorted(done) and all(n % 150 == 0 for n in done)
    assert edge.client.get(f"{REPORTS}/{run.job_id}").json() == report
    assert len([c for c in edge.calls("topics") if c["ts"] >= since]) == 34
