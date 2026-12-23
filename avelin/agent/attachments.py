"""Attachment processing for Chat Composer: text/code, PDF (with page refs), and vision images."""
from __future__ import annotations

import base64
import mimetypes
import os
from dataclasses import dataclass
from pathlib import Path

from avelin.files import file_manager as fm

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
PDF_EXTS = {".pdf"}
CODE_EXTS = {
    ".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".html", ".htm",
    ".css", ".scss", ".less", ".json", ".xml", ".yaml", ".yml", ".toml", ".csv",
    ".sql", ".sh", ".bash", ".ps1", ".psm1", ".bat", ".cmd", ".rs", ".go", ".java",
    ".c", ".h", ".cpp", ".hpp", ".cs", ".php", ".rb", ".vue", ".svelte", ".ini",
    ".env", ".md", ".txt", ".log",
}

MIME_OVERRIDE = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}


@dataclass
class AttachmentInfo:
    path: str
    name: str
    ext: str
    size: int
    kind: str  # image | pdf | code | text | binary

    @property
    def size_label(self) -> str:
        if self.size < 1024:
            return f"{self.size} B"
        if self.size < 1024 * 1024:
            return f"{self.size / 1024:.1f} KB"
        return f"{self.size / (1024 * 1024):.1f} MB"


def describe_attachment(path: str) -> AttachmentInfo:
    p = os.path.normpath(path)
    name = os.path.basename(p)
    ext = Path(p).suffix.lower()
    size = os.path.getsize(p) if os.path.isfile(p) else 0
    if ext in IMAGE_EXTS:
        kind = "image"
    elif ext in PDF_EXTS:
        kind = "pdf"
    elif ext in (".txt", ".md", ".csv", ".log"):
        kind = "text"
    elif ext in CODE_EXTS or (os.path.isfile(p) and not fm.is_binary(p)):
        kind = "code"
    else:
        kind = "binary"
    return AttachmentInfo(path=p, name=name, ext=ext or "(none)", size=size, kind=kind)


def extract_pdf_text(path: str, max_chars: int = 120_000) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "(pypdf is not installed; cannot extract PDF text)"
    reader = PdfReader(path)
    parts: list[str] = []
    total = 0
    for idx, page in enumerate(reader.pages, 1):
        txt = (page.extract_text() or "").strip()
        block = f"--- Page {idx} of {len(reader.pages)} ---\n{txt or '(no extractable text)'}"
        if total + len(block) > max_chars:
            remain = max(0, max_chars - total)
            if remain > 100:
                parts.append(block[:remain] + "\n… [PDF truncated due to size limit]")
            else:
                parts.append(f"… [Remaining pages {idx}-{len(reader.pages)} omitted due to size limit]")
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts) if parts else "(empty PDF)"


def read_chunked_text(path: str, max_bytes: int) -> str:
    size = os.path.getsize(path)
    if size <= max_bytes:
        return fm.read_text(path, max_bytes=max_bytes + 4096)
    head_bytes = max_bytes // 2
    tail_bytes = max_bytes // 2
    with open(path, "rb") as f:
        head = f.read(head_bytes).decode("utf-8", errors="replace")
        f.seek(max(0, size - tail_bytes))
        tail = f.read(tail_bytes).decode("utf-8", errors="replace")
    return (
        f"{head}\n\n"
        f"… [File truncated: showing first {head_bytes // 1024} KB and last {tail_bytes // 1024} KB "
        f"of {size // 1024} KB. Use read_file with start_line/end_line for specific sections.] …\n\n"
        f"{tail}"
    )


def build_attachment_context(paths: list[str], max_kb: int = 256) -> tuple[list[str], list[dict]]:
    """Reads all attached files and returns (text_blocks, image_dicts)."""
    max_bytes = max(16, int(max_kb)) * 1024
    text_blocks: list[str] = []
    images: list[dict] = []

    for raw in paths:
        if not os.path.isfile(raw):
            continue
        info = describe_attachment(raw)
        if info.kind == "image":
            try:
                raw_bytes = Path(info.path).read_bytes()
                if len(raw_bytes) > 10 * 1024 * 1024:
                    text_blocks.append(f"[Attached Image skipped: {info.path} exceeds 10 MB]")
                    continue
                mime = MIME_OVERRIDE.get(info.ext) or mimetypes.guess_type(info.path)[0] or "image/png"
                b64 = base64.b64encode(raw_bytes).decode("ascii")
                images.append({"name": info.name, "path": info.path, "mime": mime, "data": b64})
                text_blocks.append(f"[Attached Image: {info.name} ({info.size_label}, {mime}) — path: {info.path}]")
            except Exception as exc:
                text_blocks.append(f"[Attached Image error: {info.path}: {exc}]")
        elif info.kind == "pdf":
            try:
                pdf_txt = extract_pdf_text(info.path, max_chars=max_bytes)
                text_blocks.append(f"[Attached PDF: {info.name} ({info.size_label}) — path: {info.path}]\n{pdf_txt}")
            except Exception as exc:
                text_blocks.append(f"[Attached PDF error: {info.path}: {exc}]")
        elif info.kind in ("text", "code"):
            try:
                content = read_chunked_text(info.path, max_bytes=max_bytes)
                lang = info.ext.lstrip(".") if info.ext != "(none)" else ""
                text_blocks.append(
                    f"[Attached File: {info.name} ({info.size_label}) — path: {info.path}]\n"
                    f"```{lang}\n{content}\n```"
                )
            except Exception as exc:
                text_blocks.append(f"[Attached File error: {info.path}: {exc}]")
        else:
            text_blocks.append(f"[Attached Binary File: {info.name} ({info.size_label}) — path: {info.path}]")

    return text_blocks, images
