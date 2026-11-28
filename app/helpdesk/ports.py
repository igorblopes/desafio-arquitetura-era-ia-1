from collections.abc import Iterator
from typing import Protocol


class LanguageModelError(Exception):
    """A capacidade não produziu o texto (inteiro). Independe do gateway e do provider.

    `reason` é um de:
    - "timeout", "rate_limited", "unavailable": falha do modelo, pode passar sozinha;
    - "rejected": pedido, credencial ou permissão recusados; precisa de correção;
    - "throttled": a política de consumo deste serviço limitou a frequência (governança);
    - "budget_exceeded": o orçamento de consumo deste serviço acabou (governança).

    `retry_after` (segundos), quando conhecido, diz quando vale tentar de novo.

    Num fluxo (StreamingLanguageModel.stream), a mesma exceção pode surgir antes do primeiro
    trecho (nada foi gerado) ou depois de alguns trechos (a geração foi interrompida e o
    texto já entregue está incompleto). Quem consome o fluxo sabe em qual dos dois está.
    """

    def __init__(self, capability: str, reason: str, retry_after: int | None = None) -> None:
        super().__init__(f"{capability}: {reason}")
        self.capability = capability
        self.reason = reason
        self.retry_after = retry_after


class LanguageModel(Protocol):
    def complete(self, capability: str, prompt: str) -> str:
        """Executa a capacidade lógica sobre o prompt e devolve o texto gerado.

        Levanta LanguageModelError quando não consegue.
        """
        ...


class StreamingLanguageModel(Protocol):
    def stream(self, capability: str, prompt: str) -> Iterator[str]:
        """Executa a capacidade lógica e devolve o texto em trechos, na ordem, à medida que
        são gerados. Concatenar os trechos dá o mesmo texto que `complete` devolveria.

        O iterador termina normalmente SÓ quando a geração foi concluída. Qualquer falha,
        antes do primeiro trecho ou no meio do texto, levanta LanguageModelError durante a
        iteração. Fechar o iterador antes do fim (close()) libera a conexão.
        """
        ...
