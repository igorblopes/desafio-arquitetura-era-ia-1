from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from . import classification, extraction, report, sse, suggestion
from .adapters.gateway import GatewayLanguageModel
from .ports import LanguageModelError
from .schemas import Classification, OrderData, PeriodInput, TicketInput, TopicsReport

# Composition Root: uma única instância do adapter, criada no carregamento do módulo. Ela
# cumpre os dois contratos (LanguageModel e StreamingLanguageModel); cada feature recebe
# só o contrato de que precisa.
language_model = GatewayLanguageModel()

app = FastAPI(title="Helpdesk")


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


@app.post("/reports/topics")
def topics_report(period: PeriodInput) -> TopicsReport:
    return report.topics(period, language_model)
