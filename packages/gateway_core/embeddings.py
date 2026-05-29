from sentence_transformers import SentenceTransformer

model = SentenceTransformer("all-MiniLM-L6-v2")

def generate_embeddings(text:str) -> list[float]:
    embedding = model.encode(text)

    return embedding.tolist()
