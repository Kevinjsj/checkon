"""Seed deterministic W2 law and precedent classification mappings."""
from alembic import op
from sqlalchemy import text

revision = "20261129_issue_domain_map"
down_revision = "20261129_issue_dated_law"
branch_labels = None
depends_on = None

LAW = [('대한민국헌법', 'other'),
 ('민법', 'civil'),
 ('상법', 'civil'),
 ('민사소송법', 'civil'),
 ('민사집행법', 'civil'),
 ('주택임대차보호법', 'real_estate'),
 ('상가건물 임대차보호법', 'real_estate'),
 ('근로기준법', 'labor'),
 ('근로자퇴직급여 보장법', 'labor'),
 ('최저임금법', 'labor'),
 ('이자제한법', 'finance'),
 ('약관의 규제에 관한 법률', 'consumer'),
 ('전자상거래 등에서의 소비자보호에 관한 법률', 'consumer'),
 ('소비자기본법', 'consumer'),
 ('할부거래에 관한 법률', 'consumer'),
 ('가사소송법', 'family'),
 ('대부업 등의 등록 및 금융이용자 보호에 관한 법률', 'finance'),
 ('형법', 'criminal'),
 ('형사소송법', 'criminal'),
 ('특정범죄 가중처벌 등에 관한 법률', 'criminal'),
 ('특정경제범죄 가중처벌 등에 관한 법률', 'criminal'),
 ('폭력행위 등 처벌에 관한 법률', 'criminal'),
 ('성폭력범죄의 처벌 등에 관한 특례법', 'criminal'),
 ('도로교통법', 'criminal'),
 ('교통사고처리 특례법', 'criminal'),
 ('정보통신망 이용촉진 및 정보보호 등에 관한 법률', 'criminal'),
 ('범죄피해자 보호법', 'criminal'),
 ('경범죄 처벌법', 'criminal'),
 ('국세기본법', 'tax'),
 ('국세징수법', 'tax'),
 ('소득세법', 'tax'),
 ('법인세법', 'tax'),
 ('부가가치세법', 'tax'),
 ('상속세 및 증여세법', 'tax'),
 ('지방세기본법', 'tax'),
 ('지방세법', 'tax'),
 ('조세특례제한법', 'tax'),
 ('조세범 처벌법', 'tax'),
 ('국세와 지방세의 조정 등에 관한 법률', 'tax'),
 ('행정기본법', 'admin'),
 ('행정절차법', 'admin'),
 ('행정심판법', 'admin'),
 ('행정소송법', 'admin'),
 ('행정조사기본법', 'admin'),
 ('민원 처리에 관한 법률', 'admin'),
 ('공공기관의 정보공개에 관한 법률', 'admin'),
 ('국가배상법', 'admin'),
 ('개인정보 보호법', 'admin'),
 ('행정대집행법', 'admin')]
CASE = [
    ("민사", "civil"), ("형사", "criminal"), ("세무", "tax"),
    ("일반행정", "admin"), ("가사", "family"), ("특허", "other"),
]
LEGACY_EASYLAW = [("lease", "real_estate"), ("employment", "labor"), ("loan", "finance")]


def mappings():
    for title, domain in LAW:
        for suffix in ("", " 시행령", " 시행규칙", "시행령", "시행규칙"):
            yield "law_title", title + suffix, domain
    for key, domain in CASE:
        yield "prec_case_type", key, domain
    for key, domain in LEGACY_EASYLAW:
        yield "easylaw_major", key, domain


def upgrade():
    connection = op.get_bind()
    for kind, key, domain in mappings():
        connection.execute(text("""INSERT INTO domain_mappings(map_kind,key_text,domain_code)
            VALUES (:kind,:key,:domain)"""), {"kind": kind, "key": key, "domain": domain})
    op.execute("""WITH courts AS (
        SELECT DISTINCT metadata->>'court_name' AS raw_name FROM legal_documents
        WHERE source_type='prec' AND nullif(btrim(metadata->>'court_name'),'') IS NOT NULL
    ), normalized AS (
        SELECT raw_name, regexp_replace(regexp_replace(
            regexp_replace(btrim(raw_name),'[[:space:]]+',' ','g'),
            '고법($| )','고등법원\\1'),'지법($| )','지방법원\\1') AS name_norm
        FROM courts
    )
    INSERT INTO court_name_map(raw_name,name_norm,tier)
    SELECT raw_name,name_norm,CASE
        WHEN name_norm LIKE '대법원%' THEN 'supreme'
        WHEN name_norm LIKE '%고등법원%' THEN 'high'
        WHEN name_norm LIKE '%지방법원%' THEN 'district'
        WHEN name_norm LIKE '%가정법원%' THEN 'family'
        WHEN name_norm LIKE '%행정법원%' THEN 'administrative'
        WHEN name_norm LIKE '%특허법원%' THEN 'patent'
        WHEN name_norm LIKE '%군사법원%' THEN 'military' ELSE 'other' END
    FROM normalized""")


def downgrade():
    connection = op.get_bind()
    op.execute("""DELETE FROM court_name_map
        WHERE raw_name IN (SELECT metadata->>'court_name' FROM legal_documents WHERE source_type='prec')""")
    for kind, key, domain in mappings():
        connection.execute(text("""DELETE FROM domain_mappings
            WHERE map_kind=:kind AND key_text=:key AND domain_code=:domain"""),
            {"kind": kind, "key": key, "domain": domain})
