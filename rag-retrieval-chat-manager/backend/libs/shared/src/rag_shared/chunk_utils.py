from __future__ import annotations

from rag_shared.types import RerankedChunk, RetrievedChunk

ChunkLike = RetrievedChunk | RerankedChunk


def is_image_chunk(chunk: ChunkLike) -> bool:
    if chunk.chunk_type == "image":
        return True
    content = chunk.content.strip()
    return content.startswith("data:image/")


def image_data_uri(chunk: ChunkLike) -> str | None:
    content = chunk.content.strip()
    if content.startswith("data:image/"):
        return content
    image_from_meta = chunk.metadata.get("image_base64") or chunk.metadata.get("image")
    if isinstance(image_from_meta, str) and image_from_meta.strip():
        value = image_from_meta.strip()
        if value.startswith("data:image/"):
            return value
        mime = chunk.metadata.get("mime_type", "image/png")
        return f"data:{mime};base64,{value}"
    return None


def passage_text_for_chunk(chunk: ChunkLike) -> str:
    if is_image_chunk(chunk):
        # A page-image record keeps its page text in content, and that reads far
        # better as a caption than the file name. A record that carries only bytes
        # has no text to offer, so its name stands in.
        content = chunk.content.strip()
        if content and not content.startswith("data:image/"):
            return content
        return chunk.title or chunk.source_locator or f"Image chunk {chunk.chunk_index}"
    return chunk.content


def vision_image_uris(chunks: list[ChunkLike]) -> list[str]:
    """The image data URIs that reach the vision model, in the order they are sent."""
    uris: list[str] = []
    for chunk in chunks:
        if not is_image_chunk(chunk):
            continue
        uri = image_data_uri(chunk)
        if uri:
            uris.append(uri)
    return uris


def generation_evidence_chunks(chunks: list[ChunkLike]) -> list[ChunkLike]:
    """The chunks the generator actually reads: every text chunk and every usable image."""
    evidence: list[ChunkLike] = []
    for chunk in chunks:
        if not is_image_chunk(chunk) or image_data_uri(chunk):
            evidence.append(chunk)
    return evidence


def split_chunks(chunks: list[ChunkLike]) -> tuple[list[ChunkLike], list[ChunkLike]]:
    text_chunks: list[ChunkLike] = []
    image_chunks: list[ChunkLike] = []
    for chunk in chunks:
        if is_image_chunk(chunk):
            image_chunks.append(chunk)
        else:
            text_chunks.append(chunk)
    return text_chunks, image_chunks
