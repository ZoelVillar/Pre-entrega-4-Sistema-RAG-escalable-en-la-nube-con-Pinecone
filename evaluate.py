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