# CHECKON 법률 문서·계약서·약관 정밀 검토 시스템 종합 명세서

- **기준 일자**: 2026-12-04
- **대상 저장소**: `C:\projects\checkon` (패키지명 `checkon`, 버전 `0.2.0`)
- **Alembic DB 리비전**: `20261204_playbook_v2_expansion` (head)
- **개발 런타임 DB**: PostgreSQL `127.0.0.1:5433` (`paper_company` / `paper_company_test`)

---

## 1. 시스템 개요 및 핵심 설계 원칙

**CHECKON**은 계약서·이용약관·법률 질문을 입력받아 **표준 계약서·표준약관 DB(Playbook)**, **국내 법령·판례·생활법령 코퍼스 DB**, **수치/모순 결정론적 검증기**, **LLM 문맥 감사**를 결합해 당사자 맞춤형 요약, 독소·위법 조항 탐지, 조항 간 상호 모순 판정, 수정 권고 문구, 수정 계약서 PDF 내보내기까지 제공하는 엔드투엔드 한국어 법률 검토 플랫폼입니다.

### 1.1 핵심 설계 원칙
1. **DB 근거 우선 (Grounded Playbook & Verified Statutes)**
   - LLM의 자유 생성에 의존하지 않고 DB에 적재된 `standard_templates`(14종), `standard_slots`(27개), `playbook_rules`(28개), `playbook_rule_legal_refs`(43건)를 기준으로 1차 검증을 수행합니다.
   - 모든 법령 인용은 `legal_segments`(1,433,346건) 실조문 ID와 `verify_quote` 연속 문자열 검증을 통과해야만 UI와 PDF 근거에 노출됩니다.
2. **하이브리드 전수 감사 (결정론적 규칙 + Full-Context AI + 조항 간 모순 그래프)**
   - LLM 호출이 실패하거나 오프라인 폴백(`rule_fallback`)으로 전환되더라도 `fallback_regex`(multiline `re.DOTALL`)와 결정론적 조항 간 모순 그래프(`contradiction_auditor.py`)가 핵심 독소·모순 조항을 누락 없이 탐지합니다.
   - AI 감사는 30개 조항 배치 단위로 실행하되 모든 배치에 **전체 조항 압축 인덱스(`document_clause_index`)**와 **모순 후보 쌍(`candidate_contradictions`)**을 공유해 장문 계약서·특약·별지 교차 함정까지 포착합니다.
3. **비법률 자문 경계 및 개인정보·원문 보존 원칙**
   - 모든 분석 결과는 일반 법률 정보 및 검토 참고 자료(`DISCLAIMER`)로 고지하며 법률 자문·결과 보증으로 표시하지 않습니다.
   - 생활법령 서비스 근거는 `source_policy` 정책에 따라 API 수집분(`search_tier < 3`)만 사용하고 PDF 청크는 제외합니다.

---

## 2. 기술 스택 및 런타임 토폴로지

| 계층 | 구성 요소 | 버전 / 포트 | 비고 |
| --- | --- | --- | --- |
| **Frontend Web** | Next.js (`15.3.0`), React (`19.0.0`), TypeScript (`5.8.0`) | `127.0.0.1:3000` | 체크온 포털(`/assistant`), 분석 이력(`/analyses`, `/history`, `/cases`) |
| **HTTP API Server** | FastAPI (`>=0.115`), Uvicorn, Pydantic v2, SSE Streaming | `127.0.0.1:8000` | REST JSON + `/api/v1/assistant/turns/stream` SSE |
| **Background Worker** | `python -m checkon.worker` | 상주 데몬 | 다중 파일 배치 업로드, 대용량 OCR, 비동기 `jobs` 큐 처리 |
| **Database** | PostgreSQL (`psycopg >=3.2`, SQLAlchemy `>=2.0`, Alembic `>=1.13`) | `127.0.0.1:5433` | `paper_company` (개발), `paper_company_test` (테스트), `pg_trgm` 확장 |
| **Document / OCR / PDF** | `pymupdf`, `pdfplumber`, `pypdf`, `rapidocr-onnxruntime`, `opencv-python-headless`, `reportlab`, LibreOffice(`soffice`) | 로컬 내장/외부 바이너리 | 디지털 PDF·스캔 이미지·DOCX/HWPX 파싱 및 원본 보존 PDF 오버레이 Export |
| **AI Providers** | 로컬 Ollama (`qwen2.5:14b`) · Google Gemini API (`gemini-3.5-flash-lite`) | `127.0.0.1:11434` / HTTPS | 로컬 우선(기본) + 고속 클라우드 전환 선택 가능 |

---

## 3. 전체 시스템 아키텍처 및 처리 파이프라인

```mermaid
flowchart TD
    UI["Next.js Web UI (/assistant, checkon-portal.tsx)"] -->|파일 드래그·첨부| UP["POST /api/v1/uploads or /uploads/batch"]
    UP -->|소형 단건 sync=true| EXT["문서 텍스트/OCR 추출 (extract.py)"]
    UP -->|배치·대용량 background| JOB["jobs 큐 적재 -> worker 데몬 처리"]
    JOB --> EXT
    EXT --> ART["artifacts + storage_path 저장"]

    UI -->|질문/문서/역할/AI모델 선택| TURN["POST /api/v1/assistant/turns or /turns/stream"]
    ART --> TURN

    subgraph Pipeline["백엔드 문서 검토 파이프라인 (assistant.py)"]
        PARSE["문서 구조 파싱·조항 분리 (document_structure.py / extract_contract_clauses)"]
        CLASSIFY["유형 분류 (document_type_signals 126건 + LLM 후보보정) -> 23종 계층"]
        SCHEMA["계층 상속 조회: resolve_schema / resolve_role_overlay (parent_code 체인)"]
        PB["Playbook 계층 병합: load_effective_playbook (common->root->family->sub)"]
        RET["관계 법령 DB 검색 + 인용 검증 (LegalRetriever + verify_quote)"]
        AUDIT["통합 감사: Full-Context AI(run_unified_playbook_audit) + 결정론적 모순 그래프(contradiction_auditor)"]
        MERGE["가이드·조항판정·충돌쌍 통합 (extract_must_follow_items / review_clauses_with_db / merge_contradiction_pairs)"]
        PERSIST["DB 영속화: contract_clause_reviews + analysis_cache(L1/L2/L3) + session_schema_state"]
        PARSE --> CLASSIFY --> SCHEMA --> PB --> RET --> AUDIT --> MERGE --> PERSIST
    end

    TURN --> PARSE
    PERSIST -->|JSON / SSE result| UI
    UI -->|수정문구·체크 반영| EXP["POST /api/v1/assistant/export-pdf"]
    EXP --> PDF["수정 계약서 PDF (원본 PDF 오버레이 / DOCX LibreOffice / A4 재구성 + 대비표 부록)"]
```

---

## 4. 디렉터리 및 모듈 구조

### 4.1 백엔드 (`src/checkon/`)

| 패키지 / 파일 | 주요 책임 |
| --- | --- |
| `main.py`, `settings.py`, `db.py`, `errors.py`, `logging_config.py` | FastAPI 앱 초기화, `.env`(`APP_` 접두어) 설정 검증, PostgreSQL 세션 풀, RFC 9457 Problem JSON 예외 처리, JSON 구조화 로깅 |
| `models.py` | SQLAlchemy ORM 모델 27개 테이블(`Workspace`, `Artifact`, `Analysis`, `Job`, `LegalDocument`, `LegalSegment`, `ContractClauseReview` 등) |
| `api/assistant.py` | `/api/v1/assistant/*` (config, models, turns, turns/stream, export-pdf, feedback), L1/L2/L3 캐싱(`structured-sections-v30-contradiction-graph`), 6단계 파이프라인 오케스트레이션 |
| `api/assistant_logic.py` | 문서/질문 분류기(`guess_document`), `resolve_doc_type_chain`, `resolve_schema`, `resolve_role_overlay`, 쿼리 정제(`refine`) |
| `api/uploads.py`, `analyses.py`, `cases.py`, `jobs.py`, `models_api.py`, `results.py`, `health.py`, `idempotency.py` | 파일 업로드·미리보기, 비동기 분석 생명주기(`confirm`/`finalize`/`withdraw`), 사례 재사용, 잡 상태/취소/재시도, 헬스 체크(`/health/live`, `/health/ready`) |
| `ai/playbook_seed.py` | 14종 표준 양식(`standard_templates`), 27개 슬롯(`standard_slots`), 28개 법적 룰(`playbook_rules`), 43건 실조문 참조(`playbook_rule_legal_refs`) 멱등 시드 로더 |
| `ai/playbook_engine.py` | 계층 상속 Playbook 로더(`load_effective_playbook`), 주택/상가 임대차 세분화(`refine_doc_type_for_playbook`), Full-Context AI 전수 감사(`run_unified_playbook_audit`) |
| `ai/contradiction_auditor.py` | 전 조항 압축 인덱스(`build_compact_clause_index`), 8대 토픽 극성·특약우회(`override_trap`)·수치불일치(`asymmetry_or_numeric`) 결정론 탐지(`detect_cross_clause_contradictions`), 모순 쌍 병합(`merge_contradiction_pairs`) |
| `ai/contract_reviewer.py` | 조항 파서(`extract_contract_clauses`), 조건 요약표·당사자 관점 요약(`build_perspective_summary`), 수정/보완 가이드(`extract_must_follow_items`), DB 조항별 판정(`review_clauses_with_db`), 적법성 총평(`build_legality_assessment`), DB 영속화(`persist_clause_reviews`) |
| `ai/contract_domain_rules.py` | 도메인별 검색 힌트(`DOC_DOMAIN_QUERY_HINTS`), 법령명 힌트(`DOC_LAW_TITLE_HINTS`), 생활법령 허용 규칙(`DOC_EASYLAW_DOMAINS`, `_DOC_EASYLAW_RULES`), 조건표 스펙(`DOC_SUMMARY_SPECS`), 공통 독소 패턴(`UNIVERSAL_TOXIC_PATTERNS`) |
| `ai/contract_math_auditor.py`, `citation_verifier.py`, `retriever.py`, `contract_exporter.py` | 계약 수치·날짜 교차 검증, 실조문 연속 문자열 인용 검증(`verify_quote`), 법령/판례/생활법령 계층 검색, 3중 경로 수정 PDF 생성 |
| `ai/qwen_adapter.py`, `gemini_adapter.py`, `workflow.py` | Ollama / Gemini 어댑터 (JSON 스키마 강제, 호출 예산/재시도/타임아웃 가드, JSON 복구 파서 `extract_json_object`) |
| `worker/__main__.py`, `runner.py`, `queue.py`, `handlers.py` | DB 기반 리스(lease)·하트비트 워커 큐(`extract_text`, `extract_batch` 등 비동기 잡 처리) |
| `ingest/extract.py`, `law_parser.py`, `prec_parser.py`, `easylaw*.py` | PDF/DOCX/HWPX/이미지 추출 및 RapidOCR, 법령/판례/생활법령 수집 파서 |
| `issue_discovery/*` | W1~W10 생활법률 질문 쟁점 카드 엔진(`facts`, `matching`, `card_gate`, `cache`, `domain_config`, `service`) |

### 4.2 프론트엔드 (`web/src/`)

| 파일 | 주요 역할 |
| --- | --- |
| `app/assistant/page.tsx`, `checkon-portal.tsx` | 메인 CHECKON 대화형 계약·약관 포털 (드래그앤드롭 업로드, 모델 선택기, 역할 선택, 6단계 검토 카드, 모순 비교 UI, 원문 뷰어·하이라이트, 직접 편집 및 수정 PDF 다운로드) |
| `app/assistant/checkon-types.ts` | 백엔드 Turn·Playbook·ContradictionPair·ClauseReview·LegalityAssessment 응답 TypeScript 타입 계약 |
| `app/assistant/assistant.css`, `app/globals.css` | 라이트 테마 기반 포털·체크포인트·모순 비교 박스(`.action-contradiction-box`, `.contradiction-summary-banner`) 스타일 |
| `app/analyses/*`, `cases/page.tsx`, `history/page.tsx` | 비동기 분석 상세/진행/결과/검토 페이지, 사례/이력 화면 |
| `lib/api.ts`, `lib/ai-settings.ts`, `types/api.ts` | REST/Multipart/SSE 클라이언트, AI 선택 상태 관리, 공통 API 타입 |

---

## 5. 데이터베이스 스키마 명세 (PostgreSQL 5433)

### 5.1 핵심 엔티티 관계도 (ERD)

```mermaid
erDiagram
    document_types ||--o{ document_types : "parent_code"
    document_types ||--o{ document_type_signals : "signals"
    document_types ||--o{ analysis_schemas : "schemas"
    analysis_purposes ||--o{ analysis_schemas : "purposes"
    analysis_schemas ||--o{ role_overlays : "role_overlays"
    document_types ||--o{ standard_templates : "templates"
    document_types ||--o{ standard_slots : "slots"
    document_types ||--o{ playbook_rules : "rules"
    playbook_rules ||--o{ playbook_rule_legal_refs : "legal_refs"
    legal_documents ||--o{ legal_versions : "versions"
    legal_versions ||--o{ legal_segments : "segments"
    legal_segments ||--o{ playbook_rule_legal_refs : "grounded_in"
    playbook_rules ||--o{ contract_clause_reviews : "matched_rule"
    analyses ||--o{ contract_clause_reviews : "clause_reviews"
    workspaces ||--o{ artifacts : "owns"
    workspaces ||--o{ analyses : "owns"
    analyses ||--o{ jobs : "async_jobs"
    session_schema_state ||--o{ analysis_cache : "l1_l2_l3_cache"
```

### 5.2 주요 테이블 목록 및 개발 DB 현황 (`paper_company`, 총 97개 테이블 중 핵심 27+)

#### (1) 법률 코퍼스 및 검색 인덱스
| 테이블 | 현재 행 수(DEV) | 주요 컬럼 및 역할 |
| --- | ---: | --- |
| `legal_documents` | 136,279 | `id`, `public_id(UUID)`, `source_type`(`prec`: 125,354 / `law`: 5,632 / `easylaw`: 5,293), `source_id`, `title`, `metadata(JSONB)` |
| `legal_versions` | 136,301 | `id`, `document_id(FK)`, `version_key`, `effective_date`, `promulgated_date`, `raw_sha256` |
| `legal_segments` | 1,433,346 | `id`, `version_id(FK)`, `path`, `ordinal`, `heading`, `text`, `char_start`, `char_end` (Playbook·카드 실조문 원천) |
| `search_chunks` | 1,433,340 | `id`, `index_id`, `segment_id(FK)`, `content`, `tsv(TSVECTOR)` (BM25/FTS 검색 인덱스) |

#### (2) 표준 양식·Playbook 및 분류 계층 테이블
| 테이블 | 현재 행 수 | 주요 컬럼 및 외래키 |
| --- | ---: | --- |
| `document_types` | 23 | `code(PK)`, `name`, `parent_code(FK self)`, `default_role`, `opposite_role(JSONB)`, `confidence_threshold` |
| `document_type_signals` | 126 | `document_type_id(FK)`, `signal_type`(`title`/`keyword`/`party`/`section`), `signal_value`, `weight` |
| `analysis_purposes` | 17 | `code(PK)`, `label`, `keywords(ARRAY)`, `fill_priority`, `domain_type_id(FK)` |
| `analysis_schemas` | 21 | `(document_type_id, purpose_code)`, `required_sections`, `optional_sections`, `risk_patterns(JSONB)`, `prompt_template`, `result_template` |
| `role_overlays` | 18 | `(document_type_id, purpose_code, role)`, `extra_risk_patterns(JSONB)`, `extra_prompt` |
| `standard_templates` | 14 | `id`, `code(UQ)`, `document_type_id(FK)`, `title`, `issuing_authority`, `legal_basis_statute`, `standard_version`, `standard_sections(JSONB)` |
| `standard_slots` | 27 | `id`, `document_type_id(FK)`, `slot_key`, `label_ko`, `importance`, `expected_rule`, `example_text`, `missing_alert_ko`, `fallback_supplement_clause`, `priority_roles`, `extract_patterns` |
| `playbook_rules` | 28 | `id`, `code(UQ)`, `document_type_id(FK)`, `applies_to_role`, `section_category`, `menu_label`, `topic_title`, `severity`, `standard_baseline`, `legal_tolerance_json(JSONB)`, `redline_criteria`, `contradiction_check_hint`, `action_title`, `reason_ko`, `recommended_clause`, `fallback_regex`, `priority` |
| `playbook_rule_legal_refs` | 43 | `id`, `playbook_rule_id(FK)`, `legal_document_id(FK)`, `legal_segment_id(FK)`, `statute_label`, `ref_role`, `display_order` (DEV 기준 **43/43 실조문 조인**) |

#### (3) 세션·분석·작업 큐·조항 검토 영속화
| 테이블 | 현재 행 수(DEV) | 주요 컬럼 및 역할 |
| --- | ---: | --- |
| `workspaces`, `artifacts` | 1 / 23 | 파일 메타(`sha256`, `original_filename`, `media_type`, `page_count`, `storage_path`, `extraction_status`, `extracted_text_path`) |
| `analyses`, `analysis_inputs`, `jobs` | 64 / 58 / 64 | 분석 요청·텍스트 입력·백그라운드 워커 잡(`kind`, `status`, `lease_token`, `lease_owner`, `attempts`, `result`) |
| `session_schema_state` | 163 | `session_id(PK UUID)`, `purpose_code`, `role`, `document_type_id`, `document_hash`, `document_text`, `document_evidence(JSONB)`, `turn_no`, `document_quality` |
| `contract_clause_reviews` | 2,202 | 조항별 판정 저장: `clause_index`, `clause_title`, `clause_text`, `verdict`(`risk_high`/`caution`/`clear`), `summary_ko`, `revision_hint`, `evidence_refs(JSONB)`, `playbook_rule_id(FK)`, `finding_origin`, `tolerance_violation(JSONB)`, `contradicts_clause_index` |
| `analysis_cache` | 492 | `L1`(문서파싱/신호), `L2`(법령검색/기본위험), `L3`(최종 응답 결과, `seed_version`) 캐시 |
| `ui_life_domains`, `ui_situation_examples`, `ui_labels`, `legal_domains`, `domain_mappings` | 6 / 11 / 42 / 10 / 269 | 생활영역 3단계 도메인 추론 및 UI 문구·서비스 기준(`service_promise`) |

---

## 6. 문서 유형 계층(23종) · 표준 양식(14종) · Playbook 룰(28개) 카탈로그

### 6.1 23종 `document_types` 계층 및 상속 구조

- **루트**: `common` (일반)
- **1차 분기**:
  - `contract` (계약, parent=`common`)
    - `contract.lease` (임대차계약서) → `contract.lease.housing` (주택 임대차계약서), `contract.lease.commercial` (상가건물 임대차계약서)
    - `contract.employment` (근로계약서)
    - `contract.loan` (금전거래계약서)
    - `contract.service` (용역·위탁 계약서)
    - `contract.sale` (매매·공급 계약서)
    - `contract.franchise_agency` (가맹·대리점 거래계약서)
    - `contract.ip_creative` (저작권·콘텐츠·출판 계약서)
    - `contract.nda` (비밀유지·동업 약정서)
    - `contract.invest_partner` (투자·동업·주주간 계약서)
    - `contract.settlement` (화해·합의·임치 계약서)
    - `contract.custom` (기타·비전형 계약서)
    - 레거시 호환 별칭: `lease`, `employment`, `loan`
  - `terms` (약관, parent=`common`)
    - `terms.service` (서비스 이용약관)
    - `terms.consumer_life` (생활·여가·상조 표준약관)
    - `terms.insurance` (보험·금융 약관)
    - `terms.custom` (기타·신규 서비스 약관)

> **상속 규칙**:
> - `load_effective_playbook`: `common → root(contract/terms) → family → sub-profile` 순으로 템플릿·슬롯·룰을 병합(자식이 동일 `slot_key`/`code` 재정의 가능)하고, `role != 'both'`일 때 `both` + 선택 역할 룰만 정밀 필터링합니다.
> - `resolve_schema` & `resolve_role_overlay`: `resolve_doc_type_chain`을 따라 `sub-profile → family → contract/terms` 순으로 `analysis_schemas` 및 `role_overlays`를 상속 조회하며, 목적 코드(`risk_review` 등) 미일치 시 동일 유형 내 역할 오버레이로 폴백합니다.

### 6.2 등록된 14종 공식 표준 양식 (`standard_templates`)

| 코드 | 문서 유형 | 표준 양식명 | 소관 기관 | 근거 법령 |
| --- | --- | --- | --- | --- |
| `moj.housing_lease_standard` | `contract.lease.housing` | 주택임대차 표준계약서 | 법무부·국토교통부 | 주택임대차보호법 |
| `ftc.commercial_lease_standard` | `contract.lease.commercial` | 상가건물임대차 표준계약서 | 법무부·공정거래위원회 | 상가건물 임대차보호법 |
| `moel.employment_standard_7` | `contract.employment` | 표준근로계약서 7종 및 노무제공자 표준계약서 | 고용노동부 | 근로기준법 |
| `fsc.credit_loan_terms` | `contract.loan` | 은행여신거래기본약관 및 금전소비대차 기준 | 금융감독원·은행연합회 | 이자제한법·대부업법·금융소비자보호법 |
| `ftc_msit.service_subcontract_sw` | `contract.service` | 표준하도급(53종)·민간건설도급·SW(6종)·데이터(5종) 표준계약서 | 공정위·과기정통부·국토부 | 하도급법·민법 |
| `ftc.retail_sale_standard` | `contract.sale` | 표준유통거래(직매입·특약매입 10종) 및 매매 표준양식 | 공정거래위원회·법무부 | 민법·대규모유통업법 |
| `ftc.franchise_agency_standard` | `contract.franchise_agency` | 표준가맹계약서(45종+) 및 표준대리점거래계약서(57종) | 공정거래위원회 | 가맹사업법·대리점법 |
| `mcst.creative_ip_standard` | `contract.ip_creative` | 문화예술·웹툰·방송·대중문화·저작재산권 표준계약서 | 문화체육관광부 | 저작권법·예술인복지법 |
| `mss_ftc.nda_standard` | `contract.nda` | 기술자료 보호 표준비밀유지계약서(NDA) | 중소벤처기업부·공정위 | 부정경쟁방지법·상생협력법 |
| `mss.venture_invest_standard` | `contract.invest_partner` | 벤처투자 표준계약서(SPA·SHA) 및 동업 조합 기준 | 중소벤처기업부 | 민법(조합)·상법·벤처투자법 |
| `moj.settlement_custody_base` | `contract.settlement` | 화해·합의·임치 표준 기준 | 민법 전형계약 기준 | 민법 제693조·제731조 |
| `ftc.ecommerce_service_terms` | `terms.service` | 인터넷사이버몰·디지털콘텐츠·게임·상품권 표준약관 | 공정거래위원회 | 약관규제법·전자상거래법 |
| `ftc.consumer_life_terms_85` | `terms.consumer_life` | 소비자 생활·여행·체육·예식·상조 분야 표준약관(85종) | 공정거래위원회 | 약관규제법·방문판매법·할부거래법 |
| `fss.insurance_standard_terms` | `terms.insurance` | 생명보험·질병상해(실손) 보험 표준약관 | 금융감독원·생명/손해보험협회 | 상법(보험편)·보험업법·금소법 |

### 6.3 28개 법적 허용범위·독소 조항 룰 (`playbook_rules`)

| ID | 코드 | 적용 유형 | 역할 | 위험도 | 메뉴명 |
| ---: | --- | --- | --- | --- | --- |
| 1 | `common.gross_negligence_indemnity` | `common` | `both` | `critical` | 면책·책임제한 |
| 2 | `common.excessive_penalty_unlimited` | `common` | `both` | `critical` | 손해배상·위약벌 |
| 3 | `common.unilateral_termination_no_cure` | `common` | `both` | `critical` | 해지·정산 배제 |
| 4 | `common.access_to_justice_waiver` | `common` | `both` | `critical` | 권리·구제 금지 |
| 5 | `common.personal_device_privacy_intrusion` | `common` | `both` | `critical` | 사생활·정보침해 |
| 6 | `common.exclusive_jurisdiction_unfair` | `common` | `both` | `warn` | 전속관할 강제 |
| 7 | `lease.housing.opposability_defer` | `contract.lease.housing` | `tenant` | `critical` | 전입신고·확정일자 |
| 8 | `lease.housing.renewal_prewaiver` | `contract.lease.housing` | `tenant` | `critical` | 계약갱신요구권 |
| 9 | `lease.housing.deposit_defer_no_interest` | `contract.lease.housing` | `tenant` | `critical` | 보증금 반환·선인도 |
| 10 | `lease.common.rent_increase_cap` | `contract.lease` | `tenant` | `warn` | 차임·보증금 증액 |
| 11 | `lease.common.restoration_normal_wear` | `contract.lease` | `tenant` | `warn` | 원상복구·수선 |
| 12 | `lease.commercial.key_money_protection` | `contract.lease.commercial` | `tenant` | `critical` | 상가 권리금 보호 |
| 13 | `employment.overtime_allowance_waiver` | `contract.employment` | `employee` | `critical` | 임금·수당 |
| 14 | `employment.leave_severance_waiver` | `contract.employment` | `employee` | `critical` | 연차·퇴직금 |
| 15 | `employment.liquidated_damages_wage_deduction` | `contract.employment` | `employee` | `critical` | 위약예정·임금공제 |
| 16 | `employment.unilateral_condition_change` | `contract.employment` | `employee` | `critical` | 근로조건 일방변경 |
| 17 | `loan.max_interest_cap` | `contract.loan` | `borrower` | `critical` | 최고이자율 상한 |
| 18 | `loan.upfront_deduction_deemed_interest` | `contract.loan` | `borrower` | `critical` | 선이자·공제 |
| 19 | `loan.unfair_acceleration` | `contract.loan` | `borrower` | `critical` | 기한이익 상실 |
| 20 | `service.unfair_payment_reduction` | `contract.service` | `contractor` | `critical` | 대금 감액·보류 |
| 21 | `service.unfair_ip_grab` | `contract.service` | `contractor` | `critical` | 지식재산권 귀속 |
| 22 | `nda.seizure_destruction_no_cause` | `contract.nda` | `recipient` | `critical` | 자료 반환·파기 |
| 23 | `invest.accounting_opacity_forfeit` | `contract.invest_partner` | `both` | `critical` | 회계·이익정산 |
| 24 | `ip_creative.unfair_transfer` | `contract.ip_creative` | `contractor` | `critical` | 저작재산권·정산 |
| 25 | `franchise.unfair_restraint` | `contract.franchise_agency` | `contractor` | `critical` | 영업지역·거래제한 |
| 26 | `sale.warranty_exclusion_unfair` | `contract.sale` | `buyer` | `warn` | 하자담보책임 |
| 27 | `terms.no_refund_withdrawal_waiver` | `terms` | `consumer` | `critical` | 청약철회·환불 |
| 28 | `terms.insurance.duty_explanation_waiver` | `terms.insurance` | `consumer` | `critical` | 약관 설명·면책 |

---

## 7. 핵심 분석·모순 판정·PDF Export 엔진 명세

### 7.1 3단계 조항 간 모순 판정 엔진 (`contradiction_auditor.py` + `playbook_engine.py`)
1. **1단계 · 결정론적 주제-극성 충돌 그래프 (`detect_cross_clause_contradictions`)**
   - 8대 토픽 버킷(`opposability`, `deposit_return`, `renewal`, `termination`, `jurisdiction`, `liability_asymmetry`, `payment_deduction`, `restoration`)에 대해 문서 내 모든 조항을 `protect`(보호/동시이행/최고)와 `restrict`(유예/선인도/포기/즉시해지) 극성으로 스캔해 충돌 쌍을 자동 추출합니다.
   - **특약·별지 우선 우회 탐지(`override_trap`)**: `_OVERRIDE_RIDER_RE`로 "특약/별지가 본문에 우선한다"(어순 양방향 지원) 조항을 식별하고, 특약 내 제한 조항이 본문 보호조항을 무력화하는 경우 `override_trap`으로 분류합니다.
   - **수치 불일치 탐지(`asymmetry_or_numeric`)**: 동일 계약 내 서로 다른 조항에 기재된 `위약금·위약벌 비율(%)`, `지체상금·연체이율(%)`, `약정이자율(%)`이 1%p 이상 상충할 때 자동 적발합니다.
2. **2단계 · Cross-Batch Full-Context AI 감사 (`run_unified_playbook_audit`)**
   - 30개 조항 배치마다 `playbook_rules`(기준·허용한도·레드라인·모순점검힌트), `document_clause_index`(전체 조항의 번호·제목·토픽·핵심 수치·1줄 스니펫), `candidate_contradictions`(1단계 후보 쌍)를 함께 전달해 문맥 기반 `playbook_match` / `contradiction` / `open_semantic`을 판정합니다.
   - JSON 응답 스키마의 `contradiction_type` enum은 Gemini API 호환을 위해 `["none", "direct_conflict", "nullification", "override_trap", "asymmetry_or_numeric"]`로 엄격 검증합니다.
3. **3단계 · 정규 충돌 쌍 병합 및 DB/API/PDF 통합**
   - `merge_contradiction_pairs`가 AI 결과·결정론 결과·조항 판정을 단일 `contradiction_pairs` 목록으로 통합하고 `guide_index`로 수정 가이드 카드와 연결합니다.

### 7.2 조항별 적법성 검증 및 수정 계약서 PDF 내보내기
- **`review_clauses_with_db`**: 전 조항(`[:24]` LLM 확장, `[:28]` 스캔)을 검토해 `risk_high`/`caution`/`clear` 및 `finding_origin`(`playbook_match`/`contradiction`/`open_semantic`/`fallback_regex`)을 판정하고 `contract_clause_reviews`에 저장합니다.
- **`build_revised_contract_pdf`** ([contract_exporter.py](file:///C:/projects/checkon/src/checkon/ai/contract_exporter.py)):
  1. 디지털 PDF 원본이 존재하면 `_export_native_pdf_overlay`로 원본 레이아웃을 유지한 채 문제 문구를 수정문으로 직접 치환
  2. `.docx` 원본 + LibreOffice 환경이면 `_export_native_docx_via_libreoffice`로 XML 치환 후 PDF 변환
  3. 스캔 PDF·텍스트 입력 시 ReportLab 기반 고해상도 한글 A4 계약서 + 변경 대비표·이행 주의 체크리스트·법령/모순 근거 부록 PDF 생성

---

## 8. HTTP API 및 SSE 스트리밍 명세

### 8.1 등록 엔드포인트 전체 목록 (29개 경로 / 35개 메서드 / OpenAPI 기준)

| 그룹 | 메서드 및 경로 | 요약 |
| --- | --- | --- |
| **Assistant** | `GET /api/v1/assistant/config` | 6개 생활영역(`ui_life_domains`), 상황 예시 칩, UI 라벨 및 `service_promise` 반환 |
| | `GET /api/v1/assistant/models` | 가용 AI 공급자·모델 목록(`qwen:qwen2.5:14b`, `gemini:gemini-3.5-flash-lite`) 반환 |
| | `POST /api/v1/assistant/turns` | 턴 단위 문서 분석/질의 응답(JSON) |
| | `POST /api/v1/assistant/turns/stream` | 진행률(`event: progress`) + 최종 응답(`event: result`) SSE 스트림 |
| | `POST /api/v1/assistant/export-pdf` | 수정 문구·보완 특약·모순 대상 주석(`contradiction_note`) 반영 수정 계약서 PDF 다운로드 |
| | `POST /api/v1/assistant/feedback` | 쟁점 카드 사용자 피드백 저장 |
| **Uploads** | `POST /api/v1/uploads` (`?sync=true\|false&background=...`) | 단건 파일 업로드 및 텍스트/OCR 추출 |
| | `POST /api/v1/uploads/batch` | 다중 파일 일괄 업로드 및 병합 추출(워커 큐 처리) |
| | `GET /api/v1/uploads/{artifact_id}/preview` | 업로드 원본 PDF/이미지/렌더링 페이지 미리보기 스트림 |
| **Analyses / Cases / Jobs** | `POST/GET /api/v1/analyses`, `GET/PATCH/DELETE /api/v1/analyses/{id}`, `/confirm`, `/finalize`, `/withdraw`, `/messages`, `/results`, `/status` | 비동기 분석 생성·조회·확정·최종화·철회·상태 조회 |
| | `GET/POST /api/v1/cases`, `GET /api/v1/cases/{id}`, `/reuse`, `/revisions` | 분석 사례 관리 및 개정 이력 생성 |
| | `GET /api/v1/jobs/{job_id}`, `/cancel`, `/retry` | 백그라운드 잡 진행률(`done_pages`/`total_pages`) 조회·취소·재시도 |
| **System** | `GET /api/v1/models`, `GET /health/live`, `GET /health/ready` | 모델 상태 및 라이브/레디니스(DB·Alembic·업로드 디렉터리 검사) |

### 8.2 `/api/v1/assistant/turns` 주요 응답 페이로드 구조
- **`stage`**: `"select_role"` (당사자 입장 선택 단계) | `"reviewed"` (문서 검토 완료) | `"answer"` (일반 법률 Q&A)
- **`understood` / `routing`**: `document_type_id`, `purpose_code`, `role`, `domain_code`, `life_domain_code`, `schema_type`, `fallback_level`, `confidence`
- **`document_summary`**: `overview`, `plain_summary`, `term_glossary`, `summary_box`(누락·주의 행 포함 2컬럼 조건표), `role_advantages`, `role_burdens`, `role_supplements`, `generation_mode`(`llm_grounded` | `rule_fallback`)
- **`must_follow_items[]`**: `category`(`prohibition`|`missing_fill`|`obligation`|`deadline`), `clause_title`, `action_text`, `reason`, `original_text`, `recommended_text`, `playbook_rule_id`, `finding_origin`, `primary_clause_index`, `contradicts_clause_index`, `contradicts_clause_title`, `contradicts_quote`, `contradiction_type`, `verified_legal_refs`
- **`contradiction_pairs[]`**: `pair_id`, `primary_clause_index`, `primary_clause_title`, `primary_quote`, `secondary_clause_index`, `secondary_clause_title`, `secondary_quote`, `contradiction_type`, `contradiction_type_label`, `menu_label`, `summary_ko`, `origin`, `guide_index`
- **`legality_assessment`**: `level`(`toxic_found`|`caution_needed`|`no_clear_violation`), `headline`, `summary`, `counts` (`total`, `risk_high`, `caution`, `clear`, `contradictions`), `clause_items`
- **`guide_legal_bases[]` / `clause_reviews[]`**: 가이드·조항별 실조문 검증 인용(`segment_id`, `source_type`, `title`, `path`, `quote`, `source_url`, `verification_status`, `statute_label`)
- **캐시 키 버전**: L2 `clean-paths-v5-no-easylaw`, L3 `structured-sections-v30-contradiction-graph`

---

## 9. 프론트엔드 UI 명세 (`web/src/app/assistant`)

- **파일 입력 UX**: 검색 바(`checkon-search-pill`) 내부 첨부 칩 배치, 검색 바 전역 드래그 앤 드롭(`onDragOver`/`onDrop`), 다중·이미지·PDF/DOCX 지원
- **서비스 안내 기준 박스**: 포털 너비와 정렬된 상시 펼침 안내 패널(`service_promise`)
- **검토 결과 2단계 화면 (`stage === "reviewed"`)**:
  - 상단 헤더 칩: 총 조항 수, `수정 N건`, `상호 모순 N건`, `보완 N건` 배지
  - 탭 전환: `전체 보기` / `핵심 요약·조건표` / `수정·보완 가이드` + 좌·우 분할 원본 뷰어(이미지 라이트박스 및 원문 하이라이트)
  - **상호 모순 요약 배너(`.contradiction-summary-banner`)**: 탐지된 모든 모순 쌍(`primary ↔ secondary`, 유형 태그, 요약)과 카드 스크롤 점프(`수정 가이드 보기 ↓`) 제공
  - **가이드 카드(`.action-guide-card`)**: 법령 요지 칩, 모순 유형 배지, **충돌 조항 원문 비교 박스(`.action-contradiction-box`)**, `원문 조항` ↔ `추천 수정 예시`(직접 편집·복사·보완 조건 입력·수정본 반영 토글)
  - **수정 계약서 PDF 내보내기**: 변경 대비표 포함 옵션과 함께 체크된 항목·모순 주석(`contradiction_note`)을 반영한 PDF 다운로드

---

## 10. 환경 변수(`.env`) · 기동 절차 · 검증 현황

### 10.1 주요 환경 변수 (값 제외, 구조 명세)
| 변수명 | 설명 | 비고 |
| --- | --- | --- |
| `APP_DATABASE_URL`, `APP_TEST_DATABASE_URL` | PostgreSQL 접속 URI (`postgresql+psycopg://...`) | 개발/테스트 DB `127.0.0.1:5433` (`paper_company`, `paper_company_test`) |
| `APP_AI_DEFAULT_PROVIDER` | 기본 AI 공급자 (`qwen` \| `gemini`) | 기본값 `qwen` (로컬 실행, 원문 외부 미전송) |
| `APP_QWEN_BASE_URL`, `APP_QWEN_MODEL` | Ollama 서버(`http://127.0.0.1:11434`) 및 태그(`qwen2.5:14b`) | 로컬 모델 설정 |
| `APP_GEMINI_API_KEY`, `APP_GEMINI_MODEL` | Gemini API 키 및 기본 모델(`gemini-3.5-flash-lite`) | UI 모델 선택기에서 고속 클라우드 감사 전환 가능 |
| `APP_AI_TIMEOUT_SECONDS`, `APP_AI_MAX_RETRIES_PER_CALL`, `APP_ANALYSIS_MAX_MODEL_CALLS` | AI 호출 타임아웃(180s), 재시도(2), 턴당 상한(20) | 예산 초과·오류 시 안전 폴백 |
| 경로 설정(`APP_DATA_DIR`, `APP_UPLOADS_DIR`, `APP_EXPORTS_DIR`, `APP_LOG_DIR`) | 프로젝트 루트 기준 파일 저장·로그 경로 | `.env` 내 상대 경로 자동 해석 |
| `ocLAW_API_OC`, `easylaw_api` | 국가법령정보센터 및 찾기쉬운 생활법령정보 OpenAPI 키 | 코퍼스 수집기 전용 |

### 10.2 기동 및 테스트 명령어
```powershell
# 1. DB 마이그레이션 (DEV / TEST)
.\.venv\Scripts\alembic.exe upgrade head

# 2. FastAPI 백엔드 (8000) & 백그라운드 워커
.\.venv\Scripts\uvicorn.exe checkon.main:app --host 127.0.0.1 --port 8000
.\.venv\Scripts\python.exe -m checkon.worker

# 3. Next.js 프론트엔드 (3000) & 타입 검사
cd web; npm run dev -- --port 3000
cd web; .\node_modules\.bin\tsc --noEmit

# 4. 전체 백엔드 단위·통합 테스트
.\.venv\Scripts\python.exe -m pytest -q research/tests
```

### 10.3 최신 검증 결과 요약 (2026-12-04 기준)
- **`pytest -q research/tests`**: **`186 passed`** (Playbook 계층·실조문 참조·5쪽 전세계약서 독소/모순 탐지·특약 우선 우회·수치 불일치·신규 5개 패밀리 스펙 포함)
- **`tsc --noEmit` & 프론트 `/assistant`**: TypeScript 오류 `0건`, HTTP `200` (`has_error: False`)
- **라이브 E2E 검증 (`gemini-3.5-flash-lite`, `generation_mode: llm_grounded`)**:
  - **주택 전세계약서 PDF**: 총 25조항 전수 감사, **독소 3건 (`전입신고·확정일자`, `계약갱신요구권`, `보증금 반환·선인도`) + 상호 모순 2건 (`c_9_7 nullification`, `c_21_22 direct_conflict`)** 탐지 및 수정 PDF 내보내기·DB 영속화 완료
  - **가맹계약서 샘플 (`contract.franchise_agency`)**: 전용 조건표 7행 생성, **특약 우선 우회(`override_trap`) + 위약금 비율 불일치(`10%` vs `35%`, `asymmetry_or_numeric`)** 탐지 완료
