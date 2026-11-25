# HTML 50,540건 전수 조사 및 샘플 리포트

```text
작성자: 그래비티
일시: 2026-11-25
대상: data/legal_raw/prec/bodies/**/*.html (총 50,540건)
조사 목적: 50,540건 HTML 전체가 partial로 분류된 원인 및 실제 본문 존재 여부 검증
```

---

## 1. 전수 조사 요약

| 항목 | 수치 | 비고 |
|---|---|---|
| 전체 HTML 파일 수 | **50,540건** | 인벤토리 대상 수치와 정확히 일치 |
| 동일 파일 크기(1,921 Bytes) 비율 | **100% (50,540건)** | 단 1건의 예외 없이 모두 1,921 바이트 |
| `<iframe>` 태그 포함 파일 수 | **50,540건 (100%)** | 전 파일이 외부 URL을 로드하는 iframe 포함 |
| 판례 본문 텍스트 직접 포함 파일 수 | **0건 (0%)** | HTML 내에 판례 판결문/이유 본문 텍스트 전무 |
| script 태그 내 JSON 데이터 존재 여부 | **없음 (False)** | JSON 데이터 블록 없음 (단순 jQuery ajax 호출 스크립트) |

---

## 2. 대표 샘플 10건 정밀 분석

| 번호 | 파일 경로 | 크기 (Bytes) | script 태그 수 | iframe 수 | 가시 텍스트 | iframe 대상 URL | 판정 |
|:---:|---|:---:|:---:|:---:|:---:|---|:---:|
| 1 | `prec/bodies/000625/625857.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=625857&mode=0` | partial |
| 2 | `prec/bodies/000209/209654.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209654&mode=0` | partial |
| 3 | `prec/bodies/000209/209656.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209656&mode=0` | partial |
| 4 | `prec/bodies/000209/209658.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209658&mode=0` | partial |
| 5 | `prec/bodies/000209/209660.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209660&mode=0` | partial |
| 6 | `prec/bodies/000209/209662.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209662&mode=0` | partial |
| 7 | `prec/bodies/000209/209664.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209664&mode=0` | partial |
| 8 | `prec/bodies/000209/209666.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209666&mode=0` | partial |
| 9 | `prec/bodies/000209/209668.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209668&mode=0` | partial |
| 10 | `prec/bodies/000209/209670.html` | 1,921 | 2 | 1 | 0자 | `https://www.law.go.kr/LSW/precInfoP.do?precSeq=209670&mode=0` | partial |

---

## 3. 대표 HTML 파일 내부 구조

대표 파일(`prec/bodies/000625/625857.html`)의 실제 전체 소스 구조는 다음과 같습니다:

```html
<html>
<head>
<script type="text/javascript" src="/DRF/js/jquery.js"></script>
	<style>
	body { overflow: hidden; width: 100%; height: 100%; }
	#bodyDiv { width: 100%; height: 100%; overflow-x: hidden; overflow-y: auto; }
	</style>
</head>
<script type="text/javascript">
	$(document).ready(function(){
		if($("#mobileYn").val() == 'Y'){
			var url = "mobilePrecInfoR.do";
			var param = "precSeq="+$("#precSeq").val(); 
			$.ajax({ ... });
		}
	});
</script>
<body topmargin="0" leftmargin="0" rightmargin="0" bottommargin="0" marginheight="0" marginwidth="0">
<input type="hidden" id="precSeq" value ="625857"/>
<input type="hidden" id="mobileYn" value=""/> 
<input type="hidden" id="url" value="https://www.law.go.kr/LSW/precInfoP.do?precSeq=625857&mode=0"/>
<table cellspacing="1" cellpadding="0" border="0" height="98%" width="100%" style="border:1px solid #cacaca;">
	<tr>
		<td>
			<iframe style="position: absolute; top: 0px; left: 0px; right: 0px; bottom: 0px; width: 100%; height: 100%;"
				scrolling="auto" frameborder="0" width="100%" height="100%"
				src="https://www.law.go.kr/LSW/precInfoP.do?precSeq=625857&mode=0"></iframe>
		</td>
	</tr>
</table>
</body>
</html>
```

---

## 4. 분석 결과 및 결론

1. **파서의 결함이 아님**:
   - 파서가 본문을 놓친 것이 아니라, 원천 수집 단계에서 법제처 OpenAPI/웹으로부터 판례 본문 데이터가 아니라 **iframe 호출 래퍼 웹페이지만 저장**된 상태입니다.
2. **지시서 선택지 결론: [A. 실제로 모든 HTML이 빈 래퍼임을 증명]**:
   - 50,540건 전체가 단 1바이트의 차이도 없이 정확히 1,921 바이트이며, 동일한 `iframe` 래퍼 코드만 담고 있음을 전수 검사로 입증했습니다.
3. **2단계 처리 방안 제안**:
   - 판례 본문 분석 및 색인은 XML 판례(125,354건)를 우선 대상으로 진행하고,
   - HTML 50,540건은 해당 iframe URL(`precInfoP.do?precSeq=...`)을 통한 추가 본문 수집 파이프라인 또는 보류 대상으로 분류하는 것이 타당합니다.

