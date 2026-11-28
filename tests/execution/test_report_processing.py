"""Processamento e contrato HTTP da F3 assíncrona com o código REAL da app, em processo (Passo 15).

O modelo de linguagem é um substituto que responde como o simulador (temas por lote) e
deixa o teste provocar o que o simulador não provoca de forma determinística: falha num
lote específico, saída fora do contrato e lote lento. Os tickets são os de data/ (os
mesmos da borda). A prova com gateway e provider reais está em test_async_report.py,
test_report_failures.py e test_report_latency.py.
"""

import json
import re
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT

LINE = re.compile(r"^\[(TK-\d+)\] ", re.M)


class TopicsModel:
    """Responde `TASK: topics` contando os tickets do lote num tema por paridade do id."""

    def __init__(self, fail_on: int | None = None, error=None, output: str | None = None,
                 delay: float = 0.0) -> None:
        self.batches: list[list[str]] = []
        self.fail_on, self.error, self.output, self.delay = fail_on, error, output, delay
        self.lock = threading.Lock()

    def complete(self, capability: str, prompt: str) -> str:
        assert capability == "topics-report" and prompt.startswith("TASK: topics\n")
        ids = LINE.findall(prompt)
        with self.lock:
            self.batches.append(ids)
            number = len(self.batches)
        time.sleep(self.delay)
        if number == self.fail_on:
            raise self.error
        if self.output is not None:
            return self.output
        even = [i for i in ids if int(i[3:]) % 2 == 0]
        odd = [i for i in ids if int(i[3:]) % 2 == 1]
        return json.dumps({"topics": [t for t in (
            {"topic": "par", "count": len(even), "examples": even[:3]},
            {"topic": "ímpar", "count": len(odd), "examples": odd[:3]}) if t["count"]]})


@pytest.fixture
def app(helpdesk, monkeypatch):
    """App real em processo, com os tickets de data/ e um modelo substituto trocável."""
    from helpdesk import config
    monkeypatch.setattr(config, "TICKETS_FILE", str(ROOT / "data" / "tickets.jsonl"))

    def use(model):
        monkeypatch.setattr(helpdesk, "language_model", model)
        return model

    helpdesk.use = use
    with TestClient(helpdesk.app) as client:   # `with`: roda o lifespan (encerramento do executor)
        helpdesk.client = client
        yield helpdesk


def wait(client, location: str, limit: float = 10.0):
    deadline = time.monotonic() + limit
    seen = []
    while time.monotonic() < deadline:
        response = client.get(location, follow_redirects=False)
        body = response.json() if response.status_code != 303 else {"state": "done"}
        seen.append((response.status_code, body.get("state"), body.get("progress")))
        if response.status_code in (303, 404) or body.get("state") == "failed":
            return response, seen
        time.sleep(0.01)
    raise AssertionError(f"não terminou: {seen[-3:]}")


# ------------------------------------------------------------------ report.topics (serviço)

def test_lotes_de_150_progresso_real_e_agregacao(app):
    from helpdesk import report
    from helpdesk.schemas import PeriodInput
    model = TopicsModel()
    marks = []

    result = report.topics(PeriodInput(start="2026-08-01", end="2026-08-03"), model,
                           lambda processed, total: marks.append((processed, total)))

    sizes = [len(b) for b in model.batches]
    total = result.total_tickets
    assert sizes == [150] * (total // 150) + ([total % 150] if total % 150 else [])
    assert sum(sizes) == total and len({i for b in model.batches for i in b}) == total  # sem repetição
    # progresso: antes do 1º lote e depois de cada um, pelo tamanho REAL de cada lote
    expected, done = [(0, total)], 0
    for size in sizes:
        done += size
        expected.append((done, total))
    assert marks == expected
    counts = {t.topic: t.count for t in result.topics}
    assert sum(counts.values()) == total                      # soma das contagens = tickets
    assert [t.count for t in result.topics] == sorted(counts.values(), reverse=True)
    assert all(len(t.examples) <= 3 for t in result.topics)


def test_mes_inteiro_tem_34_lotes_33_de_150_e_1_de_50(app):
    from helpdesk import report
    from helpdesk.schemas import PeriodInput
    model = TopicsModel()

    result = report.topics(PeriodInput(start="2026-08-01", end="2026-08-31"), model)

    assert result.total_tickets == 5000
    assert [len(b) for b in model.batches] == [150] * 33 + [50]
    assert report.batch_count(5000) == 34


def test_periodo_sem_tickets_nao_chama_o_modelo(app):
    from helpdesk import report
    from helpdesk.schemas import PeriodInput
    model = TopicsModel()
    result = report.topics(PeriodInput(start="2026-09-01", end="2026-09-30"), model)
    assert result.total_tickets == 0 and result.topics == [] and model.batches == []


@pytest.mark.parametrize("output", [
    "não é json", '{"temas": []}', '{"topics": [{"topic": "x", "count": "3", "examples": []}]}',
    '{"topics": [{"topic": "x", "count": -1, "examples": []}]}',
    '{"topics": [{"topic": "x", "count": 1, "examples": [7]}]}', "[]"])
def test_saida_do_lote_fora_do_contrato_nao_entra_na_soma(app, output):
    from helpdesk import report
    from helpdesk.schemas import PeriodInput
    with pytest.raises(report.ModelOutputError):
        report.topics(PeriodInput(start="2026-08-01", end="2026-08-01"), TopicsModel(output=output))


# ------------------------------------------------------------------ contrato HTTP em processo

def test_202_location_retry_after_e_303_para_o_resultado(app):
    model = app.use(TopicsModel())
    accepted = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-02"})

    assert accepted.status_code == 202
    job_id = accepted.json()["job_id"]
    assert uuid.UUID(job_id) and accepted.json()["state"] == "pending"
    assert accepted.headers["location"] == f"/reports/topics/status/{job_id}"
    assert accepted.headers["retry-after"] == "5"

    done, seen = wait(app.client, accepted.headers["location"])
    assert done.status_code == 303 and done.headers["location"] == f"/reports/topics/{job_id}"
    assert all(code == 200 for code, *_ in seen[:-1])
    result = app.client.get(done.headers["location"])
    assert result.status_code == 200 and result.json()["total_tickets"] == 274
    assert set(result.json()) == {"start", "end", "total_tickets", "topics"}
    calls = len(model.batches)
    assert app.client.get(done.headers["location"]).json() == result.json()
    assert len(model.batches) == calls == 2                   # ler de novo não chama o modelo


def test_status_running_mostra_o_progresso_real_com_retry_after(app):
    app.use(TopicsModel(delay=0.2))
    accepted = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-03"})
    _, seen = wait(app.client, accepted.headers["location"])
    progress = [p for code, state, p in seen if state == "running" and p]
    done_counts = [int(p.split("/")[0]) for p in progress]
    assert done_counts == sorted(done_counts) and done_counts[0] == 0
    assert all(n % 150 == 0 or n == int(progress[-1].split("/")[1]) for n in done_counts)
    after = app.client.get(accepted.headers["location"], follow_redirects=False)
    assert after.status_code == 303                            # já terminou: redireciona


def test_falha_num_lote_vira_failed_com_motivo_sem_resultado_parcial(app):
    from helpdesk.ports import LanguageModelError
    model = app.use(TopicsModel(fail_on=2, error=LanguageModelError("topics-report", "unavailable")))
    accepted = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-03"})

    final, _ = wait(app.client, accepted.headers["location"])

    assert final.status_code == 200
    assert final.json() == {"state": "failed", "progress": f"150/{final.json()['progress'].split('/')[1]}",
                            "reason": "Não foi possível concluir o relatório. O modelo está indisponível.",
                            "code": "model_unavailable"}
    assert "retry-after" not in final.headers
    assert len(model.batches) == 2                           # o 3º lote nunca começou
    result = app.client.get(f"/reports/topics/{accepted.json()['job_id']}")
    assert result.status_code == 409 and result.json()["state"] == "failed"
    assert "topics" not in result.json()                     # nada de relatório parcial


@pytest.mark.parametrize("reason,code", [("budget_exceeded", "model_budget_exceeded"),
                                         ("throttled", "model_throttled"),
                                         ("rejected", "model_rejected"), ("timeout", "model_timeout")])
def test_motivos_do_modelo_viram_codigos_estaveis(app, reason, code):
    from helpdesk.ports import LanguageModelError
    app.use(TopicsModel(fail_on=1, error=LanguageModelError("topics-report", reason)))
    accepted = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-01"})
    final, _ = wait(app.client, accepted.headers["location"])
    assert final.json()["state"] == "failed" and final.json()["code"] == code
    assert final.json()["reason"].startswith("Não foi possível concluir o relatório.")


def test_erro_inesperado_e_saida_invalida_tambem_terminam_em_failed(app):
    app.use(TopicsModel(output="isso não é json"))
    bad = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-01"})
    assert wait(app.client, bad.headers["location"])[0].json()["code"] == "model_invalid_output"

    app.use(TopicsModel(fail_on=1, error=RuntimeError("defeito com detalhe interno sk-xyz")))
    boom = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-01"})
    body = wait(app.client, boom.headers["location"])[0].json()
    assert body["code"] == "report_error" and "sk-" not in json.dumps(body) and "defeito" not in body["reason"]


@pytest.mark.parametrize("payload", [{"start": "2026-08-10", "end": "2026-08-01"}, {"start": "2026-08-01"},
                                     {"start": "2026-13-01", "end": "2026-08-01"}])
def test_entrada_invalida_e_422_sem_tarefa(app, payload):
    model = app.use(TopicsModel())
    response = app.client.post("/reports/topics", json=payload)
    assert response.status_code == 422 and "location" not in response.headers
    assert model.batches == []
    assert sum(1 for j in app.report_store._jobs.values()) == 0


@pytest.mark.parametrize("path", ["/reports/topics/status/{id}", "/reports/topics/{id}"])
@pytest.mark.parametrize("job_id", ["7f3a", str(uuid.UUID(int=0)), "nao-e-um-uuid"])
def test_identificador_inexistente_ou_malformado_e_404(app, path, job_id):
    response = app.client.get(path.format(id=job_id), follow_redirects=False)
    assert response.status_code == 404
    if response.headers.get("content-type", "").startswith("application/json") and "code" in response.json():
        assert response.json() == {"detail": "Relatório não encontrado", "code": "report_not_found"}


def test_resultado_antes_da_conclusao_e_409_com_location_do_status(app):
    app.use(TopicsModel(delay=0.5))
    accepted = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-01"})
    early = app.client.get(f"/reports/topics/{accepted.json()['job_id']}")
    assert early.status_code == 409 and early.json()["state"] in ("pending", "running")
    assert early.headers["location"] == accepted.headers["location"]
    wait(app.client, accepted.headers["location"])


def test_capacidade_esgotada_e_503_com_retry_after_e_sem_tarefa(app):
    gate = threading.Event()

    class Blocked(TopicsModel):
        def complete(self, capability, prompt):
            gate.wait(10)
            return super().complete(capability, prompt)

    app.use(Blocked())
    accepted = [app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-01"})
                for _ in range(6)]
    refused = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-01"})
    assert [r.status_code for r in accepted] == [202] * 6
    assert refused.status_code == 503 and refused.headers["retry-after"] == "30"
    assert refused.json()["code"] == "report_capacity_exceeded" and "location" not in refused.headers
    states = [app.client.get(r.headers["location"]).json()["state"] for r in accepted]
    assert states.count("running") == 2 and states.count("pending") == 4
    gate.set()
    assert all(wait(app.client, r.headers["location"])[0].status_code == 303 for r in accepted)


def test_status_e_health_respondem_enquanto_os_workers_processam(app):
    app.use(TopicsModel(delay=1.0))
    accepted = app.client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-03"})
    times = []
    for _ in range(10):
        t0 = time.monotonic()
        assert app.client.get("/health").status_code == 200
        assert app.client.get(accepted.headers["location"]).json()["state"] == "running"
        times.append(time.monotonic() - t0)
    assert max(times) < 0.5                                   # o relatório não ocupa o atendimento HTTP


def test_encerrar_a_app_marca_tarefas_nao_terminais_como_failed(helpdesk, monkeypatch):
    from helpdesk import config
    monkeypatch.setattr(config, "TICKETS_FILE", str(ROOT / "data" / "tickets.jsonl"))
    monkeypatch.setattr(helpdesk, "language_model", TopicsModel(delay=2.0))
    with TestClient(helpdesk.app) as client:
        accepted = client.post("/reports/topics", json={"start": "2026-08-01", "end": "2026-08-02"})
        time.sleep(0.1)
    job = helpdesk.report_store.get(accepted.json()["job_id"])
    assert job.state.value == "failed" and job.failure_code == "job_interrupted"
