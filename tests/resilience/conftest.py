"""Infraestrutura dos testes de resiliência (Passo 10, ADR 0005; revisada no Passo 11, ADR 0006).

Integração real: aplicação, borda (porta 8000), gateway e provider-fake do docker compose.
O modo de falha é estado global do provider, então a suíte roda em sequência (sem
pytest-xdist) e cada teste começa e termina com o provider resetado.

Desde o Passo 11 o gateway tem fallback: falhar só o modelo primário agora RECUPERA a
feature. Para isolar timeout, retry e backoff, os testes que precisam do esgotamento põem os
dois providers inteiros em falha (`set_all`). `calls(feature)` filtra pela tarefa da feature,
porque uma cadeia órfã de um teste anterior pode registrar chamadas atrasadas.

Desde o Passo 14 a F2 responde em SSE: `run()` devolve, para ela, um `StreamedReply` cujo
`json()` é o resultado lógico (trechos concatenados + ticket_id do `end`). Desde o Passo 15
a F3 é assíncrona: `run()` acompanha o job até o terminal e devolve um `AsyncReport`; o tempo
medido passa a ser até o estado terminal ficar visível na consulta de status.

Variáveis de ambiente: HELPDESK_BASE_URL e PROVIDER_ADMIN_URL (as mesmas da caracterização).
"""

import json
import os
import threading
import time

import httpx
import pytest

BASE_URL = os.environ.get("HELPDESK_BASE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_ADMIN_URL", "http://localhost:8090")
TEXT = "Meu pedido #481516 não chegou e já passou do prazo, urgente"
TICKET = {"ticket_id": "TK-00042", "text": TEXT}

# feature -> (rota, corpo, provider e modelo físico do destino PRIMÁRIO da feature)
FEATURES = {
    "F1": ("/tickets/classification", TICKET, "openai", "gpt-fake-large"),
    "F2": ("/tickets/reply-suggestion", TICKET, "anthropic", "claude-fake-large"),
    "F3": ("/reports/topics", {"start": "2026-08-01", "end": "2026-08-01"}, "anthropic",
           "claude-fake-large"),
    "F4": ("/tickets/extraction", TICKET, "openai", "gpt-fake-large"),
}


TASKS = {"F1": "classify", "F2": "suggest", "F3": "topics", "F4": "extract"}
# destinos depois do primário na cadeia de fallback (ADR 0006): equivalente (+ mini na F1/F2)
FALLBACK_DESTINATIONS = {"F1": 2, "F2": 2, "F3": 1, "F4": 1}


class Stack:
    def __init__(self) -> None:
        self.edge = httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(40.0, connect=5.0))
        self.provider = httpx.Client(base_url=PROVIDER_URL, timeout=10.0)

    def reset(self) -> None:
        self.provider.post("/admin/reset").raise_for_status()

    def set_mode(self, feature: str, mode: str) -> None:
        _, _, provider, model = FEATURES[feature]
        self.provider.post(
            "/admin/failures", json={"provider": provider, "model": model, "mode": mode}
        ).raise_for_status()

    def set_all(self, mode: str) -> None:
        """Os dois providers inteiros (large e mini) no mesmo modo: a cadeia toda falha."""
        for provider in ("openai", "anthropic"):
            self.provider.post(
                "/admin/failures", json={"provider": provider, "mode": mode}
            ).raise_for_status()

    def calls(self, feature: str | None = None) -> list[dict]:
        body = self.provider.get("/admin/calls", params={"last": 50}).json()
        body = body["calls"] if isinstance(body, dict) else body
        if feature is not None:
            body = [c for c in body if c["task"] == TASKS[feature]]
        return sorted(body, key=lambda c: c["ts"])

    def wait_calls(self, feature: str, count: int, limit: float) -> None:
        """Espera uma cadeia órfã do gateway registrar `count` chamadas da feature."""
        deadline = time.monotonic() + limit
        while len(self.calls(feature)) < count and time.monotonic() < deadline:
            time.sleep(0.5)

    def run(self, feature: str) -> tuple[httpx.Response, float]:
        route, body, _, _ = FEATURES[feature]
        start = time.monotonic()
        response = self.edge.post(route, json=body)
        return delivered(response, self.edge), time.monotonic() - start

    def run_recovering(self, feature: str, mode: str) -> tuple[httpx.Response, float]:
        """Liga a falha e volta ao normal assim que a 1ª tentativa chega ao provider."""
        self.set_mode(feature, mode)
        result: list = []
        request = threading.Thread(target=lambda: result.append(self.run(feature)))
        request.start()
        limit = time.monotonic() + 10
        while not self.calls() and time.monotonic() < limit:
            time.sleep(0.02)
        self.set_mode(feature, "normal")  # sem /admin/reset: o registro é a evidência
        request.join()
        return result[0]


class StreamedReply:
    """Resposta SSE da F2 (Passo 14) vista pelo resultado lógico, para os testes anteriores.

    Desde o Passo 14 a F2 entrega `data: {"chunk": ...}` em ordem e um evento terminal
    (`end` ou `error`). Os testes de resiliência e fallback continuam comparando o RESULTADO
    de negócio: `json()` devolve {"ticket_id", "suggestion"} com os trechos concatenados,
    e só existe se o fluxo terminou com `end`. Erros antes do 1º trecho continuam sendo
    JSON com status de erro e não passam por aqui.
    """

    def __init__(self, response: httpx.Response) -> None:
        self.response, self.status_code, self.headers = response, response.status_code, response.headers
        self.text = response.text
        self.chunks: list[str] = []
        self.terminal: tuple[str, dict] | None = None
        for block in filter(None, self.text.split("\n\n")):
            fields = dict(line.split(": ", 1) for line in block.split("\n"))
            data = json.loads(fields["data"])
            assert self.terminal is None, "evento depois do terminal"
            if "event" in fields:
                self.terminal = (fields["event"], data)
            else:
                self.chunks.append(data["chunk"])

    def json(self) -> dict:
        assert self.terminal is not None and self.terminal[0] == "end", self.terminal
        return {"ticket_id": self.terminal[1]["ticket_id"], "suggestion": "".join(self.chunks)}


def delivered(response: httpx.Response, client: httpx.Client | None = None):
    """A resposta como o teste a compara: SSE da F2 vira StreamedReply; o 202 da F3 vira
    AsyncReport (acompanhado até o fim); o resto, intacto."""
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        return StreamedReply(response)
    if response.status_code == 202 and client is not None:
        return AsyncReport(client, response)
    return response


class AsyncReport:
    """F3 desde o Passo 15 (ADR 0011): POST 202 -> status (200) -> 303 -> resultado (200).

    Os testes de resiliência e fallback continuam olhando o RESULTADO lógico: quando o job
    termina em `done`, `status_code` e `json()` são os do resultado (200 + o relatório da v1);
    quando termina em `failed`, são os da consulta de status (200 + {"state": "failed",
    "reason", "code", "progress"}). O erro explícito deixou de ser o status HTTP do POST.
    """

    def __init__(self, client: httpx.Client, accepted: httpx.Response, limit: float = 120.0) -> None:
        assert accepted.status_code == 202, accepted.text
        self.accepted, self.state = accepted, None
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            time.sleep(0.25)
            status = client.get(accepted.headers["location"], follow_redirects=False)
            if status.status_code == 303:
                self.state, self.response = "done", client.get(status.headers["location"])
                break
            if status.json()["state"] == "failed":
                self.state, self.response = "failed", status
                break
        else:
            raise AssertionError("o job da F3 não chegou a um estado terminal")
        self.status_code, self.headers, self.text = (self.response.status_code, self.response.headers,
                                                     self.response.text)

    def json(self) -> dict:
        return self.response.json()


def explicit_failure(response, status: int, code: str) -> None:
    """Falha explícita: JSON da app com status e `code`; na F3, o job em `failed` com o `code`."""
    if isinstance(response, AsyncReport):
        assert response.state == "failed" and response.json()["code"] == code, response.text
        assert response.json()["reason"].startswith("Não foi possível concluir o relatório.")
    else:
        assert response.status_code == status, response.text
        assert response.json()["code"] == code


@pytest.fixture(scope="session")
def _stack() -> Stack:
    stack = Stack()
    try:
        stack.edge.get("/health").raise_for_status()
        stack.reset()
    except httpx.HTTPError as error:
        pytest.exit(f"Suba o ambiente antes (docker compose up -d --wait): {error}", returncode=2)
    return stack


@pytest.fixture
def stack(_stack: Stack):
    _stack.reset()
    yield _stack
    _stack.reset()
