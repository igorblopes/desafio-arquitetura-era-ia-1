"""Falhas da F2 em streaming, pela borda (Passo 14; ADRs 0005, 0006 e 0011).

A fronteira que decide o tratamento é o 1º trecho de texto:
- ANTES dele, o gateway ainda pode repetir e trocar de destino (retry e fallback do ADR 0006)
  e a app ainda não enviou nada: sucesso pelo destino alternativo ou erro HTTP explícito
  (JSON com `code`), nunca um 200 vazio;
- DEPOIS dele, o texto parcial já está com o atendente: nenhuma nova geração transparente.
  A falha vira `event: error` (com ticket_id e mensagem), sem `end`, e o fluxo termina.
A prova das chamadas físicas é sempre o /admin/calls (modelo, stream, status).
"""

import json
import pathlib
import time

from conftest import CLA_L, CLA_M, GPT_L, GPT_M, T42

EXPECTED = pathlib.Path(__file__).resolve().parents[1] / "characterization" / "expected"
GOLDEN = json.loads((EXPECTED / "reply_suggestion_TK-00042.json").read_text(encoding="utf-8"))
REQUEST = {"ticket_id": "TK-00042", "text": T42}
ERROR = {"ticket_id": "TK-00042", "message": "A geração foi interrompida"}


def sequence(edge) -> list[tuple[str, bool, int]]:
    return [(c["model"], c["stream"], c["status"]) for c in edge.calls("suggest")]


def assert_completed_with_the_characterized_text(stream) -> None:
    assert stream.status == 200
    assert [name for _, name, _ in stream.terminals] == ["end"]
    assert stream.text == GOLDEN["body"]["suggestion"]     # sem duplicação nem mistura


# ---------------------------------------------------------------- antes do 1º trecho

def test_primario_500_repete_e_recupera_no_equivalente_tambem_em_streaming(edge):
    edge.fail(CLA_L, "error_500")

    stream = edge.stream(REQUEST)

    assert_completed_with_the_characterized_text(stream)
    assert sequence(edge) == [(CLA_L, True, 500)] * 2 + [(GPT_L, True, 200)]
    assert stream.first_content_s < 6.0                  # backoff de uma retentativa + 0,8 s


def test_primario_travado_e_cortado_pelo_silencio_e_recupera_no_equivalente(edge):
    edge.fail(CLA_L, "timeout")

    stream = edge.stream(REQUEST)

    assert_completed_with_the_characterized_text(stream)
    assert sequence(edge) == [(CLA_L, True, 504), (GPT_L, True, 200)]   # timeout não repete
    assert 4.0 <= stream.first_content_s < 7.0            # stream_timeout de 4 s + 0,8 s
    assert stream.total_s < 25.0                          # e nenhum 504 da borda (30 s)


def test_primario_lento_antes_do_1o_token_tambem_migra(edge):
    """`slow`: 8 s até o 1º token. O silêncio passa de 4 s antes de qualquer texto: migra."""
    edge.fail(CLA_L, "slow")

    stream = edge.stream(REQUEST)

    assert_completed_with_the_characterized_text(stream)
    assert [(m, s) for m, s, _ in sequence(edge)] == [(CLA_L, True), (GPT_L, True)]
    assert stream.first_content_s < 7.0


def test_dois_large_fora_usa_o_mini_aprovado_e_ele_tambem_faz_streaming(edge):
    edge.fail(CLA_L, "error_500")
    edge.fail(GPT_L, "error_500")

    stream = edge.stream(REQUEST)

    assert stream.status == 200 and stream.terminal == "end"
    assert sequence(edge) == [(CLA_L, True, 500)] * 2 + [(GPT_L, True, 500), (CLA_M, True, 200)]
    assert 0 < len(stream.text) < len(GOLDEN["body"]["suggestion"])   # inferior, mas utilizável
    assert len(stream.chunks) > 50 and stream.chunks[-1][0] - stream.chunks[0][0] > 1.0
    assert GPT_M not in {m for m, _, _ in sequence(edge)}


def test_tudo_fora_antes_do_1o_trecho_vira_503_json_sem_200_vazio(edge):
    for model in (CLA_L, GPT_L, CLA_M, GPT_M):
        edge.fail(model, "error_500")

    stream = edge.stream(REQUEST)

    assert stream.status == 503
    assert stream.headers["content-type"].startswith("application/json")
    assert json.loads(stream.body) == {"detail": "O modelo está indisponível.",
                                       "code": "model_unavailable"}
    assert sequence(edge) == [(CLA_L, True, 500)] * 2 + [(GPT_L, True, 500), (CLA_M, True, 500)]
    assert stream.total_s < 5.0


def test_tudo_travado_termina_com_503_antes_da_borda_e_sem_cadeia_orfa(edge):
    for model in (CLA_L, GPT_L, CLA_M):
        edge.fail(model, "timeout")

    stream = edge.stream(REQUEST)

    assert stream.status == 503                           # nunca o 504 HTML do nginx
    assert json.loads(stream.body)["code"] == "model_timeout"
    assert 9.0 <= stream.total_s < 15.0                   # 4 + 4 + 2 s de silêncio no gateway
    time.sleep(2.0)
    assert [m for m, _, _ in sequence(edge)] == [CLA_L, GPT_L, CLA_M]   # nada depois da resposta


# ---------------------------------------------------------------- depois do 1º trecho

def test_midstream_error_entrega_o_parcial_e_termina_com_evento_error(edge):
    edge.fail(CLA_L, "midstream_error")

    stream = edge.stream(REQUEST)

    assert stream.status == 200                           # já enviado; não muda depois
    assert len(stream.chunks) > 0 and stream.first_content_s < 1.5
    assert GOLDEN["body"]["suggestion"].startswith(stream.text)   # parcial, sem mistura
    assert len(stream.text) < len(GOLDEN["body"]["suggestion"])
    assert [(name, payload) for _, name, payload in stream.terminals] == [("error", ERROR)]
    assert stream.events[-1][1] == "error" and stream.after_terminal == 0
    time.sleep(3.0)
    assert sequence(edge) == [(CLA_L, True, 500)]         # nenhuma nova geração, nenhum fallback


def test_falha_no_meio_do_equivalente_tambem_nao_vira_nova_geracao(edge):
    """Fallback antes do texto (primário 500) e falha depois do texto (equivalente)."""
    edge.fail(CLA_L, "error_500")
    edge.fail(GPT_L, "midstream_error")

    stream = edge.stream(REQUEST)

    assert stream.status == 200 and stream.terminal == "error"
    assert GOLDEN["body"]["suggestion"].startswith(stream.text) and stream.text
    time.sleep(3.0)
    assert sequence(edge) == [(CLA_L, True, 500)] * 2 + [(GPT_L, True, 500)]   # o mini não entra
    assert all(name != "end" for _, name, _ in stream.events)
