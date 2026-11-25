"""4. 이미지 전용·암호 PDF 거부 및 텍스트 추출 테스트."""

from paper_company.ingest.extract import extract_text


def test_extract_synthetic_text_pdf(synthetic_text_pdf: bytes):
    res = extract_text(synthetic_text_pdf, ".pdf", max_pages=200, min_chars=50)
    assert res.status == "completed"
    assert "General Provisions" in res.text
    assert res.page_count == 1


def test_extract_encrypted_pdf_failed(synthetic_encrypted_pdf: bytes):
    res = extract_text(synthetic_encrypted_pdf, ".pdf")
    assert res.status == "failed"
    assert res.error == "pdf_encrypted"
    assert "비밀번호" in res.message


def test_extract_empty_or_image_pdf_failed(synthetic_empty_pdf: bytes):
    res = extract_text(synthetic_empty_pdf, ".pdf")
    assert res.status == "failed"
    assert res.error == "pdf_no_text"
    assert "OCR" in res.message


def test_extract_damaged_pdf_failed():
    damaged = b"%PDF-1.4\nthis is clearly broken and truncated data"
    res = extract_text(damaged, ".pdf")
    assert res.status == "failed"
    assert res.error == "pdf_damaged"

