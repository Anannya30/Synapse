from packages.gateway_core.embeddings import generate_embedding


embedding = generate_embedding(
    "Send a Slack message"
)

print(len(embedding))

print(type(embedding))