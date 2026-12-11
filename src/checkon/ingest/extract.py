"""업로드 파일 검증과 텍스트 추출 (txt, 텍스트 PDF).

검증은 확장자·선언 MIME·매직 바이트를 함께 확인한다.
추출 결과 상태: completed / partial / failed
"""

from __future__ import annotations

import base64
import io
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

import httpx
from pypdf import PdfReader
from pypdf.errors import PdfReadError, PyPdfError

from checkon.db import sanitize_pg_text

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

try:
    import pdfplumber
except ImportError:  # pragma: no cover
    pdfplumber = None  # type: ignore[assignment]

try:
    import pymupdf
except ImportError:  # pragma: no cover
    pymupdf = None  # type: ignore[assignment]

from checkon.settings import PROJECT_ROOT, get_settings

ALLOWED = {
    ".txt": {"text/plain", "application/octet-stream"},
    ".pdf": {"application/pdf", "application/x-pdf", "application/octet-stream"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/octet-stream"},
    ".hwpx": {"application/hwp+zip", "application/vnd.hancom.hwpx", "application/zip", "application/octet-stream"},
    ".png": {"image/png", "application/octet-stream"},
    ".jpg": {"image/jpeg", "application/octet-stream"},
    ".jpeg": {"image/jpeg", "application/octet-stream"},
}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
XML_LIMIT = 32 * 1024 * 1024


def _read_xml(archive, name, remaining):
    info = archive.getinfo(name)
    if info.file_size > remaining:
        raise ValueError("Office XML size limit")
    with archive.open(info) as source:
        xml = source.read(remaining + 1)
    if len(xml) > remaining or b"<!DOCTYPE" in xml.replace(b"\x00", b"").upper():
        raise ValueError("Unsupported office XML")
    return ElementTree.fromstring(xml), len(xml)


def _paragraphs(root, namespace):
    return "\n".join("".join(node.text or "" for node in paragraph.iter(namespace + "t"))
                     for paragraph in root.iter(namespace + "p"))


def _format_table_row(cells: list[str]) -> str:
    cleaned = [re.sub(r"\s+", " ", c).strip() for c in cells if c and c.strip()]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]
    def _is_label(val: str) -> bool:
        return len(val) <= 24 and not re.fullmatch(r"[\d,.\s₩원%년월일~-]+", val)
    if len(cleaned) == 2 and _is_label(cleaned[0]) and not cleaned[0].endswith((":", "：")):
        return f"{cleaned[0]}: {cleaned[1]}"
    if len(cleaned) == 4 and _is_label(cleaned[0]) and _is_label(cleaned[2]):
        left = cleaned[0].rstrip(":：")
        right = cleaned[2].rstrip(":：")
        return f"{left}: {cleaned[1]} | {right}: {cleaned[3]}"
    return " | ".join(cleaned)


def _structured_xml_text(root: ElementTree.Element, ns: str) -> str:
    """Extract Office XML text while preserving table row Key:Value layout without duplicating nested nodes."""
    tbl_tag, tr_tag, tc_tag, p_tag, t_tag = (
        ns + "tbl", ns + "tr", ns + "tc", ns + "p", ns + "t",
    )
    lines: list[str] = []

    def _p_text(p_elem: ElementTree.Element) -> str:
        return "".join(node.text or "" for node in p_elem.iter(t_tag)).strip()

    def _walk(node: ElementTree.Element) -> None:
        if node.tag == tbl_tag:
            for tr in node.findall(f"./{tr_tag}"):
                cells = [
                    " ".join(t for t in (_p_text(p) for p in tc.iter(p_tag)) if t)
                    for tc in tr.findall(f"./{tc_tag}")
                ]
                formatted = _format_table_row(cells)
                if formatted:
                    lines.append(formatted)
            return
        if node.tag == p_tag:
            txt = _p_text(node)
            if txt:
                lines.append(txt)
            return
        for child in node:
            _walk(child)

    _walk(root)
    return "\n".join(lines) if lines else _paragraphs(root, ns)


def _docx_text(data: bytes) -> str:
    with ZipFile(io.BytesIO(data)) as archive:
        root, _ = _read_xml(archive, "word/document.xml", XML_LIMIT)
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    return _structured_xml_text(root, namespace)


def _hwpx_text(data: bytes) -> str:
    remaining = XML_LIMIT
    parts = []
    with ZipFile(io.BytesIO(data)) as archive:
        files = sorted((int(match[1]), name) for name in archive.namelist()
                       if (match := re.fullmatch(r"Contents/section(\d{1,5})\.xml", name)))
        if not files or len(files) > 1000:
            raise ValueError("Invalid HWPX section list")
        for _, name in files:
            root, size = _read_xml(archive, name, remaining)
            remaining -= size
            parts.append(_structured_xml_text(root, "{http://www.hancom.co.kr/hwpml/2011/paragraph}"))
    return "\n\n".join(parts)


def _parse_tesseract_tsv(tsv_text: str) -> str:
    """Reconstruct visual table columns and horizontal Key:Value rows from Tesseract TSV."""
    words: list[tuple[int, int, int, int, str]] = []
    lines_in = tsv_text.splitlines()
    if len(lines_in) < 2:
        return ""
    for row in lines_in[1:]:
        cols = row.split("\t")
        if len(cols) < 12:
            continue
        txt = cols[11].strip()
        if not txt:
            continue
        try:
            left, top, width, height = int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9])
        except ValueError:
            continue
        if width <= 0 or height <= 0:
            continue
        words.append((top, left, width, height, txt))
    if not words:
        return ""
    heights = sorted(w[3] for w in words)
    median_h = heights[len(heights) // 2]
    row_tol = max(8, int(median_h * 0.65))
    col_gap = max(32, int(median_h * 2.2))

    # Group tokens sharing a horizontal band so two-column table keys & values stay on one line
    bands: list[list[tuple[int, int, int, int, str]]] = []
    for item in sorted(words, key=lambda w: (w[0], w[1])):
        placed = False
        for band in bands:
            anchor_top = band[0][0]
            if abs(item[0] - anchor_top) <= row_tol:
                band.append(item)
                placed = True
                break
        if not placed:
            bands.append([item])

    out_lines: list[str] = []
    for band in bands:
        band.sort(key=lambda w: w[1])
        cells: list[list[str]] = [[band[0][4]]]
        prev_right = band[0][1] + band[0][2]
        for _, left, width, _, txt in band[1:]:
            if left - prev_right > col_gap:
                cells.append([txt])
            else:
                cells[-1].append(txt)
            prev_right = max(prev_right, left + width)
        cell_texts = [" ".join(tokens) for tokens in cells]
        formatted = _format_table_row(cell_texts) if len(cell_texts) > 1 else cell_texts[0]
        if formatted:
            out_lines.append(formatted)
    return "\n".join(out_lines)


_SOFT_WRAP_HEADING_RE = re.compile(
    r"^(?:제\s*\d+\s*조|\(\d+\)|[①-⑩]|\d{1,2}\.\s+|[•*▪◦●○]\s+|별지\s*\d+|항목$|합의\s*내용$|위탁자$|수탁자$|임대인$|임차인$|채권자$|채무자$|사용자$|근로자$|검토용\s*예시|[가-힣A-Za-z0-9/()]+(?:\s+[가-힣A-Za-z0-9/()]+){0,3}\s*[:：])"
)


def _reflow_wrapped_lines(lines: list[tuple[str, bool]]) -> list[str]:
    """Join PDF soft-wrapped prose lines back into complete sentences without merging headings or Key:Value rows."""
    merged: list[str] = []
    prev_had_space = False
    for text, ends_with_space in lines:
        if not text:
            if merged and merged[-1] != "":
                merged.append("")
            prev_had_space = False
            continue
        if (
            merged
            and merged[-1]
            and len(merged[-1]) >= 28
            and " | " not in merged[-1]
            and " | " not in text
            and not re.match(r"^[가-힣A-Za-z0-9/()]{1,18}\s*[:：]", merged[-1].split()[0] if merged[-1].split() else "")
            and not merged[-1].endswith((".", "!", "?", ":", "：", "다", ")"))
            and not _SOFT_WRAP_HEADING_RE.match(text)
        ):
            joiner = " " if (prev_had_space or merged[-1].endswith((",", ")", "]", "·"))) else ""
            merged[-1] = f"{merged[-1]}{joiner}{text}"
        elif (
            merged
            and merged[-1]
            and not merged[-1].endswith((".", "!", "?", ":", "："))
            and len(merged[-1]) >= 45
            and re.match(r"^[가-힣]{1,3}(?:하지|한다|된다|이다|이며|이고|으나|으면|면서|에도|까지|에서|으로)\b", text)
        ):
            # Rejoin single split Korean word/ending (e.g. "구체적 이의를 제\n기하지...") even after short tail line
            joiner = " " if prev_had_space else ""
            merged[-1] = f"{merged[-1]}{joiner}{text}"
        else:
            merged.append(text)
        prev_had_space = ends_with_space
    return merged


def _normalize_layout_text(raw: str) -> str:
    """Convert layout-mode multi-space column gaps into clean Key:Value rows and reflow soft-wrapped prose."""
    raw_rows: list[tuple[str, bool]] = []
    for raw_line in raw.splitlines():
        ends_with_space = raw_line.endswith(" ")
        stripped = raw_line.strip()
        if not stripped:
            raw_rows.append(("", False))
            continue
        parts = [p.strip() for p in re.split(r"[ \t]{3,}", stripped) if p.strip()]
        formatted = _format_table_row(parts) if len(parts) > 1 else parts[0]
        raw_rows.append((formatted, ends_with_space))
    return "\n".join(_reflow_wrapped_lines(raw_rows)).strip()


def _normalize_ocr_korean(text: str) -> str:
    """Fix recurring Korean OCR syllable confusions and strip isolated ASCII garbage in legal contracts."""
    if not text:
        return text
    fixed = re.sub(r"휴계\s*시간", "휴게시간", text)
    fixed = re.sub(r"근로제(?=\s*(?:주소|성명|연락처|서명|\(이하|는|가|에게|의|와|과|\n|$))", "근로자", fixed)
    fixed = re.sub(r"(?:임데인|임대임)", "임대인", fixed)
    fixed = re.sub(r"(?:임처인|입차인)", "임차인", fixed)
    fixed = re.sub(r"(?:체무자|채무지)", "채무자", fixed)
    fixed = re.sub(r"(?:체권자|채권지)", "채권자", fixed)
    # Remove isolated OCR artifact ASCII tokens between Korean syllables (e.g. "해당 월의 Aas 지급함", "별도의 aE) 없이")
    fixed = re.sub(
        r"(?<=[가-힣])[ \t]+(?!(?:KRW|USD|EUR|VAT|NDA|API|SLA|KPI|B2B|B2C|PDF|TXT|PNG|JPG|AM|PM|MB|KB|GB|TB|km|cm|mm)\b)[A-Za-z]{1,4}\)?"
        r"(?=[ \t]+(?:[가-힣]|[0-9])|\)|$)",
        "",
        fixed,
    )
    # Strip line-leading OCR circled-bullet / seal / stamp noise tokens before Korean text (e.g. "ARE 연차...", "sisi 대표자", "영식) 사업장 주소")
    cleaned_lines: list[str] = []
    for ln in fixed.splitlines():
        s_ln = re.sub(r"^\s*(?:[a-z]{2,4}|[가-힣]{1,2}\))\s+(?=(?:대표자|사업장|주소|성명|연락처|서명))", "", ln)
        s_ln = re.sub(
            r"^\s*(?!(?:KRW|USD|EUR|VAT|NDA|API|SLA|KPI|B2B|B2C|PDF|TXT|PNG|JPG|AM|PM|SNS|SMS|URL|ID|IP)\b)"
            r"(?:[A-Z]{2,4}|@{1,2}|o\|)\s+(?=[가-힣]{2,})",
            "",
            s_ln,
        )
        cleaned_lines.append(s_ln)
    return "\n".join(cleaned_lines)


def _compact_image_for_vision(data: bytes, *, max_dim: int = 1800) -> tuple[str, bytes]:
    """Compress/downscale PNG/JPG bytes to compact JPEG for fast Vision OCR while preserving Hangul strokes."""
    if Image is not None:
        try:
            im = Image.open(io.BytesIO(data)).convert("RGB")
            if max(im.size) > max_dim:
                im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88, optimize=True)
            return ("image/jpeg", buf.getvalue())
        except Exception:
            pass
    mime = "image/png" if data.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
    return (mime, data)


def _gemini_vision_ocr_image(
    data: bytes,
    *,
    model: str | None = None,
    timeout: float = 28.0,
) -> str | None:
    """Transcribe Korean contract/table/signature images verbatim via Gemini Vision when enabled."""
    if not data:
        return None
    try:
        settings = get_settings()
        api_key = settings.gemini_api_key.get_secret_value().strip()
        if not api_key:
            return None
        chosen = (model or settings.gemini_model or "gemini-3.5-flash-lite").strip()
        if chosen in {"gemini-2.5-flash-lite", "gemini-2.5-flash"}:
            chosen = "gemini-3.5-flash-lite"
        mime, payload_bytes = _compact_image_for_vision(data)
        b64 = base64.b64encode(payload_bytes).decode("ascii")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{chosen}:generateContent?key={api_key}"
        )
        body = {
            "contents": [{
                "parts": [
                    {
                        "text": (
                            "이 계약서·약관 문서 이미지의 모든 텍스트(제목, 표 항목, 원문자 번호, 특약, "
                            "당사자 성명·상호·주소·연락처·서명란 포함)를 오탈자나 생략 없이 원문 그대로 전사하세요. "
                            "단, 표(테이블)의 같은 행에 좌우로 나뉜 열은 반드시 한 줄에 '항목 | 내용' 형식으로 구분해 적고, "
                            "마크다운 코드블록이나 부연 설명 없이 본문만 출력하세요."
                        )
                    },
                    {"inline_data": {"mime_type": mime, "data": b64}},
                ]
            }],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 4096},
        }
        resp = httpx.post(url, json=body, timeout=timeout)
        if resp.status_code != 200:
            return None
        data_json = resp.json()
        candidates = data_json.get("candidates") or []
        if not candidates:
            return None
        parts = ((candidates[0].get("content") or {}).get("parts") or [])
        txt = "".join(str(p.get("text") or "") for p in parts).strip()
        txt = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", txt).strip()
        if not txt or len(re.sub(r"\s+", "", txt)) < 8:
            return None
        return txt.replace("\r\n", "\n")
    except Exception:
        return None


def _preprocess_image_for_ocr(data: bytes) -> bytes:
    """Upscale and erase table grid borders via OpenCV so Korean OCR preserves table text and seals."""
    if cv2 is None or np is None or not data:
        return data
    try:
        arr = np.frombuffer(data, np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return data
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        if max(gray.shape) < 1800:
            gray = cv2.resize(gray, None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
        inv = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 15, 10)
        h_k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(80, gray.shape[1] // 14), 1))
        v_k = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(80, gray.shape[0] // 16)))
        h_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, h_k, iterations=1)
        v_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, v_k, iterations=1)
        lines = cv2.add(h_lines, v_lines)
        if np.any(lines):
            lines = cv2.dilate(lines, np.ones((3, 3), np.uint8), iterations=1)
            clean = gray.copy()
            clean[lines > 0] = 255
        else:
            clean = gray
        ok, enc = cv2.imencode(".png", clean)
        return enc.tobytes() if ok else data
    except Exception:
        return data


def _tesseract_path() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    installed = Path("C:/Program Files/Tesseract-OCR/tesseract.exe")
    return str(installed) if installed.is_file() else None


def _ocr_image(
    data: bytes,
    *,
    timeout: float = 45,
    prefer_vision: bool = False,
    vision_model: str | None = None,
) -> ExtractionResult:
    if prefer_vision:
        vision_txt = _gemini_vision_ocr_image(data, model=vision_model, timeout=min(timeout, 28.0))
        if vision_txt:
            return ExtractionResult("completed", vision_txt, 1, None, None)

    scanner = _tesseract_path()
    if not scanner:
        return ExtractionResult("failed", "", 1, "ocr_unavailable", "로컬 한국어 OCR(Tesseract)이 설치되어 있지 않습니다.")
    ocr_input = _preprocess_image_for_ocr(data)
    try:
        env = os.environ.copy()
        tessdata = PROJECT_ROOT / "data" / "tools" / "tessdata"
        if (tessdata / "kor.traineddata").is_file() and (tessdata / "eng.traineddata").is_file():
            env["TESSDATA_PREFIX"] = str(tessdata)
        tsv_cmd = [scanner, "stdin", "stdout", "-l", "kor+eng", "--psm", "6", "--dpi", "300", "tsv"]
        run_tsv = subprocess.run(tsv_cmd, input=ocr_input, capture_output=True, timeout=timeout, check=True, env=env)
        output = _parse_tesseract_tsv(run_tsv.stdout.decode("utf-8", errors="ignore")).strip()
        if not output:
            plain_cmd = [scanner, "stdin", "stdout", "-l", "kor+eng", "--psm", "6", "--dpi", "300"]
            run = subprocess.run(plain_cmd, input=ocr_input, capture_output=True, timeout=timeout, check=True, env=env)
            output = run.stdout.decode("utf-8").strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ExtractionResult("failed", "", 1, "ocr_failed", "이미지에서 텍스트를 읽지 못했습니다.")
    if not output:
        return ExtractionResult("failed", "", 1, "ocr_no_text", "이미지에 인식할 텍스트가 없습니다.")
    output = _normalize_ocr_korean(output)
    return ExtractionResult("partial", output, 1, "ocr_low_quality", "OCR로 읽은 내용은 원문과 대조해 주세요.")


def _pdf_page_dct_images(page) -> list[bytes]:
    """Extract raw JPEG (/DCTDecode) image streams when pdftoppm is unavailable."""
    resources = page.get("/Resources")
    if not resources:
        return []
    res_obj = resources.get_object() if hasattr(resources, "get_object") else resources
    xobjs = res_obj.get("/XObject") if hasattr(res_obj, "get") else None
    if not xobjs:
        return []
    xobj_dict = xobjs.get_object() if hasattr(xobjs, "get_object") else xobjs
    images: list[bytes] = []
    for ref in xobj_dict.values():
        obj = ref.get_object() if hasattr(ref, "get_object") else ref
        if obj.get("/Subtype") == "/Image" and obj.get("/Filter") == "/DCTDecode":
            try:
                images.append(obj.get_data())
            except Exception:
                continue
    return images


def _ocr_scanned_pdf(
    data: bytes,
    page_count: int,
    *,
    per_page_timeout: float = 45,
    progress_cb: Callable[[int, int], None] | None = None,
    prefer_vision: bool = False,
    vision_model: str | None = None,
) -> ExtractionResult | None:
    use_vision_pages = bool(prefer_vision and page_count <= 12)
    if not _tesseract_path() and not use_vision_pages:
        return None
    deadline = time.monotonic() + min(1800, max(90, page_count * 35))
    parts = []
    processed_pages = 0
    all_pages_vision_clean = use_vision_pages

    if pymupdf is not None:
        try:
            page_images: list[bytes] = []
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                total_to_ocr = min(page_count, len(doc))
                for page_idx in range(total_to_ocr):
                    if deadline - time.monotonic() <= 0:
                        break
                    pix = doc[page_idx].get_pixmap(dpi=220)
                    page_images.append(pix.tobytes("png"))
            if page_images:
                ordered: list[str] = [""] * len(page_images)
                workers = 1 if len(page_images) <= 1 else min(4, max(2, os.cpu_count() or 2), len(page_images))
                if workers == 1:
                    for idx, img_bytes in enumerate(page_images):
                        rem = min(per_page_timeout, deadline - time.monotonic())
                        if rem <= 0:
                            break
                        res = _ocr_image(img_bytes, timeout=rem, prefer_vision=use_vision_pages, vision_model=vision_model)
                        if res.status != "completed":
                            all_pages_vision_clean = False
                        ordered[idx] = res.text or ""
                        processed_pages = idx + 1
                        if progress_cb and (processed_pages % 2 == 0 or processed_pages == total_to_ocr):
                            progress_cb(processed_pages, total_to_ocr)
                else:
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = {
                            pool.submit(
                                _ocr_image,
                                img_bytes,
                                timeout=per_page_timeout,
                                prefer_vision=use_vision_pages,
                                vision_model=vision_model,
                            ): idx
                            for idx, img_bytes in enumerate(page_images)
                        }
                        done_cnt = 0
                        for fut in as_completed(futures):
                            idx = futures[fut]
                            done_cnt += 1
                            processed_pages = max(processed_pages, done_cnt)
                            try:
                                res = fut.result()
                                if res.status != "completed":
                                    all_pages_vision_clean = False
                                ordered[idx] = res.text or ""
                            except Exception:
                                all_pages_vision_clean = False
                                ordered[idx] = ""
                            if progress_cb and (done_cnt % 2 == 0 or done_cnt == total_to_ocr):
                                progress_cb(done_cnt, total_to_ocr)
                parts = [txt for txt in ordered if txt]
        except Exception:
            all_pages_vision_clean = False
            parts = []
            processed_pages = 0

    if not parts and not processed_pages and _tesseract_path():
        all_pages_vision_clean = False
        renderer = shutil.which("pdftoppm")
        if renderer:
            try:
                with tempfile.TemporaryDirectory(prefix="paper_ocr_") as directory:
                    source = Path(directory) / "input.pdf"
                    source.write_bytes(data)
                    for page in range(1, page_count + 1):
                        remaining = min(per_page_timeout, deadline - time.monotonic())
                        if remaining <= 0:
                            break
                        image_base = Path(directory) / "page"
                        subprocess.run([renderer, "-f", str(page), "-l", str(page), "-scale-to", "2200",
                                        "-singlefile", "-png", str(source), str(image_base)],
                                       capture_output=True, timeout=remaining, check=True)
                        remaining = min(per_page_timeout, deadline - time.monotonic())
                        if remaining <= 0:
                            break
                        page_result = _ocr_image(
                            image_base.with_suffix(".png").read_bytes(),
                            timeout=remaining,
                            prefer_vision=use_vision_pages,
                            vision_model=vision_model,
                        )
                        processed_pages = page
                        if page_result.text:
                            parts.append(page_result.text)
                        if progress_cb and (page % 3 == 0 or page == page_count):
                            progress_cb(page, page_count)
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            try:
                reader = _open_pdf(data)
                for page_idx, page in enumerate(reader.pages[:page_count], 1):
                    remaining = min(per_page_timeout, deadline - time.monotonic())
                    if remaining <= 0:
                        break
                    jpegs = _pdf_page_dct_images(page)
                    if not jpegs:
                        continue
                    processed_pages = page_idx
                    for img_bytes in jpegs:
                        remaining = min(per_page_timeout, deadline - time.monotonic())
                        if remaining <= 0:
                            break
                        page_result = _ocr_image(
                            img_bytes,
                            timeout=remaining,
                            prefer_vision=use_vision_pages,
                            vision_model=vision_model,
                        )
                        if page_result.text:
                            parts.append(page_result.text)
                    if progress_cb and (page_idx % 3 == 0 or page_idx == page_count):
                        progress_cb(page_idx, page_count)
            except (PdfReadError, PyPdfError, ValueError, KeyError, TypeError):
                return None
            if not processed_pages and not parts:
                return None
    if not parts:
        return ExtractionResult("failed", "", page_count, "ocr_failed", "스캔 PDF에서 텍스트를 읽지 못했습니다.")
    if all_pages_vision_clean and processed_pages >= page_count:
        return ExtractionResult("completed", "\n\n".join(parts), page_count, None, None)
    notice = (
        f"스캔 PDF {page_count}쪽 중 {processed_pages}쪽까지만 OCR 처리되었습니다. 원문과 대조해 주세요."
        if processed_pages < page_count
        else "OCR로 읽은 내용은 원문과 대조해 주세요."
    )
    return ExtractionResult("partial", "\n\n".join(parts), page_count, "ocr_low_quality", notice)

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
        raise UploadRejected(415, "unsupported_type", "허용 형식은 TXT, 텍스트 PDF, DOCX, HWPX, PNG, JPEG입니다.")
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

    if ext in {".docx", ".hwpx"}:
        if not data.startswith(b"PK\x03\x04"):
            raise UploadRejected(415, "magic_mismatch", "압축 문서 파일 형식이 아닙니다.")
        media = "application/hwp+zip" if ext == ".hwpx" else next(
            item for item in ALLOWED[ext] if item != "application/octet-stream"
        )
        return ValidatedFile(ext, media, None)
    if ext in IMAGE_TYPES:
        magic = b"\x89PNG\r\n\x1a\n" if ext == ".png" else b"\xff\xd8\xff"
        if not data.startswith(magic):
            raise UploadRejected(415, "magic_mismatch", "이미지 파일 형식이 일치하지 않습니다.")
        return ValidatedFile(ext, IMAGE_TYPES[ext], 1)

    if data.startswith(BINARY_MAGIC) or decode_text(data) is None:
        raise UploadRejected(415, "magic_mismatch", "텍스트 파일 형식이 아닙니다.")
    return ValidatedFile(".txt", "text/plain", None)


def _classify_length(text: str, page_count: int | None, min_chars: int) -> ExtractionResult:
    text = sanitize_pg_text(text)
    if len(text.strip()) < min_chars:
        return ExtractionResult("partial", text, page_count, "text_too_short",
                                f"추출된 텍스트가 {min_chars}자 미만입니다.")
    return ExtractionResult("completed", text, page_count)


def _overlaps_any_bbox(bx0: float, by0: float, bx1: float, by1: float, bboxes: list[tuple[float, float, float, float]]) -> bool:
    for tx0, ty0, tx1, ty1 in bboxes:
        if bx1 > tx0 + 2 and bx0 < tx1 - 2 and by1 > ty0 + 2 and by0 < ty1 - 2:
            return True
    return False


def _extract_pdf_structured(data: bytes, page_count: int) -> str | None:
    """Extract PDF text per page via fast 1-pass PyMuPDF, lazily running pdfplumber only on pages with tables."""
    if pymupdf is None:
        return None
    plumb_doc = None
    try:
        page_texts: list[str] = []
        with pymupdf.open(stream=data, filetype="pdf") as fitz_doc:
            total = min(page_count, len(fitz_doc))
            for idx in range(total):
                f_page = fitz_doc[idx]
                items: list[tuple[float, float, str]] = []
                table_bboxes: list[tuple[float, float, float, float]] = []

                has_table_drawings = pdfplumber is not None and len(f_page.get_drawings() or ()) >= 4
                if has_table_drawings:
                    if plumb_doc is None:
                        plumb_doc = pdfplumber.open(io.BytesIO(data))
                    if idx < len(plumb_doc.pages):
                        p_page = plumb_doc.pages[idx]
                        for tbl in p_page.find_tables() or ():
                            bbox = tuple(float(v) for v in tbl.bbox)
                            table_bboxes.append((bbox[0], bbox[1], bbox[2], bbox[3]))
                            rows_out: list[str] = []
                            for row in tbl.extract() or ():
                                formatted = _format_table_row([str(c or "") for c in row])
                                if formatted:
                                    rows_out.append(formatted)
                            if rows_out:
                                items.append((bbox[1], bbox[0], "\n".join(rows_out)))

                for blk in f_page.get_text("blocks", clip=pymupdf.INFINITE_RECT()) or ():
                    if len(blk) < 7 or int(blk[6]) != 0:
                        continue
                    x0, y0, x1, y1, raw_txt = float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3]), str(blk[4] or "")
                    if not raw_txt.strip() or (table_bboxes and _overlaps_any_bbox(x0, y0, x1, y1, table_bboxes)):
                        continue
                    raw_rows = [(ln.strip(), ln.endswith(" ")) for ln in raw_txt.splitlines()]
                    reflowed = "\n".join(_reflow_wrapped_lines(raw_rows)).strip()
                    if reflowed:
                        items.append((y0, x0, reflowed))

                items.sort(key=lambda item: (round(item[0], 1), round(item[1], 1)))
                page_body = "\n".join(text for _, _, text in items if text).strip()
                if page_body:
                    page_texts.append(page_body)
        joined = "\n\n".join(page_texts).strip()
        return joined or None
    except Exception:
        return None
    finally:
        if plumb_doc is not None:
            try:
                plumb_doc.close()
            except Exception:
                pass


def extract_text(
    data: bytes,
    extension: str,
    max_pages: int = 500,
    min_chars: int = 100,
    *,
    progress_cb: Callable[[int, int], None] | None = None,
    prefer_vision: bool = False,
    vision_model: str | None = None,
) -> ExtractionResult:
    if extension == ".txt":
        text = decode_text(data)
        if text is None:
            return ExtractionResult("failed", "", None, "decode_error", "텍스트 인코딩을 해석할 수 없습니다.")
        return _classify_length(text.replace("\r\n", "\n"), None, min_chars)

    if extension in IMAGE_TYPES:
        res = _ocr_image(data, prefer_vision=prefer_vision, vision_model=vision_model)
        return ExtractionResult(res.status, sanitize_pg_text(res.text), res.page_count, res.error, res.message)
    if extension in {".docx", ".hwpx"}:
        try:
            extracted = _hwpx_text(data) if extension == ".hwpx" else _docx_text(data)
            if not extracted.strip():
                return ExtractionResult("failed", "", None, "office_no_text", "문서에 추출할 본문이 없습니다.")
            return _classify_length(extracted, None, min_chars)
        except (BadZipFile, KeyError, ValueError, RuntimeError, NotImplementedError, ElementTree.ParseError):
            return ExtractionResult("failed", "", None, "office_invalid", "문서에서 텍스트를 읽을 수 없습니다.")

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
        structured_text = _extract_pdf_structured(data, page_count)
        if structured_text is not None and len(re.sub(r"\s+", "", structured_text)) >= max(min_chars, 60):
            text = structured_text
        else:
            parts = []
            for p in pages:
                try:
                    layout_txt = p.extract_text(extraction_mode="layout") or ""
                    parts.append(_normalize_layout_text(layout_txt))
                except Exception:
                    parts.append(p.extract_text() or "")
            pypdf_text = "\n\n".join(parts)
            if structured_text is not None and len(re.sub(r"\s+", "", structured_text)) >= len(re.sub(r"\s+", "", pypdf_text)) * 0.92:
                text = structured_text
            else:
                text = pypdf_text
    except (PdfReadError, PyPdfError, ValueError, KeyError, TypeError, AttributeError):
        return ExtractionResult("failed", "", None, "pdf_damaged", "PDF 파일이 손상되어 읽을 수 없습니다.")
    if not text.strip():
        scanned = _ocr_scanned_pdf(
            data,
            page_count,
            progress_cb=progress_cb,
            prefer_vision=prefer_vision,
            vision_model=vision_model,
        )
        if scanned is not None:
            return ExtractionResult(
                scanned.status,
                sanitize_pg_text(scanned.text),
                scanned.page_count,
                scanned.error,
                scanned.message,
            )
        return ExtractionResult("failed", "", page_count, "pdf_no_text",
                                "텍스트가 없는 이미지 전용 PDF입니다. OCR로 텍스트를 만든 뒤 다시 업로드하세요.")
    return _classify_length(text, page_count, min_chars)


class LegalXmlError(ValueError):
    """Raised when uploaded or raw legal XML fails basic structural parsing."""


@dataclass(frozen=True)
class LegalXmlInfo:
    root_tag: str
    source_type: str  # law | prec | unknown
    title: str | None
    element_count: int


_XML_TITLE_TAGS = {
    "law": ("법령명_한글", "법령명한글", "법령명"),
    "prec": ("사건명",),
}


def _first_xml_text(root: ElementTree.Element, tags: tuple[str, ...]) -> str | None:
    for tag in tags:
        node = root.find(f".//{tag}")
        if node is not None and (node.text or "").strip():
            return node.text.strip()
    return None


def parse_legal_xml(data: bytes) -> LegalXmlInfo:
    """Validate and extract top-level metadata from legal or precedent XML bytes."""
    if not data or not data.strip():
        raise LegalXmlError("empty_xml")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise LegalXmlError(f"xml_parse_error: line {exc.position[0]}") from None

    tag = root.tag
    if tag in ("법령", "Law") or root.find(".//기본정보") is not None:
        source = "law"
    elif tag in ("PrecService", "판례") or root.find(".//판례정보일련번호") is not None:
        source = "prec"
    else:
        source = "unknown"
    count = sum(1 for _ in root.iter())
    if count <= 1 and not (root.text or "").strip():
        raise LegalXmlError("xml_root_empty")
    return LegalXmlInfo(tag, source, _first_xml_text(root, _XML_TITLE_TAGS.get(source, ())), count)

