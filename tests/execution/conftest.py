"""Infraestrutura dos testes de execução: síncrona F1/F4 (Passo 13) e streaming F2 (Passo 14),
ADR 0011.

Dois tipos de teste, com fronteiras diferentes:

1. Integração pela BORDA (test_sync_*.py): app real, gateway real, provider-fake real, tudo
   do docker compose, medido em http://localhost:8000. É a evidência dos requisitos de
   latência (3 s normal na F1, 15 s sob travamento) e da ausência de 504 da borda. As
   chamadas reais vêm de /admin/calls. O provider é estado global: a suíte roda em
   sequência e cada teste começa e termina com /admin/reset.

2. Contrato de saída EM PROCESSO (test_output_contract.py, test_deadline.py): o código real
   das features e do adapter, com um modelo de linguagem substituto ou um "gateway" que
   aceita a conexão e nunca responde. Cobre o que o simulador não produz (ele é
   determinístico e sempre devolve JSON bem formado) e o deadline da app sem precisar
   congelar o container do gateway.

Streaming da F2 (test_streaming_*.py): os mesmos dois tipos. Pela borda, `Edge.stream()` lê
o corpo progressivamente com relógio monotônico e registra a chegada de cada evento SSE
completo; só conta como "primeiro trecho" um evento `data` com texto (nunca cabeçalhos,
comentários ou eventos vazios). Em processo, um gateway de mentira (`fake_gateway`) produz
fluxos que o simulador não produz (silêncio no meio do texto, fim sem conclusão).

Relatório assíncrono da F3 (Passo 15; test_job_lifecycle.py, test_report_*.py,
test_async_report.py): pela borda, `Edge.report()` faz o POST, consulta o status sem seguir
redirecionamentos (o 303 precisa ser visto) e busca o resultado; o tempo é medido desde antes
do POST com relógio monotônico. Em processo, o gerenciador de tarefas roda com relógio
controlado e o relatório com um modelo substituto. O relatório do mês inteiro (~5,6 min) só
roda com RUN_MONTHLY_REPORT=1.
"""

import importlib
import json
import os
import pathlib
import sys
import time

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BASE_URL = os.environ.get("HELPDESK_BASE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_ADMIN_URL", "http://localhost:8090")

GPT_L, CLA_L, GPT_M, CLA_M = "gpt-fake-large", "claude-fake-large", "gpt-fake-mini", "claude-fake-mini"
PROVIDER_OF = {GPT_L: "openai", GPT_M: "openai", CLA_L: "anthropic", CLA_M: "anthropic"}
MINI = {GPT_M, CLA_M}

# Requisitos do enunciado (medidos pela borda).
F1_NORMAL_LIMIT = 3.0       # F1, resultado completo em modo normal
SYNC_FAILURE_LIMIT = 15.0   # qualquer feature síncrona com provider travado: sucesso ou erro explícito
F2_PATH = "/tickets/reply-suggestion"
F2_FIRST_CONTENT_LIMIT = 1.5   # F2: 1º trecho em até 1,5 s com o provider normal (Passo 14)
REPORTS = "/reports/topics"
F3_ACCEPT_LIMIT = 1.0          # F3: aceite (202) em até 1 s (Passo 15)
F3_FAILURE_LIMIT = 60.0        # F3: failed visível em até 60 s com os dois providers em error_500
DAY1 = {"start": "2026-08-01", "end": "2026-08-01"}    # 137 tickets, 1 lote
DAYS2 = {"start": "2026-08-01", "end": "2026-08-02"}   # 274 tickets, 2 lotes
DAYS3 = {"start": "2026-08-01", "end": "2026-08-03"}   # 443 tickets, 3 lotes
MONTH = {"start": "2026-08-01", "end": "2026-08-31"}   # 5.000 tickets, 34 lotes

CATEGORIES = {"delivery", "payment", "exchange_return", "product_defect", "other"}
PRIORITIES = {"low", "medium", "high"}
ORDER_RE = r"#[0-9]{6}"

T42 = "Meu pedido #481516 não chegou e já passou do prazo, urgente"
T200 = "Pedido #481516, o fone de ouvido bluetooth veio com chiado"


class Edge:
    """Cliente da borda + administração do provider-fake."""

    def __init__(self) -> None:
        # Maior que os 30 s da borda: se a borda der 504, o teste vê o 504 (não um timeout dele).
        self.client = httpx.Client(base_url=BASE_URL, timeout=httpx.Timeout(45.0, connect=5.0))
        self.provider = httpx.Client(base_url=PROVIDER_URL, timeout=10.0)

    def reset(self) -> None:
        self.provider.post("/admin/reset").raise_for_status()

    def fail(self, model: str | None, mode: str, provider: str | None = None) -> None:
        body = {"provider": provider or PROVIDER_OF[model], "mode": mode}
        if model is not None:
            body["model"] = model
        self.provider.post("/admin/failures", json=body).raise_for_status()

    def calls(self, task: str) -> list[dict]:
        body = self.provider.get("/admin/calls", params={"last": 200}).json()
        return sorted((c for c in body if c["task"] == task), key=lambda c: c["ts"])

    def all_calls(self) -> int:
        return len(self.provider.get("/admin/calls", params={"last": 500}).json())

    def post(self, path: str, body: dict) -> tuple[httpx.Response, float]:
        start = time.perf_counter()
        response = self.client.post(path, json=body)
        return response, time.perf_counter() - start

    def report(self, period: dict, interval: float = 0.25, limit: float = 120.0) -> "ReportRun":
        """F3 assíncrona (Passo 15): POST, status até o terminal e o resultado, sem seguir
        redirecionamentos sozinho. `interval` curto mede o instante da mudança de estado;
        `limit` só impede o teste de travar (não decide nada no servidor)."""
        run = ReportRun()
        start = time.perf_counter()
        run.accepted = self.client.post(REPORTS, json=period)
        run.accept_s = time.perf_counter() - start
        if run.accepted.status_code != 202:
            return run
        location = run.accepted.headers["location"]
        while time.perf_counter() - start < limit:
            time.sleep(interval)
            status = self.client.get(location, follow_redirects=False)
            body = status.json() if status.status_code != 303 else {"state": "done"}
            run.polls.append((time.perf_counter() - start, status.status_code, body))
            if status.status_code == 303:
                run.result = self.client.get(status.headers["location"], follow_redirects=False)
                break
            if body.get("state") == "failed":
                break
        run.terminal_s = run.polls[-1][0] if run.polls else None
        return run

    def stream(self, body: dict, path: str = F2_PATH, stop_after: int | None = None) -> "Stream":
        """POST lendo o corpo aos poucos; `stop_after` fecha a conexão depois de N trechos."""
        result = Stream()
        start = time.perf_counter()
        with self.client.stream("POST", path, json=body) as response:
            result.headers_s = time.perf_counter() - start
            result.status, result.headers = response.status_code, response.headers
            if not response.headers.get("content-type", "").startswith("text/event-stream"):
                result.body = response.read().decode("utf-8")
            else:
                for name, data in sse_events(response.iter_lines()):
                    result.add(time.perf_counter() - start, name, data)
                    if stop_after is not None and len(result.chunks) >= stop_after:
                        break
            result.total_s = time.perf_counter() - start
        return result


class ReportRun:
    """Linha do tempo de uma tarefa da F3: aceite, consultas de status e resultado."""

    def __init__(self) -> None:
        self.accepted: httpx.Response | None = None
        self.accept_s: float | None = None
        self.polls: list[tuple[float, int, dict]] = []   # (segundos desde antes do POST, HTTP, corpo)
        self.result: httpx.Response | None = None
        self.terminal_s: float | None = None

    @property
    def state(self) -> str | None:
        return self.polls[-1][2].get("state") if self.polls else None

    @property
    def status(self) -> dict:
        return self.polls[-1][2] if self.polls else {}

    @property
    def job_id(self) -> str:
        return self.accepted.json()["job_id"]


def sse_events(lines):
    """Linhas -> (evento, data) a cada linha vazia (WHATWG SSE); comentários viram 'comment'."""
    name, data = "message", []
    for line in lines:
        if line == "":
            if data:
                yield name, "\n".join(data)
            name, data = "message", []
        elif line.startswith(":"):
            yield "comment", line[1:]
        else:
            field, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if field == "event":
                name = value
            elif field == "data":
                data.append(value)
    if data:
        yield "incomplete", "\n".join(data)


class Stream:
    """Linha do tempo de uma resposta SSE da F2."""

    def __init__(self) -> None:
        self.status = None
        self.headers = {}
        self.body = None              # corpo JSON quando a resposta não é SSE (erro antes do 1º trecho)
        self.headers_s = self.total_s = None
        self.events: list[tuple[float, str, object]] = []
        self.chunks: list[tuple[float, str]] = []
        self.terminals: list[tuple[float, str, dict]] = []
        self.after_terminal = 0

    def add(self, t: float, name: str, data: str) -> None:
        if name == "comment":
            return
        payload = json.loads(data) if name != "incomplete" else data
        if self.terminals:
            self.after_terminal += 1
        self.events.append((t, name, payload))
        if name == "message":
            self.chunks.append((t, payload["chunk"]))
        else:
            self.terminals.append((t, name, payload))

    @property
    def text(self) -> str:
        return "".join(c for _, c in self.chunks)

    @property
    def first_content_s(self) -> float | None:
        return next((t for t, c in self.chunks if c), None)

    @property
    def terminal(self) -> str | None:
        return self.terminals[-1][1] if self.terminals else None


def explicit_app_error(response: httpx.Response, status: int, code: str) -> None:
    """Erro explícito da APP: JSON {"detail", "code"}; nunca o HTML do 504 do nginx."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/json"), response.text
    assert response.json()["code"] == code
    assert "Traceback" not in response.text and "sk-" not in response.text


@pytest.fixture(scope="session")
def _edge() -> Edge:
    edge = Edge()
    try:
        edge.client.get("/health").raise_for_status()
        edge.reset()
    except httpx.HTTPError as error:
        pytest.exit(f"Suba o ambiente antes (docker compose up -d --wait): {error}", returncode=2)
    return edge


@pytest.fixture
def edge(_edge: Edge):
    _edge.reset()
    yield _edge
    _edge.reset()


# ------------------------------------------------------------------ app em processo

@pytest.fixture
def helpdesk(monkeypatch):
    """Importa a app REAL (app/helpdesk) em processo, com um gateway apontado por variável.

    Nenhuma chamada sai daqui a menos que o teste aponte GATEWAY_URL para algo que escute.
    """
    monkeypatch.setenv("GATEWAY_URL", os.environ.get("EXEC_TEST_GATEWAY_URL", "http://127.0.0.1:9"))
    monkeypatch.setenv("GATEWAY_API_KEY", "sk-teste-sem-uso")
    monkeypatch.syspath_prepend(str(ROOT / "app"))
    _forget_helpdesk()
    yield importlib.import_module("helpdesk.main")
    _forget_helpdesk()


def _forget_helpdesk() -> None:
    for name in [m for m in sys.modules if m == "helpdesk" or m.startswith("helpdesk.")]:
        del sys.modules[name]
