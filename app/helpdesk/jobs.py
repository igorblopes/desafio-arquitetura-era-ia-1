"""Tarefas de longa duração no mesmo processo da app (Asynchronous Request-Reply, ADR 0012).

Três responsabilidades, separadas por classe e não por serviço:

- `Job` e `State`: o que é uma tarefa e a máquina de estados dela;
- `JobStore`: onde a tarefa vive (memória do processo) e as ÚNICAS transições permitidas,
  cada uma atômica sob um lock;
- `JobRunner`: quem executa (um thread pool pequeno e limitado) e quem admite ou recusa.

O módulo não conhece relatório, modelo nem gateway: recebe uma função `work(request,
progress)` e devolve o resultado dela. Nada aqui sobrevive a uma reinicialização da app.

    pending ──> running ──> done
       │           │
       └───────────┴──────> failed

`done` e `failed` são terminais: nenhuma transição sai deles. Assim uma execução tardia
(um lote que termina depois de o job ter sido dado como travado) não sobrescreve o estado.
"""

import dataclasses
import logging
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from typing import Any

logger = logging.getLogger("uvicorn.error")


class State(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


TERMINAL = {State.DONE, State.FAILED}
TRANSITIONS = {
    State.PENDING: {State.RUNNING, State.FAILED},
    State.RUNNING: {State.DONE, State.FAILED},
    State.DONE: set(),
    State.FAILED: set(),
}


@dataclasses.dataclass
class Job:
    """Uma tarefa. Instantes em `time.monotonic()` (só servem para medir intervalos)."""

    id: str
    request: Any
    state: State = State.PENDING
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    last_activity_at: float = 0.0   # último sinal de vida: criação, início ou lote concluído
    deadline_at: float | None = None  # limite operacional do job, fixado quando o total é conhecido
    total: int | None = None          # itens selecionados (tickets), conhecido só no worker
    processed: int = 0                # itens de lotes CONCLUÍDOS; nunca adiantado
    result: Any = None                # só existe em `done`
    failure_code: str | None = None   # só existe em `failed`
    failure_reason: str | None = None


class CapacityExceeded(Exception):
    """Não há vaga para mais uma tarefa: a solicitação não é admitida (sem 202)."""


class NotAdmitted(Exception):
    """A tarefa não pôde ser entregue ao executor (ex.: app encerrando): sem 202."""


class Abandoned(Exception):
    """A tarefa deixou de estar em `running` (falhou por prazo ou encerramento): parar já."""


# Motivos de falha decididos pelo próprio gerenciador (os do processamento vêm de fora).
STALLED = ("job_stalled", "O processamento parou de progredir.")
EXPIRED = ("job_deadline_exceeded", "O processamento excedeu o tempo máximo do relatório.")
NOT_STARTED = ("job_not_started", "O processamento não começou a tempo.")
SHUTDOWN = ("job_interrupted", "A aplicação foi encerrada durante o processamento.")


class JobStore:
    """Repositório em memória. Toda leitura e escrita passa pelo mesmo lock.

    O lock protege só dicionário e campos (microssegundos); nunca é mantido durante uma
    chamada ao modelo. Quem lê recebe uma CÓPIA, então nunca vê uma tarefa pela metade
    (ex.: `done` sem resultado).
    """

    def __init__(self, max_active: int, max_finished: int, stall_seconds: float,
                 pending_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._lock = threading.Lock()
        self._max_active = max_active
        self._max_finished = max_finished
        self._stall_seconds = stall_seconds
        self._pending_seconds = pending_seconds
        self._clock = clock

    # ---------------------------------------------------------------- criação e leitura

    def admit(self, request: Any) -> Job:
        """Registra uma tarefa `pending`, ou recusa se já há `max_active` não terminais.

        Verificar e inserir acontecem sob o mesmo lock: duas solicitações simultâneas não
        conseguem ocupar a mesma última vaga.
        """
        with self._lock:
            active = sum(1 for job in self._jobs.values() if job.state not in TERMINAL)
            if active >= self._max_active:
                raise CapacityExceeded()
            now = self._clock()
            job = Job(id=str(uuid.uuid4()), request=request, created_at=now, last_activity_at=now)
            self._jobs[job.id] = job
            self._evict_finished()
            return dataclasses.replace(job)

    def get(self, job_id: str) -> Job | None:
        """Cópia da tarefa, depois de aplicar os prazos (vigia passivo). None se não existe."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            self._enforce_limits(job)
            return dataclasses.replace(job)

    def discard(self, job_id: str) -> None:
        """Remove uma tarefa que nunca foi aceita (o executor recusou a entrega)."""
        with self._lock:
            self._jobs.pop(job_id, None)

    # ---------------------------------------------------------------- transições

    def start(self, job_id: str) -> bool:
        """pending -> running. False se a tarefa já não está pendente: expirou na fila, a app
        está encerrando ou OUTRO executor já a assumiu (só um vence; o teste-e-troca é atômico)."""
        with self._lock:
            job = self._jobs[job_id]
            self._enforce_limits(job)
            if job.state is not State.PENDING:
                return False
            self._move(job, State.RUNNING)
            job.started_at = job.last_activity_at = self._clock()
            return True

    def advance(self, job_id: str, processed: int, total: int,
                max_seconds: Callable[[int], float]) -> bool:
        """Registra o progresso REAL (itens de lotes concluídos). False se não está `running`.

        Na primeira chamada fixa o total e o limite operacional do job, que depende dele.
        É também o ponto de verificação antes de cada lote: se o job já falhou (prazo ou
        encerramento), o worker não inicia o próximo.
        """
        with self._lock:
            job = self._jobs[job_id]
            self._enforce_limits(job)
            if job.state is not State.RUNNING:
                return False
            if job.total is None:
                job.total = total
                job.deadline_at = job.started_at + max_seconds(total)
            if not (job.processed <= processed <= job.total):
                raise ValueError(f"progresso inválido: {processed}/{job.total} (era {job.processed})")
            job.processed = processed
            job.last_activity_at = self._clock()
            return True

    def finish(self, job_id: str, result: Any) -> bool:
        """running -> done, com o resultado gravado NA MESMA operação atômica.

        Nunca existe um instante em que a tarefa está `done` e o resultado não. False se a
        tarefa já é terminal (uma execução tardia não sobrescreve `failed`).
        """
        if result is None:
            raise ValueError("done exige um resultado")
        with self._lock:
            job = self._jobs[job_id]
            self._enforce_limits(job)
            if not self._move(job, State.DONE):
                return False
            job.result = result
            job.finished_at = self._clock()
            return True

    def fail(self, job_id: str, code: str, reason: str) -> bool:
        """pending|running -> failed, com o motivo. False se já é terminal."""
        with self._lock:
            job = self._jobs.get(job_id)
            return job is not None and self._fail(job, code, reason)

    def fail_unfinished(self, code: str, reason: str) -> int:
        """Encerramento da app: toda tarefa não terminal vira `failed`. Devolve quantas."""
        with self._lock:
            return sum(self._fail(job, code, reason) for job in self._jobs.values())

    # ---------------------------------------------------------------- internos (com lock)

    def _move(self, job: Job, target: State) -> bool:
        if target not in TRANSITIONS[job.state]:
            if job.state not in TERMINAL:  # pending -> done, por exemplo: defeito de código
                raise ValueError(f"transição inválida: {job.state.value} -> {target.value}")
            return False
        job.state = target
        return True

    def _fail(self, job: Job, code: str, reason: str) -> bool:
        if not self._move(job, State.FAILED):
            return False
        job.failure_code, job.failure_reason = code, reason
        job.finished_at = self._clock()
        logger.warning("relatório falhou: job=%s código=%s progresso=%s/%s",
                       job.id, code, job.processed, job.total)
        return True

    def _enforce_limits(self, job: Job) -> None:
        """Vigia passivo: aplica os prazos a cada leitura ou transição, sem thread própria.

        Não interrompe uma chamada em andamento (isso é papel do timeout dela); garante que
        o estado observado nunca fique preso e que o worker não inicie o próximo lote.
        """
        now = self._clock()
        if job.state is State.PENDING and now - job.created_at > self._pending_seconds:
            self._fail(job, *NOT_STARTED)
        elif job.state is State.RUNNING:
            if job.deadline_at is not None and now > job.deadline_at:
                self._fail(job, *EXPIRED)
            elif now - job.last_activity_at > self._stall_seconds:
                self._fail(job, *STALLED)

    def _evict_finished(self) -> None:
        """Guarda no máximo `max_finished` tarefas terminais (as mais antigas saem primeiro).

        Tarefas ativas nunca são removidas: o limite de memória é ativas + terminais.
        """
        finished = [job_id for job_id, job in self._jobs.items() if job.state in TERMINAL]
        for job_id in finished[:max(0, len(finished) - self._max_finished)]:
            del self._jobs[job_id]


class JobRunner:
    """Executor em background: um ThreadPoolExecutor com poucas threads, dono do ciclo de vida.

    Threads (e não asyncio) porque o processamento é código síncrono que bloqueia em I/O
    (SDK do gateway); elas são separadas do pool de 40 threads que atende as requisições,
    então um relatório longo não ocupa a vez de F1, F2, F4, status ou health.
    """

    def __init__(self, store: JobStore, work: Callable[[Any, Callable[[int, int], None]], Any],
                 describe_failure: Callable[[Exception], tuple[str, str]],
                 max_seconds: Callable[[int], float], workers: int) -> None:
        self._store = store
        self._work = work
        self._describe_failure = describe_failure
        self._max_seconds = max_seconds
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="report-job")

    def submit(self, request: Any) -> Job:
        """Admite, registra e entrega ao executor. Só devolve depois de tudo isso dar certo."""
        job = self._store.admit(request)  # CapacityExceeded sobe: nada foi registrado
        try:
            future = self._pool.submit(self._run, job.id)
        except RuntimeError as error:  # executor encerrado: a tarefa não existiria de fato
            self._store.discard(job.id)
            raise NotAdmitted() from error
        future.add_done_callback(_log_escaped)
        return job

    def shutdown(self) -> None:
        """Encerramento da app: nenhuma tarefa nova, as na fila são canceladas e todas as não
        terminais viram `failed`. Um lote em andamento termina sozinho (timeout dele) e o
        worker para no ponto de verificação seguinte; o resultado dele é descartado."""
        self._pool.shutdown(wait=False, cancel_futures=True)
        count = self._store.fail_unfinished(*SHUTDOWN)
        logger.warning("executor de relatórios encerrado: %s tarefa(s) marcada(s) como failed", count)

    def _run(self, job_id: str) -> None:
        if not self._store.start(job_id):
            return  # expirou na fila ou a app está encerrando
        job = self._store.get(job_id)

        def progress(processed: int, total: int) -> None:
            if not self._store.advance(job_id, processed, total, self._max_seconds):
                raise Abandoned()

        try:
            result = self._work(job.request, progress)
        except Abandoned:
            logger.warning("relatório abandonado (já terminal): job=%s", job_id)
            return
        except Exception as error:  # qualquer falha vira `failed` com motivo; nada escapa
            code, reason = self._describe_failure(error)
            if code == "report_error":
                logger.exception("relatório falhou por erro inesperado: job=%s", job_id)
            self._store.fail(job_id, code, reason)
            return
        if not self._store.finish(job_id, result):
            logger.warning("resultado descartado: o job já era terminal: job=%s", job_id)


def _log_escaped(future) -> None:
    """Rede de segurança: `_run` não deixa exceção escapar; se escapar, fica no log."""
    if not future.cancelled() and future.exception() is not None:
        logger.error("exceção escapou do worker de relatórios", exc_info=future.exception())
