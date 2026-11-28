import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from starlette.background import BackgroundTask

from . import classification, config, extraction, jobs, report, sse, suggestion
from .adapters.gateway import GatewayLanguageModel
from .ports import LanguageModelError
from .schemas import (Classification, OrderData, PeriodInput, ReportAccepted, ReportStatus,
                      TicketInput, TopicsReport)

# Composition Root: uma única instância do adapter, criada no carregamento do módulo. Ela
# cumpre os dois contratos (LanguageModel e StreamingLanguageModel); cada feature recebe
# só o contrato de que precisa.
language_model = GatewayLanguageModel()


# Status e mensagem por motivo (ADR 0005; governança no ADR 0010). 503: vale tentar mais
# tarde. 502: precisa de correção. O 504 fica só para a borda, para não confundir as origens.
# As recusas de governança dizem só o motivo: nada de chave, orçamento ou limite configurado.
MODEL_ERRORS = {
    "timeout": (503, "O modelo não respondeu dentro do prazo."),
    "rate_limited": (503, "O modelo está limitando requisições."),
    "unavailable": (503, "O modelo está indisponível."),
    "rejected": (502, "A requisição ao modelo foi recusada."),
    "throttled": (503, "O limite de uso de IA deste serviço foi atingido. Tente novamente em instantes."),
    "budget_exceeded": (503, "O orçamento de uso de IA deste serviço está esgotado."),
}


# F3 assíncrona (Passo 15, ADRs 0011 e 0012): tarefas em memória deste processo, executadas
# por um thread pool próprio. O executor só conhece uma função `work`; o relatório não sabe
# que roda em background. Uma única instância do uvicorn (sem --workers): o estado das
# tarefas não é compartilhado entre processos.
def _describe_report_failure(error: Exception) -> tuple[str, str]:
    """Motivo público de um relatório que falhou: código estável + frase, sem detalhe interno."""
    if isinstance(error, LanguageModelError):
        code, detail = f"model_{error.reason}", MODEL_ERRORS[error.reason][1]
    elif isinstance(error, report.ModelOutputError):
        code, detail = "model_invalid_output", "Resposta do modelo fora do formato esperado."
    else:
        code, detail = "report_error", "Erro inesperado ao gerar o relatório."
    return code, f"{REPORT_FAILED} {detail}"


REPORT_FAILED = "Não foi possível concluir o relatório."
report_store = jobs.JobStore(max_active=config.REPORT_MAX_ACTIVE_JOBS,
                             max_finished=config.REPORT_MAX_FINISHED_JOBS,
                             stall_seconds=config.REPORT_STALL_SECONDS,
                             pending_seconds=config.REPORT_PENDING_MAX_SECONDS)
report_jobs = jobs.JobRunner(
    report_store,
    work=lambda period, progress: report.topics(period, language_model, progress),
    describe_failure=_describe_report_failure,
    max_seconds=lambda total: (report.batch_count(total)
                               * config.GATEWAY_DEADLINE_SECONDS[report.CAPABILITY]
                               + config.REPORT_JOB_SLACK_SECONDS),
    workers=config.REPORT_WORKERS,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    report_jobs.shutdown()  # tarefas não terminais viram `failed`; nada fica "running" na memória


app = FastAPI(title="Helpdesk", lifespan=lifespan)


@app.exception_handler(LanguageModelError)
def model_error(request: Request, error: LanguageModelError) -> JSONResponse:
    status, detail = MODEL_ERRORS[error.reason]
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
    return JSONResponse(status_code=status, headers=headers,
                        content={"detail": detail, "code": f"model_{error.reason}"})


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets/classification")
def classify_ticket(ticket: TicketInput) -> Classification:
    return classification.classify(ticket, language_model)


# Cabeçalhos do fluxo SSE. X-Accel-Buffering: no pede ao nginx da borda (que não podemos
# alterar e usa proxy_buffering ligado, o padrão) para repassar cada evento sem acumular;
# Cache-Control: no-cache impede que um intermediário guarde ou junte a resposta.
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@app.post("/tickets/reply-suggestion", response_class=StreamingResponse,
          responses={200: {"content": {"text/event-stream": {}},
                           "description": "Eventos SSE: data {chunk}; event end; event error"}})
def suggest_reply(ticket: TicketInput) -> StreamingResponse:
    chunks = suggestion.suggest(ticket, language_model)
    # Espera o 1º trecho ANTES de começar a resposta. Até aqui nada foi enviado ao cliente:
    # recusa de governança, indisponibilidade de todos os destinos ou prazo esgotado sobem
    # como LanguageModelError e viram o mesmo JSON de erro (503/502) das outras features,
    # em vez de um 200 sem texto. Retry e fallback, se houver, já aconteceram no gateway.
    first = next(chunks, None)
    events = sse.reply_events(ticket.ticket_id, first, chunks)
    # Se o atendente desconectar, o Starlette cancela o envio mas não fecha o generator
    # síncrono, que segue preso (e com ele a conexão com o gateway) até o coletor de lixo.
    # A tarefa de fundo roda depois do fim OU da desconexão e fecha o generator na hora:
    # o `finally` dele fecha o fluxo do adapter e o gateway para de gerar.
    return StreamingResponse(events, media_type="text/event-stream", headers=SSE_HEADERS,
                             background=BackgroundTask(events.close))


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, language_model)


# ---------------------------------------------------------------- F3: Asynchronous Request-Reply
# POST aceita (202) e devolve onde acompanhar; o status diz o estado (200) ou manda ao
# resultado (303); o resultado só existe para tarefas `done`. Nenhuma das consultas chama o
# modelo nem refaz a soma: só leem a memória.
REPORTS = "/reports/topics"
RETRY_AFTER = {"Retry-After": str(config.REPORT_POLL_SECONDS)}
NOT_FOUND = {"detail": "Relatório não encontrado", "code": "report_not_found"}


def _status_url(job_id: str) -> str:
    return f"{REPORTS}/status/{job_id}"


@app.post(REPORTS, status_code=202, response_model=ReportAccepted, responses={
    202: {"description": "Tarefa registrada; acompanhe em Location, no intervalo de Retry-After"},
    503: {"description": "Sem capacidade para mais um relatório agora (Retry-After)"}})
def request_topics_report(period: PeriodInput) -> JSONResponse:
    report.validate(period)  # 422 antes do aceite: período inválido não vira tarefa
    try:
        job = report_jobs.submit(period)
    except jobs.CapacityExceeded:
        return JSONResponse(status_code=503,
                            headers={"Retry-After": str(config.REPORT_REJECTED_RETRY_SECONDS)},
                            content={"detail": "Há relatórios demais em andamento. Tente novamente mais tarde.",
                                     "code": "report_capacity_exceeded"})
    except jobs.NotAdmitted:
        return JSONResponse(status_code=503, content={"detail": "O serviço de relatórios está encerrando.",
                                                      "code": "report_unavailable"})
    return JSONResponse(status_code=202, headers={"Location": _status_url(job.id), **RETRY_AFTER},
                        content={"job_id": job.id, "state": job.state.value})


def _find(job_id: str) -> jobs.Job | None:
    try:
        uuid.UUID(job_id)
    except ValueError:
        return None  # identificador malformado: mesmo 404 de um inexistente
    return report_store.get(job_id)


@app.get(f"{REPORTS}/status/{{job_id}}", response_model=ReportStatus, responses={
    200: {"description": "pending, running (com progress) ou failed (com reason e code)"},
    303: {"description": "done: o resultado está em Location"},
    404: {"description": "Tarefa inexistente ou já descartada"}})
def topics_report_status(job_id: str):
    job = _find(job_id)
    if job is None:
        return JSONResponse(status_code=404, content=NOT_FOUND)
    if job.state is jobs.State.DONE:
        return RedirectResponse(f"{REPORTS}/{job.id}", status_code=303)
    body = {"state": job.state.value}
    if job.total is not None:
        body["progress"] = f"{job.processed}/{job.total}"  # tickets de lotes concluídos
    if job.state is jobs.State.FAILED:
        body.update(reason=job.failure_reason, code=job.failure_code)
        return JSONResponse(content=body)
    return JSONResponse(content=body, headers=RETRY_AFTER)


@app.get(f"{REPORTS}/{{job_id}}", response_model=TopicsReport, responses={
    200: {"description": "Relatório completo (o mesmo contrato da v1)"},
    404: {"description": "Tarefa inexistente ou já descartada"},
    409: {"description": "A tarefa não está done: não há resultado (o estado vem no corpo)"}})
def topics_report_result(job_id: str):
    job = _find(job_id)
    if job is None:
        return JSONResponse(status_code=404, content=NOT_FOUND)
    if job.state is not jobs.State.DONE:
        return JSONResponse(status_code=409, headers={"Location": _status_url(job.id)},
                            content={"detail": "O relatório não está concluído", "code": "report_not_done",
                                     "state": job.state.value})
    return job.result
