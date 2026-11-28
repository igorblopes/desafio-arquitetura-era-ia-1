"""Serialização Server-Sent Events da F2 (contrato no ADR 0011 e no README).

    data: {"chunk": "<trecho>"}                                  um por trecho, em ordem
    event: end    + data: {"ticket_id": "..."}                    geração concluída
    event: error  + data: {"ticket_id": "...", "message": "..."}  geração interrompida

Cada evento termina com uma linha vazia. O conteúdo vai como JSON numa única linha `data`:
quebras de linha, aspas e acentos do texto ficam escapados dentro do JSON, então nenhum
trecho consegue quebrar a delimitação do evento. Há exatamente UM evento terminal, e nada
é enviado depois dele.
"""

import json
import logging
from collections.abc import Iterator

from .ports import LanguageModelError

logger = logging.getLogger("uvicorn.error")

INTERRUPTED = "A geração foi interrompida"


def event(data: dict, name: str | None = None) -> str:
    # ensure_ascii=False: "não" vai como UTF-8, não como \u00e3o (os dois são JSON válido).
    line = f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
    return f"event: {name}\n{line}" if name else line


def reply_events(ticket_id: str, first: str | None, rest: Iterator[str]) -> Iterator[str]:
    """Eventos SSE de uma sugestão cujo 1º trecho já chegou (ou None se o texto é vazio).

    Generator síncrono: o Starlette o consome no thread pool, um `next()` por evento, e
    envia cada evento ao socket antes de pedir o próximo. Nada fica acumulado aqui.
    """
    try:
        if first is not None:
            yield event({"chunk": first})
        for chunk in rest:
            yield event({"chunk": chunk})
    except LanguageModelError as error:
        # O 200 já foi enviado: a falha só pode ser dita dentro do fluxo. Sem retry e sem
        # fallback aqui: o texto parcial já está na tela do atendente.
        logger.warning("sugestão interrompida: ticket=%s motivo=%s", ticket_id, error.reason)
        yield event({"ticket_id": ticket_id, "message": INTERRUPTED}, "error")
        return
    except Exception:  # defeito inesperado: mesmo contrato, e o rastro fica no log
        logger.exception("sugestão interrompida por erro inesperado: ticket=%s", ticket_id)
        yield event({"ticket_id": ticket_id, "message": INTERRUPTED}, "error")
        return
    finally:
        close = getattr(rest, "close", None)
        if close is not None:
            close()  # consumidor desconectou ou fluxo terminou: libera a conexão upstream
    yield event({"ticket_id": ticket_id}, "end")
