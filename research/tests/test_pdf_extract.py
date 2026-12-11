"""4. 이미지 전용·암호 PDF 거부 및 텍스트 추출 테스트."""

from checkon.ingest.extract import extract_text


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
    assert res.error in {"pdf_no_text", "ocr_failed"}


def test_extract_damaged_pdf_failed():
    damaged = b"%PDF-1.4\nthis is clearly broken and truncated data"
    res = extract_text(damaged, ".pdf")
    assert res.status == "failed"
    assert res.error == "pdf_damaged"


def test_docx_table_and_tesseract_tsv_preserve_key_value_pairs():
    import io
    from zipfile import ZipFile
    from checkon.ingest.extract import _normalize_layout_text, _parse_tesseract_tsv

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>주택임대차계약서</w:t></w:r></w:p>'
        '<w:tbl>'
        '<w:tr><w:tc><w:p><w:r><w:t>보증금</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>금 200,000,000원</w:t></w:r></w:p></w:tc></w:tr>'
        '<w:tr>'
        '<w:tc><w:p><w:r><w:t>계약기간</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>2026.05.01 ~ 2028.04.30</w:t></w:r></w:p></w:tc>'
        '<w:tc><w:p><w:r><w:t>관리비</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>별도 정산</w:t></w:r></w:p></w:tc>'
        '</w:tr>'
        '</w:tbl>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    res = extract_text(buf.getvalue(), ".docx", min_chars=5)
    assert res.status == "completed"
    assert "보증금: 금 200,000,000원" in res.text
    assert "계약기간: 2026.05.01 ~ 2028.04.30 | 관리비: 별도 정산" in res.text

    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t20\t100\t60\t20\t95\t보증금\n"
        "5\t1\t1\t1\t1\t2\t240\t102\t30\t20\t95\t금\n"
        "5\t1\t1\t1\t1\t3\t276\t101\t120\t20\t95\t150,000,000원\n"
    )
    assert _parse_tesseract_tsv(tsv) == "보증금: 금 150,000,000원"
    assert _normalize_layout_text("차용원금      10,000,000원") == "차용원금: 10,000,000원"

