"""Contrato assíncrono da F3 pela BORDA, com app, gateway e provider-fake reais (Passo 15).

    POST /reports/topics              202 + Location + Retry-After (ou 422 / 503 sem tarefa)
    GET  /reports/topics/status/{id}  200 pending|running|failed  ·  303 done  ·  404
    GET  /reports/topics/{id}         200 relatório  ·  409 não concluído  ·  404

O resultado de negócio é o mesmo da v1: o golden master da caracterização para 1 dia.
"""

import json
import pathlib
import uuid
from datetime import datetime, timezone

from conftest import CLA_L, DAY1, DAYS2, F3_ACCEPT_LIMIT, REPORTS

GOLDEN = pathlib.Path(__file__).resolve().parents[1] / "characterization" / "expected" / "topics_2026-08-01.json"


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def topics_calls(edge, since: str) -> list[dict]:
    return [c for c in edge.calls("topics") if c["ts"] >= since]


def test_aceite_202_rapido_com_location_e_retry_after(edge):
    since = utc()
    run = edge.report(DAY1)

    accepted = run.accepted
    assert accepted.status_code == 202
    assert run.accept_s <= F3_ACCEPT_LIMIT
    job_id = accepted.json()["job_id"]
    assert uuid.UUID(job_id).version == 4 and accepted.json()["state"] == "pending"
    assert accepted.headers["location"] == f"{REPORTS}/status/{job_id}"
    assert int(accepted.headers["retry-after"]) > 0
    assert run.state == "done"
    assert all(ts >= since for ts in (c["ts"] for c in topics_calls(edge, since)))


def test_status_200_com_progresso_real_e_303_no_fim(edge):
    run = edge.report(DAYS2)

    intermediate = run.polls[:-1]
    assert intermediate and all(code == 200 for _, code, _ in intermediate)
    assert {body["state"] for _, _, body in intermediate} <= {"pending", "running"}
    progress = [body["progress"] for _, _, body in intermediate if "progress" in body]
    assert set(progress) <= {"0/274", "150/274"} and "0/274" in progress
    _, code, _ = run.polls[-1]
    assert code == 303


def test_resultado_igual_ao_da_v1_e_lido_sem_chamar_o_modelo(edge):
    since = utc()
    run = edge.report(DAY1)

    assert run.result.status_code == 200
    assert run.result.json() == json.loads(GOLDEN.read_text(encoding="utf-8"))["body"]
    url = f"{REPORTS}/{run.job_id}"
    calls = len(topics_calls(edge, since))
    assert calls == 1
    for _ in range(3):
        again = edge.client.get(url)
        assert again.status_code == 200 and again.json() == run.result.json()
    status = edge.client.get(run.accepted.headers["location"], follow_redirects=False)
    assert status.status_code == 303 and status.headers["location"] == url
    assert len(topics_calls(edge, since)) == calls       # status e resultado não chamam o modelo


def test_periodo_sem_tickets_conclui_sem_chamadas(edge):
    since = utc()
    run = edge.report({"start": "2026-09-01", "end": "2026-09-30"})
    assert run.result.json() == {"start": "2026-09-01", "end": "2026-09-30", "total_tickets": 0, "topics": []}
    assert topics_calls(edge, since) == []


def test_entradas_invalidas_sao_422_sem_tarefa_e_sem_chamadas(edge):
    since = utc()
    for payload in ({"start": "2026-08-10", "end": "2026-08-01"}, {"start": "2026-08-01"},
                    {"start": "2026-13-01", "end": "2026-08-01"}, {"start": "01/08/2026", "end": "2026-08-01"}):
        response = edge.client.post(REPORTS, json=payload)
        assert response.status_code == 422 and "location" not in response.headers
    assert edge.client.post(REPORTS, json={"start": "2026-08-10", "end": "2026-08-01"}).json() == {
        "detail": "A data inicial é posterior à data final"}
    assert topics_calls(edge, since) == []


def test_identificadores_inexistentes_e_resultado_nao_concluido(edge):
    unknown = str(uuid.uuid4())
    for path in (f"{REPORTS}/status/{unknown}", f"{REPORTS}/{unknown}", f"{REPORTS}/status/7f3a"):
        response = edge.client.get(path, follow_redirects=False)
        assert response.status_code == 404
        assert response.json() == {"detail": "Relatório não encontrado", "code": "report_not_found"}

    accepted = edge.client.post(REPORTS, json=DAY1)
    early = edge.client.get(f"{REPORTS}/{accepted.json()['job_id']}")
    assert early.status_code == 409 and early.json()["state"] in ("pending", "running")
    assert early.headers["location"] == accepted.headers["location"]

    edge.fail(CLA_L, "error_500")
    edge.fail("gpt-fake-large", "error_500")
    failed = edge.report(DAY1)
    assert failed.state == "failed"
    late = edge.client.get(f"{REPORTS}/{failed.job_id}")
    assert late.status_code == 409 and late.json()["state"] == "failed" and "topics" not in late.json()
