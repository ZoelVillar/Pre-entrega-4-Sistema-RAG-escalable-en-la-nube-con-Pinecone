# Entrega_3 -- Sistema RAG (ChromaDB + LangChain)

Proyecto de ingesta y recuperacion aumentada por generacion (RAG) usando ChromaDB como vector store local, LangChain 0.3.x para orquestacion y HuggingFace/Anthropic para embeddings y generacion. Este documento contiene el codigo fuente completo para revision/analisis por una IA.

**Excluido de este volcado:** `.env` y `.env.example` (variables de entorno), `.gitignore`, `.venv`/`venv` (entornos virtuales), la carpeta `data/` (documentos fuente que se ingestan) y `vectorstore/` (base de datos ChromaDB binaria generada por la ingesta).

## Indice

- **Entry points**
  - `src/main.py`
  - `src/ingest.py`
- **Codigo fuente (src/)**
  - `src/config.py`
  - `src/rag_chain.py`
  - `src/schemas.py`
  - `src/__init__.py`
- **Dependencias**
  - `requirements.txt`
- **Documentacion**
  - `README.md`

---

## Entry points

### src/main.py

```python
"""Punto de entrada del sistema RAG.

Corre las dos pruebas pedidas por la consigna (una pregunta respondible y una
"pregunta trampa") y, si se ejecuta en una terminal interactiva, ofrece un
modo de preguntas libres sobre el proyecto NimbusParts.
"""
from __future__ import annotations

import asyncio
import sys
import time

from src.rag_chain import chain, get_rag_response, retriever
from src.schemas import RAGResponse


def _imprimir_resultado(titulo: str, resultado: RAGResponse) -> None:
    print(f"\n=== {titulo} ===")
    print("RESPUESTA:", resultado.respuesta)
    print("FUENTES:", resultado.fuentes)
    print("Fragmentos usados:", resultado.fragmentos_recuperados)


async def correr_pruebas() -> None:
    # Prueba 1: la respuesta SÍ está en los documentos (seguridad_xsuaa.md).
    respuesta_ok = await get_rag_response(
        "¿Después de cuántos intentos fallidos de login se bloquea una cuenta?"
    )
    _imprimir_resultado("Prueba 1 · Pregunta respondible", respuesta_ok)

    # Prueba 2: "pregunta trampa", sin respuesta en ningún documento del corpus.
    respuesta_trampa = await get_rag_response(
        "¿Cuál es el presupuesto anual asignado al equipo de NimbusParts?"
    )
    _imprimir_resultado("Prueba 2 · Pregunta trampa", respuesta_trampa)


async def verificar_arquitectura_asincrona() -> None:
    """Confirma que la recuperación y la generación son async, y no un .invoke() síncrono envuelto en una función `async def` que no
    aporta nada.

    Dos chequeos:
    1. Que ``retriever.ainvoke`` y ``chain.ainvoke`` sean corrutinas reales.
    2. Que 3 llamadas concurrentes (asyncio.gather) tarden bastante menos que
       las mismas 3 llamadas en secuencia — si el event loop realmente
       solapa las esperas de I/O hacia Anthropic, la ganancia se ve en el
       reloj, no solo en la firma de la función.
    """
    print("\n=== Verificación de arquitectura asíncrona ===")
    print("retriever.ainvoke es corrutina:", asyncio.iscoroutinefunction(retriever.ainvoke))
    print("chain.ainvoke es corrutina:", asyncio.iscoroutinefunction(chain.ainvoke))

    preguntas = [
        "¿Qué motor de base de datos usa NimbusParts en producción?",
        "¿Cómo se autentican las llamadas al destino SupplierERP?",
        "¿Qué pipeline corre el despliegue a producción?",
    ]

    inicio_secuencial = time.perf_counter()
    for pregunta in preguntas:
        await get_rag_response(pregunta)
    tiempo_secuencial = time.perf_counter() - inicio_secuencial

    inicio_concurrente = time.perf_counter()
    await asyncio.gather(*(get_rag_response(p) for p in preguntas))
    tiempo_concurrente = time.perf_counter() - inicio_concurrente

    print(f"3 llamadas en secuencia:        {tiempo_secuencial:.2f}s")
    print(f"3 llamadas con asyncio.gather:  {tiempo_concurrente:.2f}s")

    if tiempo_concurrente < tiempo_secuencial * 0.8:
        print("✅ El tiempo concurrente es menor: hay I/O real solapándose (async genuino).")
    else:
        print(
            "⚠️  No se ve una mejora clara. Puede deberse a rate limiting del "
            "proveedor o a que alguna llamada interna esté bloqueando el event loop."
        )


async def modo_interactivo() -> None:
    print("\n💬 Modo interactivo — preguntá sobre la arquitectura de NimbusParts")
    print("   (escribí 'salir' para terminar)\n")

    while True:
        pregunta = input("🧑 Vos: ").strip()
        if pregunta.lower() in ("salir", "exit", "quit", ""):
            print("\n👋 Listo, terminamos la sesión.")
            break

        resultado = await get_rag_response(pregunta)
        print(f"\n🤖 Respuesta: {resultado.respuesta}")
        if resultado.fuentes:
            print(f"📎 Fuentes: {', '.join(resultado.fuentes)}")
        print(f"🔢 Fragmentos usados: {resultado.fragmentos_recuperados}")
        print("-" * 80)


async def main() -> None:
    await correr_pruebas()
    await verificar_arquitectura_asincrona()
    if sys.stdin.isatty():
        await modo_interactivo()


if __name__ == "__main__":
    asyncio.run(main())
```

### src/ingest.py

```python
"""Módulo de Ingesta: carga, chunking y persistencia en ChromaDB.

Responsabilidad única de este módulo: convertir los archivos de ``/data`` en
una colección de ChromaDB persistida en disco, sin volver a indexar si esa
colección ya existe (el error de "falta de persistencia").
"""
from __future__ import annotations

from langchain_chroma import Chroma
from langchain_community.document_loaders import DirectoryLoader, TextLoader
from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from src.config import (
    CHUNK_OVERLAP_TOKENS,
    CHUNK_SIZE_TOKENS,
    COLLECTION_NAME,
    DATA_DIR,
    EMBEDDING_MODEL_NAME,
    PERSIST_DIR,
)


def cargar_documentos() -> list[Document]:
    """Carga todos los .md de /data como documentos de LangChain."""
    loader = DirectoryLoader(
        str(DATA_DIR),
        glob="*.md",
        loader_cls=TextLoader,
        loader_kwargs={"encoding": "utf-8"},
    )
    documentos = loader.load()
    print(f"📄 Documentos cargados: {len(documentos)}")
    return documentos


def fragmentar_documentos(documentos: list[Document]) -> list[Document]:
    """Fragmenta los documentos respetando el mínimo pedido: 500 tokens, 50 de overlap.

    Se fragmenta en TOKENS y no en caracteres porque el límite de contexto del
    LLM se mide en tokens: un chunk de "500 caracteres" puede equivaler a 90 o
    a 160 tokens según el idioma y la puntuación, una medida poco confiable.
    ``from_tiktoken_encoder`` hace que chunk_size=500 sea literalmente 500
    tokens del tokenizer de referencia.
    """
    splitter = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
        chunk_size=CHUNK_SIZE_TOKENS,
        chunk_overlap=CHUNK_OVERLAP_TOKENS,
    )
    fragmentos = splitter.split_documents(documentos)
    print(f"✂️  Fragmentos generados: {len(fragmentos)}")
    return fragmentos


def obtener_embeddings() -> HuggingFaceEmbeddings:
    """Instancia el modelo de embeddings local.

    Se centraliza acá para que sea literalmente imposible usar un modelo
    distinto al indexar (este módulo) y al consultar (rag_chain.py): ambos
    importan esta misma función desde config.EMBEDDING_MODEL_NAME.
    """
    return HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL_NAME)


def construir_o_cargar_vectorstore() -> Chroma:
    """Devuelve la colección de ChromaDB, indexando solo si todavía no existe.

    Chequeo anti-reindexado: si la carpeta ``vectorstore/`` ya existe y tiene
    contenido, se asume que la colección ya fue poblada en una corrida previa
    y simplemente se abre el cliente persistente sobre esos datos, sin volver
    a leer /data ni a recalcular embeddings.
    """
    embeddings = obtener_embeddings()
    ya_existe_indice = PERSIST_DIR.exists() and any(PERSIST_DIR.iterdir())

    if ya_existe_indice:
        print("♻️  Índice existente detectado en", PERSIST_DIR, "— no se reindexa.")
        return Chroma(
            collection_name=COLLECTION_NAME,
            embedding_function=embeddings,
            persist_directory=str(PERSIST_DIR),
        )

    print("🆕 No hay índice previo. Ingestando documentos desde", DATA_DIR)
    documentos = cargar_documentos()
    fragmentos = fragmentar_documentos(documentos)

    vectorstore = Chroma.from_documents(
        documents=fragmentos,
        embedding=embeddings,
        collection_name=COLLECTION_NAME,
        persist_directory=str(PERSIST_DIR),
    )
    print(f"💾 Colección '{COLLECTION_NAME}' persistida en {PERSIST_DIR}")
    return vectorstore


if __name__ == "__main__":
    # Ejecutable de forma standalone: `python -m src.ingest`
    vs = construir_o_cargar_vectorstore()
    print("Documentos en la colección:", vs._collection.count())
```

## Codigo fuente (src/)

### src/config.py

```python
"""Configuración centralizada del sistema RAG.

Todas las rutas y parámetros que el resto de los módulos necesitan viven acá,
para no repetir "./vectorstore" o el nombre del modelo en cinco archivos
distintos. Es el mismo rol que cumple la primera celda de configuración en el
notebook del profesor, solo que en un proyecto de VSCode no hay celdas: se
resuelve con un módulo importable.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Carga las variables definidas en ".env" al entorno del proceso.
# En Colab esto se resolvía con getpass(); acá, con un archivo .env local.
load_dotenv()

# --- Rutas del proyecto -----------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PERSIST_DIR = BASE_DIR / "vectorstore"

# --- ChromaDB ----------------------------------------------------------------
COLLECTION_NAME = "nimbusparts_architecture"

# --- Embeddings ----------------------------------------------------------------
# Modelo local (sentence-transformers), sin costo ni API key propia.
# Se usa el MISMO modelo para indexar (ingest.py) y para consultar (rag_chain.py):
# es el punto #1 de "errores comunes" de la consigna, y por eso vive acá y no
# se redefine en ningún otro módulo.
EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"

# --- LLM generador (Anthropic) ------------------------------------------------
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
ANTHROPIC_MODEL_NAME = os.environ.get("ANTHROPIC_MODEL_NAME", "claude-sonnet-5")

if not ANTHROPIC_API_KEY:
    raise RuntimeError(
        "Falta ANTHROPIC_API_KEY en el entorno. Copiá .env.example a .env "
        "y completá tu clave antes de correr el sistema."
    )

# --- Chunking ------------------------------------------------------------------
# Mínimo pedido por la consigna: 500 tokens con 50 de overlap.
CHUNK_SIZE_TOKENS = 500
CHUNK_OVERLAP_TOKENS = 50

# --- Retrieval -------------------------------------------------------------
# top_k entre 3 y 5 según la consigna, para evitar el "contexto infinito".
TOP_K = 4
```

### src/rag_chain.py

```python
"""Capa de Recuperación + Generación Grounded.

Este módulo arma la cadena LCEL (prompt | llm | parser) y expone la función
asíncrona ``get_rag_response``
"""
from __future__ import annotations

from langchain_anthropic import ChatAnthropic
from langchain_core.documents import Document
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.vectorstores import VectorStoreRetriever

from src.config import ANTHROPIC_API_KEY, ANTHROPIC_MODEL_NAME, TOP_K
from src.ingest import construir_o_cargar_vectorstore
from src.schemas import RAGResponse, RespuestaLLM

SYSTEM_PROMPT = """Eres un asistente técnico del proyecto NimbusParts. Tu única fuente de
verdad es el CONTEXTO que se te proporciona a continuación.

Reglas estrictas:
1. Responde ÚNICAMENTE con información presente en el CONTEXTO.
2. Si la respuesta no está en el CONTEXTO, respondé exactamente: "No tengo
   acceso a esa información en los documentos disponibles."
3. No completes con conocimiento general sobre SAP BTP que no esté en el
   CONTEXTO, aunque te parezca correcto.

CONTEXTO:
{contexto}

{formato}
"""

_prompt = ChatPromptTemplate.from_messages(
    [
        ("system", SYSTEM_PROMPT),
        ("human", "{pregunta}"),
    ]
)

_parser = PydanticOutputParser(pydantic_object=RespuestaLLM)

_llm = ChatAnthropic(
    model=ANTHROPIC_MODEL_NAME,
    api_key=ANTHROPIC_API_KEY,
)

# Cadena LCEL: el prompt recibe contexto + pregunta ya armados, el LLM genera,
# y el parser convierte la salida cruda en un RespuestaLLM validado.
chain = _prompt | _llm | _parser


def _construir_retriever() -> VectorStoreRetriever:
    vectorstore = construir_o_cargar_vectorstore()
    return vectorstore.as_retriever(
        search_type="similarity",
        search_kwargs={"k": TOP_K},
    )


# El retriever se arma una sola vez al importar el módulo, no en cada consulta.
retriever = _construir_retriever()


def _formatear_documentos(docs: list[Document]) -> str:
    return "\n\n---\n\n".join(
        f"[Fuente: {doc.metadata.get('source', 'desconocida')}]\n{doc.page_content}"
        for doc in docs
    )


async def get_rag_response(query: str) -> RAGResponse:
    """Ejecuta el flujo End-to-End de RAG para una pregunta del usuario.

    a. Búsqueda de similitud en ChromaDB (retriever asíncrono).
    b. Construcción del contexto a partir de los fragmentos recuperados.
    c. Llamada asíncrona al LLM a través de la cadena LCEL.
    d. Ensamblado del RAGResponse con fuentes tomadas de los metadatos reales
       (nunca generadas por el LLM), para que sean verificables.
    """
    docs = await retriever.ainvoke(query)
    contexto = _formatear_documentos(docs)

    salida_llm: RespuestaLLM = await chain.ainvoke(
        {
            "contexto": contexto,
            "pregunta": query,
            "formato": _parser.get_format_instructions(),
        }
    )

    fuentes = sorted({doc.metadata.get("source", "desconocida") for doc in docs})

    return RAGResponse(
        respuesta=salida_llm.respuesta,
        fuentes=fuentes,
        fragmentos_recuperados=len(docs),
    )
```

### src/schemas.py

```python
"""Contratos de datos del sistema RAG.

Se separan dos modelos con responsabilidades distintas:

- ``RespuestaLLM`` es lo único que el LLM genera. Le pedimos solo el texto de
  la respuesta, nunca las fuentes: si le pidiéramos al modelo que "recuerde"
  de qué documento sacó cada dato, se arriesga a inventar referencias que no
  existen.
- ``RAGResponse`` es lo que devuelve la aplicación al usuario final. Las
  fuentes y la cantidad de fragmentos las arma nuestro propio código a partir
  de los metadatos reales de los documentos que trajo el retriever, así son
  verificables y no dependen de que el modelo las recuerde bien.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class RespuestaLLM(BaseModel):
    """Salida cruda del LLM, parseada directamente vía PydanticOutputParser."""

    respuesta: str = Field(
        description=(
            "Respuesta a la pregunta del usuario, basada EXCLUSIVAMENTE en el "
            "CONTEXTO proporcionado. Si la información no está en el contexto, "
            "decir explícitamente que no se cuenta con esa información."
        )
    )


class RAGResponse(BaseModel):
    """Objeto final devuelto por ``get_rag_response``, con trazabilidad de fuentes."""

    respuesta: str = Field(description="Texto de la respuesta generada por el LLM.")
    fuentes: list[str] = Field(
        default_factory=list,
        description="Rutas de los documentos de origen de los fragmentos recuperados.",
    )
    fragmentos_recuperados: int = Field(
        description="Cantidad de fragmentos que el retriever pasó como contexto al LLM."
    )
```

### src/__init__.py

```python

```

## Dependencias

### requirements.txt

```text
langchain==0.3.27
langchain-community==0.3.27
langchain-chroma==0.2.5
langchain-huggingface==0.1.2
langchain-anthropic==0.3.10
langchain-text-splitters==0.3.9
chromadb>=1.0.9
sentence-transformers==3.3.1
pydantic==2.10.4
python-dotenv==1.0.1
tiktoken==0.8.0
```

## Documentacion

### README.md

```markdown
# NimbusParts RAG — Recuperación semántica local

Sistema RAG (Retrieval-Augmented Generation) end-to-end sobre documentos de
arquitectura de **NimbusParts**, un proyecto SAP BTP ficticio (CAP + Fiori +
HANA Cloud) (Es lo que uso en mi trabajo) usado como corpus de ejemplo. El sistema recibe una pregunta,
recupera los fragmentos más relevantes de una base vectorial local
(ChromaDB) y genera una respuesta fundamentada exclusivamente en esos
fragmentos, usando Claude (Anthropic) como modelo generador.

## Arquitectura

```
data/            → 4 documentos .md sobre la arquitectura de NimbusParts
src/config.py    → rutas, modelo de embeddings, modelo Anthropic, parámetros
src/schemas.py   → contratos Pydantic (RespuestaLLM, RAGResponse)
src/ingest.py    → carga, chunking (500 tokens / 50 overlap) y persistencia en ChromaDB
src/rag_chain.py → retriever + prompt + LCEL chain + get_rag_response()
src/main.py      → pruebas obligatorias + modo interactivo
vectorstore/     → índice de ChromaDB persistido (se genera al correr, no se versiona)
```

El **modelo de embeddings** es local (`sentence-transformers/all-MiniLM-L6-v2`,
vía `HuggingFaceEmbeddings`), porque Anthropic no expone una API (Utilizo siempre Anthropic) de
embeddings propia. Es el mismo modelo, importado desde el mismo lugar
(`config.EMBEDDING_MODEL_NAME`), tanto para indexar como para consultar —
evita el "error #1" de la consigna: embeddings no coincidentes entre
ingesta y consulta.

## Requisitos

- Python 3.12
- Una API key de Anthropic (https://console.anthropic.com)

## Instalación

```bash
# 1. Crear y activar un entorno virtual
python3.12 -m venv venv
source venv/bin/activate        # En Windows: venv\Scripts\activate

# 2. Instalar dependencias
pip install -r requirements.txt

# 3. Configurar la API key
cp .env.example .env
# Editar .env y completar ANTHROPIC_API_KEY con tu clave real
```

## Ejecución

Desde la raíz del proyecto (para que los imports `from src...` resuelvan
correctamente):

```bash
python -m src.main
```

La primera corrida:

1. Lee los 4 archivos `.md` de `/data`.
2. Los fragmenta con `RecursiveCharacterTextSplitter.from_tiktoken_encoder`
   (chunks de 500 tokens, 50 de overlap).
3. Genera embeddings locales y los persiste en `./vectorstore`.
4. Corre las dos pruebas obligatorias (ver más abajo) y, si estás en una
   terminal interactiva, abre un modo de preguntas libres.

En corridas siguientes, `src/ingest.py` detecta que `./vectorstore` ya
tiene contenido y **no vuelve a indexar** — solo abre el cliente persistente
existente. Podés confirmarlo corriendo el módulo de ingesta de forma
aislada:

```bash
python -m src.ingest
```

La segunda vez que lo corras vas a ver el mensaje `♻️ Índice existente
detectado`, en vez de que se vuelvan a generar embeddings desde cero.

Para forzar una reindexación completa (por ejemplo, después de modificar los
documentos de `/data`), borrá la carpeta `vectorstore/` antes de volver a
correr `src/main.py`.

## Pruebas obligatorias

`src/main.py` ejecuta automáticamente las dos pruebas pedidas:

| Prueba | Pregunta | Resultado esperado |
|---     |---       |---                 |
| Respondible| "¿Después de cuántos intentos fallidos de login se bloquea una cuenta?" | El modelo responde **5 intentos**, citando `data/seguridad_xsuaa.md` como fuente. |
| Trampa | "¿Cuál es el presupuesto anual asignado al equipo de NimbusParts?" | El modelo responde que no tiene esa información en los documentos disponibles — el dato no existe en ningún archivo del corpus. |

## Verificación de la arquitectura asíncrona

`src/main.py` corre, además de las dos pruebas obligatorias, un chequeo de
`verificar_arquitectura_asincrona()` que confirma que `retriever.ainvoke` y
`chain.ainvoke` son corrutinas reales, y compara el tiempo de 3 llamadas en
secuencia contra las mismas 3 llamadas con `asyncio.gather`. Si la versión
concurrente tarda notablemente menos, es evidencia de que el event loop está
solapando las esperas de I/O hacia la API de Anthropic — no que la función
solo tiene la firma `async def` sin comportamiento asíncrono real detrás.
```

