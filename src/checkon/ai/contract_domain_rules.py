"""Declarative domain dictionaries, toxic-clause rules, and role/summary specs for contract review."""
from __future__ import annotations

import re
from typing import Any

ROLE_DISPLAY: dict[str, tuple[str, str]] = {
    "tenant": ("임차인 (세입자)", "보증금 보호, 대항력, 과도한 원상복구·특약 위험 중심으로 검토합니다."),
    "landlord": ("임대인 (집주인)", "차임 연체·명도, 공제 한도, 계약 갱신 거절 요건 중심으로 검토합니다."),
    "employee": ("근로자 (직원)", "임금·퇴직금, 근로시간, 부당해고·불리한 징계 조항 중심으로 검토합니다."),
    "employer": ("사용자 (고용주)", "근로기준법 강행규정 준수, 수습·비밀유지·경업 요건 중심으로 검토합니다."),
    "borrower": ("채무자 (차주)", "최고이자율·선이자 공제, 기한이익 상실, 과도한 연체이자 중심으로 검토합니다."),
    "lender": ("채권자 (대주)", "원리금 회수 절차, 이자제한법 준수, 기한이익 상실 통지 요건 중심으로 검토합니다."),
    "consumer": ("이용자 (회원·소비자)", "사업자 면책, 환불·청약철회 제한, 자동 갱신·전속관할 중심으로 검토합니다."),
    "provider": ("사업자 (운영사)", "약관규제법상 무효 위험, 사전 통지·책임 한계 규정 적법성 중심으로 검토합니다."),
    "contractor": ("수급인 (프리랜서)", "대금 지급 기한, 검수 기준, 지식재산권 귀속, 지체상금 상한 중심으로 검토합니다."),
    "client": ("발주자 (위탁자)", "산출물 검수·납품 지연, 지식재산권 확보, 비밀유지·하자 보수 중심으로 검토합니다."),
    "buyer": ("매수인 (구매자)", "하자담보책임, 인도 지연 해제권, 계약금 반환 조건 중심으로 검토합니다."),
    "seller": ("매도인 (공급자)", "대금 지급·지연손해금, 소유권 유보, 위험부담 이전 시점 중심으로 검토합니다."),
    "recipient": ("정보수령자", "비밀정보 예외 사유, 존속기간 상한, 과도한 경업금지·위약벌 중심으로 검토합니다."),
    "discloser": ("정보제공자", "목적 외 사용 금지, 계약 종료 시 파기·반환, 유출 시 구제 수단 중심으로 검토합니다."),
    "both": ("통합 검토", "계약서 전반의 수정·보완 필요 조항과 법적 분쟁 소지를 통합 점검합니다."),
}

CATEGORY_LABELS: dict[str, str] = {
    "parties": "계약 주체",
    "scope": "목적·범위",
    "duration": "기간·갱신",
    "payments": "금액·대금·보증금",
    "performance": "이행·인도",
    "termination": "해지·해제",
    "penalties": "위약금·손해배상",
    "deadlines": "기한·통지",
    "interest": "이자·연체",
    "disputes": "분쟁·관할",
    "privacy": "개인정보·비밀",
    "signatures": "서명·날인",
    "special": "특약사항",
    "other": "일반 조항",
}

CATEGORY_LAW_HINTS: dict[str, list[str]] = {
    "payments": ["보증금", "임금", "대금 지급"],
    "termination": ["계약 해지", "청약철회", "위약금"],
    "penalties": ["손해배상", "면책 조항", "위약벌"],
    "interest": ["이자제한", "지연손해금", "최고이자율"],
    "privacy": ["개인정보", "비밀유지"],
    "disputes": ["전속관할", "불공정약관"],
    "special": ["강행규정", "불리한 약정", "특약"],
    "duration": ["계약 기간", "자동 갱신"],
}

DOC_DOMAIN_QUERY_HINTS: dict[str, list[str]] = {
    "contract.lease": ["임대차 보증금 반환 동시이행", "전입신고 대항력 계약갱신요구권"],
    "contract.lease.housing": ["주택임대차보호법 대항력 계약갱신", "보증금 반환 동시이행"],
    "contract.lease.commercial": ["상가건물 임대차 권리금 회수", "계약갱신요구 보증금 반환"],
    "contract.employment": ["근로자 임금 가산수당 연차휴가", "위약금 손해배상액 예정 금지"],
    "contract.loan": ["이자 최고이자율 초과 무효", "선이자 공제 이자 간주"],
    "terms.service": ["고의 중대한 과실 책임 배제 무효", "청약철회 환급"],
    "terms.consumer_life": ["청약철회 환불 위약금", "고의 중대한 과실 책임 배제 무효"],
    "terms.insurance": ["약관 교부 설명 의무", "보상하지 아니하는 손해 면책"],
    "contract.service": ["용역 대금 지급 검수", "저작권 지식재산권 귀속"],
    "contract.sale": ["매도인 하자담보책임", "계약금 위약금 해제"],
    "contract.nda": ["영업비밀 침해 금지", "경업금지 직업선택 자유"],
    "contract.franchise_agency": ["가맹점 영업지역 침해 금지", "불공정 거래조건 변경"],
    "contract.ip_creative": ["저작재산권 양도 2차적저작물", "수익 정산 불공정"],
    "contract.invest_partner": ["조합 손익분배 회계검사", "벤처투자 신의성실"],
    "contract.settlement": ["화해계약 착오 임치", "신의성실 손해배상"],
}

DOC_LAW_TITLE_HINTS: dict[str, tuple[str, ...]] = {
    "contract.loan": ("이자제한법", "대부업 등의 등록 및 금융이용자 보호에 관한 법률", "약관의 규제에 관한 법률", "민법"),
    "contract.employment": ("근로기준법", "근로자퇴직급여 보장법", "최저임금법", "기간제 및 단시간근로자 보호 등에 관한 법률"),
    "contract.lease": ("주택임대차보호법", "상가건물 임대차보호법", "약관의 규제에 관한 법률", "민법"),
    "contract.lease.housing": ("주택임대차보호법", "약관의 규제에 관한 법률", "민법"),
    "contract.lease.commercial": ("상가건물 임대차보호법", "약관의 규제에 관한 법률", "민법"),
    "terms.service": ("약관의 규제에 관한 법률", "전자상거래 등에서의 소비자보호에 관한 법률", "소비자기본법", "민법"),
    "terms.consumer_life": ("약관의 규제에 관한 법률", "전자상거래 등에서의 소비자보호에 관한 법률", "할부거래에 관한 법률", "방문판매 등에 관한 법률", "민법"),
    "terms.insurance": ("상법", "보험업법", "금융소비자 보호에 관한 법률", "약관의 규제에 관한 법률"),
    "contract.service": ("하도급거래 공정화에 관한 법률", "약관의 규제에 관한 법률", "저작권법", "민법"),
    "contract.sale": ("민법", "전자상거래 등에서의 소비자보호에 관한 법률", "할부거래에 관한 법률", "약관의 규제에 관한 법률"),
    "contract.nda": ("부정경쟁방지 및 영업비밀보호에 관한 법률", "개인정보 보호법", "약관의 규제에 관한 법률", "저작권법", "근로기준법", "민법"),
    "contract.franchise_agency": ("가맹사업거래의 공정화에 관한 법률", "대리점거래의 공정화에 관한 법률", "약관의 규제에 관한 법률", "민법"),
    "contract.ip_creative": ("저작권법", "예술인 복지법", "약관의 규제에 관한 법률", "민법"),
    "contract.invest_partner": ("민법", "상법", "벤처투자 촉진에 관한 법률", "약관의 규제에 관한 법률"),
    "contract.settlement": ("민법", "약관의 규제에 관한 법률"),
}
_DEFAULT_LAW_TITLE_HINTS: tuple[str, ...] = ("약관의 규제에 관한 법률", "민법")

DOC_EASYLAW_DOMAINS: dict[str, tuple[str, ...]] = {
    "contract.lease": ("부동산/임대차",),
    "contract.lease.housing": ("부동산/임대차",),
    "contract.lease.commercial": ("부동산/임대차", "사업"),
    "contract.employment": ("근로/노동",),
    "contract.loan": ("금융/금전",),
    "terms.service": ("소비자", "정보통신/기술"),
    "terms.consumer_life": ("소비자", "문화/여가생활"),
    "terms.insurance": ("금융/금전", "소비자"),
    "contract.service": ("창업", "사업", "민형사/소송"),
    "contract.sale": ("소비자", "사업", "민형사/소송"),
    "contract.nda": ("사업", "정보통신/기술", "민형사/소송"),
    "contract.franchise_agency": ("사업", "창업"),
    "contract.ip_creative": ("사업", "문화/여가생활", "정보통신/기술"),
    "contract.invest_partner": ("창업", "사업", "금융/금전"),
    "contract.settlement": ("민형사/소송", "소비자"),
}

_DOC_EASYLAW_RULES: dict[str, tuple[re.Pattern[str], re.Pattern[str] | None]] = {
    "contract.lease": (
        re.compile(r"임대차|임차인|임대인|보증금|전세|월세|차임|주택임대|상가건물|확정일자|대항력|계약갱신|원상회복|묵시적"),
        re.compile(r"근로계약|근로기준법|건설일용근로|사용자와\s*근로자|퇴직금|주휴일|가맹점|유언|입양|혼인"),
    ),
    "contract.employment": (
        re.compile(r"근로|임금|수당|휴가|퇴직|근로계약|해고|4대\s*보험|근로기준법|사용자"),
        re.compile(r"임대차|전세보증금|전세권|부동산|분양"),
    ),
    "contract.loan": (
        re.compile(r"차용|금전|대부|이자|원금|변제|채권자|채무자|연체|최고이자율|기한의?\s*이익|담보|보증"),
        re.compile(r"근로계약|일용근로|임대차|전세보증금|지방자치단체"),
    ),
    "contract.service": (
        re.compile(r"용역|위탁|하도급|수급|도급|지식재산권|저작권|검수|대금|계약"),
        re.compile(r"지방자치단체|국가계약|입찰|수의계약|근로기준법|건설일용근로|국방"),
    ),
    "terms.service": (
        re.compile(r"약관|전자상거래|청약철회|환불|이용자|사업자|면책|소비자"),
        re.compile(r"근로계약|건설일용|국방|가맹점|지방자치단체"),
    ),
    "terms.insurance": (
        re.compile(r"보험|보험계약자|보험금|보험료|청약철회|면책|알릴\s*의무"),
        re.compile(r"근로계약|임대차|전세|지방자치단체"),
    ),
    "contract.sale": (
        re.compile(r"매매|매도인|매수인|대금|계약금|인도|하자담보|해제"),
        re.compile(r"근로계약|일용근로|국방|지방자치단체"),
    ),
    "contract.nda": (
        re.compile(r"비밀유지|영업비밀|부정경쟁|기밀|경업|지식재산"),
        re.compile(r"근로기준법|건설일용|임대차|혼인|지방자치단체"),
    ),
    "contract.franchise_agency": (
        re.compile(r"가맹|대리점|영업지역|로열티|가맹금|정보공개서|공정거래"),
        re.compile(r"근로기준법|주택임대차|혼인|지방자치단체"),
    ),
    "contract.ip_creative": (
        re.compile(r"저작|지식재산|2차적저작물|출판|콘텐츠|웹툰|전속|로열티"),
        re.compile(r"주택임대차|일용근로|지방자치단체"),
    ),
    "contract.invest_partner": (
        re.compile(r"투자|지분|신주|전환사채|동업|조합|주주간|우선권|회계"),
        re.compile(r"주택임대차|일용근로|지방자치단체"),
    ),
    "contract.settlement": (
        re.compile(r"합의|화해|손해배상|부제소|면책|임치|반환"),
        re.compile(r"일용근로|국방|지방자치단체"),
    ),
    "terms.consumer_life": (
        re.compile(r"약관|회원|이용권|위약금|청약철회|환불|상조|헬스|여행|소비자"),
        re.compile(r"근로계약|건설일용|국방|지방자치단체"),
    ),
}
_EASYLAW_TOPIC_STOPWORDS = frozenset({
    "계약", "계약서", "약관", "조항", "항목", "기준", "내용", "명시", "요청", "확인",
    "문서", "서명", "보완", "검토", "주의", "사항", "법령", "적법성", "구체적", "관련",
})

_PARTY_MARKERS = (
    ("임차인", "임대인"),
    ("세입자", "집주인"),
    ("근로자", "사용자"),
    ("채무자", "채권자"),
    ("계약자", "회사"),
    ("이용자", "사업자"),
    ("회원", "회사"),
    ("수급인", "발주자"),
    ("수탁자", "위탁자"),
    ("을", "갑"),
    ("매수인", "매도인"),
    ("정보수령자", "정보제공자"),
)

UNIVERSAL_TOXIC_PATTERNS: tuple[dict[str, Any], ...] = (
    {
        "level": "critical",
        "desc": "고의·중과실 책임 전면 배제 (약관규제법 제7조 등 무효 소지)",
        "pattern": r"(?:고의\s*(?:또는|및)?\s*중(?:대한)?\s*과실).{0,40}(?:책임.{0,15}(?:지지\s*않|면제|배제)|일체.{0,15}책임.{0,15}없)",
    },
    {
        "level": "critical",
        "desc": "일방적 환불·해지 전면 금지 (약관규제법 제9조 등 확인 필요)",
        "pattern": r"(?:어떠한\s*경우에도|일체)\s*(?:환불|반환|해지|해제).{0,15}(?:불가|할\s*수\s*없|않)",
    },
    {
        "level": "warn",
        "desc": "상대방 소재지 전속관할 강제 (불공정 관할 조항 여부 확인)",
        "pattern": r"(?:소송|분쟁).{0,25}(?:본점|본사|회사|사업자|갑).{0,15}(?:소재지|관할).{0,10}법원.{0,10}전속",
    },
    {
        "level": "critical",
        "domains": ("contract.loan", "common", "contract"),
        "desc": "법정 최고이자율(연 20%) 초과 약정 의심 (이자제한법·대부업법 위반 소지)",
        "pattern": r"(?:이자|지연손해금|연체료).{0,15}(?:연\s*(?:2[1-9]|[3-9]\d)\s*%|월\s*(?:[2-9])\s*%)",
    },
    {
        "level": "critical",
        "domains": ("contract.loan", "common", "contract"),
        "desc": "선이자·취급비 원금 사전 공제 (이자제한법상 간주이자·최고이자율 위반 소지)",
        "pattern": r"(?:취급비|수수료|선이자|중개료).{0,38}(?:원금에서|미리|사전\s*공제|공제|차감)|원금에서\s*미리",
    },
    {
        "level": "critical",
        "domains": ("contract.loan", "common", "contract"),
        "desc": "단기 연체 시 즉시 기한이익 상실 (채무자에게 과도하게 불리한 조항)",
        "pattern": r"(?:단\s*하루|1일|1회).{0,15}(?:지체|연체)|기한의?\s*이익\s*상실.{0,35}(?:단\s*하루|1일|즉시)",
    },
    {
        "level": "critical",
        "domains": ("contract.employment", "common", "contract"),
        "desc": "연장·야간·휴일근로 수당 청구 금지·미지급 특약 (근로기준법 제56조 강행규정 위반 소지)",
        "pattern": r"(?:연장|야간|휴일|시간외).{0,28}(?:수당|가산|보상).{0,28}(?:청구하지\s*않|지급하지\s*않|없다|무급|별도.{0,10}없)",
    },
    {
        "level": "critical",
        "domains": ("contract.employment", "common", "contract"),
        "desc": "연차유급휴가 사용 제한 및 미사용 금전보상 포기 특약 (근로기준법 제60조 강행규정 위반 소지)",
        "pattern": r"(?:연차|유급휴가|퇴직금).{0,35}(?:사용하지\s*않|청구하지\s*않|포기|제외|지급하지\s*않|보상.{0,12}없)",
    },
    {
        "level": "critical",
        "domains": ("contract.employment", "common", "contract"),
        "desc": "퇴직 예고 미이행 시 임금 공제·위약금 약정 (근로기준법 제20조·제43조 위약예정·임금전액불 위반 소지)",
        "pattern": r"(?:임금|급여|마지막\s*달\s*(?:임금|급여)).{0,32}(?:위약금|위약벌|공제|차감)|(?:퇴사|퇴직).{0,35}(?:위약금|위약벌|임금.{0,12}공제)|(?:근로계약|위약금|위약벌).{0,25}(?:위약금|위약벌).{0,15}(?:공제|차감|배상한다|예정)",
    },
    {
        "level": "critical",
        "domains": ("contract.employment", "contract.lease", "contract.service", "common", "contract"),
        "desc": "상대방 동의 없는 근무장소·업무·임금 등 핵심 조건 일방 변경 (근로기준법 제4조·불이익 변경 위험)",
        "pattern": r"(?:근로자|임차인|수급인).{0,18}동의\s*없이.{0,28}(?:변경|감액|조정|해지)|(?:근무장소|업무내용|임금|대금|보증금).{0,28}동의\s*없이.{0,22}변경",
    },
    {
        "level": "critical",
        "domains": ("contract.employment", "common", "contract"),
        "desc": "퇴사 후 장기간 동종업계 취업 금지 및 거액 배상 특약 (직업선택의 자유·근기법 제20조 과도한 제한 위험)",
        "pattern": r"(?:퇴사|퇴직)\s*(?:후|시).{0,35}(?:동종|경쟁|취업|전직).{0,35}(?:금지|않으며|배상|위약)",
    },
    {
        "level": "critical",
        "domains": ("contract.service", "contract.franchise_agency", "contract.ip_creative", "common", "contract"),
        "desc": "일방적 대금 감액·전액 지급 보류·지연이자 배제 (하도급법·약관규제법 불공정 조항 위험)",
        "pattern": r"(?:대금을?\s*(?:일방적으로\s*)?감액|대금\s*전액을?\s*보류|지연손해금은\s*지급하지\s*않|지급을\s*유예할\s*수\s*있)",
    },
    {
        "level": "critical",
        "desc": "대금 미지급 상태에서도 결과물 지식재산권·기존 노하우까지 영구 독점 이전 및 저작인격권 포기 (약관규제법·저작권법 위반 소지)",
        "pattern": r"(?:지식재산권.{0,45}(?:생성\s*즉시|지급\s*여부와\s*관계없이|무상|영구|독점적?.{0,15}이전)|기존.{0,22}(?:기술|지식재산권).{0,45}(?:이전|영구적|독점적|귀속)|저작인격권.{0,30}(?:포기|행사하지\s*않))",
    },
    {
        "level": "critical",
        "desc": "귀책사유·실제 손해 무관 위약벌·무제한 손해배상 및 상대방 책임 전면 면책 (민법 제390조·제398조·약관규제법 제7조 위반 소지)",
        "pattern": r"(?:(?:귀책\s*여부와?|실제\s*손해와?)\s*관계없이.{0,25}(?:배상|위약벌|위약금)|(?:직·?\s*간접·?\s*미래\s*손해|모든\s*손해).{0,18}무제한\s*배상|책임은?\s*어떠한\s*경우에도\s*없|책임한도는\s*적용되지\s*않|대금에서.{0,25}일방적으로\s*공제)",
    },
    {
        "level": "critical",
        "desc": "사유·사전통지·정산 없는 일방 즉시 탈퇴·해지 및 출자금 반환·정산 배제 (민법 제544조·약관규제법 제9조 무효 소지)",
        "pattern": r"(?:사유·?\s*(?:사전\s*)?통지·?\s*정산\s*없이|시정기간.{0,12}보상\s*없이\s*해지|중대한\s*위반에도.{0,15}해지할\s*수\s*없|(?:정산|보상|출자금\s*반환).{0,18}(?:청구하지\s*않|요구할\s*수\s*없)|손익과\s*채무를\s*무기한\s*부담)",
    },
    {
        "level": "critical",
        "desc": "법원·수사기관·감독기관 신고·구제 청구 및 법률상 이의제기 금지 (헌법상 재판청구권·약관규제법 제14조 무효 소지)",
        "pattern": r"(?:법원|수사기관|감독기관|행정기관|법률상\s*(?:권리|이의)).{0,28}(?:신고|행사|제기|신청).{0,16}(?:않기로|할\s*수\s*없|포기)|(?:이의|이기)를\s*제기하거나.{0,25}(?:구제를\s*신청|신고)",
    },
    {
        "level": "critical",
        "desc": "개인 계정·기기·사생활 무단 열람·수집·삭제 및 법령상 공개 의무 예외 배제 (개인정보 보호법 제15조·제16조 위반 소지)",
        "pattern": r"(?:개인\s*(?:계정|기기|저장매체|사적\s*자료).{0,35}(?:열람|복사|삭제|수집|이용)|개인\s*정보.{0,22}(?:무단|동의\s*없이|목적\s*외|임의로).{0,22}(?:열람|복사|삭제|수집|제공|이용)|합리적\s*사유\s*없이도.{0,30}(?:가져가거나\s*파기|영구\s*보관)|법령상\s*공개가\s*필요한\s*정보도\s*예외.{0,12}인정하지\s*않)",
    },
    {
        "level": "critical",
        "desc": "회계장부 비공개·단독 임의 정산 및 이익분배금 전액 몰수 (민법 제709조·제711조·약관규제법 제6조 위반 소지)",
        "pattern": r"(?:회계장부.{0,15}공개하지\s*않|매출·?\s*이익·?\s*비용을?\s*단독으로\s*확정|지급\s*시기와\s*금액을?\s*임의로|이익분배금을?.{0,15}전액\s*몰수)",
    },
)

_NEGATIVE_ADVANTAGE_BLOCKER_RE = re.compile(
    r"(?:청구하지\s*않|지급하지\s*않|사용하지\s*않|취업하지\s*않|보상.{0,10}않|"
    r"포기|면제|면책|배제|공제|차감|위약금|위약벌|손해배상|배상한다|"
    r"동의\s*없이|일방적으로|불가|금지|제한|책임.{0,12}없|벌금|몰수|실효|특약\s*[①②③④⑤]|"
    r"열람|복사|삭제|무제한|무상|독점적|탈퇴|신고.{0,8}않|구제를\s*신청|예외.{0,10}인정하지\s*않)"
)

_POSITIVE_ADVANTAGE_HINTS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("4대 사회보험 가입 명시", re.compile(r"(?:국민연금|건강보험|고용보험|산업재해보상|산재보험|사회보험).{0,25}가입"), "국민연금·건강·고용·산재보험 등 법정 사회보험 가입이 명시되어 있습니다."),
    ("계약서 서면 교부·보관", re.compile(r"(?:계약서|근로계약서|약정서).{0,24}(?:1부\s*)?(?:교부|보관)"), "계약서 교부 또는 각자 보관 조항이 있어 추후 조건 입증 근거가 됩니다."),
    ("법정 연차유급휴가 부여", re.compile(r"(?:연차\s*유급\s*휴가|연차휴가).{0,35}(?:부여|보장|지급)"), "법정 기준에 따른 연차유급휴가 부여 기준이 명시되어 있습니다."),
    ("근로·휴게시간 및 주휴일 명시", re.compile(r"(?:주휴일|휴게시간).{0,40}(?:시간|분|요일|일요일)"), "휴게시간 또는 주휴일이 명시되어 법정 휴식 기준을 확인할 수 있습니다."),
    ("정기 임금·대금 지급일 명시", re.compile(r"(?:지급일|매월\s*\d+\s*일|기본급).{0,35}(?:지급|원)"), "기본 지급 금액과 정기 지급일이 명시되어 체불 여부 확인 기준이 됩니다."),
    ("관련 강행법령 준용 조항", re.compile(r"(?:근로기준법|주택임대차보호법|상법|관련\s*법령).{0,25}(?:따른다|준용)"), "계약서에 정하지 않은 사항은 관련 법령 기준을 따르도록 정해져 있습니다."),
    ("보증금 반환·대항력 보호", re.compile(r"(?:보증금).{0,25}(?:반환|보호|전액)"), "보증금 반환 관련 기준이 명시되어 있습니다."),
)

_ROLE_PARTY_REGEXES: dict[str, tuple[str, ...]] = {
    "employee": (
        r"([가-힣]{2,6})\s*\(이하\s*[\"“'‘]?근로자[\"”'’]?(?:라|이라)\s*한다\)",
        r"근로자\s*[:·|\s]+([가-힣]{2,6})(?=[은는이가과와\s(,|\n]|$)",
        r"근로자[^\n]{0,20}성명\s*[:·|\s]+([가-힣]{2,6})",
        r"성\s*명\s*[|:]\s*([가-힣]{2,6})(?=\s*\n[^\n]{0,40}근로자)",
    ),
    "employer": (
        r"([가-힣A-Za-z0-9·\s]{2,24}?)\s*\(이하\s*[\"“'‘]?(?:사용자|회사)[\"”'’]?(?:라|이라)\s*한다\)",
        r"사용자\s*[:·|\s]+([가-힣A-Za-z0-9·\s]{2,24}?)(?=\s*(?:\(이하|[은는이가과와](?:\s|,|$)|[,\n]))",
        r"상호\s*\(?사업체명\)?\s*[:·|\s]+([가-힣A-Za-z0-9·\s]{2,24}?)(?=\s*(?:\n|대표자|$))",
        r"대표자\s*[:·|\s]+([가-힣]{2,8})(?=\s*(?:\n|$))",
    ),
    "tenant": (
        r"([가-힣]{2,6})\s*\(이하\s*[\"“'‘]?(?:임차인|세입자)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:임차인|세입자)\s*[:·|\s]+([가-힣]{2,6})(?=[은는이가과와\s(,|\n]|$)",
        r"(?:임차인|세입자)[^\n]{0,20}성명\s*[:·|\s]+([가-힣]{2,6})",
    ),
    "landlord": (
        r"([가-힣]{2,6})\s*\(이하\s*[\"“'‘]?(?:임대인|집주인)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:임대인|집주인)\s*[:·|\s]+([가-힣]{2,6})(?=[은는이가과와\s(,|\n]|$)",
        r"(?:임대인|집주인)[^\n]{0,20}성명\s*[:·|\s]+([가-힣]{2,6})",
    ),
    "borrower": (
        r"([가-힣]{2,6})\s*\(이하\s*[\"“'‘]?(?:채무자|차주)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:채무자|차주)\s*[:·|\s]+([가-힣]{2,6})(?=[은는이가과와\s(,|\n]|$)",
        r"(?:채무자|차주)[^\n]{0,20}성명\s*[:·|\s]+([가-힣]{2,6})",
    ),
    "lender": (
        r"([가-힣]{2,6})\s*\(이하\s*[\"“'‘]?(?:채권자|대주|대여인)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:채권자|대주|대여인)\s*[:·|\s]+([가-힣]{2,6})(?=[은는이가과와\s(,|\n]|$)",
        r"(?:채권자|대주|대여인)[^\n]{0,20}성명\s*[:·|\s]+([가-힣]{2,6})",
    ),
    "consumer": (
        r"(?:보험계약자|이용자|회원|소비자|계약자)\s*[:·|\s]+([가-힣]{2,6})(?=[은는이가과와\s(,|\n]|$)",
    ),
    "provider": (
        r"([가-힣A-Za-z0-9·\s]{2,24}?)\s*\(이하\s*[\"“'‘]?(?:회사|사업자|운영사)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:보험회사|사업자|운영사|회사)\s*[:·|\s]+([가-힣A-Za-z0-9·\s]{2,24}?)(?=\s*(?:\(이하|[은는이가과와](?:\s|,|$)|[,\n]))",
    ),
    "contractor": (
        r"(?:수급인|수탁자|프리랜서)\s*\n+\s*(?:상호/?성명|성명|상호)\s*[:·]\s*([가-힣A-Za-z0-9·\s]{2,26}?)(?=\s*\(|$|\n)",
        r"([가-힣A-Za-z0-9·\s]{2,20}?)\s*\(이하\s*[\"“'‘]?(?:수급인|수탁자|프리랜서|을)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:수급인|수탁자|프리랜서)\s*[:·]\s*([가-힣A-Za-z0-9·\s]{2,20}?)(?=[은는이가과와\s(,|\n]|$)",
    ),
    "client": (
        r"(?:발주자|위탁자)\s*\n+\s*(?:상호/?성명|성명|상호)\s*[:·]\s*([가-힣A-Za-z0-9·\s]{2,26}?)(?=\s*\(|$|\n)",
        r"([가-힣A-Za-z0-9·\s]{2,24}?)\s*\(이하\s*[\"“'‘]?(?:발주자|위탁자|갑)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:발주자|위탁자)\s*[:·]\s*([가-힣A-Za-z0-9·\s]{2,22}?)(?=\s*(?:\(이하|[은는이가과와](?:\s|,|$)|[,\n]))",
    ),
    "buyer": (
        r"(?:매수인|구매자)[^\n]{0,35}?성\s*명\s*[:·|\s]+([가-힣]{2,6})",
        r"([가-힣]{2,6})\s*\(이하\s*[\"“'‘]?(?:매수인|구매자)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:매수인|구매자)\s*[:·|]\s*([가-힣]{2,6})(?=[은는이가과와\s(,|\n]|$)",
    ),
    "seller": (
        r"(?:매도인|공급자)[^\n]{0,35}?성\s*명\s*[:·|\s]+([가-힣A-Za-z0-9·]{2,18})",
        r"([가-힣A-Za-z0-9·\s]{2,22}?)\s*\(이하\s*[\"“'‘]?(?:매도인|공급자)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:매도인|공급자)\s*[:·|]\s*([가-힣A-Za-z0-9·\s]{2,22}?)(?=\s*(?:\(이하|[은는이가과와](?:\s|,|$)|[,\n]))",
    ),
    "recipient": (
        r"([가-힣A-Za-z0-9·\s]{2,20}?)\s*\(이하\s*[\"“'‘]?(?:정보수령자|수령자|수신자)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:정보수령자|수령자|수신자)\s*[:·|\s]+([가-힣A-Za-z0-9·]{2,18})(?=[은는이가과와\s(,|\n]|$)",
    ),
    "discloser": (
        r"([가-힣A-Za-z0-9·\s]{2,22}?)\s*\(이하\s*[\"“'‘]?(?:정보제공자|제공자|공개자)[\"”'’]?(?:라|이라)\s*한다\)",
        r"(?:정보제공자|제공자|공개자)\s*[:·|\s]+([가-힣A-Za-z0-9·\s]{2,22}?)(?=\s*(?:\(이하|[은는이가과와](?:\s|,|$)|[,\n]))",
    ),
}

DOC_SUMMARY_SPECS: dict[str, list[dict[str, Any]]] = {
    "contract.employment": [
        {"key": "party_giver", "party_role": "employer", "label": "사용자 · 고용 측", "example": "예: OO주식회사 (대표 OOO)", "patterns": [r"(?:사용자|회사)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("employer", "employee", "both")},
        {"key": "party_receiver", "party_role": "employee", "label": "근로자 · 근로 측", "example": "예: 근로자 홍길동", "patterns": [r"근로자\s*[:·]?\s*([가-힣]{2,6})"], "priority_roles": ("employee", "employer", "both")},
        {"key": "contract_date", "label": "계약일", "example": "예: 2026년 12월 1일", "patterns": [r"계약일\s*[:·]?\s*(\d{4}년\s*\d{1,2}월\s*\d{1,2}일|\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2})"], "priority_roles": ("employee", "employer", "both")},
        {"key": "start_date", "label": "근로개시일", "example": "예: 2027년 1월 1일 (수습기간 유무 포함)", "patterns": [r"(?:근로개시일|취업일|근무시작일)\s*[:·]?\s*(\d{4}년\s*\d{1,2}월\s*\d{1,2}일|\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2})"], "priority_roles": ("employee", "employer", "both")},
        {"key": "workplace", "label": "근무장소", "example": "예: 서울특별시 OO구 OO로 10 본사", "patterns": [r"(?:근무\s*장소|취업\s*장소)\s*[:·]?\s*([^\n]{2,50})"], "exclude_re": r"동의\s*없이", "priority_roles": ("employee", "employer", "both")},
        {"key": "duty", "label": "업무내용", "example": "예: 사무행정 및 고객지원 업무", "patterns": [r"(?:업무\s*내용|담당\s*업무)\s*[:·]?\s*([^\n]{2,50})"], "exclude_re": r"동의\s*없이", "priority_roles": ("employee", "employer", "both")},
        {"key": "work_hours", "label": "근로시간", "example": "예: 월~금 09:00 ~ 18:00 (1일 8시간, 주 40시간)", "patterns": [r"(?:근무\s*요일\s*및\s*시간|소정\s*근로\s*시간)\s*[:·|]\s*([^\n|]{4,60})", r"(?:월(?:요일)?\s*~\s*[금토일](?:요일)?[^\n|]{0,20}\d{1,2}\s*:\s*\d{2}\s*~\s*\d{1,2}\s*:\s*\d{2}[^\n|]{0,25})", r"(?:근로\s*시간)\s*[:·|]\s*([^\n|]{4,55})", r"(?:소정\s*근로\s*시간|근로\s*시간)\s*[:·|]?\s*([^\n|]{0,20}\d{1,2}\s*:\s*\d{2}\s*~\s*\d{1,2}\s*:\s*\d{2}[^\n|]{0,25})"], "exclude_re": r"동의\s*없이|휴게\s*시간|휴계\s*시간|점심\s*시간", "priority_roles": ("employee", "employer", "both")},
        {"key": "break_time", "label": "휴게시간", "example": "예: 12:00 ~ 13:00 (1일 8시간 기준 1시간)", "patterns": [r"(?:휴게\s*시간|휴계\s*시간|점심\s*시간)\s*[:·|]\s*([^\n|]{2,45})", r"((?:휴게\s*시간|휴계\s*시간)[^\n|]{2,45})"], "priority_roles": ("employee", "employer", "both")},
        {"key": "weekly_holiday", "label": "주휴일", "example": "예: 매주 일요일 (유급 주휴일)", "patterns": [r"주휴일\s*[:·]?\s*(?:매주\s*)?([월화수목금토일]요일(?:\s*\([^)\n]+\))?)", r"주휴일\s*[:·]?\s*([^\n.]{2,22})"], "priority_roles": ("employee", "employer", "both")},
        {"key": "wage", "label": "임금", "example": "예: 월 기본급 3,000,000원 (세전, 수당 별도)", "patterns": [r"(?:월\s*기본급|기본급|월급|연봉|시급)\s*[:·]?\s*([0-9,]+\s*원[^\n]{0,20})"], "exclude_re": r"(?:위약금|공제|동의\s*없이)", "priority_roles": ("employee", "employer", "both")},
        {"key": "payday", "label": "지급일", "example": "예: 매월 25일 (근로자 계좌 지급)", "patterns": [r"(?:지급일|임금\s*지급일)\s*[:·]?\s*([^\n]{2,35})"], "priority_roles": ("employee", "employer", "both")},
        {"key": "annual_leave", "label": "연차휴가", "example": "예: 근로기준법 제60조에 따라 15일 부여", "patterns": [r"연차\s*유급\s*휴가\s*[:·]?\s*([^\n]{4,55})"], "exclude_re": r"(?:사용하지\s*않|청구하지\s*않|포기)", "priority_roles": ("employee", "both")},
        {"key": "social_insurance", "label": "4대보험", "example": "예: 국민연금·건강·고용·산재보험 가입", "patterns": [r"(?:사회\s*보험|4대\s*보험)\s*[:·]?\s*([^\n]{4,55})"], "priority_roles": ("employee", "both")},
        {"key": "delivery", "label": "계약서 교부", "example": "예: 체결 즉시 근로계약서 1부 서면 교부", "patterns": [r"계약서\s*교부\s*[:·]?\s*([^\n]{4,55})", r"(근로자에게\s*1부\s*교부[^\n]{0,20})"], "priority_roles": ("employee", "employer", "both")},
        {"key": "special_rider", "label": "특약사항", "example": "예: 수당·연차·위약금 등 추가 특약 유무", "is_special_slot": True, "priority_roles": ("employee", "employer", "both")},
    ],
    "contract.loan": [
        {"key": "party_giver", "party_role": "lender", "label": "채권자 · 빌려주는 측", "example": "예: 채권자 김OO", "patterns": [r"(?:채권자|대주|대여인)\s*[:·]?\s*([가-힣A-Za-z0-9·]{2,18})"], "priority_roles": ("lender", "borrower", "both")},
        {"key": "party_receiver", "party_role": "borrower", "label": "채무자 · 빌리는 측", "example": "예: 채무자 홍길동", "patterns": [r"(?:채무자|차주)\s*[:·]?\s*([가-힣]{2,6})"], "priority_roles": ("borrower", "lender", "both")},
        {"key": "principal", "label": "대여 원금", "example": "예: 금 10,000,000원 (계좌이체 지급액 일치)", "patterns": [r"(?:차용원금|대여원금|대여\s*원금|원금)\s*[:·]?\s*(금\s*[가-힣0-9,]+\s*원정?(?:\s*\([^)]+\))?)", r"(?:차용원금|대여원금|원금)\s*[:·]?\s*([0-9,]+\s*원)", r"(금\s*[가-힣0-9,]+\s*원정?(?:\s*\([\\₩0-9,]+\))?)"], "exclude_re": r"(?:취급비|위약금|공제|배상)", "priority_roles": ("borrower", "lender", "both")},
        {"key": "actual_payout", "label": "실제 지급액", "example": "예: 공제 없이 원금 전액 10,000,000원 지급", "patterns": [r"실제\s*지급액\s*[:·]?\s*([^\n]{4,60})"], "priority_roles": ("borrower", "lender", "both")},
        {"key": "due_date", "label": "변제기", "example": "예: 2027년 11월 30일 (만기일 명시)", "patterns": [r"(?:원금\s*)?(?:변제기|상환\s*기한|만기일?)\s*[:·]?\s*(\d{4}년\s*\d{1,2}월\s*\d{1,2}일|\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2})"], "priority_roles": ("borrower", "lender", "both")},
        {"key": "repayment_method", "label": "상환 방식", "example": "예: 매월 원리금 균등 분할상환 또는 만기 일시상환", "patterns": [r"(?:상환\s*방식|변제\s*방법)\s*[:·]?\s*([^\n]{2,45})", r"(일시\s*상환|분할\s*상환|원리금\s*균등|원금\s*균등|계좌\s*이체)"], "priority_roles": ("borrower", "lender", "both")},
        {"key": "interest_rate", "label": "약정 이자율", "example": "예: 연 5.0% (법정 최고이자율 연 20% 이내)", "patterns": [r"(?:약정\s*)?이자(?:율)?\s*[:·]?\s*((?:연|월)\s*\d+(?:\.\d+)?\s*%)"], "exclude_re": r"(?:연체|지연)", "priority_roles": ("borrower", "lender", "both")},
        {"key": "overdue_rate", "label": "연체 이자율", "example": "예: 약정이율 + 연 3% (총 연 20% 상한 이내)", "patterns": [r"(?:연체\s*이자|지연\s*손해금|연체\s*이율)\s*[:·]?\s*([^\n]{0,16}(?:연|월)\s*\d+(?:\.\d+)?\s*%)"], "priority_roles": ("borrower", "lender", "both")},
        {"key": "collateral", "label": "담보", "example": "예: 담보 없음(신용) 또는 부동산 근저당·차량 담보", "patterns": [r"(?:담보\s*제공|담보\s*목적물|근저당|저당권|질권)\s*[:·]?\s*([^\n]{2,50})"], "priority_roles": ("borrower", "lender", "both")},
        {"key": "guarantee", "label": "보증", "example": "예: 보증인 없음 또는 보증인 성명·보증 한도", "patterns": [r"(?:연대\s*보증|보증인)\s*[:·]?\s*([^\n]{2,50})"], "priority_roles": ("borrower", "lender", "both")},
    ],
    "contract.lease": [
        {"key": "party_giver", "party_role": "landlord", "label": "임대인 · 빌려주는 측", "example": "예: 임대인 김OO", "patterns": [r"(?:임대인|집주인)\s*[:·]?\s*([가-힣]{2,6})"], "priority_roles": ("landlord", "tenant", "both")},
        {"key": "party_receiver", "party_role": "tenant", "label": "임차인 · 빌리는 측", "example": "예: 임차인 홍길동", "patterns": [r"(?:임차인|세입자)\s*[:·]?\s*([가-힣]{2,6})"], "priority_roles": ("tenant", "landlord", "both")},
        {"key": "property", "label": "임대 목적물", "example": "예: 서울 OO구 OO동 123-4 201호 (전용 59㎡)", "patterns": [r"(?:소\s*재\s*지|임대할\s*부분|부동산의\s*표시)\s*[:·]?\s*([^\n]{4,60})"], "priority_roles": ("tenant", "landlord", "both")},
        {"key": "term", "label": "계약기간", "example": "예: 2026년 12월 1일부터 24개월", "patterns": [r"(?:임대차\s*기간|계약\s*기간)\s*(?:은|는|:|·)?\s*(\d{4}년[^\n]{4,50})", r"(?:임대차\s*기간|계약\s*기간)\s*(?:은|는|:|·)?\s*([^\n]{4,55}(?:\d+\s*(?:년|개월))[^\n]{0,20})"], "exclude_re": r"종료된\s*때|만료되거나|원상회복", "priority_roles": ("tenant", "landlord", "both")},
        {"key": "deposit", "label": "보증금", "example": "예: 금 200,000,000원 (임대인 명의 계좌 지급)", "patterns": [r"(?:전세\s*보[증중]금|임대\s*보증금|보증금)\s*(?:은|는|으로|:|·)?\s*((?:일?금\s*)?[가-힣0-9,]+\s*(?:원정?|AZ)[^\n]{0,26})"], "exclude_re": r"(?:반환을\s*청구|반환한다)", "priority_roles": ("tenant", "landlord", "both")},
        {"key": "rent", "label": "월세", "example": "예: 월 금 800,000원 (매월 말일 선불/후불)", "patterns": [r"(?:월\s*차임|월세|차임)\s*(?:은|는|:|·)?\s*((?:월\s*)?(?:일?금\s*)?[가-힣0-9,]+\s*원[^\n]{0,20})"], "exclude_re": r"미납|정산|공과금", "priority_roles": ("tenant", "landlord", "both")},
        {"key": "maintenance", "label": "관리비", "example": "예: 월 100,000원 (수도·전기·가스 별도/포함)", "patterns": [r"(?:^|\s)관리비\s*(?:은|는|:|·)\s*([^\n]{4,55})"], "exclude_re": r"(?:이의를\s*제기|공과금\s*등\)|정산한\s*후)", "priority_roles": ("tenant", "landlord", "both")},
        {"key": "restoration", "label": "원상복구", "example": "예: 통상적 사용에 따른 마모 제외 원상회복", "patterns": [r"(?:원상\s*회복|원상\s*복구)\s*(?:은|는|의무|:|·)\s*([^\n]{6,60})", r"([가-힣][^\n]{4,35}원상\s*(?:회복|복구)[^\n]{4,45})"], "exclude_re": r"도배ㆍ장판", "priority_roles": ("tenant", "landlord", "both")},
        {"key": "special_rider", "label": "특약사항", "example": "예: 전세대출 불가 시 계약금 반환 등 특약", "is_special_slot": True, "priority_roles": ("tenant", "landlord", "both")},
    ],
    "terms.insurance": [
        {"key": "party_giver", "party_role": "provider", "label": "보험사 · 보상 측", "example": "예: OO화재해상보험 주식회사", "patterns": [r"(?:보험회사|보험사|회사)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("provider", "consumer", "both")},
        {"key": "party_receiver", "party_role": "consumer", "label": "계약자 · 가입 측", "example": "예: 보험계약자 / 피보험자", "patterns": [r"(?:보험계약자|피보험자)\s*[:·]?\s*([가-힣]{2,8})"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "coverage", "label": "보상하는 손해", "example": "예: 약관에서 정한 사고·질병으로 인한 직접 손해", "patterns": [r"보상하는\s*손해[^\n]{2,60}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "exclusion", "label": "면책 사유", "example": "예: 계약자 고의·전쟁 등 보험금 미지급 사유", "patterns": [r"보상하지\s*아니하는\s*손해[^\n]{2,60}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "premium", "label": "보험료", "example": "예: 월 납입 보험료 금액 및 납입 최고 기간(14일)", "patterns": [r"보험료[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "duty_notify", "label": "알릴 의무", "example": "예: 가입 시 질문표 고지 및 가입 후 위험변경 통지", "patterns": [r"(?:계약\s*전\s*)?알릴\s*의무[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "withdraw", "label": "청약철회", "example": "예: 보험증권 수령일로부터 15일(청약일 30일) 이내", "patterns": [r"청약\s*철회[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "claim_limit", "label": "청구 기한", "example": "예: 보험금 청구 소멸시효 3년 · 지급기한 3영업일", "patterns": [r"(?:소멸시효|청구\s*기한|지급\s*기한)[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
    ],
    "terms.service": [
        {"key": "party_giver", "party_role": "provider", "label": "사업자 · 제공 측", "example": "예: OO주식회사", "patterns": [r"(?:회사|사업자|운영사)\s*[:·]?\s*([가-힣A-Za-z0-9·]{2,20})"], "priority_roles": ("provider", "consumer", "both")},
        {"key": "party_receiver", "party_role": "consumer", "label": "이용자 · 이용 측", "example": "예: 서비스 가입 회원 · 이용자", "patterns": [r"(?:이용자|회원|고객)\s*[:·]?\s*([가-힣A-Za-z0-9·]{2,18})"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "fee", "label": "이용요금", "example": "예: 월 9,900원 (부가세 포함 여부)", "patterns": [r"(?:이용료|이용요금)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "renewal", "label": "자동갱신", "example": "예: 갱신 7일 전 사전 안내 후 동의 시 연장", "patterns": [r"(?:자동\s*갱신|정기\s*결제)[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "refund", "label": "환불 기준", "example": "예: 결제일로부터 7일 이내 미사용 시 전액 환불", "patterns": [r"(?:환불|청약\s*철회)[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "liability", "label": "사업자 면책", "example": "예: 천재지변 제외, 고의·중과실 시 회사 배상", "patterns": [r"(?:책임을\s*지지\s*않|면책)[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "dispute", "label": "분쟁 관할", "example": "예: 민사소송법상 관할 법원(소비자 주소지 포함)", "patterns": [r"(?:관할\s*법원|재판\s*관할)[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
    ],
    "contract.service": [
        {"key": "party_giver", "party_role": "client", "label": "발주자 · 의뢰 측", "example": "예: 주식회사 OO", "patterns": [r"(?:발주자|위탁자)\s*[:·]\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("client", "contractor", "both")},
        {"key": "party_receiver", "party_role": "contractor", "label": "수급인 · 수행 측", "example": "예: 수급인 홍길동", "patterns": [r"(?:수급인|수탁자)\s*[:·]\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("contractor", "client", "both")},
        {"key": "scope", "label": "과업 범위", "example": "예: 웹 서비스 개발 및 산출물 3종 납품", "patterns": [r"(?:업무명|과업\s*내용|용역\s*내용|위탁\s*업무(?:\s*명)?)\s*[:·]\s*([^\n]+)", r"(?:과업|용역\s*내용|위탁\s*업무|개발\s*업무)\s*(?:은|는|:|·)?\s*([^\n]+)"], "exclude_re": r"본문에\s*포함|재위탁", "priority_roles": ("contractor", "client", "both")},
        {"key": "term", "label": "계약기간", "example": "예: 2026년 12월 1일 ~ 2027년 3월 31일", "patterns": [r"(?:계약\s*기간|용역\s*기간|납품\s*기한)\s*(?:은|는|:|·)?\s*([^\n]+)"], "priority_roles": ("contractor", "client", "both")},
        {"key": "payment", "label": "용역 대금", "example": "예: 총 10,000,000원 (선금 40%, 잔금 검수 후 14일)", "patterns": [r"(?:총\s*)?(?:용역\s*대금|위탁\s*대금|계약\s*대금|계약\s*금액|대금|보수|수수료)\s*(?:은|는|:|·)\s*([^\n]+)", r"([0-9,]+\s*원[^\n]*(?:지급|선금|잔금|부가가치세|부가세)[^\n]*)"], "exclude_re": r"(?:지체상금|위약금|손해배상|배상|감액|보류)", "priority_roles": ("contractor", "client", "both")},
        {"key": "inspect", "label": "검수 기준", "example": "예: 납품일로부터 7영업일 이내 서면 통지", "patterns": [r"([^\n]*검수\s*(?:결과|기준|절차|기간)[^\n]+)", r"([^\n]*(?:납품|검수)[^\n]*(?:영업일|이내|통지)[^\n]*)"], "exclude_re": r"본문에\s*포함|확인하시기", "priority_roles": ("contractor", "client", "both")},
        {"key": "ip", "label": "지식재산권", "example": "예: 용역 대금 완납 시 발주자·수급인 귀속 명시", "patterns": [r"([^\n]*(?:저작권|지식재산권|소유권)[^\n]+)"], "exclude_re": r"본문에\s*포함", "priority_roles": ("contractor", "client", "both")},
        {"key": "special_rider", "label": "특약사항", "example": "예: 지체상금률 상한(계약금액 10%) 등 특약", "is_special_slot": True, "priority_roles": ("contractor", "client", "both")},
    ],
    "contract.sale": [
        {"key": "party_giver", "party_role": "seller", "label": "매도인 · 파는 측", "example": "예: 매도인 김OO", "patterns": [r"(?:매도인|공급자)\s*[:·|]\s*([가-힣]{2,12})"], "priority_roles": ("seller", "buyer", "both")},
        {"key": "party_receiver", "party_role": "buyer", "label": "매수인 · 사는 측", "example": "예: 매수인 이OO", "patterns": [r"(?:매수인|구매자)\s*[:·|]\s*([가-힣]{2,12})"], "priority_roles": ("buyer", "seller", "both")},
        {"key": "item", "label": "매매 목적물", "example": "예: 서울특별시 OO구 OO동 123-4 아파트 101동 1001호", "patterns": [r"(?:소\s*재\s*지|매매\s*목적물|목적물|물품|상품)\s*[:·|\s]+\s*([^\n]+)"], "priority_roles": ("buyer", "seller", "both")},
        {"key": "price", "label": "매매대금", "example": "예: 총 500,000,000원 (계약금·중도금·잔금)", "patterns": [r"(?:매매\s*대금|총\s*매매\s*금액|대금)\s*[:·|ㅣ\s]+((?:일?금\s*)?[가-힣0-9,]+\s*원정?(?:\s*\([^)]+\))?)", r"([^\n]*매매\s*대금[^\n]+)"], "exclude_re": r"(?:다음과\s*같다|아래와\s*같다|배액|위약금)", "priority_roles": ("buyer", "seller", "both")},
        {"key": "delivery", "label": "인도 조건", "example": "예: 2027년 3월 1일까지 명도(인도)", "patterns": [r"([^\n]*(?:명도\s*\(?인도\)?|인도\s*(?:한다|기한|일|조건))[^\n]*)", r"([^\n]*인도[^\n]+)"], "exclude_re": r"(?:다음과\s*같다|아래와\s*같다|하자|이행하지\s*아니하는)", "priority_roles": ("buyer", "seller", "both")},
        {"key": "warranty", "label": "하자담보책임", "example": "예: 인도 후 6개월 이내 무상 보수·손해배상", "patterns": [r"([^\n]*하자[^\n]+)"], "exclude_re": r"(?:다음과\s*같다|아래와\s*같다)", "priority_roles": ("buyer", "seller", "both")},
    ],
    "contract.nda": [
        {"key": "party_giver", "party_role": "discloser", "label": "정보제공자 · 제공 측", "example": "예: OO주식회사", "patterns": [r"(?:정보제공자|제공자)\s*[:·]?\s*([가-힣A-Za-z0-9·]{2,18})"], "priority_roles": ("discloser", "recipient", "both")},
        {"key": "party_receiver", "party_role": "recipient", "label": "정보수령자 · 수령 측", "example": "예: OOO", "patterns": [r"(?:정보수령자|수령자)\s*[:·]?\s*([가-힣A-Za-z0-9·]{2,18})"], "priority_roles": ("recipient", "discloser", "both")},
        {"key": "scope", "label": "비밀정보 범위", "example": "예: 서면·전자 비밀표시 자료(공지정보 제외)", "patterns": [r"(?:비밀\s*정보|영업\s*비밀)[^\n]{2,55}"], "priority_roles": ("recipient", "discloser", "both")},
        {"key": "term", "label": "존속기간", "example": "예: 계약 종료 후 2년~3년 이내 명시", "patterns": [r"(?:존속\s*기간|유지\s*기간)[^\n]{2,45}"], "priority_roles": ("recipient", "discloser", "both")},
        {"key": "destroy", "label": "반환 · 파기", "example": "예: 종료 후 14일 이내 원본 반환·사본 파기", "patterns": [r"(?:반환|파기)[^\n]{2,55}"], "priority_roles": ("recipient", "discloser", "both")},
        {"key": "penalty", "label": "위약벌 · 배상", "example": "예: 실제 발생한 입증 손해 배상 한도 명시", "patterns": [r"(?:위약벌|손해배상)[^\n]{2,55}"], "priority_roles": ("recipient", "discloser", "both")},
    ],
    "contract.franchise_agency": [
        {"key": "party_giver", "party_role": "client", "label": "가맹본부 · 공급 측", "example": "예: 주식회사 OO프랜차이즈", "patterns": [r"(?:가맹본부|공급자|본사)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("client", "contractor", "both")},
        {"key": "party_receiver", "party_role": "contractor", "label": "가맹점주 · 대리점 측", "example": "예: 가맹점사업자 홍길동", "patterns": [r"(?:가맹점사업자|가맹점주|대리점)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("contractor", "client", "both")},
        {"key": "brand", "label": "영업표지 · 업종", "example": "예: 상호·상표 사용권 및 대상 업종 명시", "patterns": [r"(?:영업표지|상표|브랜드|점포)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("contractor", "client", "both")},
        {"key": "franchise_fee", "label": "가맹금 · 로열티", "example": "예: 가입비·보증금 및 월 매출 대비 로열티율", "patterns": [r"(?:가맹금|가입비|로열티|수수료)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("contractor", "client", "both")},
        {"key": "territory", "label": "영업지역 보호", "example": "예: 점포 반경 OOO m 내 동일 업종 출점 금지", "patterns": [r"(?:영업\s*지역|독점\s*권|상권)[^\n]{2,55}"], "priority_roles": ("contractor", "client", "both")},
        {"key": "term", "label": "계약기간 · 갱신", "example": "예: 최초 2년 및 법정 10년 갱신요구권 보장", "patterns": [r"(?:계약\s*기간|갱신)[^\n]{2,55}"], "priority_roles": ("contractor", "client", "both")},
        {"key": "special_rider", "label": "특약사항", "example": "예: 필수품목·경업금지·위약금 관련 특약 유무", "is_special_slot": True, "priority_roles": ("contractor", "client", "both")},
    ],
    "contract.ip_creative": [
        {"key": "party_giver", "party_role": "client", "label": "제작사 · 이용 측", "example": "예: OO콘텐츠 주식회사", "patterns": [r"(?:제작사|출판사|기획사|발주자)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("client", "contractor", "both")},
        {"key": "party_receiver", "party_role": "contractor", "label": "창작자 · 권리자 측", "example": "예: 작가/창작자 OOO", "patterns": [r"(?:저작권자|창작자|작가|아티스트)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("contractor", "client", "both")},
        {"key": "work_title", "label": "대상 저작물", "example": "예: 작품명·콘텐츠 규격 및 납품 분량", "patterns": [r"(?:저작물|작품명|대상\s*콘텐츠)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("contractor", "client", "both")},
        {"key": "rights_scope", "label": "권리 범위 · 2차저작", "example": "예: 복제·전송 이용허락(2차적저작물 별도 합의)", "patterns": [r"(?:저작재산권|이용허락|2차적\s*저작물)[^\n]{2,55}"], "priority_roles": ("contractor", "client", "both")},
        {"key": "royalty", "label": "대가 · 정산비율", "example": "예: 선급금 및 순매출 대비 정산비율·정산주기", "patterns": [r"(?:인세|로열티|저작권료|원고료|수익\s*배분)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("contractor", "client", "both")},
        {"key": "term", "label": "계약기간 · 해지", "example": "예: 3년 및 미정산 시 계약 해지 사유", "patterns": [r"(?:계약\s*기간|존속\s*기간)[^\n]{2,55}"], "priority_roles": ("contractor", "client", "both")},
    ],
    "contract.invest_partner": [
        {"key": "party_giver", "party_role": "discloser", "label": "투자자 · 조합원 측", "example": "예: OO벤처투자조합", "patterns": [r"(?:투자자|인수인|조합원)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("discloser", "recipient", "both")},
        {"key": "party_receiver", "party_role": "recipient", "label": "회사 · 이해관계인 측", "example": "예: 주식회사 OO / 대표이사", "patterns": [r"(?:피투자회사|회사|이해관계인)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("recipient", "discloser", "both")},
        {"key": "invest_amount", "label": "투자금 · 지분율", "example": "예: 금 500,000,000원 (발행주식 OOO주, 지분 O%)", "patterns": [r"(?:투자\s*금액|인수\s*대금|출자금)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("both",)},
        {"key": "valuation", "label": "가치 · 주당가액", "example": "예: 투자 전 기업가치 및 1주당 발행가액", "patterns": [r"(?:기업\s*가치|발행\s*가액|전환\s*가격)[^\n]{2,55}"], "priority_roles": ("both",)},
        {"key": "governance", "label": "동의권 · 회계보고", "example": "예: 정관 변경 사전동의 및 분기 결산보고", "patterns": [r"(?:사전\s*동의|회계|결산|정산\s*보고|이익\s*분배)[^\n]{2,55}"], "priority_roles": ("both",)},
        {"key": "special_rider", "label": "위약 · 매수청구", "example": "예: 이해관계인 연대책임·위약벌 범위 확인", "is_special_slot": True, "priority_roles": ("both",)},
    ],
    "contract.settlement": [
        {"key": "party_giver", "party_role": "seller", "label": "갑 · 합의 지급 측", "example": "예: 지급 당사자 OO", "patterns": [r"(?:갑|가해자|지급인)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,20})"], "priority_roles": ("both",)},
        {"key": "party_receiver", "party_role": "buyer", "label": "을 · 합의 수령 측", "example": "예: 수령 당사자 OOO", "patterns": [r"(?:을|피해자|수령인)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,20})"], "priority_roles": ("both",)},
        {"key": "dispute_scope", "label": "합의 · 분쟁 대상", "example": "예: 2026년 O월 발생 사고·분쟁에 관한 일체", "patterns": [r"(?:대상\s*사건|분쟁\s*내용|합의\s*목적)[^\n]{2,55}"], "priority_roles": ("both",)},
        {"key": "settlement_amount", "label": "합의금 · 지급일", "example": "예: 금 5,000,000원 (2026년 12월 15일 계좌 지급)", "patterns": [r"(?:합의금|배상금|지급액)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("both",)},
        {"key": "no_suit", "label": "부제소 · 면책 범위", "example": "예: 합의금 완납을 조건으로 민·형사 이의제기 종결", "patterns": [r"(?:부제소|이의\s*제기|고소\s*취하|면책)[^\n]{2,55}"], "priority_roles": ("both",)},
    ],
    "terms.consumer_life": [
        {"key": "party_giver", "party_role": "provider", "label": "사업자 · 시설 측", "example": "예: OO피트니스 / OO여행사", "patterns": [r"(?:사업자|회사|시설|상조회)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,22})"], "priority_roles": ("provider", "consumer", "both")},
        {"key": "party_receiver", "party_role": "consumer", "label": "회원 · 소비자 측", "example": "예: 가입 회원 홍길동", "patterns": [r"(?:회원|이용자|소비자|계약자)\s*[:·]?\s*([가-힣A-Za-z0-9·\s]{2,18})"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "membership", "label": "상품 · 이용권", "example": "예: 헬스장 6개월 회원권 / 여행 패키지", "patterns": [r"(?:이용권|회원권|상품명|가입\s*구좌)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "fee", "label": "가입대금 · 회비", "example": "예: 총 600,000원 (부가세 포함)", "patterns": [r"(?:가입비|회비|이용\s*대금|요금)\s*[:·]?\s*([^\n]{2,55})"], "priority_roles": ("consumer", "provider", "both")},
        {"key": "refund", "label": "중도해지 · 환불", "example": "예: 잔여기간 일할 계산 + 총액 10% 이내 위약금 공제", "patterns": [r"(?:중도\s*해지|환불|해약\s*환급금|위약금)[^\n]{2,55}"], "priority_roles": ("consumer", "provider", "both")},
    ],
}

_DEFAULT_SUMMARY_SPECS: list[dict[str, Any]] = [
    {"key": "party_giver", "party_role": "provider", "label": "갑 · 제공 측", "example": "예: OO주식회사 (갑)", "patterns": [r"(?:갑|회사|임대인|매도인|발주자)\s*[:·]?\s*([가-힣A-Za-z0-9·]{2,20})"], "priority_roles": ("both",)},
    {"key": "party_receiver", "party_role": "consumer", "label": "을 · 받는 측", "example": "예: 홍길동 (을)", "patterns": [r"(?:을|이용자|임차인|매수인|수급인)\s*[:·]?\s*([가-힣A-Za-z0-9·]{2,20})"], "priority_roles": ("both",)},
    {"key": "period", "label": "계약기간", "example": "예: 2026년 12월 1일 ~ 2027년 11월 30일", "patterns": [r"(?:계약\s*기간|유효\s*기간|개시일|만료)\s*[:·]?\s*([^\n]{4,55})"], "priority_roles": ("both",)},
    {"key": "payment", "label": "금액 조건", "example": "예: 거래 금액·지급 기한 및 계좌", "patterns": [r"(?:금액|대금|보증금|임금|요금|보험료)\s*[:·]?\s*([^\n]{2,50})"], "exclude_re": r"(?:위약금|공제|배상)", "priority_roles": ("both",)},
    {"key": "termination", "label": "해지 · 환불", "example": "예: 중도 해지 예고 기간 및 환불 정산 기준", "patterns": [r"(?:해지|해제|청약철회|환불)[^\n]{2,55}"], "priority_roles": ("both",)},
    {"key": "special_rider", "label": "특약사항", "example": "예: 별도 특약 포함 여부", "is_special_slot": True, "priority_roles": ("both",)},
]

_ARTICLE_HEADING_PREFIX_RE = re.compile(
    r"^\s*제\s*\d+\s*조(?:\s*의\s*\d+)?\s*(?:[（(][^）)]*[）)])?\s*[:·\-]?\s*"
)
_INTRO_BOILERPLATE_RE = re.compile(r"(?:계약\s*조항\s*본문에\s*포함|원문과\s*대조|법률\s*정보)")
_LIST_ITEM_PREFIX_RE = re.compile(r"^\s*(?:\(\d+\)|[①-⑩]|[•*▪◦●○])\s*")
_SLOT_PROSE_HEADING_RE = re.compile(
    r"^(?:제\s*\d+\s*조|\(\d+\)|[①-⑩]|\d{1,2}\.\s+|[•*▪◦●○]\s+|별지\s*\d+|위탁자$|수탁자$|임대인$|임차인$|채권자$|채무자$|사용자$|근로자$|[가-힣A-Za-z0-9/()]+(?:\s+[가-힣A-Za-z0-9/()]+){0,3}\s*[:：])"
)
_STANDALONE_ARTICLE_TITLE_RE = re.compile(r"^\s*제\s*\d+\s*조(?:\s*의\s*\d+)?\s*(?:\([^)]+\))?\s*$")

_LEGAL_TERM_GLOSSARY: tuple[tuple[str, str, str], ...] = (
    ("기한의 이익", "기한의 이익 상실", "약속된 만기까지 천천히 갚을 수 있는 권리를 잃고, 한 번만 연체해도 남은 원금 전체를 당장 한꺼번에 갚아야 하는 조건입니다."),
    ("선이자", "선이자 · 사전 공제", "돈을 빌려줄 때 약속한 원금에서 이자나 취급수수료를 미리 떼고 적은 돈만 내어주는 방식으로, 실제 연 이자율을 크게 높입니다."),
    ("지체상금", "지체상금", "약속된 납품·완료 날짜보다 늦어졌을 때 지연된 일수만큼 대금에서 공제하거나 추가로 물어내야 하는 지연 배상금입니다."),
    ("지식재산권", "지식재산권 귀속", "이 계약으로 만든 결과물(코드·디자인·문서 등)의 저작권과 소유권을 발주자와 수급인 중 누구에게 줄지 정하는 조건입니다."),
    ("연대보증", "연대보증", "원래 돈을 갚아야 할 사람과 똑같은 수준으로 보증인이 직접 전액 갚아야 하는 무거운 보증 책임입니다."),
    ("위약벌", "위약금 · 위약벌", "계약을 어겼을 때 실제 손해와 별도로 정해진 벌금 성격의 돈을 무조건 물어내야 하는 조항입니다."),
    ("면책", "면책 조항", "사업자나 상대방의 잘못으로 피해가 생겨도 책임을 지지 않겠다고 적어 둔 조항으로, 고의·중과실 면책은 무효가 될 수 있습니다."),
    ("원상회복", "원상회복 (원상복구)", "계약이 끝났을 때 처음 계약 당시 상태대로 돌려놓아야 하는 의무이며, 일상적인 사용 흔적까지 물리지 않도록 기준을 봐야 합니다."),
    ("청약철회", "청약철회", "계약을 맺거나 결제한 뒤 법으로 정해진 기간(예: 7일·15일) 안에 이유를 불문하고 취소·환불할 수 있는 권리입니다."),
    ("전속관할", "전속관할", "분쟁이 생겨 재판할 때 특정 지역의 법원(주로 상대방 회사 본사 근처)에서만 소송하도록 정해 둔 조건입니다."),
    ("경업금지", "경업금지", "퇴사나 계약 종료 뒤 일정 기간 같은 업종 회사에 취업하거나 창업하지 못하게 막는 조항입니다."),
    ("하자담보", "하자담보책임", "넘겨받은 물건이나 결과물에 결함이 발견됐을 때 고쳐주거나 값을 깎아주거나 계약을 해제해 줄 책임입니다."),
)

_CLAUSE_TITLE_PREFIX_RE = re.compile(
    r"^\s*(?:제?\s*\d+\s*조(?:\s*의\s*\d+)?|\d+\s*항|제\s*\d+\s*항|\d+[.)]|dl)\s*",
    re.IGNORECASE,
)
_CLAUSE_TOPIC_QUERY_MAP: tuple[tuple[str, str], ...] = (
    (r"선이자|취급\s*(?:비|수수료).*공제|사전\s*공제", "이자제한법 제3조"),
    (r"기한(?:의)?\s*이익\s*(?:을\s*)?상실|단\s*하루라도\s*지체", "기한의 이익 상실"),
    (r"변제\s*충당|충당\s*순서", "민법 제479조 변제충당"),
    (r"연체\s*이자|지연\s*손해금|최고\s*이자율", "이자제한법 제2조"),
    (r"원상\s*회복|원상\s*복구", "임대차 원상회복"),
    (r"연장\s*[·ㆍ\s]*야간|별도\s*수당.*청구하지\s*않", "근로기준법 제56조"),
    (r"위약금|위약벌|손해\s*배상액.*예정", "위약금 손해배상액 예정"),
    (r"면책|일체\s*책임.*지지\s*않", "약관의 규제에 관한 법률 제7조"),
    (r"지식\s*재산권|저작권", "지식재산권 귀속"),
)

_CRIMINAL_PRECEDENT_NOISE_RE = re.compile(r"(?:강도살인|사체유기|살해하였다|살인|피고인\s*\d|피해자\s*공소외|징역\s*\d)")
_EASYLAW_TITLE_NOISE_RE = re.compile(
    r"(?:부동산등기|아파트\s*입주|산지전용|대리경작|기간입찰|경매|취득세|재산세|분양가|청약저축|건축허가|입주자대표)"
)

ROLE_TYPE_FOCUS: dict[tuple[str, str], list[dict[str, str]]] = {
    ("contract.lease", "tenant"): [
        {"title": "보증금 반환·선순위 권리", "description": "계약 종료 시 보증금 반환 기한과 근저당·전입신고·확정일자 보호 여부", "why_important": "보증금 미반환·경매 시 우선변제권 확보의 핵심입니다."},
        {"title": "원상복구·수선비 부담 범위", "description": "통상적 사용 마모 제외 여부와 과도한 원상복구 특약 포함 여부", "why_important": "퇴거 시 수선비 전가로 보증금이 공제되는 분쟁을 막기 위함입니다."},
        {"title": "계약갱신·중도해지 위약금", "description": "갱신거절 통지 기한과 중도 해지 시 복비·위약금 부담 조건", "why_important": "묵시적 갱신·해지 통지 실수로 불필요한 비용을 물지 않기 위함입니다."},
    ],
    ("contract.lease", "landlord"): [
        {"title": "차임 연체·계약 해지 요건", "description": "월세 연체 기준 기수 및 해지 통지·명도 절차 조건", "why_important": "장기 연체 발생 시 적법하게 계약을 해지하고 점유를 회수하기 위함입니다."},
        {"title": "임대 목적물 관리·전대 금지", "description": "임차인의 무단 전대·용도변경·원상변경 금지 및 손해배상 기준", "why_important": "건물 훼손이나 제3자 점유 확산을 예방하기 위함입니다."},
        {"title": "계약갱신 거절·보증금 공제 근거", "description": "정당한 갱신거절 사유와 미납 공과금·원상회복 공제 항목 명시", "why_important": "명도 시 공제 범위 분쟁과 법적 무효 위험을 줄이기 위함입니다."},
    ],
    ("contract.employment", "employee"): [
        {"title": "임금 구성·수당 및 지급일", "description": "기본급·연장·야간·휴일수당 구분(포괄임금 포함)과 정기 지급일", "why_important": "체불 임금이나 무급 추가근로 강요를 예방하기 위함입니다."},
        {"title": "근로시간·휴게·연차휴가", "description": "소정근로시간, 주휴일, 연차 유급휴가 보장 및 사용 제한 여부", "why_important": "법정 휴식권과 수당 정산 기준이 침해되지 않는지 확인해야 합니다."},
        {"title": "해고·징계 및 위약금·경업금지", "description": "퇴직 시 손해배상 예정이나 과도한 경업금지·교육비 반환 조항", "why_important": "근로기준법 강행규정에 반하는 부당한 퇴직 제한을 막기 위함입니다."},
    ],
    ("contract.employment", "employer"): [
        {"title": "근로기준법 필수 기재사항 충족", "description": "임금·소정근로시간·휴일·연차의 서면 명시 및 교부 여부", "why_important": "필수 근로조건 미기재 시 과태료 및 분쟁 리스크가 발생합니다."},
        {"title": "비밀유지·직무발명·경업 요건", "description": "영업비밀 범위·기간과 합리적 보상 유무", "why_important": "과도한 경업금지는 법원에서 무효로 판단될 수 있습니다."},
        {"title": "수습 평가·징계 및 해지 절차", "description": "객관적 평가 기준과 해고예고 30일 등 법정 절차 준수 여부", "why_important": "절차 하자 시 부당해고 판정 위험을 피하기 위함입니다."},
    ],
    ("contract.loan", "borrower"): [
        {"title": "이자율·연체이자율 법정 상한", "description": "약정이자·지연손해금 및 수수료·선이자 포함 실질 이자율", "why_important": "이자제한법·대부업법 최고이자율(연 20%) 초과 여부를 확인해야 합니다."},
        {"title": "기한이익 상실·담보권 실행 조건", "description": "연체 며칠 시 일시 상환 청구되는지와 사전 통지 여부", "why_important": "경미한 연체로 전액 상환 요구를 받지 않도록 확인해야 합니다."},
        {"title": "중도상환수수료 및 조기상환 권리", "description": "원금 조기 상환 가능 여부와 수수료 산식", "why_important": "불필요하게 높은 위약수수료를 부담하지 않기 위함입니다."},
    ],
    ("contract.loan", "lender"): [
        {"title": "이자·선이자 법정 상한 준수", "description": "공제 비용을 포함한 실질 이자율이 법정 최고이자율 이하인지 여부", "why_important": "초과 이자는 무효이며 형사처벌·반환 청구 대상이 됩니다."},
        {"title": "기한이익 상실·담보 설정 명확성", "description": "채무불이행 사유, 통지 방법, 담보·연대보증 효력 범위", "why_important": "채권 회수 절차의 법적 적법성을 확보하기 위함입니다."},
        {"title": "변제 충당 순서·소멸시효", "description": "비용·이자·원금 충당 순서와 분할상환·청구 기준", "why_important": "정산 분쟁 없이 적법하게 원리금을 회수하기 위함입니다."},
    ],
    ("terms.service", "consumer"): [
        {"title": "사업자 면책·책임 제한 범위", "description": "사업자의 고의·중과실까지 면책하거나 손해배상을 과도하게 제한하는지 여부", "why_important": "약관규제법상 고객에게 부당하게 불리한 면책 조항은 무효가 될 수 있습니다."},
        {"title": "청약철회·환불 및 자동갱신 해지", "description": "유료결제 환불 기한, 위약금 공제 기준, 정기결제 해지 절차", "why_important": "해지 방해·과다 위약금이나 원치 않는 자동결제를 피하기 위함입니다."},
        {"title": "개인정보·약관 변경·관할 법원", "description": "불리한 약관 변경 시 사전 고지 및 사업자 소재지 전속관할 강제 여부", "why_important": "분쟁 시 재판관할이나 동의 없는 조건 변경 불이익을 막기 위함입니다."},
    ],
    ("terms.service", "provider"): [
        {"title": "약관규제법상 무효 위험 조항 점검", "description": "고의·중과실 배제, 부당한 해지권 제한, 전속관할 조항 포함 여부", "why_important": "불공정약관으로 시정명령이나 조항 무효 리스크를 예방합니다."},
        {"title": "약관 명시·설명·변경 통지 절차", "description": "중요 내용 강조 및 불리한 변경 시 30일 전 통지 규정 유무", "why_important": "설명·통지 절차 미비 시 약관 자체가 계약 내용에 편입되지 않을 수 있습니다."},
        {"title": "이용제한·계약해지 및 환불 산정", "description": "귀책사유 기준, 이의제기 절차, 잔여 이용료 정산 방식", "why_important": "소비자 민원과 공정위 제재를 줄이기 위함입니다."},
    ],
    ("terms.insurance", "consumer"): [
        {"title": "보상하는 손해 vs 면책(보상 불가) 사유", "description": "어떤 사고·질병이 보장되고 어떤 사유에서 보험금이 지급 거절되는지", "why_important": "면책 조항 때문에 정작 사고 시 보험금을 받지 못하는 위험을 막아야 합니다."},
        {"title": "계약 전·후 알릴 의무(고지·통지 의무)", "description": "가입 시 질문표 고지 및 가입 후 직업·주소·위험변경 통지 의무", "why_important": "고지·통지 의무 위반 시 계약을 해지당하고 보험금을 못 받을 수 있습니다."},
        {"title": "약관 설명의무·청약철회·보험금 청구 기한", "description": "청약철회(15일 등), 품질보증해지(3개월), 보험금 청구 소멸시효(3년)", "why_important": "중요 내용 설명 누락 시 계약 취소 및 기한 내 권리 행사를 보장받기 위함입니다."},
    ],
    ("terms.insurance", "provider"): [
        {"title": "약관 교부·중요내용 설명의무 이행 기준", "description": "면책사유·해지사유 등 중요사항의 명시 및 설명 증빙 절차", "why_important": "설명의무 미이행 시 해당 면책조항을 계약 내용으로 주장할 수 없습니다."},
        {"title": "고지·통지의무 위반 해지권 행사 기한", "description": "위반 사실을 안 날로부터 1개월 등 제척기간 및 인과관계 요건 준수", "why_important": "법정 해지 요건·기간 미준수 시 해지 효력이 부정될 수 있습니다."},
        {"title": "보험금 지급 기한·지연이자 및 면책 해석", "description": "청구 접수 후 지급 기한(3~10영업일 등) 및 작성자 불이익 원칙 리스크", "why_important": "약관 문구가 모호하면 고객에게 유리하게 해석될 수 있습니다."},
    ],
    ("contract.service", "contractor"): [
        {"title": "대금 지급 시기·검수 지연 방지", "description": "기성금·잔금 지급 기한과 발주자의 무제한 검수·지급 유보 조항 여부", "why_important": "용역을 완료하고도 검수 지연을 이유로 대금을 못 받는 상황을 막아야 합니다."},
        {"title": "과업 범위(SOW)·추가 작업 정산", "description": "요구사항 변경 시 추가 비용·기간 연장 합의 기준", "why_important": "무상 추가 업무(스코프 크리프)를 방지하기 위함입니다."},
        {"title": "지식재산권 귀속·지체상금 상한", "description": "결과물 저작권 귀속 시점과 지체상금률·배상책임 한도", "why_important": "대금 미수령 상태에서 권리만 넘기거나 무한 배상을 지는 위험을 막습니다."},
    ],
    ("contract.service", "client"): [
        {"title": "납품물 검수 기준·하자 보수 기간", "description": "검수 합격 기준, 불합격 시 수정 기한, 무상 하자보수 기간", "why_important": "기대 품질에 미달하는 결과물에 대한 보완·감액 권리를 확보하기 위함입니다."},
        {"title": "지식재산권·제3자 권리 비침해 보증", "description": "산출물 저작권·사용권 귀속 및 오픈소스·특허 침해 면책 책임", "why_important": "납품 결과물 사용 중 제3자 저작권 분쟁을 예방하기 위함입니다."},
        {"title": "기한 준수·비밀유지 및 중도 해지", "description": "납품 지연 시 지체상금·해제권과 미완성 산출물 인계 기준", "why_important": "프로젝트 중단 시 매몰 비용과 일정 차질을 최소화하기 위함입니다."},
    ],
    ("contract.sale", "buyer"): [
        {"title": "목적물 인도·소유권·위험부담 이전", "description": "인도 일정, 소유권 이전 조건, 인도 전 멸실·훼손 책임 주체", "why_important": "대금을 지급한 뒤 물건 하자·분실 책임을 떠안지 않기 위함입니다."},
        {"title": "하자담보책임·반품·해제 조건", "description": "수량 부족·불량 발견 시 교환·감액·계약 해제 및 계약금 반환 기준", "why_important": "매도인의 하자 책임 전면 배제 특약을 걸러내기 위함입니다."},
    ],
    ("contract.sale", "seller"): [
        {"title": "매매대금 지급 방법·지연손해금", "description": "계약금·중도금·잔금 일정, 미지급 시 소유권 유보·해제권", "why_important": "물품 인도 후 대금 미회수 위험을 차단하기 위함입니다."},
        {"title": "검수 통지 기한·책임 범위 한계", "description": "매수인의 하자 통지 기한과 간접손해 배상 한도", "why_important": "장기간 지난 뒤 과도한 손해배상 청구를 예방하기 위함입니다."},
    ],
    ("contract.nda", "recipient"): [
        {"title": "비밀정보 정의·예외 사유 명확성", "description": "이미 공개된 정보·독자 개발 정보·법원 제출 의무의 예외 포함 여부", "why_important": "공지 정보까지 비밀유지 의무를 지는 과도한 책임을 막기 위함입니다."},
        {"title": "존속기간 및 경업·위약벌 제한", "description": "비밀유지 의무 기간과 과도한 위약벌·전업 금지 조항 유무", "why_important": "과도한 기간이나 징벌적 위약벌을 피하기 위함입니다."},
    ],
    ("contract.nda", "discloser"): [
        {"title": "목적 외 사용 금지·제3자 제공 통제", "description": "수령자의 복제·재위탁 제한 및 임직원 관리 의무", "why_important": "핵심 영업비밀이나 기술자료 유출을 사전에 통제하기 위함입니다."},
        {"title": "계약 종료 시 반환·파기 및 구제수단", "description": "원본·사본 파기 확인 의무와 가처분·손해배상 근거", "why_important": "계약 종료 후 자료 회수와 신속한 유출 차단을 위함입니다."},
    ],
}

_DEADLINE_RE = re.compile(r"(?:\d+\s*(?:일|주|개월|년|영업일)\s*(?:이내|전|후|까지)|지체\s*없이|즉시|만료\s*\d+|기한\s*내|소멸시효|통지|신고|알릴\s*의무)")
_PROHIBITION_RE = re.compile(r"(?:하여야\s*하지\s*아니|해서는\s*안\s*된다|할\s*수\s*없다|금지|아니\s*된다|무단으로|임의로|전대|양도|누설|제3자에게\s*제공|목적\s*외)")
_OBLIGATION_RE = re.compile(r"(?:하여야\s*한다|의무를\s*진다|의무가\s*있다|책임을\s*진다|부담한다|지급한다|납부하여야|반환하여야|제출하여야|교부하여야|유지하여야)")

_OPPOSITE_ROLE_MARKERS: dict[str, tuple[str, ...]] = {
    "tenant": ("임대인은", "집주인은"),
    "landlord": ("임차인은", "세입자는"),
    "employee": ("사용자는", "회사는", "고용주는"),
    "employer": ("근로자는", "직원은"),
    "borrower": ("채권자는", "대주는", "금융회사는"),
    "lender": ("채무자는", "차주는"),
    "consumer": ("회사는", "사업자는", "운영사는", "보험회사는"),
    "provider": ("회원은", "이용자는", "계약자는", "피보험자는"),
    "contractor": ("발주자는", "위탁자는", "갑은"),
    "client": ("수급인은", "수탁자는", "을은"),
    "buyer": ("매도인은", "공급자는"),
    "seller": ("매수인은", "구매자는"),
    "recipient": ("제공자는", "공개자는"),
    "discloser": ("수령자는", "수신자는"),
}

_OWN_ROLE_MARKERS: dict[str, tuple[str, ...]] = {
    "tenant": ("임차인", "세입자", "을"),
    "landlord": ("임대인", "집주인", "갑"),
    "employee": ("근로자", "직원", "을"),
    "employer": ("사용자", "회사", "고용주", "갑"),
    "borrower": ("채무자", "차주", "을"),
    "lender": ("채권자", "대주", "갑"),
    "consumer": ("이용자", "회원", "소비자", "계약자", "피보험자", "수익자", "본인", "가입자"),
    "provider": ("회사", "사업자", "운영사", "보험회사", "당사"),
    "contractor": ("수급인", "프리랜서", "을", "수탁자"),
    "client": ("발주자", "위탁자", "갑"),
    "buyer": ("매수인", "구매자", "을"),
    "seller": ("매도인", "공급자", "갑"),
    "recipient": ("정보수령자", "수령자", "을"),
    "discloser": ("정보제공자", "제공자", "갑"),
}

_MUST_FOLLOW_LABELS = {
    "deadline": "기한·통지 의무",
    "obligation": "반드시 지켜야 할 의무",
    "prohibition": "금지·주의 행위",
}

_ACTION_GUIDE_SPECS: dict[str, dict[str, Any]] = {
    "실제 지급액": {
        "action": "취급비·선이자 원금 사전 공제 조항 삭제 및 약정 원금 전액 지급 요청",
        "reason": "명목을 불문하고 사전 공제한 금액은 이자제한법 제4조 간주이자로 산정되어 법정 최고이자율 초과 위험이 큽니다.",
        "recommended_text": "채권자는 약정 원금 전액을 별도 취급비·선이자 공제 없이 채무자에게 지급하며, 부대비용을 청구하지 아니한다.",
        "legal_queries": ("선이자 공제 이자", "최고이자율 간주이자 초과"),
    },
    "기한이익 상실": {
        "action": "단기 연체 시 즉시 전액 상환 조항 삭제 및 서면 이행최고·상당한 유예 기간 명시 요청",
        "reason": "민법 제544조(상당한 기간을 정한 이행 최고 후 해제) 및 민법 제2조(신의성실)에 비추어, 민법 제388조의 법정 사유 없이 단 하루 지연만으로 즉시 전액 변제를 강제하면 기한이익 부당 박탈·약관 무효 분쟁 소지가 큽니다.",
        "recommended_text": "채무자가 이자 지급을 지체한 경우 채권자는 상당한 유예 기간을 정하여 서면으로 이행을 최고하여야 하며, 그 최고 기간 내에 이행하지 아니한 때에 한하여 잔여 원금의 기한의 이익을 상실한다.",
        "legal_queries": ("당사자 일방이 그 채무를 이행하지 아니하는 때에는 상당한 기간", "기한의 이익의 상실 채무자는 다음 각호", "신의에 좇아 성실히"),
    },
    "약정 이자율": {
        "action": "선이자·수수료 포함 실질 이자율이 법정 최고한도(연 20%) 이내인지 확인·조정 요청",
        "reason": "약정 이자와 간주이자를 합산해 연 20%를 초과하는 부분은 이자제한법 제2조에 따라 무효입니다.",
        "recommended_text": "이자율은 수수료·부대비용 일체를 합산하여도 이자제한법이 정한 최고이자율(연 20%)을 초과하지 아니하며, 초과분은 원금 변제에 충당한다.",
        "legal_queries": ("최고이자율 100분의 20 초과 무효", "초과 이자 원금 충당"),
    },
    "임금·수당": {
        "action": "연장·야간·휴일 별도 수당 미청구 특약 삭제(근기법 제56조 기준 산정) 요청",
        "reason": "법정 가산수당을 포괄적으로 포기하게 하는 특약은 근로기준법 제56조 강행규정 위반으로 효력이 없습니다.",
        "recommended_text": "사용자는 연장·야간 및 휴일근로에 대하여 근로기준법 제56조에 따라 통상임금의 100분의 50 이상을 가산한 수당을 별도로 지급한다.",
        "legal_queries": ("근로기준법 제56조 연장근로 야간근로 휴일근로", "통상임금 100분의 50 가산"),
    },
    "연차휴가": {
        "action": "연차유급휴가 사용 제한 및 미사용 수당 포기 특약 삭제 요청",
        "reason": "법정 연차휴가와 미사용 수당 청구권은 근로기준법 제60조상 강행권리이므로 사전 포기가 허용되지 않습니다.",
        "recommended_text": "사용자는 근로기준법 제60조에 따라 연차유급휴가를 보장하며, 미사용 휴가가 발생한 경우 법정 기준에 따른 연차수당을 지급한다.",
        "legal_queries": ("연차 유급휴가 청구권", "유급휴가 수당"),
    },
    "퇴직금": {
        "action": "퇴직금 지급 배제·포기 특약 삭제 요청",
        "reason": "계속근로기간 1년 이상 근로자의 퇴직급여 청구권은 사전 포기나 배제 약정이 무효입니다.",
        "recommended_text": "사용자는 계속근로기간 1년 이상인 근로자가 퇴직하는 경우 근로자퇴직급여 보장법에 따른 법정 퇴직금을 퇴직일로부터 14일 이내에 지급한다.",
        "legal_queries": ("퇴직금 지급 14일 이내", "퇴직급여 계속근로기간"),
    },
    "임금·위약금": {
        "action": "퇴사 미통지 시 임금 위약금 공제 특약 삭제 요청",
        "reason": "근로계약 불이행에 대한 위약금·손해배상액 예정과 임금 일방 공제는 근로기준법 제20조·제43조 위반입니다.",
        "recommended_text": "근로자의 퇴직 사유와 무관하게 기왕의 근로에 대한 임금 전액을 공제 없이 지급하며, 근로계약 불이행에 따른 위약금 또는 손해배상액을 예정하지 아니한다.",
        "legal_queries": ("위약금 손해배상액 예정 금지", "임금 전액 공제 금지"),
    },
    "근무조건·임금": {
        "action": "근로자 동의 없는 근무장소·업무·임금 일방 변경 조항 삭제 요청",
        "reason": "임금·근로시간·근무지 등 핵심 근로조건은 근로기준법 제4조에 따라 대등한 지위에서 서면 동의를 거쳐 정해야 합니다.",
        "recommended_text": "사용자는 근로자의 근무장소, 주요 업무내용 또는 임금을 변경하고자 할 때에는 사전에 근로자와 성실히 협의하여 서면 동의를 얻어야 한다.",
        "legal_queries": ("근로조건 대등 결정 서면 명시", "취업규칙 불이익 변경 동의"),
    },
    "경업금지 특약": {
        "action": "퇴사 후 동종업계 취업 금지 및 거액 위약배상 특약 삭제·축소 요청",
        "reason": "정당한 대가(보상금)와 합리적 범위 없는 포괄 경업금지·위약벌은 직업선택의 자유를 침해해 무효가 될 수 있습니다.",
        "recommended_text": "퇴직 후 부정한 영업비밀 침해 행위 외에는 자유로운 전직을 제한하지 아니하며, 손해배상은 실제 입증된 직접 손해 범위로 한정한다.",
        "legal_queries": ("경업금지 약정 유효성 직업선택 자유", "영업비밀 손해배상 위약벌"),
    },
    "면책·책임제한": {
        "action": "사업자 고의·중과실 전면 면책 조항 수정·삭제 요청",
        "reason": "약관규제법 제7조에 따라 사업자의 고의 또는 중대한 과실로 인한 법률상 책임을 배제하는 조항은 무효입니다.",
        "recommended_text": "회사는 회사의 고의 또는 중대한 과실로 이용자에게 손해가 발생한 경우 관련 법령에 따라 적정한 배상 책임을 진다.",
        "legal_queries": ("고의 중대한 과실 책임 배제 무효", "면책 조항 무효"),
    },
    "청약철회·환불": {
        "action": "일방적 환불·청약철회 금지 조항 수정 요청",
        "reason": "법정 청약철회 기간(7일 등)과 합리적 환불 권리를 부당하게 배제하는 약관은 효력이 인정되지 않습니다.",
        "recommended_text": "이용자는 전자상거래법 등 관계 법령이 정한 청약철회 가능 기간 내에 계약을 철회하고 대금 환불을 청구할 수 있다.",
        "legal_queries": ("계약 해제 해지 환불 권리 배제 무효", "청약철회 7일"),
    },
    "용역 대금": {
        "action": "일방적 대금 감액·지급 보류 및 지연이자 배제 조항 삭제 요청",
        "reason": "하도급법 제11조(정당한 사유 없는 대금 감액 금지)·제13조 및 약관규제법상 상당한 이유 없는 급부 보류·지연손해금 면제는 부당 특약 분쟁의 주요 사유가 됩니다.",
        "recommended_text": "위탁자는 검수 완료 후 합의된 지급 기한 내 약정 대금 전액을 지급하며, 지급 지체 시 상법 제54조(연 6%) 또는 민법 제379조(연 5%)에 따른 지연손해금을 가산하고 정당한 사유 없이 감액·보류하지 아니한다.",
        "legal_queries": ("하도급대금을 감액하여서는 아니 된다", "약관의 규제에 관한 법률 불공정 무효", "지급기일 지연이자"),
    },
    "자료 반환·파기": {
        "action": "사유 없는 상대방 자료·장비 무상 압수·파기 및 영구 보관 강제 삭제 요청",
        "reason": "약정 종료 후 합리적 사유 없이 상대방의 모든 자료와 장비를 무상으로 가져가거나 파기하고 확인·보상 청구를 막는 조항은 민법상 소유권 침해 및 약관규제법 제6조·제7조 위반 무효 소지가 큽니다.",
        "recommended_text": "약정 종료 시 수령 당사자는 비밀정보가 포함된 자료를 상호 확인 하에 반환 또는 폐기하고 확인서를 교부하며, 상대방의 일반 자료나 장비를 합리적 사유 없이 임의로 반출·파기하지 아니한다.",
        "legal_queries": ("계약 종료 비밀정보 반환 파기", "신의성실 공정성 잃은 약관 무효"),
    },
    "비밀유지·사생활": {
        "action": "개인 계정·기기 무단 열람·수집·삭제 및 법령상 공개 의무 배제 조항 삭제 요청",
        "reason": "비밀유지와 무관한 개인 자료 수집·열람·삭제 및 사유 없는 장비 파기는 개인정보 보호법 제15조·제16조 및 재산권 침해 소지가 크며, 법령상 공개 의무까지 약정으로 배제할 수 없습니다.",
        "recommended_text": "비밀정보는 계약 목적상 서면으로 특정된 영업정보에 한하며 법령·법원 명령에 따른 공개는 예외로 한다. 당사자는 상대방의 개인 계정·기기·사적 자료를 임의로 열람·복사·삭제하지 아니하고, 계약 종료 시 상호 확인 하에 반환 또는 폐기한다.",
        "legal_queries": ("개인정보 보호법 제15조 개인정보 수집 이용", "개인정보 보호법 제16조 최소수집", "영업비밀 비밀유지 법령 공개 예외"),
    },
    "회계·정산": {
        "action": "회계장부 비공개·단독 임의 정산 및 이익분배금 몰수 조항 삭제 요청",
        "reason": "민법 제709조·제711조(조합 업무·재산 검사권 및 손익분배) 및 약관규제법 제6조·제10조에 반하여 회계 공개를 막거나 이익분배금을 임의 몰수·조정하는 조항은 효력이 제한되거나 무효가 될 수 있습니다.",
        "recommended_text": "공동사업 관련 매출·비용 및 회계장부는 정기적으로 투명하게 공개하며, 수익 정산과 이익 분배는 객관적 증빙자료와 약정 비율에 따라 기한 내 지급한다.",
        "legal_queries": ("조합 업무 재산 검사 손익분배", "신의성실 공정성 잃은 약관 무효"),
    },
    "권리·구제 금지": {
        "action": "법원·수사기관·행정기관 신고 및 이의제기·구제청구 금지 조항 삭제 요청",
        "reason": "약관규제법 제14조(고객에 대하여 부당하게 불리한 소송제기 금지 조항 무효) 및 헌법상 재판청구권·공익신고 보호 원칙에 따라 법적 구제 수단을 포괄적으로 포기하게 하는 약정은 효력이 인정되지 않습니다.",
        "recommended_text": "본 계약과 관련하여 분쟁이나 위법 행위가 발생한 경우 각 당사자는 관계 법령이 정한 절차에 따라 관계 기관 신고, 이의 제기 및 법원에 의한 권리 구제를 청구할 수 있다.",
        "legal_queries": ("약관의 규제에 관한 법률 제14조 소송제기 금지", "재판청구권 권리 포기 약정"),
    },
    "지식재산권": {
        "action": "대금·기여 무관 결과물 및 기존 보유 지식재산권 영구·독점 이전 및 권리 포기 삭제 요청",
        "reason": "대가 지급·기여도와 무관하게 결과물과 기존 보유 기술·저작인격권까지 일방에게 무상·영구 귀속시키는 조항은 약관규제법 제6조·저작권법 위반 및 권리 침해 분쟁 위험이 큽니다.",
        "recommended_text": "본 계약 및 공동사업 수행으로 생성된 지식재산권은 약정 대가 지급 또는 당사자 기여·지분 비율에 따라 합리적으로 귀속·정산하며, 각 당사자가 기존에 보유하던 권리·노하우 및 저작인격권은 원권리자에게 유보된다.",
        "legal_queries": ("신의성실의 원칙에 위반하여 공정성을 잃은 약관 조항은 무효", "저작권 지식재산권 양도 귀속"),
    },
    "손해배상·책임": {
        "action": "실제 손해 무관 과도한 위약벌·무제한 손해배상 및 일방 전면 면책 삭제 요청",
        "reason": "민법 제390조(과실책임 원칙)·제398조(부당히 과다한 손해배상액 예정 감액) 및 약관규제법 제7조·제8조·제14조에 비추어 귀책·실제 손해와 무관한 거액 위약벌·무제한 배상, 상대방 일방 면책, 법원·수사기관 구제 청구를 막는 조항은 감액 또는 무효 대상입니다.",
        "recommended_text": "각 당사자는 자신의 고의 또는 과실로 상대방에게 직접 발생한 통상손해 범위에서 책임지며, 일방의 고의·중과실 책임을 배제하거나 실제 손해와 현저히 균형을 잃은 과도한 위약벌을 부과하지 아니하고, 법원 및 관계 기관 구제 청구를 제한하지 아니한다.",
        "legal_queries": ("손해배상액 예정 부당히 과다 감액", "고객에게 부당하게 과중한 지연 손해금 등의 손해배상 의무", "고의 중대한 과실 책임 배제 무효"),
    },
    "해지·보상": {
        "action": "사유·시정기간·정산 없는 일방 즉시 해지·탈퇴 및 출자금·기투입분 몰수 삭제 요청",
        "reason": "민법 제544조(상당한 기간 최고 후 해제)·제718조(조합원 제명 정당사유) 및 약관규제법 제9조에 위반하여 사유·통지·정산 없이 즉시 해지·탈퇴시키고 정산·출자금 반환을 박탈하는 조항은 무효 소지가 큽니다.",
        "recommended_text": "일방이 중대한 계약을 위반하고 서면 시정 최고를 받은 후 상당한 기간 내에 시정하지 않을 때 해지 또는 탈퇴 정산할 수 있으며, 종료 시점까지의 기성고·출자 지분 및 손익은 객관적 자료로 정산하여 지급한다.",
        "legal_queries": ("계약의 해제ㆍ해지에 관하여 정하고 있는 약관의 내용", "상당한 기간을 정하여 그 이행을 최고", "계약을 해제한 때에는 각 당사자는 그 상대방에 대하여 원상회복"),
    },
}

_MISSING_SUPPLEMENT_SPECS: dict[str, dict[str, Any]] = {
    "repayment_method": {
        "action": "분할·일시 상환 방식 및 입금 계좌 명시 추가",
        "recommended_text": "채무자는 원리금을 만기 일시상환(또는 매월 OO일 지정 계좌 균등 분할상환) 방식으로 변제한다.",
        "legal_queries": ("변제충당 순서 원본 이자", "금전소비대차 변제기"),
    },
    "overdue_rate": {
        "action": "연체 이자율 상한(최고 연 20% 이내) 명시 추가",
        "recommended_text": "연체이자율은 약정이자율에 연 3%p를 더한 이율로 하되, 어떠한 경우에도 법정 최고이자율(연 20%)을 초과하지 아니한다.",
        "legal_queries": ("지연손해금 최고이자율 초과", "약정이자 연체이자 상한"),
    },
    "collateral": {
        "action": "담보 제공 유무(신용 거래 여부) 명시 추가",
        "recommended_text": "본 계약은 무담보(신용) 차용으로 하며, 별도 부동산·동산 담보를 설정하지 아니한다.",
        "legal_queries": ("담보 설정 근저당 금전소비대차", "이자제한법"),
    },
    "guarantee": {
        "action": "연대보증인 유무 명시 추가",
        "recommended_text": "본 계약에는 별도 보증인 또는 연대보증인이 존재하지 아니한다.",
        "legal_queries": ("보증인 보호 연대보증 서면", "보증한도"),
    },
    "actual_payout": {
        "action": "선이자·수수료 공제 없는 실제 지급액 및 계좌이체 확인 조항 추가",
        "recommended_text": "채권자는 계약 체결 즉시 약정 원금 전액을 채무자 명의 계좌로 이체 지급하며 영수 내역을 보관한다.",
        "legal_queries": ("이자제한법 간주이자 원금 지급", "차용증 지급"),
    },
    "break_time": {
        "action": "법정 휴게시간(4시간 30분 / 8시간 1시간) 명시 추가",
        "recommended_text": "근로시간 도중 근로기준법 제54조에 따라 4시간 근로 시 30분, 8시간 근로 시 1시간 이상의 유급/자유 휴게시간을 부여한다.",
        "legal_queries": ("근로기준법 휴게시간 4시간 30분 8시간 1시간", "근로조건 서면 명시"),
    },
    "delivery": {
        "action": "계약서 1부 서면 교부 의무 명시 추가",
        "recommended_text": "사용자는 근로계약 체결 즉시 이 계약서 1부를 근로자에게 서면(또는 전자문서)으로 교부한다.",
        "legal_queries": ("근로기준법 근로조건 명시 서면 교부", "근로계약서 교부"),
    },
    "restoration": {
        "action": "통상적 사용 마모 제외 원상회복 기준 명시 추가",
        "recommended_text": "임차인의 통상적인 사용·노후화로 인한 마모·손상은 원상회복 대상에서 제외하며, 입주 시 상태와 비교해 정산한다.",
        "legal_queries": ("임대차 원상회복 통상적 손모", "임대차보호법 보증금 반환"),
    },
    "refund": {
        "action": "청약철회 기간 및 환불 정산 기준 명시 추가",
        "recommended_text": "이용자는 결제일 또는 수령일로부터 7일 이내 청약철회할 수 있으며, 회사는 3영업일 이내 대금을 환급한다.",
        "legal_queries": ("청약철회 대금 환급 3영업일", "약관규제법 환불"),
    },
}
