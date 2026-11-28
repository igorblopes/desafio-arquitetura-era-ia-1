"""Streaming da F2 em processo: serialização SSE, generator e adapter contra um gateway falso.

Cobre o que o simulador não produz e que o contrato precisa tratar (Passo 14):
- o gateway para de mandar bytes no MEIO do texto (silêncio além do limite);
- o fluxo termina sem a conclusão (`finish_reason`) e sem `[DONE]` (EOF inesperado);
- texto com quebra de linha, aspas e acentos não quebra a delimitação dos eventos.
O código é o real (app/helpdesk); só o "gateway" é um servidor HTTP local de teste.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from conftest import F2_PATH, sse_events

ERROR = {"ticket_id": "TK-9", "message": "A geração foi interrompida"}


# ---------------------------------------------------------------- serialização

def test_evento_de_conteudo_e_uma_linha_de_json_terminada_por_linha_vazia(helpdesk):
    from helpdesk import sse

    text = 'Linha 1\n\nLinha "2": ação à vista\r\ndata: falso evento'
    raw = sse.event({"chunk": text})

    assert raw.endswith("\n\n") and raw.count("\n") == 2      # o \n do texto vai escapado
    assert raw.startswith("data: ")
    assert json.loads(raw[len("data: "):]) == {"chunk": text}
    assert "ação" in raw                                        # UTF-8, não ção


def test_eventos_terminais_tem_nome(helpdesk):
    from helpdesk import sse

    assert sse.event({"ticket_id": "TK-1"}, "end") == 'event: end\ndata: {"ticket_id": "TK-1"}\n\n'


# ---------------------------------------------------------------- generator da resposta

class Upstream:
    """Iterador de trechos que registra se foi fechado (conexão devolvida)."""

    def __init__(self, items, fail_after: int | None = None) -> None:
        self.items, self.fail_after, self.closed, self.i = list(items), fail_after, False, 0

    def __iter__(self):
        return self

    def __next__(self):
        from helpdesk.ports import LanguageModelError
        if self.fail_after is not None and self.i >= self.fail_after:
            raise LanguageModelError("reply-suggestion", "unavailable")
        if self.i >= len(self.items):
            raise StopIteration
        self.i += 1
        return self.items[self.i - 1]

    def close(self):
        self.closed = True


def _parse(events) -> list[tuple[str, dict]]:
    lines = "".join(events).split("\n")
    return [(name, json.loads(data)) for name, data in sse_events(lines)]


def test_fluxo_concluido_tem_os_trechos_em_ordem_e_um_end(helpdesk):
    from helpdesk import sse
    upstream = Upstream([" b", "c\n"])

    events = _parse(sse.reply_events("TK-9", "a", upstream))

    assert events == [("message", {"chunk": "a"}), ("message", {"chunk": " b"}),
                      ("message", {"chunk": "c\n"}), ("end", {"ticket_id": "TK-9"})]
    assert upstream.closed


def test_falha_depois_de_trechos_vira_error_e_nunca_end(helpdesk):
    from helpdesk import sse
    upstream = Upstream(["b", "c", "d"], fail_after=2)

    events = _parse(sse.reply_events("TK-9", "a", upstream))

    assert events == [("message", {"chunk": "a"}), ("message", {"chunk": "b"}),
                      ("message", {"chunk": "c"}), ("error", ERROR)]
    assert upstream.closed


def test_consumidor_que_desiste_fecha_o_upstream(helpdesk):
    from helpdesk import sse
    upstream = Upstream(["b", "c", "d"])
    events = sse.reply_events("TK-9", "a", upstream)

    next(events), next(events)
    events.close()                     # o que o Starlette faz quando o cliente desconecta

    assert upstream.closed


# ---------------------------------------------------------------- adapter + rota, gateway falso

def _chunk(content=None, finish=None) -> bytes:
    delta = {"content": content} if content is not None else {}
    body = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "reply-suggestion",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    return f"data: {json.dumps(body)}\n\n".encode()


class FakeGateway(BaseHTTPRequestHandler):
    """POST /v1/chat/completions respondendo SSE no formato do gateway, conforme o cenário."""

    scenario = "ok"
    requests = 0
    disconnected = threading.Event()

    def do_POST(self):  # noqa: N802
        FakeGateway.requests += 1
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.scenario == "never":
            time.sleep(5)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for piece in ("Olá", " mundo", "!"):
                self.wfile.write(_chunk(piece))
                self.wfile.flush()
                time.sleep(0.05)
            if self.scenario == "ok":
                self.wfile.write(_chunk(finish="stop") + b"data: [DONE]\n\n")
            elif self.scenario == "stall":
                time.sleep(5)
            elif self.scenario == "endless":
                for _ in range(200):
                    time.sleep(0.05)
                    self.wfile.write(_chunk("."))
                    self.wfile.flush()
            # "eof": fecha sem finish_reason e sem [DONE]
        except (BrokenPipeError, ConnectionResetError):
            FakeGateway.disconnected.set()

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_gateway(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGateway)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    FakeGateway.requests = 0
    monkeypatch.setenv("EXEC_TEST_GATEWAY_URL", f"http://127.0.0.1:{server.server_address[1]}")
    yield FakeGateway
    server.shutdown()
    server.server_close()


def _post(helpdesk, monkeypatch, scenario: str, **limits):
    from helpdesk import config
    FakeGateway.scenario = scenario
    for name, value in limits.items():
        monkeypatch.setitem(getattr(config, name), "reply-suggestion", value)
    client = TestClient(helpdesk.app, raise_server_exceptions=False)
    start = time.perf_counter()
    response = client.post(F2_PATH, json={"ticket_id": "TK-9", "text": "x"})
    elapsed = time.perf_counter() - start
    events = [(name, json.loads(data)) for name, data in sse_events(response.text.split("\n"))] \
        if response.headers["content-type"].startswith("text/event-stream") else None
    return response, events, elapsed


def test_conclusao_declarada_pelo_gateway_vira_end(fake_gateway, helpdesk, monkeypatch):
    response, events, _ = _post(helpdesk, monkeypatch, "ok")

    assert response.status_code == 200
    assert [d.get("chunk") for n, d in events if n == "message"] == ["Olá", " mundo", "!"]
    assert events[-1] == ("end", {"ticket_id": "TK-9"})
    assert fake_gateway.requests == 1


def test_eof_sem_conclusao_nao_e_sucesso(fake_gateway, helpdesk, monkeypatch):
    """O iterador acabou, mas o gateway nunca disse que a geração terminou: texto truncado."""
    response, events, _ = _post(helpdesk, monkeypatch, "eof")

    assert response.status_code == 200
    assert "".join(d["chunk"] for n, d in events if n == "message") == "Olá mundo!"
    assert events[-1] == ("error", ERROR) and all(n != "end" for n, _ in events)
    assert fake_gateway.requests == 1                       # a app não repete sozinha


def test_silencio_no_meio_do_texto_vira_error_no_limite_de_inatividade(fake_gateway, helpdesk,
                                                                       monkeypatch):
    response, events, elapsed = _post(helpdesk, monkeypatch, "stall",
                                      GATEWAY_STREAM_IDLE_SECONDS=1.0)

    assert response.status_code == 200
    assert events[-1] == ("error", ERROR)
    assert 1.0 <= elapsed < 3.0                             # não esperou os 5 s do silêncio


def test_fluxo_que_nunca_termina_e_cortado_pelo_prazo_total(fake_gateway, helpdesk, monkeypatch):
    response, events, elapsed = _post(helpdesk, monkeypatch, "endless",
                                      GATEWAY_STREAM_TOTAL_SECONDS=1.5)

    assert events[-1] == ("error", ERROR)
    assert 1.5 <= elapsed < 3.5                             # bytes chegando não prolongam para sempre


def test_gateway_sem_resposta_antes_do_1o_trecho_vira_503_json(fake_gateway, helpdesk, monkeypatch):
    response, events, elapsed = _post(helpdesk, monkeypatch, "never",
                                      GATEWAY_STREAM_IDLE_SECONDS=1.0)

    assert events is None                                   # não começou um fluxo vazio
    assert response.status_code == 503
    assert response.json() == {"detail": "O modelo não respondeu dentro do prazo.",
                               "code": "model_timeout"}
    assert elapsed < 3.0
    assert fake_gateway.requests == 1                       # max_retries=0: o SDK não repete
