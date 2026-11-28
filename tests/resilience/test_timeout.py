"""Provider travado ou lento: tentativa cortada e resposta explícita, não o 504 da borda.

Passo 11 (ADR 0006): com fallback, só o esgotamento da cadeia inteira gera erro; por isso
os dois providers inteiros travam. Timeout não é repetido no mesmo destino: cada destino
leva no máximo o seu timeout por tentativa.
"""

import pytest

from conftest import explicit_failure

# feature -> (chamadas, mínimo e máximo de segundos)
#   F1: 3 + 3 + 2 (gpt L, claude L, gpt mini); F4: 3 + 3.
#   F2: desde o Passo 14 é um fluxo: o gateway corta cada destino pelo silêncio antes do
#       1º trecho (stream_timeout 4 + 4 + 2 s), sem cadeia órfã; antes eram 25 s e 2 chamadas.
#   F3: 12 + 12 = 24 s, o gateway desiste antes. Desde o Passo 15 é o tempo até o job
#       aparecer como `failed` na consulta de status (polling de 0,25 s).
EXPECTED = {
    "F1": (3, 7.5, 10.0),
    "F4": (2, 5.5, 8.0),
    "F2": (3, 9.5, 12.5),
    "F3": (2, 23.5, 26.0),
}


@pytest.mark.parametrize("feature", list(EXPECTED))
def test_hung_provider_returns_explicit_error_in_time(stack, feature):
    calls, minimum, maximum = EXPECTED[feature]
    stack.set_all("timeout")

    response, seconds = stack.run(feature)

    explicit_failure(response, 503, "model_timeout")  # JSON da app (F3: job failed), não o HTML do nginx
    assert minimum <= seconds <= maximum
    assert len(stack.calls(feature)) == calls


@pytest.mark.parametrize("feature,calls", [("F1", 3), ("F4", 2)])
def test_slow_provider_beyond_attempt_timeout_fails_within_15s(stack, feature, calls):
    stack.set_all("slow")

    response, seconds = stack.run(feature)

    assert response.status_code == 503
    assert seconds <= 15
    assert len(stack.calls(feature)) == calls


@pytest.mark.parametrize("feature,limit", [("F1", 3.0), ("F4", 3.0), ("F2", 20.0), ("F3", 14.0)])
def test_normal_operation_is_not_interrupted_nor_retried(stack, feature, limit):
    response, seconds = stack.run(feature)

    assert response.status_code == 200
    assert seconds <= limit
    assert [c["status"] for c in stack.calls()] == [200]
