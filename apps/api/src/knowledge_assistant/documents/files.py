"""Which stored file of a document serves what, and while a document keeps its files."""

from knowledge_assistant.clients.storage import Kind

# The statuses in which a document keeps its files, as it may still be read, indexed or kept.
FILE_STATUSES = ("pending_review", "queued", "processing", "indexed", "inactive", "failed")


def original_kind(document: dict) -> Kind:
    """Where the file as received is held: a PDF upload as its PDF, any other as its source."""
    return "pdf" if document["source_format"] == "pdf" else "source"
