import json
import math
from collections.abc import Callable

from fastapi import HTTPException

from . import config, tickets
from .ports import LanguageModel
from .schemas import PeriodInput, Topic, TopicsReport

CAPABILITY = "topics-report"


class ModelOutputError(ValueError):
    """A resposta de um lote não segue o contrato de temas: o relatório não pode ser somado."""


def validate(period: PeriodInput) -> None:
    """Regra de entrada do relatório. Roda ANTES do aceite (nenhuma tarefa para período inválido)."""
    if period.start > period.end:
        raise HTTPException(status_code=422, detail="A data inicial é posterior à data final")


def batch_count(total: int) -> int:
    return math.ceil(total / config.TICKETS_PER_CALL)


def topics(period: PeriodInput, model: LanguageModel,
           progress: Callable[[int, int], None] | None = None) -> TopicsReport:
    """Relatório de temas do período: um lote de 150 tickets por chamada, em série.

    Não sabe se roda numa requisição ou em background. `progress(processados, total)` é
    chamado antes do 1º lote e depois de cada lote CONCLUÍDO (nunca antes); quem o fornece
    pode interromper o processamento levantando uma exceção ali, que é também o ponto em que
    nenhum lote novo começou. Qualquer falha de um lote encerra tudo: não existe relatório
    com lote faltando (retry e fallback de cada chamada já aconteceram no gateway).
    """
    validate(period)
    selected = tickets.in_period(period.start, period.end)
    progress = progress or (lambda processed, total: None)
    progress(0, len(selected))

    # O mês inteiro não cabe numa chamada: processa em lotes, um depois do outro.
    totals: dict[str, dict] = {}
    for first in range(0, len(selected), config.TICKETS_PER_CALL):
        batch = selected[first:first + config.TICKETS_PER_CALL]
        content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
        for item in _batch_topics(model.complete(CAPABILITY, f"TASK: topics\n{content}")):
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]
        progress(first + len(batch), len(selected))

    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=len(selected), topics=items)


def _batch_topics(text: str | None) -> list[dict]:
    """Temas de UM lote, validados antes de entrar na soma (fora do contrato: ModelOutputError)."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as error:
        raise ModelOutputError("resposta do lote não é JSON") from error
    items = data.get("topics") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ModelOutputError("resposta do lote sem a lista 'topics'")
    for item in items:
        if not (isinstance(item, dict) and isinstance(item.get("topic"), str)
                and type(item.get("count")) is int and item["count"] >= 0
                and isinstance(item.get("examples"), list)
                and all(isinstance(example, str) for example in item["examples"])):
            raise ModelOutputError("tema fora do contrato")
    return items
