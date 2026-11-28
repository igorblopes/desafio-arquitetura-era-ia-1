"""Máquina de estados, repositório e executor das tarefas da F3 (Passo 15, ADR 0012), em processo.

Testes determinísticos do gerenciador de tarefas SEM modelo, gateway ou relatório: um
relógio controlado pelo teste e funções de trabalho de duração conhecida. É a validação das
transições e dos prazos antes de integrar o processamento real.
"""

import threading
import time

import pytest


@pytest.fixture
def jobs(monkeypatch):
    import importlib
    import sys

    from conftest import ROOT
    monkeypatch.syspath_prepend(str(ROOT / "app"))
    for name in [m for m in sys.modules if m == "helpdesk" or m.startswith("helpdesk.")]:
        del sys.modules[name]
    return importlib.import_module("helpdesk.jobs")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def store(jobs, clock=None, max_active=6, max_finished=100, stall=40.0, pending=1800.0):
    return jobs.JobStore(max_active=max_active, max_finished=max_finished, stall_seconds=stall,
                         pending_seconds=pending, clock=clock or Clock())


TEN_BATCHES = lambda total: 10 * 25 + 30  # noqa: E731


# ------------------------------------------------------------------ estados e transições

def test_tarefa_nasce_pending_com_uuid_proprio(jobs):
    s = store(jobs)
    a, b = s.admit({"p": 1}), s.admit({"p": 1})   # mesmo período: sem deduplicação
    assert a.state is jobs.State.PENDING and b.state is jobs.State.PENDING
    assert a.id != b.id and len(a.id) == 36
    assert a.result is None and a.failure_reason is None and a.total is None


def test_caminho_feliz_pending_running_done_com_resultado(jobs):
    s = store(jobs)
    job = s.admit("periodo")
    assert s.start(job.id)
    assert s.advance(job.id, 0, 300, TEN_BATCHES)
    assert s.advance(job.id, 150, 300, TEN_BATCHES)
    assert s.get(job.id).state is jobs.State.RUNNING
    assert s.finish(job.id, {"total_tickets": 300})
    done = s.get(job.id)
    assert done.state is jobs.State.DONE and done.result == {"total_tickets": 300}
    assert done.started_at is not None and done.finished_at is not None


@pytest.mark.parametrize("start_first", [False, True], ids=["de-pending", "de-running"])
def test_failed_sempre_com_motivo(jobs, start_first):
    s = store(jobs)
    job = s.admit("p")
    if start_first:
        s.start(job.id)
    assert s.fail(job.id, "model_unavailable", "Não foi possível concluir o relatório.")
    failed = s.get(job.id)
    assert failed.state is jobs.State.FAILED
    assert failed.failure_code == "model_unavailable" and failed.failure_reason
    assert failed.result is None


def test_estados_terminais_nao_sao_sobrescritos(jobs):
    s = store(jobs)
    done, failed = s.admit("a"), s.admit("b")
    s.start(done.id), s.finish(done.id, {"ok": 1})
    s.start(failed.id), s.fail(failed.id, "x", "motivo")

    # execução tardia: nenhuma transição sai de um estado terminal
    assert not s.start(done.id) and not s.start(failed.id)
    assert not s.fail(done.id, "tarde", "tarde")
    assert not s.finish(failed.id, {"tarde": 1})
    assert not s.advance(failed.id, 10, 10, TEN_BATCHES)
    assert s.get(done.id).state is jobs.State.DONE and s.get(done.id).result == {"ok": 1}
    assert s.get(failed.id).state is jobs.State.FAILED and s.get(failed.id).result is None


def test_transicoes_invalidas_entre_estados_nao_terminais_sao_defeito(jobs):
    s = store(jobs)
    job = s.admit("p")
    with pytest.raises(ValueError):
        s.finish(job.id, {"pulou": "running"})   # pending -> done não existe
    with pytest.raises(ValueError):
        s.finish(job.id, None)                    # done sem resultado não existe
    assert s.start(job.id)
    assert not s.start(job.id)                    # um 2º executor não assume a mesma tarefa
    assert s.get(job.id).state is jobs.State.RUNNING


def test_dois_executores_disputando_a_mesma_tarefa_so_um_vence(jobs):
    s = store(jobs)
    job = s.admit("p")
    wins, barrier = [], threading.Barrier(8)

    def claim():
        barrier.wait()
        wins.append(s.start(job.id))

    threads = [threading.Thread(target=claim) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert wins.count(True) == 1 and wins.count(False) == 7


def test_progresso_so_avanca_e_nunca_passa_do_total(jobs):
    s = store(jobs)
    job = s.admit("p")
    s.start(job.id)
    s.advance(job.id, 0, 300, TEN_BATCHES)
    s.advance(job.id, 150, 300, TEN_BATCHES)
    with pytest.raises(ValueError):
        s.advance(job.id, 100, 300, TEN_BATCHES)   # recuar (retry contado de novo)
    with pytest.raises(ValueError):
        s.advance(job.id, 301, 300, TEN_BATCHES)   # passar do total
    assert s.get(job.id).processed == 150


def test_leitura_devolve_copia_nunca_o_objeto_interno(jobs):
    s = store(jobs)
    job = s.admit("p")
    view = s.get(job.id)
    view.state = jobs.State.DONE
    assert s.get(job.id).state is jobs.State.PENDING


# ------------------------------------------------------------------ capacidade e memória

def test_admissao_limitada_recusa_sem_registrar(jobs):
    s = store(jobs, max_active=2)
    a, b = s.admit("a"), s.admit("b")
    with pytest.raises(jobs.CapacityExceeded):
        s.admit("c")
    s.start(a.id), s.fail(a.id, "x", "y")         # terminal libera a vaga
    assert s.admit("c").state is jobs.State.PENDING
    assert s.get(b.id) is not None


def test_admissao_concorrente_nao_ultrapassa_a_capacidade(jobs):
    s = store(jobs, max_active=6)
    admitted, refused = [], []
    barrier = threading.Barrier(30)

    def request():
        barrier.wait()
        try:
            admitted.append(s.admit("p").id)
        except jobs.CapacityExceeded:
            refused.append(1)

    threads = [threading.Thread(target=request) for _ in range(30)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(admitted) == 6 and len(set(admitted)) == 6 and len(refused) == 24


def test_terminais_mais_antigos_saem_ativos_nunca(jobs):
    s = store(jobs, max_active=10, max_finished=2)
    running = s.admit("ativo")
    s.start(running.id)
    finished = []
    for i in range(4):
        job = s.admit(i)
        s.start(job.id), s.finish(job.id, {"i": i})
        finished.append(job.id)
    s.admit("dispara a limpeza")
    assert s.get(finished[0]) is None and s.get(finished[1]) is None
    assert s.get(finished[2]) is not None and s.get(finished[3]) is not None
    assert s.get(running.id).state is jobs.State.RUNNING


# ------------------------------------------------------------------ prazos (vigia passivo)

def test_running_sem_progresso_vira_failed_e_lote_tardio_nao_publica(jobs):
    clock = Clock()
    s = store(jobs, clock=clock, stall=40.0)
    job = s.admit("p")
    s.start(job.id)
    s.advance(job.id, 0, 300, TEN_BATCHES)
    clock.now += 39
    assert s.get(job.id).state is jobs.State.RUNNING
    clock.now += 2
    stalled = s.get(job.id)
    assert stalled.state is jobs.State.FAILED and stalled.failure_code == "job_stalled"
    assert not s.advance(job.id, 150, 300, TEN_BATCHES)   # o worker não inicia o próximo lote
    assert not s.finish(job.id, {"tarde": True})           # nem publica um resultado tardio


def test_limite_do_job_depende_da_quantidade_de_lotes(jobs):
    clock = Clock()
    s = store(jobs, clock=clock, stall=1e9)
    job = s.admit("p")
    s.start(job.id)
    s.advance(job.id, 0, 300, lambda total: 2 * 25 + 30)   # 2 lotes: 80 s
    clock.now += 79
    assert s.advance(job.id, 150, 300, TEN_BATCHES)        # progredindo, dentro do limite
    clock.now += 2
    expired = s.get(job.id)
    assert expired.state is jobs.State.FAILED and expired.failure_code == "job_deadline_exceeded"


def test_pending_que_nao_comeca_a_tempo_vira_failed(jobs):
    clock = Clock()
    s = store(jobs, clock=clock, pending=60.0)
    job = s.admit("p")
    clock.now += 61
    assert s.get(job.id).failure_code == "job_not_started"
    assert not s.start(job.id)                              # o worker não começa uma tarefa expirada


def test_encerramento_marca_todas_as_nao_terminais(jobs):
    s = store(jobs)
    pending, running, done = s.admit("a"), s.admit("b"), s.admit("c")
    s.start(running.id)
    s.start(done.id), s.finish(done.id, {"ok": 1})
    assert s.fail_unfinished("job_interrupted", "encerrada") == 2
    assert s.get(pending.id).state is s.get(running.id).state is jobs.State.FAILED
    assert s.get(done.id).state is jobs.State.DONE


# ------------------------------------------------------------------ executor

def runner(jobs, s, work, workers=2):
    describe = lambda error: ("report_error", f"falhou: {type(error).__name__}")  # noqa: E731
    return jobs.JobRunner(s, work=work, describe_failure=describe, max_seconds=TEN_BATCHES, workers=workers)


def wait_terminal(s, job_id, limit=5.0):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        job = s.get(job_id)
        if job.state.value in ("done", "failed"):
            return job
        time.sleep(0.01)
    raise AssertionError("não terminou")


def test_executor_roda_fora_da_chamada_e_publica_so_no_fim(jobs):
    s = store(jobs)
    release = threading.Event()

    def work(request, progress):
        progress(0, 2)
        release.wait(5)
        progress(1, 2)
        progress(2, 2)
        return {"request": request}

    r = runner(jobs, s, work)
    t0 = time.monotonic()
    job = r.submit("periodo")
    assert time.monotonic() - t0 < 0.1               # submit não espera o trabalho
    time.sleep(0.05)
    running = s.get(job.id)
    assert running.state is jobs.State.RUNNING and running.result is None
    assert (running.processed, running.total) == (0, 2)
    release.set()
    done = wait_terminal(s, job.id)
    assert done.result == {"request": "periodo"} and done.processed == 2
    r.shutdown()


def test_excecao_do_trabalho_vira_failed_com_motivo_e_nada_escapa(jobs):
    s = store(jobs)

    def work(request, progress):
        progress(0, 10)
        raise KeyError("defeito")

    r = runner(jobs, s, work)
    failed = wait_terminal(s, r.submit("p").id)
    assert failed.state is jobs.State.FAILED and failed.failure_reason == "falhou: KeyError"
    assert failed.result is None
    r.shutdown()


def test_job_que_falhou_nao_inicia_o_proximo_lote(jobs):
    s = store(jobs)
    started_batches, gate = [], threading.Event()

    def work(request, progress):
        progress(0, 3)
        for batch in range(3):
            started_batches.append(batch)
            gate.wait(5)
            progress(batch + 1, 3)
        return {"nunca": True}

    r = runner(jobs, s, work)
    job = r.submit("p")
    time.sleep(0.05)
    s.fail(job.id, "job_stalled", "parou")            # o vigia decidiu enquanto o lote 0 rodava
    gate.set()
    time.sleep(0.1)
    assert started_batches == [0]                     # o lote 0 terminou; o 1 nunca começou
    final = s.get(job.id)
    assert final.state is jobs.State.FAILED and final.result is None and final.processed == 0
    r.shutdown()


def test_capacidade_do_executor_limita_execucao_simultanea(jobs):
    s = store(jobs, max_active=6)
    running_now, peak, gate = [0], [0], threading.Event()
    lock = threading.Lock()

    def work(request, progress):
        with lock:
            running_now[0] += 1
            peak[0] = max(peak[0], running_now[0])
        gate.wait(5)
        with lock:
            running_now[0] -= 1
        return {"ok": request}

    r = runner(jobs, s, work, workers=2)
    ids = [r.submit(i).id for i in range(6)]
    with pytest.raises(jobs.CapacityExceeded):
        r.submit("sétima")
    time.sleep(0.1)
    states = [s.get(i).state.value for i in ids]
    assert states.count("running") == 2 and states.count("pending") == 4
    gate.set()
    assert all(wait_terminal(s, i).state is jobs.State.DONE for i in ids)
    assert peak[0] == 2
    r.shutdown()


def test_shutdown_falha_as_pendentes_e_recusa_novas(jobs):
    s = store(jobs)
    gate = threading.Event()

    def work(request, progress):
        progress(0, 1)
        gate.wait(5)
        progress(1, 1)
        return {"ok": 1}

    r = runner(jobs, s, work, workers=1)
    first, queued = r.submit("a"), r.submit("b")
    time.sleep(0.05)
    r.shutdown()
    assert s.get(queued.id).failure_code == "job_interrupted"
    assert s.get(first.id).failure_code == "job_interrupted"
    gate.set()
    time.sleep(0.1)
    assert s.get(first.id).result is None             # o lote em andamento terminou e foi descartado
    with pytest.raises(jobs.NotAdmitted):
        r.submit("depois")
    assert sum(1 for _ in filter(None, (s.get(first.id), s.get(queued.id)))) == 2
