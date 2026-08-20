# RAG Escalable con Pinecone — Material del curso AI Engineering (Coderhouse)

Sistema de recuperación híbrida (BM25 + búsqueda vectorial en Pinecone
Serverless) sobre mi propio material de estudio del curso **AI Engineering
de Coderhouse**: permite hacer preguntas en lenguaje natural sobre mis
ejercicios y pre-entregas anteriores y recuperar el fragmento exacto donde
está la respuesta.

## Corpus

Los documentos indexados (`data/*.md`) son:

- `entregable_modulo_1.md` a `entregable_modulo_4.md` — volcado del código y
  README de mis propias Pre-entregas 1 a 4 del curso.
- `program-summary.md` — resumen general del contenido y la currícula del
  programa.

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
- **LLM**: no se usa por ahora. Anthropic queda declarado en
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

| Campo        | Ejemplo                          | Uso                                    |
|--------------|-----------------------------------|------------------------------------------|
| `source`     | `entregable_modulo_2.md`          | Filtrado por documento de origen        |
| `categoria`  | `entregable_propio` / `material_curso` | Distingue mis pre-entregas del material general del programa |
| `pagina`     | `2`                                | Posición del chunk dentro del archivo   |
| `chunk_id`   | `14`                               | Identificador único de trazabilidad     |
| `vector_id`  | `entregable_modulo_2.md::2`        | ID determinístico usado como `id` en Pinecone — reingerir el mismo chunk pisa el vector en vez de duplicarlo |

## Salida esperada de `evaluate.py`

```
📊 RECALL@5 PROMEDIO:    71.4%
📊 PRECISION@5 PROMEDIO: 51.4%
```

5 de 7 preguntas del golden set recuperan el documento esperado en el top-5.
Las 2 que no lo logran están explicadas y documentadas en la siguiente
sección — no son fallos silenciosos, son limitaciones conocidas del sistema
tal como está diseñado hoy.

## Hallazgos y limitaciones

Durante la evaluación con el golden set aparecieron dos preguntas con
`Recall@5: 0%`. En vez de ajustar el golden set o el ensemble a ciegas hasta
que "diera bien", se investigó cada caso por separado, porque no compartían
la misma causa.

### 1. Bug de tokenización en BM25 (corregido)

`BM25Retriever.from_documents()` sin `preprocess_func` tokeniza con
`str.split()`, que solo separa por espacios en blanco. En un corpus con
Markdown y bloques de código, un término técnico como
`` `sentence-transformers/all-MiniLM-L6-v2` `` queda pegado a las comillas o
backticks que lo rodean y se convierte en un único token atómico
(`` `sentence-transformers/all-minilm-l6-v2`, ``), distinto de la palabra
suelta `MiniLM` que aparece en una pregunta en lenguaje natural. Para BM25
son dos strings sin relación, aunque uno contenga al otro visualmente.

**Verificación:** se aisló `BM25Retriever` del ensemble y se comprobó que
consultándolo con el token exacto tal como aparece en el texto (comillas
incluidas) sí recuperaba el chunk correcto — confirmando que el problema era
de tokenización y no de relevancia.

**Fix** (`src/retriever.py`): se reemplazó el tokenizador por defecto por
uno basado en regex que extrae secuencias alfanuméricas conservando guiones
y barras, pero descartando comillas y backticks:

```python
def tokenizar(texto: str) -> list[str]:
    return re.findall(r"[a-zA-Z0-9_\-\./]+", texto.lower())

retriever_bm25 = BM25Retriever.from_documents(chunks, preprocess_func=tokenizar)
```

Tras el fix, la misma pregunta en lenguaje natural sí recupera
`entregable_modulo_3.md` en el top-5 de BM25 en solitario.

### 2. Desbalance de corpus (limitación conocida, no un bug)

El corpus de `data/` es muy asimétrico: `program-summary.md` (material
general del curso) concentra la gran mayoría de los chunks, mientras que
cada entregable individual aporta apenas una docena. Con `k=5`, un chunk
minoritario puede tener relevancia semántica genuina y aun así quedar fuera
del corte si varios chunks del archivo grande tienen scores marginalmente
mejores.

**Verificación:** para la pregunta sobre el modelo de embeddings del Módulo
3, se corrió `similarity_search_with_score(..., k=20)` para inspeccionar el
ranking completo en vez de solo el top-5. El chunk correcto
(`entregable_modulo_3.md`, página 12 — un párrafo explicativo completo, no
código suelto) apareció en el **puesto 10**, con score `0.4516` frente a
`0.4822` del puesto 5 (el último dentro del corte real). La diferencia es de
apenas 0.03: el chunk no es de mala calidad ni quedó mutilado por el
splitter, simplemente perdió por un margen estrecho contra la cantidad de
candidatos del archivo dominante.

Esto es una limitación arquitectónica esperable, no un fallo del sistema:
con un corpus donde un solo archivo concentra la mayoría de los chunks,
ciertos documentos minoritarios quedan sistemáticamente cerca del borde del
top-k incluso teniendo relevancia semántica real. Mitigarlo de fondo
requeriría re-balancear el corpus, aumentar `k`, o aplicar re-ranking —
queda como posible mejora futura.

### 3. Ambigüedad de vocabulario en el golden set

La pregunta sobre el Módulo 2 usa el término `with_structured_output`, que
es correcto y aparece en `entregable_modulo_2.md` — pero también aparece
**12 veces** en `program-summary.md`, porque es un concepto genérico que el
curso enseña en general, no exclusivo del entregable. No es un término mal
elegido; es un término legítimo que compite en igualdad de condiciones con
material que lo menciona con más frecuencia. Se documenta como limitación
conocida del golden set en lugar de forzar una corrección artificial del
retriever para un caso de ambigüedad léxica real.