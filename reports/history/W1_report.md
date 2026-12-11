# W1 스키마·시드 적용 기록

## 준비한 변경

- M1은 영역과 콘텐츠 정책 및 행위 유형을 관리합니다.
- M2는 조문 키, 판례 메타, 판례 인용 조문, 검색 구간과 용어집을 관리합니다.
- M3는 쟁점 카탈로그, 트리거와 근거, 검증 및 감사 이력을 관리합니다.
- M4는 사실, 매칭, 피드백, 개정본 스냅샷, 교차 검증을 관리합니다. 분석과 개정본을 참조하는 키는 bigint와 삭제 연쇄 관계를 사용합니다.
- 데이터 리비전은 정책·플래그 시드와 초안 상태를 조회하는 `v_content_readiness`를 추가합니다. 서비스 플래그의 기본값은 off입니다.

## 적용 및 확인 절차

`scripts/issue_dev_alembic.py`는 개발 DB 5433만 대상으로 삼습니다. W0 복원과 기준선 대조 후 `upgrade head`, `downgrade 20261128_v12_easylaw_runs`, `upgrade head`를 수행합니다.

시드 건수는 `SELECT count(*)`로 `legal_domains`, `fact_action_types`, `feature_flags`, `source_policy` 각각 확인합니다. FK와 CHECK는 `pg_constraint`에서 확인합니다.

## 남은 작업

- 5433 적용 결과 및 초기 시드 검토 기록.
- W2의 파생 데이터 및 분류 매핑 구축.

## 개발 DB 검증 결과

- 업그레이드 → 신규 리비전만 다운그레이드 → 재업그레이드 성공.
- 기존 법령·검색·분석 컬럼 구성과 주요 8개 테이블의 행 수 일치.
- 시드 건수: {'legal_domains': 10, 'fact_action_types': 37, 'feature_flags': 3, 'source_policy': 4, 'engine_parameters': 19, 'v_content_readiness': 36}

## 제약

```sql
SELECT conrelid::regclass::text,conname,contype,pg_get_constraintdef(oid)
 FROM pg_constraint WHERE conrelid::regclass::text IN
 ('legal_domains','domain_mappings','court_name_map','law_aliases','source_policy','coverage_profile','feature_flags','engine_parameters','domain_policies','disclaimer_templates','ui_labels','fact_action_types','emergency_cues','expert_resources','verifier_versions','verifier_controls','law_article_index','prec_facets','prec_statute_refs','chunk_scope','object_lexicon','object_synonyms','issue_catalog','issue_triggers','issue_bases','issue_questions','issue_actions','catalog_candidates','issue_verification_log','issue_claims','issue_audits','case_facts','other_verb_stats','issue_matches','card_feedback','issue_card_snapshots','crosscheck_results')
 ORDER BY 1,2
```

| table | constraint | type | definition |
| --- | --- | --- | --- |
| card_feedback | card_feedback_kind_check | c | CHECK (((kind)::text = ANY ((ARRAY['helpful'::character varying, 'not_relevant'::character varying, 'incorrect'::character varying])::text[]))) |
| card_feedback | card_feedback_match_id_fkey | f | FOREIGN KEY (match_id) REFERENCES issue_matches(id) ON DELETE CASCADE |
| card_feedback | card_feedback_pkey | p | PRIMARY KEY (id) |
| case_facts | case_facts_action_type_fkey | f | FOREIGN KEY (action_type) REFERENCES fact_action_types(code) |
| case_facts | case_facts_analysis_id_fkey | f | FOREIGN KEY (analysis_id) REFERENCES analyses(id) ON DELETE CASCADE |
| case_facts | case_facts_attribution_check | c | CHECK (((attribution)::text = ANY ((ARRAY['self'::character varying, 'document'::character varying, 'counterparty'::character varying, 'third'::character varying])::text[]))) |
| case_facts | case_facts_certainty_check | c | CHECK (((certainty)::text = ANY ((ARRAY['stated'::character varying, 'inferred'::character varying])::text[]))) |
| case_facts | case_facts_check | c | CHECK ((((action_type)::text <> 'other'::text) OR (other_verb IS NOT NULL))) |
| case_facts | case_facts_date_status_check | c | CHECK (((date_status)::text = ANY ((ARRAY['exact'::character varying, 'relative_resolved'::character varying, 'year_missing'::character varying, 'none'::character varying])::text[]))) |
| case_facts | case_facts_pkey | p | PRIMARY KEY (id) |
| case_facts | case_facts_polarity_check | c | CHECK (((polarity)::text = ANY ((ARRAY['affirmed'::character varying, 'negated'::character varying, 'hypothetical'::character varying, 'asked'::character varying])::text[]))) |
| case_facts | case_facts_source_kind_check | c | CHECK (((source_kind)::text = ANY ((ARRAY['document'::character varying, 'turn'::character varying])::text[]))) |
| catalog_candidates | catalog_candidates_pkey | p | PRIMARY KEY (id) |
| chunk_scope | chunk_scope_chunk_id_fkey | f | FOREIGN KEY (chunk_id) REFERENCES search_chunks(id) |
| chunk_scope | chunk_scope_document_id_fkey | f | FOREIGN KEY (document_id) REFERENCES legal_documents(id) |
| chunk_scope | chunk_scope_pkey | p | PRIMARY KEY (chunk_id) |
| chunk_scope | chunk_scope_segment_id_fkey | f | FOREIGN KEY (segment_id) REFERENCES legal_segments(id) |
| chunk_scope | chunk_scope_segment_kind_check | c | CHECK (((segment_kind)::text = ANY ((ARRAY['article'::character varying, 'paragraph'::character varying, 'heading'::character varying, 'addendum'::character varying, 'holding'::character varying, 'summary'::character varying, 'ref_statutes'::character varying, 'ref_precedents'::character varying, 'reason'::character varying, 'order'::character varying, 'parties'::character varying, 'claims'::character varying, 'body'::character varying, 'easylaw_section'::character varying, 'other'::character varying])::text[]))) |
| court_name_map | court_name_map_pkey | p | PRIMARY KEY (raw_name) |
| court_name_map | court_name_map_tier_check | c | CHECK (((tier)::text = ANY ((ARRAY['supreme'::character varying, 'high'::character varying, 'district'::character varying, 'family'::character varying, 'administrative'::character varying, 'patent'::character varying, 'military'::character varying, 'other'::character varying])::text[]))) |
| coverage_profile | coverage_profile_content_status_check | c | CHECK (((content_status)::text = ANY ((ARRAY['draft'::character varying, 'confirmed'::character varying])::text[]))) |
| coverage_profile | coverage_profile_pkey | p | PRIMARY KEY (source_type) |
| crosscheck_results | crosscheck_results_analysis_id_fkey | f | FOREIGN KEY (analysis_id) REFERENCES analyses(id) ON DELETE CASCADE |
| crosscheck_results | crosscheck_results_pkey | p | PRIMARY KEY (id) |
| disclaimer_templates | disclaimer_templates_content_status_check | c | CHECK (((content_status)::text = ANY ((ARRAY['draft'::character varying, 'confirmed'::character varying])::text[]))) |
| disclaimer_templates | disclaimer_templates_pkey | p | PRIMARY KEY (code) |
| domain_mappings | domain_mappings_domain_code_fkey | f | FOREIGN KEY (domain_code) REFERENCES legal_domains(code) |
| domain_mappings | domain_mappings_map_kind_check | c | CHECK (((map_kind)::text = ANY ((ARRAY['prec_case_type'::character varying, 'law_title'::character varying, 'law_department'::character varying, 'easylaw_major'::character varying, 'manual'::character varying])::text[]))) |
| domain_mappings | domain_mappings_map_kind_key_text_domain_code_key | u | UNIQUE (map_kind, key_text, domain_code) |
| domain_mappings | domain_mappings_pkey | p | PRIMARY KEY (id) |
| domain_policies | domain_policies_content_status_check | c | CHECK (((content_status)::text = ANY ((ARRAY['draft'::character varying, 'confirmed'::character varying])::text[]))) |
| domain_policies | domain_policies_domain_code_fkey | f | FOREIGN KEY (domain_code) REFERENCES legal_domains(code) |
| domain_policies | domain_policies_pkey | p | PRIMARY KEY (domain_code) |
| emergency_cues | emergency_cues_content_status_check | c | CHECK (((content_status)::text = ANY ((ARRAY['draft'::character varying, 'confirmed'::character varying])::text[]))) |
| emergency_cues | emergency_cues_pkey | p | PRIMARY KEY (id) |
| engine_parameters | engine_parameters_pkey | p | PRIMARY KEY (key) |
| expert_resources | expert_resources_check | c | CHECK (((source_segment_id IS NOT NULL) OR ((official_source_url IS NOT NULL) AND (verified_by IS NOT NULL)))) |
| expert_resources | expert_resources_pkey | p | PRIMARY KEY (id) |
| expert_resources | expert_resources_source_segment_id_fkey | f | FOREIGN KEY (source_segment_id) REFERENCES legal_segments(id) |
| fact_action_types | fact_action_types_merged_into_fkey | f | FOREIGN KEY (merged_into) REFERENCES fact_action_types(code) |
| fact_action_types | fact_action_types_pkey | p | PRIMARY KEY (code) |
| feature_flags | feature_flags_pkey | p | PRIMARY KEY (key) |
| issue_actions | issue_actions_basis_segment_id_fkey | f | FOREIGN KEY (basis_segment_id) REFERENCES legal_segments(id) |
| issue_actions | issue_actions_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_actions | issue_actions_pkey | p | PRIMARY KEY (id) |
| issue_audits | issue_audits_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_audits | issue_audits_pkey | p | PRIMARY KEY (id) |
| issue_audits | issue_audits_verdict_check | c | CHECK (((verdict)::text = ANY ((ARRAY['ok'::character varying, 'fix'::character varying, 'retire'::character varying])::text[]))) |
| issue_bases | issue_bases_basis_kind_check | c | CHECK (((basis_kind)::text = ANY ((ARRAY['law'::character varying, 'easylaw'::character varying, 'prec'::character varying])::text[]))) |
| issue_bases | issue_bases_check | c | CHECK ((quote_end > quote_start)) |
| issue_bases | issue_bases_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_bases | issue_bases_pkey | p | PRIMARY KEY (id) |
| issue_bases | issue_bases_role_check | c | CHECK (((role)::text = ANY ((ARRAY['primary'::character varying, 'supporting'::character varying])::text[]))) |
| issue_bases | issue_bases_segment_id_fkey | f | FOREIGN KEY (segment_id) REFERENCES legal_segments(id) |
| issue_card_snapshots | issue_card_snapshots_analysis_id_fkey | f | FOREIGN KEY (analysis_id) REFERENCES analyses(id) ON DELETE CASCADE |
| issue_card_snapshots | issue_card_snapshots_case_revision_id_fkey | f | FOREIGN KEY (case_revision_id) REFERENCES case_revisions(id) ON DELETE CASCADE |
| issue_card_snapshots | issue_card_snapshots_case_revision_id_key | u | UNIQUE (case_revision_id) |
| issue_card_snapshots | issue_card_snapshots_pkey | p | PRIMARY KEY (id) |
| issue_catalog | issue_catalog_check | c | CHECK ((((status)::text <> 'approved'::text) OR (approved_by IS NOT NULL))) |
| issue_catalog | issue_catalog_deadline_kind_check | c | CHECK (((deadline_kind)::text = ANY ((ARRAY['none'::character varying, 'statutory'::character varying, 'procedural'::character varying, 'unknown'::character varying])::text[]))) |
| issue_catalog | issue_catalog_issue_code_revision_key | u | UNIQUE (issue_code, revision) |
| issue_catalog | issue_catalog_origin_check | c | CHECK (((origin)::text = ANY ((ARRAY['law_rule'::character varying, 'easylaw'::character varying, 'prec'::character varying, 'manual'::character varying, 'crosscheck'::character varying])::text[]))) |
| issue_catalog | issue_catalog_pkey | p | PRIMARY KEY (id) |
| issue_catalog | issue_catalog_severity_check | c | CHECK (((severity >= 1) AND (severity <= 3))) |
| issue_catalog | issue_catalog_status_check | c | CHECK (((status)::text = ANY ((ARRAY['draft'::character varying, 'review'::character varying, 'auto_verified'::character varying, 'approved'::character varying, 'retired'::character varying])::text[]))) |
| issue_catalog | issue_catalog_tier_check | c | CHECK (((tier)::text = ANY ((ARRAY['T1'::character varying, 'T2'::character varying])::text[]))) |
| issue_catalog | issue_catalog_verification_path_check | c | CHECK (((verification_path)::text = ANY ((ARRAY['system'::character varying, 'user'::character varying])::text[]))) |
| issue_catalog | issue_catalog_verified_by_check | c | CHECK (((verified_by IS NULL) OR (verified_by ~~ 'system:%'::text))) |
| issue_claims | issue_claims_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_claims | issue_claims_pkey | p | PRIMARY KEY (id) |
| issue_claims | issue_claims_segment_id_fkey | f | FOREIGN KEY (segment_id) REFERENCES legal_segments(id) |
| issue_claims | issue_claims_verdict_check | c | CHECK (((verdict)::text = ANY ((ARRAY['support'::character varying, 'partial'::character varying, 'reject'::character varying])::text[]))) |
| issue_claims | issue_claims_verifier_version_fkey | f | FOREIGN KEY (verifier_version) REFERENCES verifier_versions(version) |
| issue_matches | issue_matches_analysis_id_fkey | f | FOREIGN KEY (analysis_id) REFERENCES analyses(id) ON DELETE CASCADE |
| issue_matches | issue_matches_grade_check | c | CHECK ((grade = ANY (ARRAY['A'::bpchar, 'B'::bpchar]))) |
| issue_matches | issue_matches_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_matches | issue_matches_match_level_check | c | CHECK (((match_level)::text = ANY ((ARRAY['full'::character varying, 'partial'::character varying, 'relevance'::character varying])::text[]))) |
| issue_matches | issue_matches_pkey | p | PRIMARY KEY (id) |
| issue_matches | issue_matches_source_check | c | CHECK (((source)::text = ANY ((ARRAY['catalog_t1'::character varying, 'catalog_t2'::character varying, 'retrieval'::character varying, 'pattern'::character varying, 'crosscheck'::character varying])::text[]))) |
| issue_questions | issue_questions_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_questions | issue_questions_pkey | p | PRIMARY KEY (id) |
| issue_questions | issue_questions_trigger_id_fkey | f | FOREIGN KEY (trigger_id) REFERENCES issue_triggers(id) |
| issue_triggers | issue_triggers_action_type_fkey | f | FOREIGN KEY (action_type) REFERENCES fact_action_types(code) |
| issue_triggers | issue_triggers_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_triggers | issue_triggers_object_lexicon_id_fkey | f | FOREIGN KEY (object_lexicon_id) REFERENCES object_lexicon(id) |
| issue_triggers | issue_triggers_pkey | p | PRIMARY KEY (id) |
| issue_triggers | issue_triggers_polarity_check | c | CHECK (((polarity)::text = ANY ((ARRAY['affirmed'::character varying, 'negated'::character varying, 'hypothetical'::character varying, 'asked'::character varying])::text[]))) |
| issue_triggers | issue_triggers_value_operator_check | c | CHECK (((value_operator)::text = ANY ((ARRAY['exists'::character varying, 'eq'::character varying, 'gte'::character varying, 'lte'::character varying, 'contains'::character varying])::text[]))) |
| issue_verification_log | issue_verification_log_issue_id_fkey | f | FOREIGN KEY (issue_id) REFERENCES issue_catalog(id) |
| issue_verification_log | issue_verification_log_pkey | p | PRIMARY KEY (id) |
| issue_verification_log | issue_verification_log_result_check | c | CHECK (((result)::text = ANY ((ARRAY['pass'::character varying, 'fail'::character varying, 'warn'::character varying])::text[]))) |
| issue_verification_log | issue_verification_log_verifier_version_fkey | f | FOREIGN KEY (verifier_version) REFERENCES verifier_versions(version) |
| law_aliases | law_aliases_alias_law_document_id_key | u | UNIQUE (alias, law_document_id) |
| law_aliases | law_aliases_alias_type_check | c | CHECK (((alias_type)::text = ANY ((ARRAY['abbreviation'::character varying, 'former_name'::character varying, 'spacing_variant'::character varying])::text[]))) |
| law_aliases | law_aliases_law_document_id_fkey | f | FOREIGN KEY (law_document_id) REFERENCES legal_documents(id) |
| law_aliases | law_aliases_pkey | p | PRIMARY KEY (id) |
| law_article_index | law_article_index_index_status_check | c | CHECK (((index_status)::text = ANY ((ARRAY['ok'::character varying, 'mismatch'::character varying])::text[]))) |
| law_article_index | law_article_index_law_document_id_fkey | f | FOREIGN KEY (law_document_id) REFERENCES legal_documents(id) |
| law_article_index | law_article_index_pkey | p | PRIMARY KEY (id) |
| law_article_index | law_article_index_segment_id_fkey | f | FOREIGN KEY (segment_id) REFERENCES legal_segments(id) |
| law_article_index | law_article_index_segment_id_parser_version_key | u | UNIQUE (segment_id, parser_version) |
| law_article_index | law_article_index_unit_kind_check | c | CHECK (((unit_kind)::text = ANY ((ARRAY['article'::character varying, 'paragraph'::character varying, 'heading'::character varying, 'addendum'::character varying, 'other'::character varying])::text[]))) |
| law_article_index | law_article_index_version_id_fkey | f | FOREIGN KEY (version_id) REFERENCES legal_versions(id) |
| legal_domains | legal_domains_parent_code_fkey | f | FOREIGN KEY (parent_code) REFERENCES legal_domains(code) |
| legal_domains | legal_domains_pkey | p | PRIMARY KEY (code) |
| object_lexicon | object_lexicon_pkey | p | PRIMARY KEY (id) |
| object_lexicon | object_lexicon_source_check | c | CHECK (((source)::text = ANY ((ARRAY['law_title'::character varying, 'easylaw_heading'::character varying, 'law_definition'::character varying, 'manual'::character varying])::text[]))) |
| object_lexicon | object_lexicon_source_segment_id_fkey | f | FOREIGN KEY (source_segment_id) REFERENCES legal_segments(id) |
| object_lexicon | object_lexicon_term_norm_source_segment_id_key | u | UNIQUE (term_norm, source_segment_id) |
| object_synonyms | object_synonyms_lexicon_id_fkey | f | FOREIGN KEY (lexicon_id) REFERENCES object_lexicon(id) |
| object_synonyms | object_synonyms_pkey | p | PRIMARY KEY (id) |
| object_synonyms | object_synonyms_source_check | c | CHECK (((source)::text = ANY ((ARRAY['law_text'::character varying, 'spacing_variant'::character varying, 'manual'::character varying])::text[]))) |
| other_verb_stats | other_verb_stats_pkey | p | PRIMARY KEY (verb_norm) |
| other_verb_stats | other_verb_stats_status_check | c | CHECK (((status)::text = ANY ((ARRAY['open'::character varying, 'proposed'::character varying, 'mapped'::character varying, 'ignored'::character varying])::text[]))) |
| prec_facets | prec_facets_case_domain_check | c | CHECK (((case_domain)::text = ANY ((ARRAY['civil'::character varying, 'criminal'::character varying, 'tax'::character varying, 'admin'::character varying, 'family'::character varying, 'patent'::character varying, 'other'::character varying])::text[]))) |
| prec_facets | prec_facets_date_status_check | c | CHECK (((date_status)::text = ANY ((ARRAY['ok'::character varying, 'missing'::character varying, 'era_converted'::character varying, 'unparseable'::character varying])::text[]))) |
| prec_facets | prec_facets_pkey | p | PRIMARY KEY (prec_document_id) |
| prec_facets | prec_facets_prec_document_id_fkey | f | FOREIGN KEY (prec_document_id) REFERENCES legal_documents(id) |
| prec_statute_refs | prec_statute_refs_check | c | CHECK ((((link_status)::text = 'resolved'::text) = (law_segment_id IS NOT NULL))) |
| prec_statute_refs | prec_statute_refs_law_document_id_fkey | f | FOREIGN KEY (law_document_id) REFERENCES legal_documents(id) |
| prec_statute_refs | prec_statute_refs_law_segment_id_fkey | f | FOREIGN KEY (law_segment_id) REFERENCES legal_segments(id) |
| prec_statute_refs | prec_statute_refs_law_version_id_fkey | f | FOREIGN KEY (law_version_id) REFERENCES legal_versions(id) |
| prec_statute_refs | prec_statute_refs_link_status_check | c | CHECK (((link_status)::text = ANY ((ARRAY['resolved'::character varying, 'law_not_in_db'::character varying, 'law_ambiguous'::character varying, 'article_unresolved'::character varying, 'parse_failed'::character varying])::text[]))) |
| prec_statute_refs | prec_statute_refs_parse_status_check | c | CHECK (((parse_status)::text = ANY ((ARRAY['parsed'::character varying, 'partial'::character varying, 'failed'::character varying])::text[]))) |
| prec_statute_refs | prec_statute_refs_pkey | p | PRIMARY KEY (id) |
| prec_statute_refs | prec_statute_refs_prec_document_id_fkey | f | FOREIGN KEY (prec_document_id) REFERENCES legal_documents(id) |
| prec_statute_refs | prec_statute_refs_resolution_method_check | c | CHECK (((resolution_method)::text = ANY ((ARRAY['exact_title'::character varying, 'alias'::character varying, 'manual'::character varying])::text[]))) |
| prec_statute_refs | prec_statute_refs_source_segment_id_fkey | f | FOREIGN KEY (source_segment_id) REFERENCES legal_segments(id) |
| prec_statute_refs | prec_statute_refs_source_segment_id_item_ordinal_ref_ordina_key | u | UNIQUE (source_segment_id, item_ordinal, ref_ordinal, parser_version) |
| source_policy | source_policy_pkey | p | PRIMARY KEY (source_type, collection_method) |
| ui_labels | ui_labels_content_status_check | c | CHECK (((content_status)::text = ANY ((ARRAY['draft'::character varying, 'confirmed'::character varying])::text[]))) |
| ui_labels | ui_labels_pkey | p | PRIMARY KEY (code) |
| verifier_controls | verifier_controls_expected_check | c | CHECK (((expected)::text = ANY ((ARRAY['support'::character varying, 'reject'::character varying])::text[]))) |
| verifier_controls | verifier_controls_kind_check | c | CHECK (((kind)::text = ANY ((ARRAY['pos'::character varying, 'neg'::character varying])::text[]))) |
| verifier_controls | verifier_controls_pkey | p | PRIMARY KEY (id) |
| verifier_controls | verifier_controls_segment_id_fkey | f | FOREIGN KEY (segment_id) REFERENCES legal_segments(id) |
| verifier_versions | verifier_versions_pkey | p | PRIMARY KEY (version) |
| verifier_versions | verifier_versions_status_check | c | CHECK (((status)::text = ANY ((ARRAY['pending'::character varying, 'enabled'::character varying, 'disabled'::character varying])::text[]))) |
