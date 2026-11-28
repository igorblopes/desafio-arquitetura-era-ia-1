"""F2 em streaming pela borda: contrato SSE, streaming real e conclusão (Passo 14, ADR 0011).

Ambiente real (borda 8000, app, gateway, provider-fake). O resultado de negócio é o mesmo
da caracterização: a concatenação dos trechos é o golden master, byte a byte.
"""

import json
import pathlib
import time

import pytest

from conftest import CLA_L, F2_PATH, T42

EXPECTED = pathlib.Path(__file__).resolve().parents[1] / "characterization" / "expected"


def golden(name: str) -> dict:
    return json.loads((EXPECTED / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["reply_suggestion_TK-00042", "reply_suggestion_TK-00100"])
def test_concatenacao_dos_trechos_e_o_resultado_caracterizado(edge, name):
    ref = golden(name)

    stream = edge.stream(ref["request"])

    assert stream.status == 200
    assert stream.text == ref["body"]["suggestion"]           # nada perdido, duplicado ou fora de ordem
    assert stream.terminals[-1][2] == {"ticket_id": ref["request"]["ticket_id"]}


def test_contrato_sse(edge):
    stream = edge.stream({"ticket_id": "TK-00042", "text": T42})

    assert stream.status == 200
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert stream.headers["cache-control"] == "no-cache"
    # Só dois tipos de evento: conteúdo (sem nome) e um terminal `end`.
    assert {name for _, name, _ in stream.events} == {"message", "end"}
    assert all(set(payload) == {"chunk"} and isinstance(payload["chunk"], str)
               for _, name, payload in stream.events if name == "message")
    assert [name for _, name, _ in stream.terminals] == ["end"]   # exatamente um terminal
    assert stream.events[-1][1] == "end" and stream.after_terminal == 0
    # Espaços nas pontas dos trechos, quebras de linha e acentos atravessam o JSON intactos.
    assert any(c.startswith(" ") for _, c in stream.chunks)
    assert any("\n" in c for _, c in stream.chunks)
    assert {"á", "ç", "ú", "à"} <= set(stream.text)


def test_bytes_do_fluxo_sao_eventos_bem_delimitados(edge):
    """Lido cru: cada evento termina com linha vazia e cada `data` é uma linha de JSON válido."""
    response = edge.client.post(F2_PATH, json={"ticket_id": "TK-00042", "text": T42})
    raw = response.text

    assert raw.endswith("\n\n")
    blocks = raw.split("\n\n")[:-1]
    for block in blocks:
        lines = block.split("\n")
        assert lines[-1].startswith("data: ")
        json.loads(lines[-1][len("data: "):])
        assert lines[:-1] in ([], ["event: end"])
    assert blocks[-1] == 'event: end\ndata: {"ticket_id": "TK-00042"}'


def test_provider_foi_chamado_em_streaming_uma_unica_vez(edge):
    edge.stream({"ticket_id": "TK-00042", "text": T42})

    calls = edge.calls("suggest")
    assert [(c["model"], c["stream"], c["status"]) for c in calls] == [(CLA_L, True, 200)]
    assert calls[0]["output_tokens"] == 606


def test_atendente_que_desiste_libera_app_gateway_e_provider(edge):
    """Fechar a conexão depois de 20 trechos fecha o generator na app, a conexão com o
    gateway e, por consequência, a geração no provider (sem cancelamento distribuído)."""
    stream = edge.stream({"ticket_id": "TK-00042", "text": T42}, stop_after=20)
    assert len(stream.chunks) == 20 and stream.terminal is None

    time.sleep(3.0)
    calls = edge.calls("suggest")
    assert len(calls) == 1
    assert calls[0]["duration_ms"] is not None and calls[0]["duration_ms"] < 4000   # não foram 16 s
    assert calls[0]["output_tokens"] is None                                        # geração incompleta


@pytest.mark.parametrize("payload", [{"ticket_id": "TK-1"}, {"ticket_id": "", "text": "x"}])
def test_entrada_invalida_continua_422_json_sem_chamar_o_modelo(edge, payload):
    response = edge.client.post(F2_PATH, json=payload)

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/json"
    assert edge.calls("suggest") == []
