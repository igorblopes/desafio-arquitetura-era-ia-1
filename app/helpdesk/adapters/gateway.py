import logging
import time
from collections.abc import Iterator

import openai
from openai import OpenAI

from .. import config
from ..ports import LanguageModel, LanguageModelError, StreamingLanguageModel

logger = logging.getLogger("uvicorn.error")


class GatewayLanguageModel(LanguageModel, StreamingLanguageModel):
    """LanguageModel servido pelo AI Gateway (API compatível com OpenAI).

    Único componente que fala com o gateway: as respostas inteiras (complete) e as em fluxo
    (stream) usam o mesmo cliente, a mesma chave, o mesmo pool de conexões e a mesma
    tradução de erros. As features só veem texto e LanguageModelError.
    """

    def __init__(self) -> None:
        # max_retries=0: só o gateway retenta (gateway/config.yaml); o SDK não multiplica.
        self._client = OpenAI(
            base_url=f"{config.GATEWAY_URL}/v1",
            api_key=config.GATEWAY_API_KEY,
            max_retries=0,
        )

    def complete(self, capability: str, prompt: str) -> str:
        # Sem streaming o gateway só envia bytes no fim, então o timeout de leitura
        # limita a espera total desta chamada.
        timeout = openai.Timeout(config.GATEWAY_DEADLINE_SECONDS[capability],
                                 connect=config.GATEWAY_CONNECT_TIMEOUT_SECONDS)
        try:
            raw = self._client.chat.completions.with_raw_response.create(
                model=capability,
                messages=[{"role": "user", "content": prompt}],
                timeout=timeout,
            )
        except openai.APIError as error:
            raise _translate(capability, error) from error
        _log_fallback(capability, raw.headers)
        return raw.parse().choices[0].message.content

    def stream(self, capability: str, prompt: str) -> Iterator[str]:
        """Encaminha cada trecho de texto assim que ele chega do gateway (generator).

        Nada é acumulado: cada `yield` entrega um trecho e o generator só pede o próximo ao
        gateway quando o consumidor pedir. Retry e fallback continuam só no gateway, que só
        troca de destino ANTES do 1º trecho; depois dele, uma falha vira LanguageModelError
        aqui e o texto parcial fica como está (ADR 0011, F2).
        """
        # Com streaming o timeout de leitura do httpx vale para CADA leitura: é o limite de
        # silêncio, não o da geração inteira. Os prazos de 1º trecho e total são vigiados
        # no laço, a cada trecho recebido.
        timeout = openai.Timeout(config.GATEWAY_STREAM_IDLE_SECONDS[capability],
                                 connect=config.GATEWAY_CONNECT_TIMEOUT_SECONDS)
        start = time.monotonic()
        first_content_deadline = start + config.GATEWAY_STREAM_FIRST_CONTENT_SECONDS[capability]
        total_deadline = start + config.GATEWAY_STREAM_TOTAL_SECONDS[capability]
        try:
            # O gateway só devolve os cabeçalhos quando tem o 1º trecho (ou o erro da cadeia
            # inteira): recusas de governança e indisponibilidade total chegam como status
            # HTTP aqui, antes de qualquer texto.
            raw = self._client.chat.completions.with_raw_response.create(
                model=capability,
                messages=[{"role": "user", "content": prompt}],
                stream=True,
                # Pede ao gateway o consumo informado pelo provider no fim do fluxo. Sem
                # isso, quando o destino é do formato OpenAI (o equivalente), o LiteLLM
                # estima os tokens com o próprio tokenizador e cobra ~11 % a mais que o
                # provider (Passo 14, docs/streaming/evidencias/22-custo.json).
                stream_options={"include_usage": True},
                timeout=timeout,
            )
        except openai.APIError as error:
            raise _translate(capability, error) from error
        _log_fallback(capability, raw.headers)
        chunks = raw.parse()
        finished, delivered = False, False
        try:
            for chunk in chunks:
                for choice in chunk.choices:
                    if choice.delta.content:
                        delivered = True
                        yield choice.delta.content
                    if choice.finish_reason is not None:
                        finished = True  # o gateway declarou o fim da geração
                now = time.monotonic()
                if now > total_deadline or (not delivered and now > first_content_deadline):
                    logger.warning("fluxo excedeu o prazo: capacidade=%s entregue=%s",
                                   capability, delivered)
                    raise LanguageModelError(capability, "timeout")
        except openai.APIError as error:  # erro no meio do fluxo ou silêncio além do limite
            raise _translate(capability, error, delivered) from error
        finally:
            chunks.close()  # devolve a conexão ao pool, inclusive se o consumidor desistiu
        if not finished:
            # O fluxo acabou sem o gateway dizer que a geração terminou: texto truncado.
            logger.warning("fluxo encerrado sem conclusão: capacidade=%s entregue=%s",
                           capability, delivered)
            raise LanguageModelError(capability, "unavailable")


def _translate(capability: str, error: openai.APIError, delivered: bool = False) -> LanguageModelError:
    reason = _reason(error)
    # Só o tipo do erro do gateway vai ao log: a mensagem pode trazer hash de chave.
    logger.warning("modelo indisponível: capacidade=%s motivo=%s erro=%s status=%s tipo=%s "
                   "depois_do_1o_trecho=%s", capability, reason, type(error).__name__,
                   getattr(error, "status_code", None), _error_type(error), delivered)
    return LanguageModelError(capability, reason, _retry_after(error))


def _log_fallback(capability: str, headers) -> None:
    """Registra quando o gateway respondeu por um destino que não é o primário (ADR 0006).

    O destino é o nome do grupo que o gateway devolve; a app não interpreta nem conhece a
    cadeia, só deixa o rastro para auditoria.
    """
    fallbacks = headers.get("x-litellm-attempted-fallbacks", "0")
    if fallbacks not in ("", "0"):
        logger.warning("capacidade atendida por fallback: capacidade=%s destino=%s saltos=%s",
                       capability, headers.get("x-litellm-model-group"), fallbacks)


# Recusas de governança do gateway (LiteLLM v1.102.1, ADR 0010). Acontecem na autenticação
# ou no limitador, ANTES do roteamento: nenhum provider foi chamado e repetir não adianta.
# O 429 do limitador e o 429 de um provider que esgotou a cadeia de fallback chegam com o
# mesmo status e o mesmo `type` (throttling_error); só o início da mensagem os separa.
GATEWAY_BUDGET_TYPE = "budget_exceeded"
GATEWAY_THROTTLE_TYPE = "throttling_error"
GATEWAY_THROTTLE_PREFIX = "Rate limit exceeded for"


def _error_body(error: openai.APIError) -> dict:
    body = getattr(error, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return body["error"]
    return body if isinstance(body, dict) else {}


def _error_type(error: openai.APIError) -> str | None:
    return _error_body(error).get("type")


def _retry_after(error: openai.APIError) -> int | None:
    response = getattr(error, "response", None)
    value = response.headers.get("retry-after") if response is not None else None
    return int(value) if value and value.isdigit() else None


def _reason(error: openai.APIError) -> str:
    """Traduz a exceção do SDK para o vocabulário do contrato."""
    if isinstance(error, openai.APITimeoutError):  # a app desistiu de esperar
        return "timeout"
    status = getattr(error, "status_code", None)
    if status in (408, 504):  # o gateway desistiu do provider
        return "timeout"
    if status == 429:
        kind = _error_type(error)
        if kind == GATEWAY_BUDGET_TYPE:
            return "budget_exceeded"
        message = str(_error_body(error).get("message", ""))
        if kind == GATEWAY_THROTTLE_TYPE and message.startswith(GATEWAY_THROTTLE_PREFIX):
            return "throttled"
        return "rate_limited"  # 429 do provider depois de esgotar retry e fallback
    if status is not None and 400 <= status < 500:  # configuração, credencial ou pedido
        return "rejected"
    return "unavailable"
