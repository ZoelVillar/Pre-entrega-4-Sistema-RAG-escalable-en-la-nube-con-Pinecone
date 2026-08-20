# Entrega_1 -- Cliente de LLM robusto y asincrono

Unified Async LLM Client: interfaz comun en Python 3.12 para instanciar clientes de OpenAI o Anthropic de forma intercambiable, con soporte async/await, streaming, reintentos con backoff exponencial y validacion de datos con Pydantic. Este documento contiene el codigo fuente completo para revision/analisis por una IA.

**Excluido de este volcado:** `.env` y `.env.example` (variables de entorno), `.gitignore`, `.git/` (historial de control de versiones) y `.venv` (entorno virtual).

## Indice

- **Modelos de datos**
  - `schemas.py`
- **Configuracion**
  - `config.py`
- **Entry point**
  - `main.py`
- **Clientes LLM (clients/)**
  - `clients/base.py`
  - `clients/openai_client.py`
  - `clients/anthropic_client.py`
  - `clients/manager.py`
  - `clients/retry.py`
  - `clients/__init__.py`
- **Dependencias**
  - `requirements.txt`
- **Documentacion**
  - `README.md`

---

## Modelos de datos

### schemas.py

```python
"""Modelos Pydantic para el cliente unificado de LLM."""

from typing import Literal

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    """Un mensaje individual dentro de una conversación."""

    role: Literal["system", "user", "assistant"]
    content: str


class ModelConfig(BaseModel):
    """Configuración de un modelo, validada independientemente del proveedor."""

    provider: Literal["openai", "anthropic"]
    model: str
    temperature: float = Field(default=1.0, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1024, gt=0, le=128_000)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)


class ModelResponse(BaseModel):
    """Respuesta estructurada, uniforme entre proveedores."""

    content: str
    provider: str
    model: str
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: str | None = None
```

## Configuracion

### config.py

```python
"""Carga de variables de entorno y valores por defecto."""

import os

from dotenv import load_dotenv

load_dotenv()

DEFAULT_OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
DEFAULT_ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-opus-5")
```

## Entry point

### main.py

```python
"""Script de validación: prueba cada proveedor disponible en modo normal y streaming."""

import asyncio
import os
import sys

if sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

from clients.manager import AsyncLLMManager
from config import DEFAULT_ANTHROPIC_MODEL, DEFAULT_OPENAI_MODEL
from schemas import ChatMessage, ModelConfig

QUESTION = "¿Qué es la entropía?"


async def run_demo(provider: str, model: str) -> None:
    print(f"\n{'=' * 60}")
    print(f"Proveedor: {provider} | Modelo: {model}")
    print("=" * 60)

    config = ModelConfig(provider=provider, model=model, temperature=0.7, max_tokens=500)
    manager = AsyncLLMManager(config)
    messages = [
        ChatMessage(role="system", content="Eres un asistente conciso y didáctico."),
        ChatMessage(role="user", content=QUESTION),
    ]

    print("\n-- Modo normal --")
    response = await manager.generate(messages)
    if response.error:
        print(f"Error: {response.error}")
    else:
        print(response.content)
        print(f"(tokens entrada={response.input_tokens}, salida={response.output_tokens})")

    print("\n-- Modo streaming --")
    async for chunk in manager.stream(messages):
        print(chunk, end="", flush=True)
    print()


async def main() -> None:
    if os.environ.get("OPENAI_API_KEY"):
        await run_demo("openai", DEFAULT_OPENAI_MODEL)
    else:
        print("OPENAI_API_KEY no configurada — se omite la demo de OpenAI.")

    if os.environ.get("ANTHROPIC_API_KEY"):
        await run_demo("anthropic", DEFAULT_ANTHROPIC_MODEL)
    else:
        print("ANTHROPIC_API_KEY no configurada — se omite la demo de Anthropic.")


if __name__ == "__main__":
    asyncio.run(main())
```

## Clientes LLM (clients/)

### clients/base.py

```python
"""Interfaz común para todos los clientes de LLM."""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator

from schemas import ChatMessage, ModelConfig, ModelResponse


class BaseLLMClient(ABC):
    """Clase base abstracta que define el contrato de un cliente de LLM asíncrono!!!"""
    """"""
    def __init__(self, config: ModelConfig) -> None:
        self.config = config

    @abstractmethod
    async def generate(self, messages: list[ChatMessage]) -> ModelResponse:
        """Genera una respuesta completa (modo no streaming)."""
        raise NotImplementedError

    @abstractmethod
    def stream(self, messages: list[ChatMessage]) -> AsyncGenerator[str, None]:
        """Genera la respuesta como un generador asíncrono de fragmentos de texto."""
        raise NotImplementedError
```

### clients/openai_client.py

```python
"""Cliente asíncrono para modelos de OpenAI."""

from collections.abc import AsyncGenerator

from openai import (
    APIConnectionError,
    APIError,
    AsyncOpenAI,
    AuthenticationError,
    RateLimitError,
)

from clients.base import BaseLLMClient
from clients.retry import with_retry
from schemas import ChatMessage, ModelConfig, ModelResponse


class OpenAIClient(BaseLLMClient):
    """Implementación de BaseLLMClient sobre AsyncOpenAI."""

    def __init__(self, config: ModelConfig, api_key: str) -> None:
        super().__init__(config)
        self._client = AsyncOpenAI(api_key=api_key)

    def _build_kwargs(self, messages: list[ChatMessage]) -> dict:
        kwargs: dict = {
            "model": self.config.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        if self.config.top_p is not None:
            kwargs["top_p"] = self.config.top_p
        return kwargs

    async def generate(self, messages: list[ChatMessage]) -> ModelResponse:
        async def _call():
            return await self._client.chat.completions.create(**self._build_kwargs(messages))

        try:
            response = await with_retry(_call, (RateLimitError, APIConnectionError))
        except AuthenticationError as exc:
            return ModelResponse(
                content="", provider="openai", model=self.config.model,
                error=f"API key inválida: {exc}",
            )
        except RateLimitError as exc:
            return ModelResponse(
                content="", provider="openai", model=self.config.model,
                error=f"Límite de cuota excedido: {exc}",
            )
        except APIConnectionError as exc:
            return ModelResponse(
                content="", provider="openai", model=self.config.model,
                error=f"Error de red: {exc}",
            )
        except APIError as exc:
            return ModelResponse(
                content="", provider="openai", model=self.config.model,
                error=f"Error de la API de OpenAI: {exc}",
            )

        choice = response.choices[0]
        usage = response.usage
        return ModelResponse(
            content=choice.message.content or "",
            provider="openai",
            model=response.model,
            finish_reason=choice.finish_reason,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
        )

    async def stream(self, messages: list[ChatMessage]) -> AsyncGenerator[str, None]:
        try:
            stream = await self._client.chat.completions.create(
                **self._build_kwargs(messages), stream=True
            )
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta.content
                if delta:
                    yield delta
        except AuthenticationError as exc:
            yield f"[error: API key inválida: {exc}]"
        except RateLimitError as exc:
            yield f"[error: límite de cuota excedido: {exc}]"
        except APIConnectionError as exc:
            yield f"[error: error de red: {exc}]"
        except APIError as exc:
            yield f"[error: error de la API de OpenAI: {exc}]"
```

### clients/anthropic_client.py

```python
"""Cliente asíncrono para modelos de Anthropic (Claude)."""

from collections.abc import AsyncGenerator

import anthropic
from anthropic import AsyncAnthropic

from clients.base import BaseLLMClient
from clients.retry import with_retry
from schemas import ChatMessage, ModelConfig, ModelResponse


class AnthropicClient(BaseLLMClient):
    """Implementación de BaseLLMClient sobre AsyncAnthropic."""

    def __init__(self, config: ModelConfig, api_key: str) -> None:
        super().__init__(config)
        self._client = AsyncAnthropic(api_key=api_key)

    @staticmethod
    def _split_messages(messages: list[ChatMessage]) -> tuple[str | None, list[dict]]:
        """Anthropic espera el system prompt separado del array de turnos."""
        system_parts = [m.content for m in messages if m.role == "system"]
        system = "\n".join(system_parts) if system_parts else None
        turns = [
            {"role": m.role, "content": m.content}
            for m in messages
            if m.role != "system"
        ]
        return system, turns

    def _build_kwargs(self, messages: list[ChatMessage]) -> dict:
        system, turns = self._split_messages(messages)
        kwargs: dict = {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            "messages": turns,
        }
        if system:
            kwargs["system"] = system
        # Nota: los modelos Claude 4.6+ (incl. claude-opus-5) rechazan con un
        # error 400 el parámetro `temperature`/`top_p`/`top_k`, por lo que no
        # se reenvía aquí. La validación de rango sigue viva en ModelConfig
        # para mantener una interfaz uniforme entre proveedores.
        return kwargs

    async def generate(self, messages: list[ChatMessage]) -> ModelResponse:
        async def _call():
            return await self._client.messages.create(**self._build_kwargs(messages))

        try:
            response = await with_retry(
                _call, (anthropic.RateLimitError, anthropic.APIConnectionError)
            )
        except anthropic.AuthenticationError as exc:
            return ModelResponse(
                content="", provider="anthropic", model=self.config.model,
                error=f"API key inválida: {exc}",
            )
        except anthropic.RateLimitError as exc:
            return ModelResponse(
                content="", provider="anthropic", model=self.config.model,
                error=f"Límite de cuota excedido: {exc}",
            )
        except anthropic.APIConnectionError as exc:
            return ModelResponse(
                content="", provider="anthropic", model=self.config.model,
                error=f"Error de red: {exc}",
            )
        except anthropic.APIStatusError as exc:
            return ModelResponse(
                content="", provider="anthropic", model=self.config.model,
                error=f"Error de la API de Anthropic ({exc.status_code}): {exc.message}",
            )

        if response.stop_reason == "refusal":
            return ModelResponse(
                content="",
                provider="anthropic",
                model=response.model,
                finish_reason="refusal",
                error="El modelo rechazó la solicitud por motivos de seguridad.",
            )

        text = "".join(block.text for block in response.content if block.type == "text")
        return ModelResponse(
            content=text,
            provider="anthropic",
            model=response.model,
            finish_reason=response.stop_reason,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )

    async def stream(self, messages: list[ChatMessage]) -> AsyncGenerator[str, None]:
        try:
            async with self._client.messages.stream(**self._build_kwargs(messages)) as stream:
                async for text in stream.text_stream:
                    yield text
        except anthropic.AuthenticationError as exc:
            yield f"[error: API key inválida: {exc}]"
        except anthropic.RateLimitError as exc:
            yield f"[error: límite de cuota excedido: {exc}]"
        except anthropic.APIConnectionError as exc:
            yield f"[error: error de red: {exc}]"
        except anthropic.APIStatusError as exc:
            yield f"[error: error de la API de Anthropic ({exc.status_code}): {exc.message}]"
```

### clients/manager.py

```python
"""AsyncLLMManager: punto de entrada único e intercambiable entre proveedores."""

import os
from collections.abc import AsyncGenerator

from clients.anthropic_client import AnthropicClient
from clients.base import BaseLLMClient
from clients.openai_client import OpenAIClient
from schemas import ChatMessage, ModelConfig, ModelResponse


class AsyncLLMManager:
    """Carga el cliente correcto (OpenAI o Anthropic) según `ModelConfig.provider`. (Solo lo puedo probar con Anthropic) """

    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self._client: BaseLLMClient = self._build_client()

    def _build_client(self) -> BaseLLMClient:
        if self.config.provider == "openai":
            api_key = os.environ.get("OPENAI_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "OPENAI_API_KEY no está configurada en el entorno (.env)."
                )
            return OpenAIClient(self.config, api_key=api_key)

        if self.config.provider == "anthropic":
            api_key = os.environ.get("ANTHROPIC_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "ANTHROPIC_API_KEY no está configurada en el entorno (.env)."
                )
            return AnthropicClient(self.config, api_key=api_key)

        raise ValueError(f"Proveedor no soportado: {self.config.provider}")

    async def generate(self, messages: list[ChatMessage]) -> ModelResponse:
        """Devuelve la respuesta completa del modelo (modo no streaming)."""
        return await self._client.generate(messages)

    async def stream(self, messages: list[ChatMessage]) -> AsyncGenerator[str, None]:
        """Devuelve la respuesta del modelo como stream de fragmentos de texto."""
        async for chunk in self._client.stream(messages):
            yield chunk
```

### clients/retry.py

```python
"""Utilidad de reintento con backoff exponencial para llamadas async."""

import asyncio
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")


async def with_retry(
    func: Callable[[], Awaitable[T]],
    retryable_exceptions: tuple[type[Exception], ...],
    max_retries: int = 2,
    base_delay: float = 1.0,
) -> T:
    """Ejecuta `func` reintentando ante excepciones transitorias (rate limit, red)."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            return await func()
        except retryable_exceptions as exc:
            last_exc = exc
            if attempt == max_retries:
                break
            delay = base_delay * (2**attempt) + random.uniform(0, 0.5)
            await asyncio.sleep(delay)
    assert last_exc is not None
    raise last_exc
```

### clients/__init__.py

```python

```

## Dependencias

### requirements.txt

```text
openai>=1.50.0
anthropic>=0.40.0
pydantic>=2.7.0
python-dotenv>=1.0.1
```

## Documentacion

### README.md

```markdown
# Pre-entrega 1 — Cliente de LLM robusto y asíncrono

Implementación de un **Unified Async LLM Client**: una interfaz común en Python 3.12 para instanciar clientes de OpenAI o Anthropic de forma intercambiable, con soporte async/await, streaming y validación de datos con Pydantic.

## Estructura del proyecto

```
Entrega_1/
├── schemas.py              # ChatMessage, ModelConfig, ModelResponse (Pydantic)
├── config.py                # Carga de .env y modelos por defecto
├── main.py                  # Script de validación (modo normal + streaming)
├── clients/
│   ├── base.py               # BaseLLMClient (clase abstracta)
│   ├── openai_client.py      # Implementación con AsyncOpenAI
│   ├── anthropic_client.py   # Implementación con AsyncAnthropic
│   ├── manager.py            # AsyncLLMManager (selector de proveedor)
│   └── retry.py              # Reintento con backoff exponencial
├── requirements.txt
├── .env.example
└── README.md
```

## Requisitos

- Python 3.12
- Una clave de API de OpenAI y/o de Anthropic (no hace falta tener ambas)

## Instalación

```bash
py -3.12 -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux

pip install -r requirements.txt
```

## Configuración

1. Copia `.env.example` a `.env`.
2. Completa al menos una de las dos claves:

```
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
```

Variables opcionales (si no se definen, se usan estos valores por defecto):

| Variable          | Por defecto      | Descripción                              |
|-------------------|------------------|-------------------------------------------|
| `OPENAI_API_KEY`    | —                | Clave de API de OpenAI                    |
| `ANTHROPIC_API_KEY` | —                | Clave de API de Anthropic                 |
| `OPENAI_MODEL`      | `gpt-4o-mini`    | Modelo de OpenAI a usar                   |
| `ANTHROPIC_MODEL`   | `claude-opus-5`  | Modelo de Anthropic a usar                |

## Ejecutar el script de prueba

```bash
python main.py
```

El script hace la pregunta *"¿Qué es la entropía?"* a cada proveedor cuya clave esté configurada, primero en **modo normal** (respuesta completa) y luego en **modo streaming** (fragmentos de texto a medida que llegan).

## Uso programático

```python
import asyncio
from clients.manager import AsyncLLMManager
from schemas import ChatMessage, ModelConfig

async def main():
    config = ModelConfig(provider="anthropic", model="claude-opus-5", temperature=0.7)
    manager = AsyncLLMManager(config)
    messages = [ChatMessage(role="user", content="Hola, ¿cómo estás?")]

    # Modo normal
    response = await manager.generate(messages)
    print(response.content)

    # Modo streaming
    async for chunk in manager.stream(messages):
        print(chunk, end="", flush=True)

asyncio.run(main())
```

Cambiar de proveedor es tan simple como cambiar `provider="anthropic"` por `provider="openai"` (y el `model` correspondiente) en `ModelConfig` — el resto del código no cambia.

## Diseño

- **`schemas.py`**: `ChatMessage` (role/content), `ModelConfig` (proveedor, modelo, `temperature` 0–2, `max_tokens`, `top_p` opcional) y `ModelResponse` (respuesta uniforme, incluyendo un campo `error` opcional para fallos controlados).
- **`clients/base.py`**: `BaseLLMClient`, clase abstracta con `generate()` (respuesta completa) y `stream()` (generador asíncrono de fragmentos).
- **`clients/openai_client.py`** y **`clients/anthropic_client.py`**: implementaciones concretas sobre `AsyncOpenAI` y `AsyncAnthropic`. Todas las llamadas usan `await` — nunca se bloquea el event loop con las variantes síncronas de los SDKs.
- **`clients/manager.py`**: `AsyncLLMManager` instancia el cliente adecuado según `ModelConfig.provider` y expone una única interfaz (`generate`/`stream`) independiente del proveedor.
- **`clients/retry.py`**: reintenta automáticamente ante errores de *rate limit* o de red (backoff exponencial, 2 reintentos por defecto).

### Manejo de errores

Ningún error de la API (API key inválida, límite de cuota, error de red, error del servidor) rompe el loop principal:

- En `generate()`, las excepciones se capturan y se devuelven como un `ModelResponse` con el campo `error` completado (`content` queda vacío).
- En `stream()`, el error se entrega como un último fragmento de texto (`[error: ...]`) en lugar de propagar la excepción.
- Los errores transitorios (límite de tasa, conexión) se reintentan automáticamente antes de reportarse como fallo definitivo.

### Nota sobre `temperature` en Anthropic

Los modelos Claude más recientes (familia 4.6 en adelante, incluido `claude-opus-5`) rechazan con un error 400 los parámetros de muestreo (`temperature`, `top_p`, `top_k`). Por eso `AnthropicClient` no reenvía `temperature` a la API, aunque `ModelConfig` sigue validando su rango (0–2) para mantener una interfaz uniforme entre proveedores.
```

