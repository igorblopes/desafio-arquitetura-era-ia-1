import os

# AI Gateway: endereço e chave VIRTUAL de consumo do helpdesk (helpdesk-app, ADR 0010),
# vindos do ambiente. Não é a master key: só consome as 4 capacidades, com orçamento e RPM.
# Usados só pelo adapter do gateway; modelo, provider, tentativas e backoff ficam no gateway.
GATEWAY_URL = os.environ["GATEWAY_URL"]
GATEWAY_API_KEY = os.environ["GATEWAY_API_KEY"]

# Limite de espera da app por chamada ao gateway, em segundos (ADR 0005, revisado no ADR
# 0006). É o deadline GLOBAL da cadeia inteira (primário, retry e fallback): uma só chamada
# HTTP, então trocar de destino no gateway não reinicia o prazo. Fica abaixo dos 30 s da
# borda. Na F3 vale por lote: 25 s cabem "primário travado (12 s) + equivalente (~10 s)".
# A F2 saiu daqui no Passo 14: virou fluxo e tem limites próprios, logo abaixo.
GATEWAY_CONNECT_TIMEOUT_SECONDS = 2.0
GATEWAY_DEADLINE_SECONDS = {
    "ticket-classification": 14.0,
    "order-extraction": 14.0,
    "topics-report": 25.0,
}

# Capacidades entregues em fluxo (Passo 14, ADR 0011). Num fluxo o tempo total depende do
# tamanho do texto, então não existe UM prazo: são três limites, todos abaixo dos 30 s SEM
# BYTES da borda (que é o que o nginx mede, não a duração da resposta):
# - silêncio: maior intervalo sem nenhum byte do gateway (inclui a espera pelos cabeçalhos,
#   que o gateway só manda com o 1º trecho). Cobre a cadeia inteira antes do 1º trecho:
#   primário (até 4 s) + equivalente (até 4 s) + mini (até 2 s) no gateway, ~10 s;
# - 1º trecho: prazo para o primeiro texto, mesmo que cheguem bytes sem texto;
# - total: teto da geração inteira. 2.000 tokens (max_tokens) a 40 tokens/s dão ~51 s;
#   uma geração legítima nunca passa disso, e um fluxo que nunca termina é cortado.
GATEWAY_STREAM_IDLE_SECONDS = {"reply-suggestion": 15.0}
GATEWAY_STREAM_FIRST_CONTENT_SECONDS = {"reply-suggestion": 15.0}
GATEWAY_STREAM_TOTAL_SECONDS = {"reply-suggestion": 60.0}

# Relatório de temas: arquivo de tickets e tamanho do lote por chamada.
TICKETS_FILE = "/data/tickets.jsonl"
TICKETS_PER_CALL = 150

# Relatório assíncrono (Passo 15, ADRs 0011 e 0012): tarefas em memória, executadas por um
# thread pool próprio. Capacidade: 2 relatórios em execução + 4 na espera; a 7ª solicitação
# simultânea é recusada (503 + Retry-After) em vez de ficar numa fila sem fim.
REPORT_WORKERS = 2
REPORT_MAX_ACTIVE_JOBS = 6            # pending + running
REPORT_MAX_FINISHED_JOBS = 100        # done/failed guardados para consulta (os mais antigos saem)
REPORT_POLL_SECONDS = 5               # Retry-After do aceite e do status: ~metade de um lote
REPORT_REJECTED_RETRY_SECONDS = 30    # Retry-After quando não há vaga
# Prazos do ciclo de vida (a falha de um lote já é limitada pelo deadline de 25 s acima):
# - sem progresso: um lote saudável termina em ~10 s e nunca passa de 25 s; 40 s sem nenhum
#   lote concluído só acontece se algo travou fora da chamada ao modelo;
# - limite do job: lotes x 25 s + 30 s de folga (o mês: 34 x 25 + 30 = 880 s, ~14,7 min),
#   o pior caso em que TODO lote termina no limite e ainda assim conclui;
# - espera para começar: 2 rodadas do pior caso de 2 workers (6 ativos), ~30 min.
REPORT_STALL_SECONDS = 40.0
REPORT_JOB_SLACK_SECONDS = 30.0
REPORT_PENDING_MAX_SECONDS = 1800.0
