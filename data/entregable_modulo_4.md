# Entrega_4 -- Sistema RAG hibrido (Pinecone + LangChain)

Proyecto de ingesta y recuperacion aumentada por generacion (RAG) usando Pinecone Serverless como vector store, LangChain para orquestacion y embeddings de OpenAI. Este documento contiene el codigo fuente completo para revision/analisis por una IA.

**Excluido de este volcado:** `.env` y `.env.example` (variables de entorno), `.gitignore`, `.venv` (entorno virtual), y las carpetas `data/` y `oldata/` (documentos fuente que se ingestan, no son codigo).

**Variables de entorno requeridas** (definidas en `.env`, no incluido): `PINECONE_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` (opcional), `INDEX_NAME`.

## Indice

- **Entry points**
  - `ingest.py`
  - `evaluate.py`
- **Codigo fuente (src/)**
  - `src/config.py`
  - `src/pinecone_client.py`
  - `src/ingestion.py`
  - `src/retriever.py`
- **Dependencias**
  - `requirements.txt`
- **Documentacion y evaluacion**
  - `README.md`
  - `golden_set.json`

---

## Entry points

### ingest.py

```python
"""Punto de entrada de la ingesta. Ejecutar con: python ingest.py"""
from src.ingestion import run_ingestion

if __name__ == "__main__":
    run_ingestion()
```

### evaluate.py

```python
"""
Evaluación del sistema RAG híbrido mediante un Golden Set.

Ejecutar con: python evaluate.py

Requisito previo: correr `python ingest.py` al menos una vez para poblar
el índice de Pinecone. Este script no modifica el índice, solo consulta.
"""
import json
from typing import Dict, List

from src.ingestion import cargar_documentos, chunkear
from src.retriever import construir_rag_system, RAGSystem

GOLDEN_SET_PATH = "golden_set.json"


def cargar_golden_set(path: str = GOLDEN_SET_PATH) -> List[Dict]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def evaluar(rag_system: RAGSystem, golden_set: List[Dict]) -> Dict:
    resultados_por_pregunta = []

    for caso in golden_set:
        top_k = rag_system.obtener_top_k(caso["pregunta"])
        fuentes_recuperadas = [r["fuente"] for r in top_k]

        # Recall@5: ¿el documento esperado aparece entre los recuperados?
        recall = 1.0 if caso["documento_id_esperado"] in fuentes_recuperadas else 0.0

        # Precision@5: qué % de los 5 recuperados coinciden con la fuente esperada
        coincidencias = sum(1 for f in fuentes_recuperadas if f == caso["documento_id_esperado"])
        precision = coincidencias / len(top_k) if top_k else 0.0

        resultados_por_pregunta.append({
            "pregunta": caso["pregunta"],
            "esperado": caso["documento_id_esperado"],
            "recuperados": fuentes_recuperadas,
            "recall@5": recall,
            "precision@5": precision,
        })

    n = len(resultados_por_pregunta)
    return {
        "detalle": resultados_por_pregunta,
        "recall@5_promedio": sum(r["recall@5"] for r in resultados_por_pregunta) / n,
        "precision@5_promedio": sum(r["precision@5"] for r in resultados_por_pregunta) / n,
    }


def imprimir_reporte(reporte: Dict) -> None:
    print("=" * 80)
    for r in reporte["detalle"]:
        estado = "✅" if r["recall@5"] == 1.0 else "❌"
        print(f"{estado} {r['pregunta']}")
        print(f"   Esperado: {r['esperado']} | Recuperados: {r['recuperados']}")
        print(f"   Recall@5: {r['recall@5']:.0%} | Precision@5: {r['precision@5']:.0%}\n")

    print("=" * 80)
    print(f"📊 RECALL@5 PROMEDIO:    {reporte['recall@5_promedio']:.1%}")
    print(f"📊 PRECISION@5 PROMEDIO: {reporte['precision@5_promedio']:.1%}")


def main():
    print("🔧 Reconstruyendo chunks locales (BM25) y conectando a Pinecone (vectorial)...")
    documentos = cargar_documentos()
    chunks = chunkear(documentos)

    rag_system = construir_rag_system(chunks)

    golden_set = cargar_golden_set()
    print(f"🧪 Evaluando sobre {len(golden_set)} preguntas del golden set...\n")

    reporte = evaluar(rag_system, golden_set)
    imprimir_reporte(reporte)


if __name__ == "__main__":
    main()
```

## Codigo fuente (src/)

### src/config.py

```python
import os
from dotenv import load_dotenv

load_dotenv()

# --- Credenciales (nunca hardcodeadas) ---
PINECONE_API_KEY = os.getenv("PINECONE_API_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

# --- Infraestructura Pinecone ---
INDEX_NAME = os.getenv("INDEX_NAME", "harbordb-docs-hibrido")
NAMESPACE = "documentacion-tecnica"

# --- Embeddings: única fuente de verdad para la dimensión ---
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSION = 1536 

# --- Chunking (rango sugerido: 500-800 tokens) ---
CHUNK_SIZE = 700
CHUNK_OVERLAP = 100

DATA_DIR = "data"
TOP_K = 5
```

### src/pinecone_client.py

```python
from pinecone import Pinecone, ServerlessSpec

from src.config import PINECONE_API_KEY, INDEX_NAME, EMBEDDING_DIMENSION


def get_pinecone_client() -> Pinecone:
    """Inicializa el cliente de Pinecone, fallando rápido si falta la API key."""
    if not PINECONE_API_KEY:
        raise RuntimeError(
            "PINECONE_API_KEY no está definida. Revisá tu archivo .env "
            "(usá .env.example como referencia)."
        )
    return Pinecone(api_key=PINECONE_API_KEY)


def ensure_index_exists(
    pc: Pinecone,
    index_name: str = INDEX_NAME,
    dimension: int = EMBEDDING_DIMENSION,
):
    """
    Verifica si el índice existe antes de crearlo (evita recreación
    accidental, que en Pinecone Serverless también implica perder los
    vectores ya cargados si se hiciera un delete+create).
    """
    indices_existentes = [idx["name"] for idx in pc.list_indexes()]

    if index_name in indices_existentes:
        print(f"♻️  El índice '{index_name}' ya existe — no se vuelve a crear.")
        return pc.Index(index_name)

    print(f"🆕 Creando índice '{index_name}' (dimensión={dimension})...")
    pc.create_index(
        name=index_name,
        dimension=dimension,
        metric="cosine",
        spec=ServerlessSpec(cloud="aws", region="us-east-1"),
    )
    return pc.Index(index_name)
```

### src/ingestion.py

```python
import os

from langchain_community.document_loaders import DirectoryLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_openai import OpenAIEmbeddings
from langchain_pinecone import PineconeVectorStore

from src.config import (
    DATA_DIR,
    EMBEDDING_MODEL,
    EMBEDDING_DIMENSION,
    INDEX_NAME,
    NAMESPACE,
    CHUNK_SIZE,
    CHUNK_OVERLAP,
)
from src.pinecone_client import get_pinecone_client, ensure_index_exists


# Etiqueta de categoría derivada del nombre de archivo — documentación
# técnica de HarborDB.
CATEGORIA_POR_ARCHIVO = {
    "instalacion.md": "guia_instalacion",
    "configuracion.md": "guia_configuracion",
    "api_referencia.md": "referencia_api",
    "troubleshooting.md": "resolucion_problemas",
}


def cargar_documentos():
    loader = DirectoryLoader(
        DATA_DIR, glob="*.md", loader_cls=TextLoader, loader_kwargs={"encoding": "utf-8"}
    )
    return loader.load()


def enriquecer_metadata(chunks):
    """
    Agrega metadata avanzada por chunk: fuente, categoría del documento y
    una "página" lógica (posición secuencial del chunk dentro de su archivo
    de origen), ya que trabajamos con Markdown en vez de PDFs paginados.
    """
    contador_por_archivo: dict[str, int] = {}

    for i, chunk in enumerate(chunks):
        nombre_archivo = os.path.basename(chunk.metadata["source"])
        chunk.metadata["source"] = nombre_archivo
        chunk.metadata["categoria"] = CATEGORIA_POR_ARCHIVO.get(nombre_archivo, "general")

        contador_por_archivo[nombre_archivo] = contador_por_archivo.get(nombre_archivo, 0) + 1
        chunk.metadata["pagina"] = contador_por_archivo[nombre_archivo]
        chunk.metadata["chunk_id"] = i

    return chunks


def chunkear(documentos):
    splitter = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
    )
    chunks = splitter.split_documents(documentos)
    return enriquecer_metadata(chunks)


def run_ingestion():
    """Pipeline completo: carga → chunking → setup de índice → upsert."""
    print(f"📂 Cargando documentos de '{DATA_DIR}'...")
    documentos = cargar_documentos()
    print(f"📄 Documentos crudos cargados: {len(documentos)}")

    chunks = chunkear(documentos)
    print(f"✂️  Chunks generados: {len(chunks)}")
    print("   Metadata de ejemplo:", chunks[0].metadata)

    embeddings = OpenAIEmbeddings(model=EMBEDDING_MODEL)

    pc = get_pinecone_client()
    ensure_index_exists(pc, INDEX_NAME, EMBEDDING_DIMENSION)

    print(f"⬆️  Subiendo {len(chunks)} chunks a Pinecone "
          f"(índice='{INDEX_NAME}', namespace='{NAMESPACE}')...")

    # from_documents genera los embeddings y hace el upsert; el texto original
    # queda embebido en metadata (LangChain lo guarda como metadata["text"]
    # por defecto), evitando una consulta adicional a una base relacional.
    PineconeVectorStore.from_documents(
        documents=chunks,
        embedding=embeddings,
        index_name=INDEX_NAME,
        namespace=NAMESPACE,
    )

    indice = pc.Index(INDEX_NAME)
    stats = indice.describe_index_stats()
    print("📦 Vectores en el namespace:", stats["namespaces"].get(NAMESPACE, {}))
    return chunks


if __name__ == "__main__":
    run_ingestion()
```

### src/retriever.py

```python
from typing import List, Dict

from langchain_community.retrievers import BM25Retriever
from langchain_classic.retrievers import EnsembleRetriever
from langchain_openai import OpenAIEmbeddings
from langchain_pinecone import PineconeVectorStore

from src.config import INDEX_NAME, NAMESPACE, EMBEDDING_MODEL, TOP_K


class RAGSystem:
    """Encapsula un EnsembleRetriever (BM25 + Pinecone) y expone el top-k con metadata."""

    def __init__(self, retriever, k: int = TOP_K):
        self.retriever = retriever
        self.k = k

    def obtener_top_k(self, query: str) -> List[Dict]:
        docs = self.retriever.invoke(query)[: self.k]
        return [
            {
                "contenido": d.page_content,
                "fuente": d.metadata.get("source", "desconocida"),
                "categoria": d.metadata.get("categoria", "desconocida"),
                "pagina": d.metadata.get("pagina"),
            }
            for d in docs
        ]


def construir_rag_system(chunks, k: int = TOP_K) -> RAGSystem:
    """
    Construye el retriever híbrido:
    - BM25 se indexa en memoria a partir de los chunks (léxico, exacto).
    - El vectorial se conecta al índice de Pinecone ya poblado (semántico).
    """
    retriever_bm25 = BM25Retriever.from_documents(chunks)
    retriever_bm25.k = k

    embeddings = OpenAIEmbeddings(model=EMBEDDING_MODEL)
    vectorstore = PineconeVectorStore(
        index_name=INDEX_NAME,
        embedding=embeddings,
        namespace=NAMESPACE,
    )
    retriever_vectorial = vectorstore.as_retriever(
        search_kwargs={"k": k, "namespace": NAMESPACE}
    )

    retriever_hibrido = EnsembleRetriever(
        retrievers=[retriever_bm25, retriever_vectorial],
        weights=[0.5, 0.5],
    )

    return RAGSystem(retriever_hibrido, k=k)
```

## Dependencias

### requirements.txt

```text
langchain
langchain-classic
langchain-core
langchain-community
langchain-text-splitters
langchain-openai
langchain-pinecone
pinecone
rank_bm25
python-dotenv
tiktoken
anthropic  # declarada para una futura extensión con generación de respuesta; no se usa en esta pre-entrega
```

## Documentacion y evaluacion

### README.md

```markdown
# HarborDB Docs — Sistema RAG Escalable con Pinecone

Sistema de recuperación híbrida (BM25 + búsqueda vectorial en Pinecone
Serverless) sobre la documentación técnica de HarborDB, una librería
ficticia de series temporales embebida. Pre-entrega 4 — módulo de RAG
avanzado a escala en la nube.

## Decisiones técnicas

- **Embeddings**: `text-embedding-3-small` de OpenAI, dimensión **1536**.
  Esta dimensión se define una única vez en `src/config.py` como
  `EMBEDDING_DIMENSION` y se reutiliza tanto al crear el índice de Pinecone
  como al instanciar el cliente de embeddings — nunca se hardcodea en dos
  lugares distintos, evitando el mismatch de dimensiones.
- **Vector DB**: Pinecone Serverless (AWS, `us-east-1`), índice
  `harbordb-docs-hibrido`, namespace `documentacion-tecnica`.
- **Retrieval**: híbrido, combinando `BM25Retriever` (léxico, en memoria)
  con `PineconeVectorStore.as_retriever()` (semántico) vía
  `EnsembleRetriever` (pesos 0.5/0.5).
- **LLM**: no se usa en esta entrega. Anthropic queda declarado en
  `requirements.txt` para una futura extensión con generación de respuesta.

## Instalación

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# completar PINECONE_API_KEY y OPENAI_API_KEY en .env
```

## Cómo replicar el índice de Pinecone

No hace falta crear el índice manualmente desde la consola de Pinecone.
`python ingest.py` verifica su existencia y lo crea automáticamente con la
configuración correcta (dimensión 1536, métrica coseno, serverless AWS
us-east-1) si todavía no existe.

## Ejecución

```bash
# 1. Ingesta: carga data/*.md, chunkea, crea el índice si no existe y sube los vectores
python ingest.py

# 2. Evaluación: corre el golden set contra el retriever híbrido
python evaluate.py
```

## Estructura de metadata por chunk

Cada vector en Pinecone incluye, además del texto original (evita consultas
a una base relacional aparte):

| Campo        | Ejemplo                  | Uso                                  |
|--------------|---------------------------|---------------------------------------|
| `source`     | `configuracion.md`        | Filtrado por documento de origen      |
| `categoria`  | `guia_configuracion`      | Filtrado por tipo de contenido        |
| `pagina`     | `2`                        | Posición del chunk dentro del archivo |
| `chunk_id`   | `14`                       | Identificador único de trazabilidad   |

## Salida esperada de `evaluate.py`
```

### golden_set.json

```json
[
  {
    "pregunta": "¿Qué versión mínima de Python necesito para instalar HarborDB?",
    "documento_id_esperado": "instalacion.md"
  },
  {
    "pregunta": "¿Qué prefijo usan las variables de entorno para sobreescribir la configuración?",
    "documento_id_esperado": "configuracion.md"
  },
  {
    "pregunta": "¿Cuál es el algoritmo de compresión por defecto de los segmentos en HarborDB?",
    "documento_id_esperado": "configuracion.md"
  },
  {
    "pregunta": "¿Qué excepción se lanza cuando un punto tiene un timestamp fuera de orden?",
    "documento_id_esperado": "api_referencia.md"
  },
  {
    "pregunta": "¿Qué comando reconstruye el índice si se corrompe?",
    "documento_id_esperado": "troubleshooting.md"
  }
]
```

