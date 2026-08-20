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


def categorizar(nombre_archivo: str) -> str:
    if nombre_archivo.startswith("entregable_"):
        return "entregable_propio"
    return "material_curso"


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
        chunk.metadata["categoria"] = categorizar(nombre_archivo)

        contador_por_archivo[nombre_archivo] = contador_por_archivo.get(nombre_archivo, 0) + 1
        chunk.metadata["pagina"] = contador_por_archivo[nombre_archivo]
        chunk.metadata["chunk_id"] = i
        chunk.metadata["vector_id"] = f"{nombre_archivo}::{contador_por_archivo[nombre_archivo]}"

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

    from collections import Counter
    conteo = Counter(c.metadata["source"] for c in chunks)
    print("Chunks por archivo:", dict(conteo))

    embeddings = OpenAIEmbeddings(model=EMBEDDING_MODEL)

    pc = get_pinecone_client()
    ensure_index_exists(pc, INDEX_NAME, EMBEDDING_DIMENSION)

    print(f"⬆️  Subiendo {len(chunks)} chunks a Pinecone "
          f"(índice='{INDEX_NAME}', namespace='{NAMESPACE}')...")

    ids = [chunk.metadata["vector_id"] for chunk in chunks]

    # from_documents genera los embeddings y hace el upsert; el texto original
    # queda embebido en metadata (LangChain lo guarda como metadata["text"]
    # por defecto), evitando una consulta adicional a una base relacional.
    PineconeVectorStore.from_documents(
        documents=chunks,
        embedding=embeddings,
        index_name=INDEX_NAME,
        namespace=NAMESPACE,
        ids=ids,  # mismo chunk siempre pisa el mismo vector, no duplica
    )

    indice = pc.Index(INDEX_NAME)
    stats = indice.describe_index_stats()
    print("📦 Vectores en el namespace:", stats["namespaces"].get(NAMESPACE, {}))
    return chunks


if __name__ == "__main__":
    run_ingestion()