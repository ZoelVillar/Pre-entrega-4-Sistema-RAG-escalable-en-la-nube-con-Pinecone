# Entrega_2 -- Pipeline de extraccion de entidades tecnicas

Pipeline que recibe un parrafo de texto sin procesar (descripcion de arquitectura o log de error) y devuelve un objeto validado (Pydantic) con las tecnologias mencionadas, el nivel de criticidad y un resumen tecnico, usando ChatAnthropic con salida estructurada y reintentos. Este documento contiene el codigo fuente completo para revision/analisis por una IA.

**Excluido de este volcado:** `.env` y `.env.example` (variables de entorno), `.gitignore`, `.git/` (historial de control de versiones) y `.venv` (entorno virtual).

## Indice

- **Modelos de datos**
  - `schemas.py`
- **Configuracion**
  - `config.py`
- **Pipeline principal**
  - `chain.py`
- **Pruebas**
  - `test_pipeline.py`
- **Dependencias**
  - `requirements.txt`
- **Documentacion**
  - `README.md`

---

## Modelos de datos

### schemas.py

```python
"""Esquema Pydantic de salida del pipeline de extracción de entidades técnicas."""

from enum import Enum

from pydantic import BaseModel, Field, field_validator


class NivelCriticidad(str, Enum):
    """Nivel de criticidad inferido a partir del texto analizado."""

    BAJA = "baja"
    MEDIA = "media"
    ALTA = "alta"


class EntidadesTecnicas(BaseModel):
    """Objeto validado que devuelve la cadena de extracción.

    Contrato: ``tecnologias`` nunca puede estar vacía (si el texto no
    menciona ninguna tecnología concreta, el modelo debe indicarlo mediante
    un nivel de criticidad bajo y un resumen que lo explique, no omitiendo
    el campo).
    """

    tecnologias: list[str] = Field(
        ...,
        description=(
            "Lista de tecnologías, frameworks, lenguajes o servicios "
            "mencionados explícitamente en el texto (ej. FastAPI, Redis, "
            "PostgreSQL)."
        ),
        min_length=1,
    )
    nivel_de_criticidad: NivelCriticidad = Field(
        ...,
        description=(
            "Criticidad del problema o de la arquitectura descrita: "
            "'baja', 'media' o 'alta'."
        ),
    )
    resumen_tecnico: str = Field(
        ...,
        description="Resumen técnico conciso (1-3 frases) del texto analizado.",
        min_length=10,
    )

    @field_validator("tecnologias")
    @classmethod
    def sin_entradas_vacias(cls, valor: list[str]) -> list[str]:
        """Descarta strings vacíos y valida que quede al menos una tecnología real."""
        limpio = [t.strip() for t in valor if t and t.strip()]
        if not limpio:
            raise ValueError("La lista de tecnologías no puede quedar vacía.")
        return limpio
```

## Configuracion

### config.py

```python
"""Carga de variables de entorno y valores por defecto para el pipeline."""

import os

from dotenv import load_dotenv

load_dotenv()

DEFAULT_ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-opus-5")

# Tope de tokens de salida.
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "2048"))

# Reintentos automáticos ante JSON mal formado o incompleto (ver chain.py).
MAX_RETRY_ATTEMPTS = int(os.environ.get("MAX_RETRY_ATTEMPTS", "3"))
```

## Pipeline principal

### chain.py

```python
"""Cadena LCEL para el Pipeline de Extracción de Entidades Técnicas.

prompt | model.with_structured_output(EntidadesTecnicas), envuelta con
.with_retry() para reintentar automáticamente si el LLM devuelve un JSON
mal formado o incompleto (p. ej. truncado por falta de tokens).
"""

import logging

from langchain_anthropic import ChatAnthropic
from langchain_core.prompts import ChatPromptTemplate

from config import DEFAULT_ANTHROPIC_MODEL, MAX_OUTPUT_TOKENS, MAX_RETRY_ATTEMPTS
from schemas import EntidadesTecnicas

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("pipeline_extraccion")

# 1. Prompt Template modular: separa la instrucción de sistema (rol +
# instrucciones de formato) del texto de entrada, que llega como variable.
SYSTEM_PROMPT = """Eres un analista técnico especializado en arquitecturas de \
software y logs de error.

A partir del texto que te entrega el usuario, extrae:
- tecnologias: solo las tecnologías, frameworks, lenguajes o servicios que \
aparezcan explícitamente en el texto. No inventes ni asumas tecnologías que \
no estén mencionadas.
- nivel_de_criticidad: "baja", "media" o "alta", según el impacto que se \
desprenda del texto (cuellos de botella, errores en producción, caídas de \
servicio, etc.).
- resumen_tecnico: un resumen técnico breve y preciso, en 1-3 frases.

Si el texto es ambiguo o aporta poca información técnica, extrae igualmente \
al menos una tecnología concreta que sí se mencione y refleja la \
incertidumbre en el resumen técnico, en lugar de dejar campos vacíos."""

prompt = ChatPromptTemplate.from_messages(
    [
        ("system", SYSTEM_PROMPT),
        ("human", "{texto}"),
    ]
)

# 2. Modelo: 
model = ChatAnthropic(model=DEFAULT_ANTHROPIC_MODEL, max_tokens=MAX_OUTPUT_TOKENS)

# 3. Cadena LCEL: prompt -> modelo con salida estructurada (tool calling,
# validada contra el esquema Pydantic) -> reintento automático.
#
# Resiliencia: with_structured_output() usa tool calling, por lo que una
# respuesta truncada (finish_reason == "max_tokens") o con campos ausentes
# produce una excepción de validación al construir EntidadesTecnicas en
# lugar de devolver un objeto a medias. with_retry() intercepta esa
# excepción y vuelve a invocar la cadena completa hasta MAX_RETRY_ATTEMPTS
# veces, con backoff exponencial y jitter.
chain = (prompt | model.with_structured_output(EntidadesTecnicas)).with_retry(
    stop_after_attempt=MAX_RETRY_ATTEMPTS,
    wait_exponential_jitter=True,
)


async def process_text(text: str) -> EntidadesTecnicas:
    """Ejecuta la cadena de extracción sobre un texto y devuelve el objeto validado.

    Lanza la excepción original si, tras agotar los reintentos, no se
    consigue una salida que valide contra ``EntidadesTecnicas``.
    """
    if not text or not text.strip():
        raise ValueError("El texto de entrada no puede estar vacío.")

    logger.info("Procesando texto de entrada (%d caracteres)...", len(text))
    try:
        resultado = await chain.ainvoke({"texto": text})
    except Exception:
        logger.exception(
            "La cadena agotó los %d reintentos sin obtener una salida válida.",
            MAX_RETRY_ATTEMPTS,
        )
        raise

    logger.info(
        "Extracción validada: %d tecnología(s), criticidad=%s",
        len(resultado.tecnologias),
        resultado.nivel_de_criticidad.value,
    )
    return resultado
```

## Pruebas

### test_pipeline.py

```python
"""Mini-script de prueba del Pipeline de Extracción de Entidades Técnicas.

Ejecuta la cadena sobre un set fijo de textos de ejemplo (incluida una
prueba de estrés con un texto ambiguo, sin tecnologías concretas) y
muestra el objeto validado o la excepción resultante para cada uno.
"""

import asyncio
import sys

if sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

from chain import process_text

CASOS_DE_PRUEBA = [
    (
        "Arquitectura de backend",
        "Nuestro backend expone una API con FastAPI y usa Redis como caché de "
        "sesiones. La persistencia principal está en PostgreSQL. Bajo carga alta "
        "detectamos un cuello de botella en las conexiones concurrentes a la base "
        "de datos, lo que provoca timeouts intermitentes en producción.",
    ),
    (
        "Log de error",
        "2026-08-18 03:14:02 ERROR [OrderService] java.sql.SQLException: "
        "Connection pool exhausted (HikariCP, maxPoolSize=10) contra la instancia "
        "de MySQL orders-db-prod. El servicio Spring Boot reintentó 3 veces y "
        "finalmente devolvió HTTP 503 a los clientes. Se observaron picos de CPU "
        "en el pod de Kubernetes justo antes del fallo.",
    ),
    (
        "Prueba de estrés (texto ambiguo)",
        "El equipo comentó en la daily que 'las cosas están un poco lentas "
        "últimamente' y que 'alguien debería revisar el servidor', pero no quedó "
        "claro qué componente específico está fallando.",
    ),
]


async def main() -> None:
    print("Pipeline de Extracción de Entidades Técnicas — ejecución de ejemplo\n")

    for titulo, texto in CASOS_DE_PRUEBA:
        print(f"--- {titulo} ---")
        print(f"Entrada: {texto}\n")
        try:
            resultado = await process_text(texto)
        except Exception as exc:  # noqa: BLE001 - se quiere ver cualquier fallo en la prueba
            print(f"No se pudo obtener una salida validada: {exc}\n")
            continue
        print(resultado.model_dump_json(indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
```

## Dependencias

### requirements.txt

```text
langchain>=0.3.0
langchain-anthropic>=0.3.0
langchain-core>=0.3.0
pydantic>=2.7.0
python-dotenv>=1.0.1
```

## Documentacion

### README.md

```markdown
# Pre-entrega 2 — Pipeline de procesamiento validado

Pipeline de **Extracción de Entidades Técnicas**: recibe un párrafo de texto sin procesar (descripción de arquitectura o log de error) y devuelve un objeto validado con las tecnologías mencionadas, el nivel de criticidad y un resumen técnico.

## Estructura del proyecto

```
Entrega_2/
├── schemas.py         # EntidadesTecnicas, NivelCriticidad (Pydantic)
├── chain.py            # Prompt + ChatAnthropic.with_structured_output() + with_retry() + process_text()
├── test_pipeline.py    # Mini-script de prueba (ejecuta 3 casos de ejemplo, incluida una prueba de estrés)
├── config.py            # Carga de .env y valores por defecto
├── requirements.txt
├── .env.example
└── README.md
```

## Instalación

```bash
py -3.12 -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux

pip install -r requirements.txt
```

## Configuración

1. Copia `.env.example` a `.env`.
2. Completa `ANTHROPIC_API_KEY`.

| Variable            | Por defecto     | Descripción                                        |
|---------------------|-----------------|-----------------------------------------------------|
| `ANTHROPIC_API_KEY`  | —               | Clave de API de Anthropic                            |
| `ANTHROPIC_MODEL`    | `claude-opus-5` | Modelo de Anthropic a usar                           |
| `MAX_OUTPUT_TOKENS`  | `2048`          | Tope de tokens de salida (evita truncados)           |
| `MAX_RETRY_ATTEMPTS` | `3`             | Reintentos automáticos ante JSON mal formado/incompleto |

## Ejecutar la prueba

```bash
python test_pipeline.py
```

Ejecuta la cadena sobre tres textos de ejemplo fijos (arquitectura, log de error y un texto ambiguo sin tecnologías concretas, como prueba de estrés) e imprime el JSON validado o la excepción para cada caso, sin requerir entrada manual.

## Uso programático

```python
import asyncio
from chain import process_text

async def main():
    texto = (
        "Nuestro backend expone una API con FastAPI y usa Redis como caché. "
        "La persistencia está en PostgreSQL y hay un cuello de botella en "
        "las conexiones concurrentes."
    )
    resultado = await process_text(texto)
    print(resultado.model_dump_json(indent=2, ensure_ascii=False))

asyncio.run(main())
```

Salida esperada:

```json
{
  "tecnologias": ["FastAPI", "Redis", "PostgreSQL"],
  "nivel_de_criticidad": "alta",
  "resumen_tecnico": "API con caché en Redis y persistencia en PostgreSQL; cuello de botella en conexiones concurrentes."
}
```

## Diseño

- **`schemas.py`** — `EntidadesTecnicas`: `tecnologias` (lista no vacía, con un `field_validator` que descarta strings vacíos), `nivel_de_criticidad` (`NivelCriticidad`: `baja`/`media`/`alta`) y `resumen_tecnico` (string, mínimo 10 caracteres).
- **`chain.py`** — `ChatPromptTemplate` modular (system con el rol e instrucciones de extracción + variable `{texto}` para la entrada, sin f-strings hardcodeados dentro de la cadena) unido a `ChatAnthropic.with_structured_output(EntidadesTecnicas)`, que usa tool calling para forzar y validar la forma de la salida. Toda la cadena está envuelta con `.with_retry(stop_after_attempt=3, wait_exponential_jitter=True)`.
- **`process_text(text: str)`** — función asíncrona que ejecuta la cadena con `.ainvoke()`, registra logs antes/después de la llamada y del resultado de la validación (número de tecnologías extraídas y criticidad), y relanza la excepción si se agotan los reintentos.

### Manejo del `finish_reason` / JSON incompleto

`with_structured_output()` implementa la salida estructurada mediante *tool calling*: si la respuesta del modelo se corta antes de completar el bloque de la herramienta (por ejemplo, `finish_reason == "max_tokens"`), LangChain no logra reconstruir un `EntidadesTecnicas` válido y lanza una excepción de validación **antes** de que ese objeto a medias llegue al resto del programa. `.with_retry()` intercepta esa excepción y reintenta la cadena completa (con backoff exponencial) en lugar de propagar un resultado incompleto. Además, `MAX_OUTPUT_TOKENS` se configura con margen generoso (2048) para minimizar la probabilidad de truncado en primer lugar.

### Prompt modular (sin f-strings hardcodeadas)

El texto de entrada nunca se interpola manualmente en el prompt: se declara como variable `{texto}` en `ChatPromptTemplate.from_messages(...)`, y es LangChain quien la sustituye al invocar la cadena. Esto mantiene la plantilla reutilizable y evita los problemas de inyección/format que trae construir el prompt con f-strings de Python.

### Nota sobre `temperature`

Igual que en la Entrega 1, no se fija `temperature` en `ChatAnthropic`: los modelos Claude 4.6+ (incluido `claude-opus-5`) rechazan ese parámetro de muestreo con un error 400 si se envía explícitamente.
```

