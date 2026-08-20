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