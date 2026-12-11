"""Contract-family standard DOCX template blueprints, OOXML builder, and Tracked-Changes renderer.

Generates official Korean standard contract layouts (.docx) per document family
(`표준근로계약서`, `주택임대차 표준계약서`, `상가건물임대차 표준계약서`, `표준가맹계약서`, etc.)
and converts them cleanly to A4 PDF via LibreOffice (`soffice --headless --convert-to pdf`).
"""
from __future__ import annotations

import io
import re
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence
from xml.sax.saxutils import escape


@dataclass(frozen=True)
class FamilyBlueprint:
    code: str
    title: str
    subtitle: str
    party_left: str
    party_right: str
    core_labels: tuple[str, ...]
    closing_line: str


STANDARD_DOCX_BLUEPRINTS: dict[str, FamilyBlueprint] = {
    "contract.employment": FamilyBlueprint(
        code="moel.employment_standard",
        title="표준근로계약서",
        subtitle="고용노동부 표준근로계약서 서식 기반 · 근로기준법 준거",
        party_left="사용자 (회사)",
        party_right="근로자",
        core_labels=("계약일", "근로개시일", "근무장소", "업무내용", "근로시간", "휴게시간", "주휴일", "임금", "연차유급휴가", "사회보험", "계약서 교부", "기타"),
        closing_line="위와 같이 근로계약을 체결하고, 계약서 2부를 작성하여 회사와 근로자가 각각 1부씩 보관한다.",
    ),
    "contract.lease.housing": FamilyBlueprint(
        code="moj.housing_lease_standard",
        title="주택임대차 표준계약서",
        subtitle="법무부·국토교통부 주택임대차 표준계약서 서식 기반 · 주택임대차보호법 준거",
        party_left="임대인 (갑)",
        party_right="임차인 (을)",
        core_labels=("소재지", "임대 범위", "보증금", "월차임", "계약금·잔금", "임대차기간", "인도일", "관리비"),
        closing_line="본 계약의 체결을 증명하기 위하여 계약서 2부를 작성하여 임대인과 임차인이 기명날인 후 각 1부씩 보관한다.",
    ),
    "contract.lease.commercial": FamilyBlueprint(
        code="ftc.commercial_lease_standard",
        title="상가건물임대차 표준계약서",
        subtitle="법무부·공정거래위원회 상가임대차 표준서식 기반 · 상가임대차보호법 준거",
        party_left="임대인 (갑)",
        party_right="임차인 (을)",
        core_labels=("점포 소재지", "임대 면적", "보증금", "월차임", "임대차기간", "권리금 회수", "관리비", "원상복구"),
        closing_line="본 상가건물 임대차계약의 성립을 증명하기 위하여 2부를 작성하고 기명날인 후 각 1부씩 보관한다.",
    ),
    "contract.loan": FamilyBlueprint(
        code="fsc.loan_standard",
        title="금전소비대차(차용) 표준계약서",
        subtitle="이자제한법·민법·여신 표준약정 기준",
        party_left="대여인·채권자 (갑)",
        party_right="차용인·채무자 (을)",
        core_labels=("차용 원금", "교부 일자", "변제 기일", "약정 이자율", "연체 이자율", "변제 방법", "변제 계좌"),
        closing_line="위 금전을 틀림없이 차용하였음을 확인하고 후일 증거로 본 계약서 2부를 작성하여 각 1부씩 보관한다.",
    ),
    "contract.service": FamilyBlueprint(
        code="ftc.service_standard",
        title="표준 용역·업무위탁 계약서",
        subtitle="공정위·과기정통부 표준도급·SW용역 기준 · 하도급법 준거",
        party_left="발주자·위탁자 (갑)",
        party_right="수급인·수행자 (을)",
        core_labels=("용역명", "계약 기간", "과업 범위", "계약 대금", "지급 조건", "검수 기준", "지체상금", "지식재산권"),
        closing_line="본 용역계약의 체결을 증명하기 위하여 2부를 작성하여 갑과 을이 서명날인 후 각 1부씩 보관한다.",
    ),
    "contract.sale": FamilyBlueprint(
        code="ftc.sale_standard",
        title="표준 매매·물품공급 계약서",
        subtitle="민법·대규모유통업법 표준매매 기준",
        party_left="매도인·공급자 (갑)",
        party_right="매수인·구매자 (을)",
        core_labels=("목적물", "매매 대금", "계약금·중도금·잔금", "인도·납품일", "인도 장소", "하자담보책임"),
        closing_line="본 매매계약의 성립을 증명하기 위하여 계약서 2부를 작성하고 기명날인 후 각 1부씩 보관한다.",
    ),
    "contract.nda": FamilyBlueprint(
        code="mss.nda_standard",
        title="비밀유지(NDA) 표준약정서",
        subtitle="중소벤처기업부·공정위 기술비밀 보호 표준서식",
        party_left="정보제공자 (갑)",
        party_right="정보수령자 (을)",
        core_labels=("계약 목적", "비밀정보 범위", "보호 기간", "예외 사유", "반환·파기 의무", "손해배상 범위"),
        closing_line="본 비밀유지약정의 성립을 증명하기 위하여 2부를 작성하여 기명날인 후 각 1부씩 보관한다.",
    ),
    "contract.franchise_agency": FamilyBlueprint(
        code="ftc.franchise_standard",
        title="표준가맹(대리점)계약서",
        subtitle="공정거래위원회 표준가맹계약서 기준 · 가맹사업법 준거",
        party_left="가맹본부·본사 (갑)",
        party_right="가맹점사업자 (을)",
        core_labels=("영업표지·업종", "정보공개서 제공일", "가맹금·로열티", "영업지역", "계약 기간", "점포환경개선", "해지 절차"),
        closing_line="가맹사업법 규정을 준수하여 본 계약서 2부를 작성하고 기명날인 후 각 1부씩 교부·보관한다.",
    ),
    "contract.ip_creative": FamilyBlueprint(
        code="mcst.ip_creative_standard",
        title="문화예술·지식재산권 표준계약서",
        subtitle="문화체육관광부 표준계약서 기준 · 저작권법 준거",
        party_left="제작사·이용자 (갑)",
        party_right="창작자·저작권자 (을)",
        core_labels=("대상 저작물", "계약 기간", "저작료·수익배분", "정산 주기", "권리 귀속 범위", "저작인격권", "2차적저작물"),
        closing_line="본 계약의 체결을 증명하기 위하여 2부를 작성하여 양 당사자가 서명날인 후 각 1부씩 보관한다.",
    ),
    "contract.invest_partner": FamilyBlueprint(
        code="mss.invest_partner_standard",
        title="투자·동업 표준계약서",
        subtitle="벤처투자·민법 조합 표준기준 준거",
        party_left="투자자·제1조합원 (갑)",
        party_right="회사·이해관계인·동업자 (을)",
        core_labels=("투자·출자 금액", "단가·지분율", "자금 용도", "손익 배분", "보고·정산 주기", "우선매수·동반매도", "책임 한도"),
        closing_line="본 계약의 성립을 증명하기 위하여 계약서 2부를 작성하고 기명날인 후 각 1부씩 보관한다.",
    ),
    "contract.settlement": FamilyBlueprint(
        code="civil.settlement_standard",
        title="표준 합의·화해 계약서",
        subtitle="민법 화해 계약 및 손해배상 정산 표준서식",
        party_left="합의인(가해·지급측) (갑)",
        party_right="합의인(피해·수령측) (을)",
        core_labels=("대상 사건", "합의금·배상액", "지급 기한·계좌", "지연 손해금", "청구 포기 범위", "비밀유지"),
        closing_line="양 당사자는 본 합의 내용을 자유로운 의사로 수락하며 2부를 작성하여 기명날인 후 각 1부씩 보관한다.",
    ),
    "terms.service": FamilyBlueprint(
        code="ftc.terms_service_standard",
        title="서비스 이용 표준약관",
        subtitle="공정거래위원회·약관규제법·전자상거래법 준거",
        party_left="사업자 (회사)",
        party_right="이용자 (회원)",
        core_labels=("사업자 정보", "적용 서비스", "계약 해지·탈퇴", "청약철회·환불", "자동결제 고지", "면책 제한", "분쟁 관할"),
        closing_line="본 약관은 관계 법령 및 약관의 규제에 관한 법률을 준수하여 공지·시행한다.",
    ),
    "terms.consumer_life": FamilyBlueprint(
        code="ftc.terms_consumer_life",
        title="소비자·할부·구독 표준계약서",
        subtitle="할부거래법·방문판매법·소비자기본법 준거",
        party_left="사업자·판매자 (갑)",
        party_right="소비자·회원 (을)",
        core_labels=("상품·서비스명", "총 결제금액", "계약 기간", "청약철회 기한", "중도 해지 위약금", "반환·환급 기한"),
        closing_line="소비자는 계약 체결 전 중요 조건 및 청약철회 안내를 교부받고 서명날인한다.",
    ),
    "terms.insurance": FamilyBlueprint(
        code="fss.insurance_terms_standard",
        title="보험·금융거래 표준약관 요약",
        subtitle="상법·금융소비자보호법·표준약관 준거",
        party_left="보험자·금융회사 (갑)",
        party_right="계약자·소비자 (을)",
        core_labels=("상품명", "보험기간", "납입 보험료", "주요 보장내용", "면책·청구 제한", "소멸시효·해지환급"),
        closing_line="회사는 약관 교부 및 중요 내용 설명의무를 이행하고 관계 법령 기준에 따라 계약을 유지한다.",
    ),
}

DEFAULT_BLUEPRINT = FamilyBlueprint(
    code="common.contract_standard",
    title="표준 계약서",
    subtitle="CHECKON 대한민국 법령·표준계약서 Playbook 기준 정렬본",
    party_left="갑 (제1당사자)",
    party_right="을 (제2당사자)",
    core_labels=("계약일", "계약 목적", "계약 기간", "계약 금액", "지급 조건", "분쟁 해결"),
    closing_line="본 계약의 성립을 증명하기 위하여 계약서 2부를 작성하여 양 당사자가 기명날인 후 각 1부씩 보관한다.",
)


def resolve_family_blueprint(doc_type_id: str | None, doc_type_name: str = "") -> FamilyBlueprint:
    key = (doc_type_id or "").strip()
    if key in STANDARD_DOCX_BLUEPRINTS:
        return STANDARD_DOCX_BLUEPRINTS[key]
    if key == "contract.lease":
        return STANDARD_DOCX_BLUEPRINTS["contract.lease.housing"]
    if key == "terms":
        return STANDARD_DOCX_BLUEPRINTS["terms.service"]
    name_l = (doc_type_name or "").lower()
    if "근로" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.employment"]
    if "상가" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.lease.commercial"]
    if "주택" in name_l or "전세" in name_l or "임대차" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.lease.housing"]
    if "가맹" in name_l or "대리점" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.franchise_agency"]
    if "차용" in name_l or "금전" in name_l or "대출" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.loan"]
    if "용역" in name_l or "도급" in name_l or "하도급" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.service"]
    if "비밀" in name_l or "nda" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.nda"]
    if "창작" in name_l or "저작권" in name_l or "웹툰" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.ip_creative"]
    if "투자" in name_l or "동업" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.invest_partner"]
    if "합의" in name_l or "화해" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.settlement"]
    if "매매" in name_l or "공급" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["contract.sale"]
    if "보험" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["terms.insurance"]
    if "할부" in name_l or "구독" in name_l or "회원권" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["terms.consumer_life"]
    if "약관" in name_l:
        return STANDARD_DOCX_BLUEPRINTS["terms.service"]
    return DEFAULT_BLUEPRINT


# ---------------------------------------------------------------------------
# Lightweight Pure-Python OOXML (.docx) Document Assembler
# ---------------------------------------------------------------------------

_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>
</Types>"""

_ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOCUMENT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>
</Relationships>"""

_STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Malgun Gothic" w:eastAsia="Malgun Gothic" w:hAnsi="Malgun Gothic" w:cs="Malgun Gothic"/>
        <w:color w:val="111827"/>
        <w:sz w:val="18"/>
        <w:szCs w:val="18"/>
      </w:rPr>
    </w:rPrDefault>
    <w:pPrDefault>
      <w:pPr>
        <w:spacing w:before="0" w:after="40" w:line="265" w:lineRule="auto"/>
      </w:pPr>
    </w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
  </w:style>
</w:styles>"""

_FOOTER_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:p>
    <w:pPr><w:jc w:val="center"/><w:spacing w:before="0" w:after="0"/></w:pPr>
    <w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="16"/></w:rPr><w:t xml:space="preserve">- </w:t></w:r>
    <w:fldSimple w:instr="PAGE"/>
    <w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="16"/></w:rPr><w:t xml:space="preserve"> -</w:t></w:r>
  </w:p>
</w:ftr>"""


def _w_run(
    text: str,
    *,
    bold: bool = False,
    strike: bool = False,
    color: str = "111827",
    size_half_pt: int = 18,
    highlight_fill: str | None = None,
) -> str:
    if not text:
        return ""
    parts = [
        '<w:rPr>',
        '<w:rFonts w:ascii="Malgun Gothic" w:eastAsia="Malgun Gothic" w:hAnsi="Malgun Gothic" w:cs="Malgun Gothic"/>',
        f'<w:color w:val="{color}"/>',
        f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/>',
    ]
    if bold:
        parts.append("<w:b/><w:bCs/>")
    if strike:
        parts.append("<w:strike/>")
    if highlight_fill:
        parts.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{highlight_fill}"/>')
    parts.append("</w:rPr>")
    safe = escape(text)
    return f'<w:r>{"".join(parts)}<w:t xml:space="preserve">{safe}</w:t></w:r>'


def _w_para(
    runs_xml: str,
    *,
    align: str = "left",
    before: int = 20,
    after: int = 50,
    line: int = 265,
    keep_next: bool = False,
    left_indent: int = 0,
    hanging: int = 0,
    shading: str | None = None,
    border_left: str | None = None,
) -> str:
    ppr = [f'<w:jc w:val="{align}"/>', f'<w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="auto"/>']
    if keep_next:
        ppr.append("<w:keepNext/>")
    if left_indent or hanging:
        ppr.append(f'<w:ind w:left="{left_indent}" w:hanging="{hanging}"/>')
    if shading:
        ppr.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{shading}"/>')
    if border_left:
        ppr.append(f'<w:pBdr><w:left w:val="single" w:sz="18" w:space="6" w:color="{border_left}"/></w:pBdr>')
    return f'<w:p><w:pPr>{"".join(ppr)}</w:pPr>{runs_xml}</w:p>'


def _w_table(
    rows_cells: Sequence[Sequence[dict[str, Any]]],
    *,
    col_widths_dxa: Sequence[int],
    border_color: str = "94A3B8",
    pad_v: int = 75,
    pad_h: int = 115,
) -> str:
    total_w = sum(col_widths_dxa)
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in col_widths_dxa)
    tbl_pr = (
        f'<w:tblPr>'
        f'<w:tblW w:w="{total_w}" w:type="dxa"/>'
        f'<w:tblLayout w:type="fixed"/>'
        f'<w:tblBorders>'
        f'<w:top w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        f'<w:left w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        f'<w:bottom w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        f'<w:right w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="{border_color}"/>'
        f'</w:tblBorders>'
        f'<w:tblCellMar>'
        f'<w:top w:w="{pad_v}" w:type="dxa"/><w:left w:w="{pad_h}" w:type="dxa"/>'
        f'<w:bottom w:w="{pad_v}" w:type="dxa"/><w:right w:w="{pad_h}" w:type="dxa"/>'
        f'</w:tblCellMar>'
        f'</w:tblPr>'
    )
    tr_list: list[str] = []
    for r_idx, row in enumerate(rows_cells):
        tc_list: list[str] = []
        is_header = bool(row and row[0].get("is_header"))
        tr_pr = "<w:trPr><w:cantSplit/>" + ("<w:tblHeader/>" if is_header else "") + "</w:trPr>"
        for c_idx, cell in enumerate(row):
            w = col_widths_dxa[c_idx] if c_idx < len(col_widths_dxa) else col_widths_dxa[-1]
            fill = cell.get("fill")
            valign = cell.get("valign", "center")
            tc_pr = [f'<w:tcW w:w="{w}" w:type="dxa"/>', f'<w:vAlign w:val="{valign}"/>']
            if fill:
                tc_pr.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>')
            paras_xml = cell.get("paras_xml") or _w_para("", before=0, after=0)
            tc_list.append(f'<w:tc><w:tcPr>{"".join(tc_pr)}</w:tcPr>{paras_xml}</w:tc>')
        tr_list.append(f'<w:tr>{tr_pr}{"".join(tc_list)}</w:tr>')
    return f'<w:tbl>{tbl_pr}<w:tblGrid>{grid}</w:tblGrid>{"".join(tr_list)}</w:tbl>'


def _package_docx(body_xml: str) -> bytes:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<w:body>"
        f"{body_xml}"
        '<w:sectPr>'
        '<w:footerReference w:type="default" r:id="rId2"/>'
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="720" w:right="820" w:bottom="720" w:left="820" w:header="400" w:footer="400" w:gutter="0"/>'
        "</w:sectPr>"
        "</w:body>"
        "</w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML.encode("utf-8"))
        zf.writestr("_rels/.rels", _ROOT_RELS_XML.encode("utf-8"))
        zf.writestr("word/_rels/document.xml.rels", _DOCUMENT_RELS_XML.encode("utf-8"))
        zf.writestr("word/styles.xml", _STYLES_XML.encode("utf-8"))
        zf.writestr("word/footer1.xml", _FOOTER_XML.encode("utf-8"))
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
    return buf.getvalue()


def convert_docx_bytes_to_pdf(docx_bytes: bytes, soffice_bin: str) -> bytes | None:
    """Convert generated OOXML .docx bytes to A4 PDF using LibreOffice headless."""
    if not docx_bytes or not soffice_bin:
        return None
    with tempfile.TemporaryDirectory(prefix="checkon_tpl_") as tmpdir:
        tmp_path = Path(tmpdir)
        in_docx = tmp_path / "template.docx"
        profile_dir = tmp_path / "lo_profile"
        profile_dir.mkdir(exist_ok=True)
        in_docx.write_bytes(docx_bytes)
        try:
            proc = subprocess.run(
                [
                    soffice_bin,
                    "--headless",
                    "--norestore",
                    "--nofirststartwizard",
                    "--nodefault",
                    "--nolockcheck",
                    f"-env:UserInstallation={profile_dir.as_uri()}",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(tmp_path),
                    str(in_docx),
                ],
                capture_output=True,
                text=True,
                timeout=45,
            )
        except Exception:
            return None
        out_pdf = tmp_path / "template.pdf"
        if proc.returncode != 0 or not out_pdf.is_file():
            return None
        return out_pdf.read_bytes()


# ---------------------------------------------------------------------------
# Structured Contract Parser -> Standard Family Slot Binder
# ---------------------------------------------------------------------------

_NOISE_META_RE = re.compile(
    r"(?:테스트용|가상\s*정보|가상\s*사례|예시용|견본|"
    r"(?:^|[\s·/|(])샘플(?:\s*문서|\s*데이터|\s*양식|\s*예시|\s*사례|$|[\s·/|)])|"
    r"실제\s*체결\s*금지|실제\s*계약에\s*사용하지\s*마세요)"
)


def _extract_structured_sections(
    revised_document: str,
    blueprint: FamilyBlueprint,
) -> dict[str, Any]:
    """Parse revised contract text cleanly into title, preamble, parties, kv_rows, clauses, specials, closing."""
    lines = [ln.rstrip() for ln in revised_document.splitlines()]
    n = len(lines)
    title = blueprint.title
    preamble_lines: list[str] = []
    party_blocks: list[tuple[str, list[str]]] = []
    kv_section_title = ""
    kv_rows: list[tuple[str, str]] = []
    general_clauses: list[tuple[str, list[str]]] = []
    special_clauses: list[tuple[str, list[str]]] = []
    closing_lines: list[str] = []
    closing_date = ""
    sig_blocks: list[tuple[str, list[str]]] = []

    i = 0
    while i < n and not lines[i].strip():
        i += 1
    if i < n:
        first = lines[i].strip()
        if len(first) <= 44 and re.search(r"(?:계약서|약정서|차용증|합의서|이용\s*약관|약관|확인서)", first) and not first.endswith("."):
            title = re.sub(r"\s*[-·/|]?\s*(?:테스트용|가상\s*정보).*", "", first).strip() or blueprint.title
            i += 1

    # Helper patterns
    re_party_hdr = re.compile(
        r"^(?:사용자|근로자|임대인|임차인|대여인|차용인|채권자|채무자|매도인|매수인|위탁자|수급인|수탁자|발주자|가맹본부|가맹점주|투자자|동업자|합의인|제\s*\d+\s*동업자|갑|을|병)"
        r"(?:\s*\([^)\n]{1,18}\))?\s*$"
    )
    re_kv_numbered = re.compile(r"^(\d{1,2}\.\s*[^:\n]{1,24}?)\s*[:：|｜]\s*(.*)$")
    re_kv_spaced_known = re.compile(
        r"^(\d{1,2}\.\s*(?:계약일|근로개시일|근무장소|업무내용|근로시간|휴게시간|주휴일|임금|연차유급휴가|사회보험|계약서\s*교부|기타|"
        r"소재지|임대\s*범위|보증금|월차임|임대차기간|인도일|관리비|차용\s*원금|변제\s*기일|이자율|영업지역|계약\s*기간))\s+(.+)$"
    )
    re_kv_label_only = re.compile(
        r"^(\d{1,2}\.\s*(?:계약일|근로개시일|근무장소|업무내용|근로시간|휴게시간|주휴일|임금|연차유급휴가|사회보험|계약서\s*교부|기타|"
        r"소재지|임대\s*범위|보증금|월차임|임대차기간|인도일|관리비|차용\s*원금|변제\s*기일|이자율|영업지역|계약\s*기간))\s*$"
    )
    re_pipe = re.compile(r"^([^|\n]{1,28})\s*[|｜ㅣ]\s*(.+)$")
    re_sig_trigger = re.compile(
        r"^(?:위와\s*같이|이를\s*증명하기\s*위하|본\s*계약(?:의|서)?\s*(?:성립|체결)을\s*증명|당사자는\s*(?:위|본)\s*계약|계약\s*당사자는\s*위)"
    )
    re_special_hdr = re.compile(r"^(?:특약\s*사항|특약|추가\s*보완\s*특약|\d{1,2}\.\s*추가\s*보완\s*특약|제\s*\d+\s*조\s*\(추가\s*보완\s*특약\))$")
    re_article_hdr = re.compile(r"^(제\s*\d+\s*조(?:\s*\([^)]+\))?|\d{1,2}\.\s+당사자.*|\d{1,2}\.\s+계약\s*당사자.*)$")
    re_section_num_hdr = re.compile(r"^(\d{1,2}\.\s+\S.{1,34})$")
    re_clause_start = re.compile(r"^(?:제\s*\d+\s*조|[①-⑮]|\d+\)|\(\d+\)|•|▪|-)")

    def _looks_like_split_kv_label(ln: str) -> bool:
        t = ln.strip()
        if not (2 <= len(t) <= 16) or t.endswith((".", "다", "함", "음", "요", "?", "!")):
            return False
        if re_party_hdr.match(t) or re_sig_trigger.match(t) or re_special_hdr.match(t) or re_section_num_hdr.match(t):
            return False
        if re.search(r"(?:\d{4}\s*년|\d{1,3}(?:,\d{3})*\s*원|^(?:\d+\)|\(\d+\)|[①-⑮]))", t):
            return False
        return True

    in_special = False
    in_closing = False
    in_kv_block = False
    seen_core = False

    def _clean_party_kv_list(raw_lines: list[str]) -> list[str]:
        out: list[str] = []
        idx2 = 0
        while idx2 < len(raw_lines):
            s = raw_lines[idx2].strip()
            if not s or _NOISE_META_RE.search(s):
                idx2 += 1
                continue
            if re.match(r"^(?:상호(?:\([^)]+\))?|성명|대표자|사업장\s*주소|주소|소재지|연락처|전화번호|사업자등록번호)\s*[:·]?\s*$", s) and idx2 + 1 < len(raw_lines):
                out.append(f"{s.rstrip(':· ')}: {raw_lines[idx2 + 1].strip()}")
                idx2 += 2
            else:
                out.append(s)
                idx2 += 1
        return out

    while i < n:
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if _NOISE_META_RE.search(s) or re.match(r"^\d{1,2}$", s):
            i += 1
            continue

        # Closing / signatures
        if in_closing or (i >= int(n * 0.55) and re_sig_trigger.match(s)):
            in_closing = True
            if re.match(r"^\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일\s*$", s):
                closing_date = s
                i += 1
                continue
            if re_party_hdr.match(s) or re.search(r"서명\s*\(?또는\s*날인\)?", s):
                # Consume party signature blocks at tail
                if re_party_hdr.match(s):
                    hdr = s
                    j = i + 1
                    sub_items: list[str] = []
                    while j < n:
                        ns = lines[j].strip()
                        if re_party_hdr.match(ns) or re.match(r"^\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일", ns):
                            break
                        if ns and not _NOISE_META_RE.search(ns):
                            sub_items.append(ns)
                        j += 1
                    sig_blocks.append((hdr, _clean_party_kv_list(sub_items)))
                    i = j
                    continue
            closing_lines.append(s)
            i += 1
            continue

        # Closing date without trigger word
        if i >= int(n * 0.65) and re.match(r"^\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일\s*$", s):
            closing_date = s
            in_closing = True
            i += 1
            continue

        # Party definition block near top
        if not seen_core and re.match(r"^\d{1,2}\.\s*(?:계약\s*)?당사자", s):
            i += 1
            continue
        if not seen_core and re_party_hdr.match(s):
            hdr = s
            j = i + 1
            sub_lines: list[str] = []
            while j < n:
                ns = lines[j].strip()
                if not ns:
                    j += 1
                    if len(sub_lines) >= 2:
                        break
                    continue
                if re_party_hdr.match(ns) or re_kv_numbered.match(ns) or re_article_hdr.match(ns):
                    break
                sub_lines.append(ns)
                j += 1
            party_blocks.append((hdr, _clean_party_kv_list(sub_lines)))
            i = j
            continue

        # Special clauses / riders header (preserve explicit numbered title like '4. 추가 보완 특약')
        if re_special_hdr.match(s):
            in_special = True
            in_kv_block = False
            seen_core = True
            if re.match(r"^(?:\d{1,2}\.|제\s*\d+\s*조)", s):
                special_clauses.append((s, []))
            i += 1
            continue

        # Numbered non-clause section title: check if followed by split-line Label\nValue table rows (e.g., '2. 차용금의 내용')
        if not in_special and re_section_num_hdr.match(s) and not re_kv_numbered.match(s) and not re_kv_spaced_known.match(s) and not re_kv_label_only.match(s):
            nxt_nonempty = next((lines[k].strip() for k in range(i + 1, min(n, i + 4)) if lines[k].strip()), "")
            if not kv_rows and _looks_like_split_kv_label(nxt_nonempty):
                kv_section_title = s
                in_kv_block = True
                seen_core = True
                i += 1
                continue
            in_kv_block = False
            seen_core = True
            general_clauses.append((s, []))
            i += 1
            continue

        # Unnumbered split-line Label\nValue inside an explicit KV table section (e.g. '차용원금\n금 일천만 원정')
        if in_kv_block and not in_special and _looks_like_split_kv_label(s):
            j = i + 1
            val_lines: list[str] = []
            while j < n:
                ns = lines[j].strip()
                if not ns:
                    j += 1
                    continue
                if re_section_num_hdr.match(ns) or re_special_hdr.match(ns) or re_sig_trigger.match(ns) or re_clause_start.match(ns) or (val_lines and _looks_like_split_kv_label(ns)):
                    break
                val_lines.append(ns)
                j += 1
            if val_lines:
                kv_rows.append((s, "\n".join(val_lines)))
                i = j
                continue
            in_kv_block = False

        # Key-value numbered row ('2. 계약일 | 2026년...' or '2. 계약일 2026년...' or '6. 근로시간\n• ...')
        m_pipe = re_pipe.match(s)
        m_kv = re_kv_numbered.match(s) or re_kv_spaced_known.match(s)
        m_kv_lbl = None if (m_pipe or m_kv) else re_kv_label_only.match(s)
        if not in_special and (m_pipe or m_kv or m_kv_lbl) and not re_article_hdr.match(s):
            seen_core = True
            if m_pipe:
                k, v = m_pipe.group(1).strip(), m_pipe.group(2).strip()
            elif m_kv:
                k, v = m_kv.group(1).strip(), m_kv.group(2).strip()
            else:
                k, v = m_kv_lbl.group(1).strip(), ""  # type: ignore[union-attr]
            # Absorb bullet sublines ('• ...') belonging to this KV row
            j = i + 1
            val_lines = [v] if v else []
            while j < n:
                ns = lines[j].strip()
                if not ns:
                    break
                if re.match(r"^[•▪◦●*-]\s+", ns) or (not val_lines and not re_kv_label_only.match(ns) and not re_kv_numbered.match(ns)):
                    val_lines.append(ns)
                    j += 1
                else:
                    break
            kv_rows.append((k, "\n".join(val_lines) or "-"))
            i = j
            continue

        # Pre-body intro sentence
        if not seen_core and not party_blocks and not re_clause_start.match(s) and len(preamble_lines) < 3:
            preamble_lines.append(s)
            i += 1
            continue

        seen_core = True
        target = special_clauses if in_special else general_clauses
        if re.match(r"^제\s*\d+\s*조(?:\s*\([^)]+\))?$", s):
            heading = s
            body_lines: list[str] = []
            j = i + 1
            while j < n:
                ns = lines[j].strip()
                if not ns:
                    j += 1
                    continue
                if re.match(r"^제\s*\d+\s*조", ns) or re_special_hdr.match(ns) or re_sig_trigger.match(ns):
                    break
                body_lines.append(ns)
                j += 1
            target.append((heading, body_lines))
            i = j
            continue

        # Single article or bullet/numbered subclause
        if re.match(r"^(?:[①-⑮]|\d+\)|\(\d+\))\s+", s):
            if target and not target[-1][0]:
                target[-1][1].append(s)
            else:
                target.append(("", [s]))
        else:
            if target and target[-1][0] and not target[-1][1]:
                target[-1][1].append(s)
            else:
                target.append(("", [s]))
        i += 1

    # Merge stray label-less short numbered lines (`2. 계약일` followed by value line)
    return {
        "title": title,
        "preamble": " ".join(preamble_lines),
        "party_blocks": party_blocks,
        "kv_section_title": kv_section_title,
        "kv_rows": kv_rows,
        "general_clauses": general_clauses,
        "special_clauses": special_clauses,
        "closing_lines": closing_lines,
        "closing_date": closing_date,
        "sig_blocks": sig_blocks,
    }


def _enrich_kv_rows_with_summary_slots(
    kv_rows: list[tuple[str, str]],
    summary_rows: Sequence[Mapping[str, Any]],
    blueprint: FamilyBlueprint,
) -> list[tuple[str, str]]:
    """Use summary_box slot values for empty blueprint keys while preserving every existing contract condition row."""
    merged = list(kv_rows)
    seen_labels = [re.sub(r"^\d+\.\s*", "", k).strip() for k, _ in merged]
    for sr in summary_rows:
        lbl = str(sr.get("label") or "").strip()
        val = str(sr.get("value") or "").strip()
        status = str(sr.get("status") or "")
        if not lbl or not val or status == "missing":
            continue
        if any(lbl in sl or sl in lbl for sl in seen_labels):
            continue
        if len(merged) < len(blueprint.core_labels) + 4 and len(val) <= 120:
            merged.append((lbl, val))
            seen_labels.append(lbl)
    return merged


def _build_standard_clean_body(
    revised_document: str,
    *,
    doc_type_id: str | None = None,
    doc_type_name: str = "계약서",
    summary_rows: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Render standard contract body XML without outer OOXML package."""
    bp = resolve_family_blueprint(doc_type_id, doc_type_name)
    parsed = _extract_structured_sections(revised_document, bp)
    total_w = 10206  # A4 210mm (11906) - 2*820 margins (~180mm usable)

    blocks: list[str] = []
    # Title + subtitle
    blocks.append(_w_para(_w_run(parsed["title"], bold=True, size_half_pt=32, color="0F172A"), align="center", before=10, after=20))
    blocks.append(_w_para(_w_run(bp.subtitle, size_half_pt=15, color="64748B"), align="center", before=0, after=70))

    if parsed["preamble"]:
        blocks.append(_w_para(_w_run(parsed["preamble"], size_half_pt=17, color="111827"), before=10, after=60))

    # Party box table (2-column grid)
    party_blocks = parsed["party_blocks"]
    left_hdr = party_blocks[0][0] if len(party_blocks) >= 1 else bp.party_left
    left_lines = party_blocks[0][1] if len(party_blocks) >= 1 else ["상호/성명: (계약서 원문 참고)", "주소: (계약서 원문 참고)"]
    right_hdr = party_blocks[1][0] if len(party_blocks) >= 2 else bp.party_right
    right_lines = party_blocks[1][1] if len(party_blocks) >= 2 else ["성명/상호: (계약서 원문 참고)", "주소: (계약서 원문 참고)"]

    blocks.append(
        _w_para(_w_run("1. 당사자(계약 주체)의 표시", bold=True, size_half_pt=19, color="0F172A"), before=20, after=30, keep_next=True)
    )
    party_rows = [
        [
            {"is_header": True, "fill": "F1F5F9", "paras_xml": _w_para(_w_run(left_hdr, bold=True, size_half_pt=16, color="1E293B"), before=0, after=0)},
            {"is_header": True, "fill": "F1F5F9", "paras_xml": _w_para(_w_run(right_hdr, bold=True, size_half_pt=16, color="1E293B"), before=0, after=0)},
        ],
        [
            {"fill": None, "valign": "top", "paras_xml": "".join(_w_para(_w_run(ln, size_half_pt=16), before=6, after=12, line=230) for ln in left_lines)},
            {"fill": None, "valign": "top", "paras_xml": "".join(_w_para(_w_run(ln, size_half_pt=16), before=6, after=12, line=230) for ln in right_lines)},
        ],
    ]
    blocks.append(_w_table(party_rows, col_widths_dxa=[total_w // 2, total_w - total_w // 2], pad_v=42, pad_h=105))
    blocks.append(_w_para("", before=0, after=25))

    # Core structured key-value conditions table
    core_rows = _enrich_kv_rows_with_summary_slots(parsed["kv_rows"], summary_rows, bp)
    if core_rows:
        if parsed.get("kv_section_title"):
            blocks.append(
                _w_para(_w_run(parsed["kv_section_title"], bold=True, size_half_pt=19, color="0F172A"), before=30, after=30, keep_next=True)
            )
        kv_tbl_rows: list[list[dict[str, Any]]] = []
        for k, v in core_rows:
            val_paras = "".join(
                _w_para(_w_run(ln, size_half_pt=16), before=4, after=10, line=225)
                for ln in (v.splitlines() or ["-"])
            )
            kv_tbl_rows.append([
                {"fill": "F8FAFC", "paras_xml": _w_para(_w_run(k, bold=True, size_half_pt=16, color="1E293B"), before=4, after=10, line=225)},
                {"fill": None, "paras_xml": val_paras},
            ])
        blocks.append(_w_table(kv_tbl_rows, col_widths_dxa=[2450, total_w - 2450], pad_v=36, pad_h=100))
        blocks.append(_w_para("", before=0, after=35))

    # General clauses
    for heading, body_lines in parsed["general_clauses"]:
        if heading:
            blocks.append(_w_para(_w_run(heading, bold=True, size_half_pt=18, color="0F172A"), before=50, after=20, keep_next=True))
        for ln in body_lines:
            is_sub = bool(re.match(r"^(?:[①-⑮]|\d+\)|\(\d+\)|•)\s+", ln))
            blocks.append(
                _w_para(
                    _w_run(ln, size_half_pt=16),
                    before=6,
                    after=22,
                    line=235,
                    left_indent=240 if is_sub else 0,
                    hanging=220 if is_sub else 0,
                )
            )

    # Special clauses / supplemented protective articles
    if parsed["special_clauses"]:
        if not parsed["special_clauses"][0][0]:
            blocks.append(_w_para(_w_run("특약사항 및 보완 조항", bold=True, size_half_pt=18, color="0F172A"), before=55, after=25, keep_next=True))
        for heading, body_lines in parsed["special_clauses"]:
            if heading:
                blocks.append(_w_para(_w_run(heading, bold=True, size_half_pt=17, color="1E293B"), before=35, after=18, keep_next=True))
            for ln in body_lines:
                is_sub = bool(re.match(r"^(?:[①-⑮]|\d+\)|\(\d+\)|•)\s+", ln))
                blocks.append(
                    _w_para(
                        _w_run(ln, size_half_pt=16),
                        before=6,
                        after=22,
                        line=235,
                        left_indent=240 if is_sub else 0,
                        hanging=220 if is_sub else 0,
                    )
                )

    # Closing + Date + Signature grid kept strictly together so signature box is never orphaned!
    closing_text = " ".join(parsed["closing_lines"]).strip() or bp.closing_line
    blocks.append(_w_para(_w_run(closing_text, size_half_pt=16), before=55, after=28, keep_next=True))
    date_str = parsed["closing_date"] or "202   년     월     일"
    blocks.append(_w_para(_w_run(date_str, size_half_pt=17, color="0F172A"), align="center", before=12, after=40, keep_next=True))

    sig_blocks = parsed["sig_blocks"]
    s_left_hdr = sig_blocks[0][0] if len(sig_blocks) >= 1 else left_hdr
    s_left_lines = sig_blocks[0][1] if len(sig_blocks) >= 1 else [ln for ln in left_lines[:2]] + ["서명(또는 날인): _______________________"]
    s_right_hdr = sig_blocks[1][0] if len(sig_blocks) >= 2 else right_hdr
    s_right_lines = sig_blocks[1][1] if len(sig_blocks) >= 2 else [ln for ln in right_lines[:2]] + ["서명(또는 날인): _______________________"]
    if not any("서명" in x or "날인" in x for x in s_left_lines):
        s_left_lines.append("서명(또는 날인): _______________________")
    if not any("서명" in x or "날인" in x for x in s_right_lines):
        s_right_lines.append("서명(또는 날인): _______________________")

    sig_rows = [
        [
            {"is_header": True, "fill": "F1F5F9", "paras_xml": _w_para(_w_run(s_left_hdr, bold=True, size_half_pt=16, color="1E293B"), before=0, after=0)},
            {"is_header": True, "fill": "F1F5F9", "paras_xml": _w_para(_w_run(s_right_hdr, bold=True, size_half_pt=16, color="1E293B"), before=0, after=0)},
        ],
        [
            {"fill": None, "valign": "top", "paras_xml": "".join(_w_para(_w_run(ln, size_half_pt=16), before=6, after=14, line=230) for ln in s_left_lines)},
            {"fill": None, "valign": "top", "paras_xml": "".join(_w_para(_w_run(ln, size_half_pt=16), before=6, after=14, line=230) for ln in s_right_lines)},
        ],
    ]
    blocks.append(_w_table(sig_rows, col_widths_dxa=[total_w // 2, total_w - total_w // 2], pad_v=45, pad_h=105))
    return "".join(blocks)


def build_standard_clean_docx(
    revised_document: str,
    *,
    doc_type_id: str | None = None,
    doc_type_name: str = "계약서",
    summary_rows: Sequence[Mapping[str, Any]] = (),
) -> bytes:
    """Build a crisp, official Korean standard contract .docx ready for LibreOffice PDF conversion or editing."""
    return _package_docx(
        _build_standard_clean_body(
            revised_document,
            doc_type_id=doc_type_id,
            doc_type_name=doc_type_name,
            summary_rows=summary_rows,
        )
    )


# ---------------------------------------------------------------------------
# Tracked-Changes Annotated Contract DOCX Builder ([유지 / 수정 / 삭제 / 추가])
# ---------------------------------------------------------------------------

_STATUS_BADGE_STYLE: dict[str, tuple[str, str, str, str]] = {
    # status -> (badge_label, text_hex, fill_hex, border_hex)
    "kept": ("[유지 ✓]", "047857", "F8FAFC", "CBD5E1"),
    "modified": ("[수정 →]", "1D4ED8", "EFF6FF", "2563EB"),
    "deleted": ("[삭제 ×]", "BE123C", "FFF1F2", "E11D48"),
    "added": ("[추가 +]", "047857", "ECFDF5", "10B981"),
}


def _build_tracked_changes_body(
    tracked_items: Sequence[Mapping[str, Any]],
    *,
    doc_type_name: str = "계약서",
    consistency_report: Mapping[str, Any] | None = None,
) -> str:
    """Render Tracked-Changes body XML highlighting 유지 / 수정 / 삭제 / 추가 + residual conflict check."""
    total_w = 10206
    kept_cnt = sum(1 for x in tracked_items if x.get("status") == "kept")
    mod_cnt = sum(1 for x in tracked_items if x.get("status") == "modified")
    del_cnt = sum(1 for x in tracked_items if x.get("status") == "deleted")
    add_cnt = sum(1 for x in tracked_items if x.get("status") == "added")

    blocks: list[str] = [
        _w_para(_w_run("기존 계약서 대비 변경·삭제·추가 체크표시 확인본", bold=True, size_half_pt=28, color="0F172A"), before=10, after=30),
        _w_para(
            _w_run(
                f"대상 문서: {doc_type_name}  ·  유지(✓) {kept_cnt}건  |  수정(→) {mod_cnt}건  |  삭제(×) {del_cnt}건  |  추가(+) {add_cnt}건",
                bold=True,
                size_half_pt=17,
                color="334155",
            ),
            before=0,
            after=80,
            shading="F1F5F9",
        ),
    ]

    # Residual consistency verification summary banner
    if consistency_report:
        c_status = str(consistency_report.get("status") or "passed")
        conflicts = list(consistency_report.get("conflicts") or ())
        placeholders = list(consistency_report.get("unresolved_placeholders") or ())
        if c_status == "passed" and not conflicts:
            blocks.append(
                _w_para(
                    _w_run("✓ [작성 후 상충 검증 통과] ", bold=True, size_half_pt=17, color="047857")
                    + _w_run(
                        "새로 수정·추가된 조항과 기존에 남아있는 모든 계약 문항 간 모순·수치 충돌이 발견되지 않았습니다.",
                        size_half_pt=17,
                        color="065F46",
                    ),
                    before=20,
                    after=90,
                    shading="ECFDF5",
                    border_left="10B981",
                )
            )
        else:
            blocks.append(
                _w_para(
                    _w_run(f"⚠ [작성 후 상충·잔여 위험 점검] 확인 필요 {len(conflicts)}건", bold=True, size_half_pt=17, color="B45309"),
                    before=20,
                    after=30,
                    shading="FFFBEB",
                    border_left="D97706",
                    keep_next=True,
                )
            )
            for cf in conflicts[:6]:
                blocks.append(
                    _w_para(
                        _w_run(f"• [{cf.get('conflict_label', '상충 주의')}] ", bold=True, size_half_pt=16, color="B45309")
                        + _w_run(str(cf.get("summary_ko") or ""), size_half_pt=16, color="78350F"),
                        before=10,
                        after=25,
                        shading="FFFBEB",
                        left_indent=180,
                    )
                )
        if placeholders:
            blocks.append(
                _w_para(
                    _w_run(f"ⓘ 미기재 빈칸 확인: {', '.join(str(p) for p in placeholders)}", size_half_pt=16, color="475569"),
                    before=10,
                    after=70,
                )
            )

    # Tracked clause table
    tbl_rows: list[list[dict[str, Any]]] = [[
        {"is_header": True, "fill": "1E293B", "paras_xml": _w_para(_w_run("구분", bold=True, size_half_pt=17, color="FFFFFF"), align="center", before=0, after=0)},
        {"is_header": True, "fill": "1E293B", "paras_xml": _w_para(_w_run("조항·항목 내용 및 변경 내역 (체크표시)", bold=True, size_half_pt=17, color="FFFFFF"), before=0, after=0)},
    ]]

    for item in tracked_items:
        st = str(item.get("status") or "kept")
        badge, b_color, fill_hex, _border = _STATUS_BADGE_STYLE.get(st, _STATUS_BADGE_STYLE["kept"])
        menu = str(item.get("menu_label") or "").strip()
        orig = str(item.get("original_text") or "").strip()
        rev = str(item.get("revised_text") or "").strip()
        basis = str(item.get("legal_basis") or "").strip()

        left_paras = _w_para(_w_run(badge, bold=True, size_half_pt=16, color=b_color), align="center", before=8, after=10)
        if menu:
            left_paras += _w_para(_w_run(menu, size_half_pt=15, color="475569"), align="center", before=0, after=8)

        right_parts: list[str] = []
        if st == "kept":
            right_parts.append(_w_para(_w_run(rev or orig, size_half_pt=16, color="1E293B"), before=6, after=12, line=240))
        elif st == "modified":
            if orig:
                right_parts.append(
                    _w_para(
                        _w_run("[기존 삭제] ", bold=True, size_half_pt=15, color="BE123C")
                        + _w_run(orig, strike=True, size_half_pt=16, color="9F1239"),
                        before=6,
                        after=18,
                        line=235,
                    )
                )
            right_parts.append(
                _w_para(
                    _w_run("[수정 반영] ", bold=True, size_half_pt=15, color="1D4ED8")
                    + _w_run(rev, bold=True, size_half_pt=16, color="0F172A"),
                    before=4,
                    after=12,
                    line=240,
                )
            )
        elif st == "deleted":
            right_parts.append(
                _w_para(
                    _w_run("[삭제됨] ", bold=True, size_half_pt=15, color="BE123C")
                    + _w_run(orig, strike=True, size_half_pt=16, color="9F1239"),
                    before=6,
                    after=12,
                    line=235,
                )
            )
        elif st == "added":
            right_parts.append(
                _w_para(
                    _w_run("[+ 신규 추가] ", bold=True, size_half_pt=15, color="047857")
                    + _w_run(rev, bold=True, size_half_pt=16, color="064E3B"),
                    before=6,
                    after=12,
                    line=240,
                )
            )
        if basis and basis != "-" and st != "kept":
            right_parts.append(_w_para(_w_run(f"근거: {basis}", size_half_pt=14, color="64748B"), before=0, after=8))

        tbl_rows.append([
            {"fill": fill_hex, "valign": "top", "paras_xml": left_paras},
            {"fill": "FFFFFF" if st == "kept" else fill_hex, "valign": "top", "paras_xml": "".join(right_parts)},
        ])

    blocks.append(_w_table(tbl_rows, col_widths_dxa=[1950, total_w - 1950], pad_v=48, pad_h=95))
    return "".join(blocks)


def build_tracked_changes_docx(
    tracked_items: Sequence[Mapping[str, Any]],
    *,
    doc_type_name: str = "계약서",
    consistency_report: Mapping[str, Any] | None = None,
) -> bytes:
    """Build Tracked-Changes annotated contract DOCX highlighting 유지 / 수정 / 삭제 / 추가 + residual conflict test."""
    return _package_docx(
        _build_tracked_changes_body(
            tracked_items,
            doc_type_name=doc_type_name,
            consistency_report=consistency_report,
        )
    )


def build_combined_clean_and_tracked_docx(
    revised_document: str,
    tracked_items: Sequence[Mapping[str, Any]],
    *,
    doc_type_id: str | None = None,
    doc_type_name: str = "계약서",
    summary_rows: Sequence[Mapping[str, Any]] = (),
    consistency_report: Mapping[str, Any] | None = None,
) -> bytes:
    """Combine clean standard contract + explicit page break + Tracked-Changes check copy into ONE .docx."""
    clean_body = _build_standard_clean_body(
        revised_document,
        doc_type_id=doc_type_id,
        doc_type_name=doc_type_name,
        summary_rows=summary_rows,
    )
    tracked_body = _build_tracked_changes_body(
        tracked_items,
        doc_type_name=doc_type_name,
        consistency_report=consistency_report,
    )
    page_break = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    return _package_docx(f"{clean_body}{page_break}{tracked_body}")
