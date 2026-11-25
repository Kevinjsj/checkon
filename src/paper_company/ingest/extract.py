"""업로드 파일 검증과 텍스트 추출 (txt, 텍스트 PDF).

검증은 확장자·선언 MIME·매직 바이트를 함께 확인한다.
추출 결과 상태: completed / partial / failed
"""

from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PdfReadError, PyPdfError

ALLOWED = {
    ".txt": {"text/plain", "application/octet-stream"},
    ".pdf": {"application/pdf", "application/x-pdf", "application/octet-stream"},
}

# 텍스트로 위장한 대표적 바이너리 매직 바이트
BINARY_MAGIC = (
    b"%PDF-", b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"PK\x03\x04", b"MZ",
    b"\x7fELF", b"\xd0\xcf\x11\xe0", b"Rar!", b"7z\xbc\xaf", b"\x1f\x8b",
)

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class UploadRejected(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class ValidatedFile:
    extension: str
    media_type: str
    page_count: int | None


@dataclass(frozen=True)
class ExtractionResult:
    status: str  # completed | partial | failed
    text: str
    page_count: int | None
    error: str | None = None
    message: str | None = None


def sanitize_filename(name: str | None) -> str:
    """기록용 파일명. 저장 경로에는 사용하지 않는다."""
    name = unicodedata.normalize("NFC", name or "")
    name = re.split(r"[\\/]", name)[-1]
    name = _CONTROL.sub("", name).replace("..", "").strip(" .")
    if not name:
        name = "upload"
    encoded = name.encode("utf-8")[:255]
    return encoded.decode("utf-8", errors="ignore")


def extension_of(name: str) -> str:
    dot = name.rfind(".")
    return name[dot:].lower() if dot >= 0 else ""


def decode_text(data: bytes) -> str | None:
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data[3:].decode("utf-8")
        except UnicodeDecodeError:
            return None
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\x00" in data:
        return None
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _open_pdf(data: bytes) -> PdfReader:
    return PdfReader(io.BytesIO(data), strict=False)


def validate_upload(filename: str, declared_type: str | None, data: bytes,
                    max_bytes: int, max_pages: int) -> ValidatedFile:
    if len(data) > max_bytes:
        raise UploadRejected(413, "file_too_large", f"파일 크기는 최대 {max_bytes // (1024 * 1024)}MB입니다.")
    if not data:
        raise UploadRejected(422, "empty_file", "빈 파일입니다.")

    ext = extension_of(filename)
    if ext not in ALLOWED:
        raise UploadRejected(415, "unsupported_type", "허용 형식은 .txt, 텍스트 PDF입니다.")
    mime = (declared_type or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in ALLOWED[ext]:
        raise UploadRejected(415, "mime_mismatch", "파일 확장자와 MIME 형식이 일치하지 않습니다.")

    if ext == ".pdf":
        if b"%PDF-" not in data[:1024]:
            raise UploadRejected(415, "magic_mismatch", "PDF 파일 형식이 아닙니다.")
        page_count = None
        try:
            reader = _open_pdf(data)
            if not reader.is_encrypted:
                page_count = len(reader.pages)
        except (PdfReadError, PyPdfError, ValueError, KeyError, TypeError):
            page_count = None  # 손상 파일은 추출 단계에서 failed 처리
        if page_count is not None and page_count > max_pages:
            raise UploadRejected(413, "too_many_pages", f"PDF는 최대 {max_pages}페이지까지 허용합니다.")
        return ValidatedFile(".pdf", "application/pdf", page_count)

    if data.startswith(BINARY_MAGIC) or decode_text(data) is None:
        raise UploadRejected(415, "magic_mismatch", "텍스트 파일 형식이 아닙니다.")
    return ValidatedFile(".txt", "text/plain", None)


def _classify_length(text: str, page_count: int | None, min_chars: int) -> ExtractionResult:
    if len(text.strip()) < min_chars:
        return ExtractionResult("partial", text, page_count, "text_too_short",
                                f"추출된 텍스트가 {min_chars}자 미만입니다.")
    return ExtractionResult("completed", text, page_count)


def extract_text(data: bytes, extension: str, max_pages: int = 200,
                 min_chars: int = 100) -> ExtractionResult:
    if extension == ".txt":
        text = decode_text(data)
        if text is None:
            return ExtractionResult("failed", "", None, "decode_error", "텍스트 인코딩을 해석할 수 없습니다.")
        return _classify_length(text.replace("\r\n", "\n"), None, min_chars)

    if extension != ".pdf":
        return ExtractionResult("failed", "", None, "unsupported_type", "지원하지 않는 형식입니다.")

    try:
        reader = _open_pdf(data)
        if reader.is_encrypted:
            return ExtractionResult("failed", "", None, "pdf_encrypted",
                                    "암호가 설정된 PDF입니다. 비밀번호를 제거한 뒤 다시 업로드하세요.")
        pages = reader.pages
        page_count = len(pages)
        if page_count > max_pages:
            return ExtractionResult("failed", "", page_count, "too_many_pages",
                                    f"PDF는 최대 {max_pages}페이지까지 허용합니다.")
        parts = [(p.extract_text() or "") for p in pages]
    except (PdfReadError, PyPdfError, ValueError, KeyError, TypeError, AttributeError):
        return ExtractionResult("failed", "", None, "pdf_damaged", "PDF 파일이 손상되어 읽을 수 없습니다.")

    text = "\n\n".join(parts)
    if not text.strip():
        return ExtractionResult("failed", "", page_count, "pdf_no_text",
                                "텍스트가 없는 이미지 전용 PDF입니다. OCR로 텍스트를 만든 뒤 다시 업로드하세요.")
    return _classify_length(text, page_count, min_chars)

