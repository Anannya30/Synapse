from packages.gateway_core.embeddings import generate_embeddings


embedding = generate_embeddings(
    "Send a Slack message"
)

print(len(embedding))

print(type(embedding))