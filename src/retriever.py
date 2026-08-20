import re
from typing import List, Dict

from langchain_community.retrievers import BM25Retriever
from langchain_classic.retrievers import EnsembleRetriever
from langchain_openai import OpenAIEmbeddings
from langchain_pinecone import PineconeVectorStore

from src.config import INDEX_NAME, NAMESPACE, EMBEDDING_MODEL, TOP_K


def tokenizar(texto: str) -> list[str]:
    """
    Tokeniza para BM25 extrayendo palabras y términos técnicos con guiones,
    ignorando comillas, backticks y demás puntuación de markdown/código que
    str.split() dejaría pegada al token.
    """
    return re.findall(r"[a-zA-Z0-9_\-\./]+", texto.lower())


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
    retriever_bm25 = BM25Retriever.from_documents(chunks, preprocess_func=tokenizar)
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