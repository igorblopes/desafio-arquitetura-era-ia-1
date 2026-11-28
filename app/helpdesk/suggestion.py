from collections.abc import Iterator

from .ports import StreamingLanguageModel
from .schemas import TicketInput

CAPABILITY = "reply-suggestion"


def suggest(ticket: TicketInput, model: StreamingLanguageModel) -> Iterator[str]:
    """Sugestão de resposta em trechos, na ordem em que o modelo os gera (ADR 0011, F2).

    O resultado de negócio continua o mesmo: a concatenação dos trechos é a sugestão. Só a
    entrega mudou: o atendente lê o começo enquanto o resto ainda está sendo gerado.
    """
    return model.stream(CAPABILITY, f"TASK: suggest\n{ticket.text}")
