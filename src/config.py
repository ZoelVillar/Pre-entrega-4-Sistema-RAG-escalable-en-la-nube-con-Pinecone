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