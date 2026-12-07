# market-data (개인 단기 투자 보고용 시세 저장소)

GitHub Actions가 하루 3번(평일) 공개 시세를 받아 이 저장소에 저장합니다. Claude 예약 보고(09:30·16:00·23:45 KST)가 이 파일을 읽어 20·60거래일 수익률, 20/50/200일선, ATR, 조정 일수·거래량, 최근 5일 시·고·저·종을 근거로 씁니다.

- 공개 시세만 저장합니다. 계좌·잔액·보유 정보는 저장하지 않습니다.
- 무료 데이터라 지연·누락이 있을 수 있습니다. 진입가는 증권사 화면에서 다시 확인하세요.

## 파일
| 경로 | 내용 |
|---|---|
| `data/market_data.json` | 종목별 지표 전체(생성 시각 `generated`, 종목별 `last_date`·`in_progress`·`source`) |
| `data/market_data.md` | 같은 내용의 표 |
| `data/prices/<티커>.csv` | 1년 일봉(date, open, high, low, close, adj_close, volume, source, in_progress) |
| `scripts/market_data.py` | 수집·계산 스크립트(Claude 프로젝트 `investing/tools/market_data.py`와 같은 파일) |
| `.github/workflows/market-data.yml` | 실행 시각 설정 |

## 실행 시각 (KST)
- 06:30 화~토: 미국 정규장 마감 후
- 15:45 월~금: 한국 장 마감 후
- 23:30 월~금: 한국 확정 일봉 재확인
- Actions 탭의 **Run workflow** 버튼으로 수동 실행 가능

## 읽는 방법 (Claude 실행 환경)
저장소는 **공개(public)** 로 두고, Claude 예약 작업은 저장소 연결 없이 아래 주소로 읽습니다(raw.githubusercontent.com은 Claude 실행 환경에서 열림, 2026-12-07 확인).
```bash
curl -s https://raw.githubusercontent.com/pandacityy/market-data/main/data/market_data.json -o market_data.json
curl -s https://raw.githubusercontent.com/pandacityy/market-data/main/data/prices/LLY.csv -o LLY.csv
```
- raw 주소는 몇 분 캐시될 수 있습니다. 반드시 `generated`(생성 시각)와 종목별 `last_date`를 확인하고, 오래된 값이면 다른 출처로 확인합니다.
- 한국 종목 CSV 이름 예: `005380.KS.csv`, 지수는 `_KS11.csv`(특수문자는 `_`로 바뀜), 환율 `KRW_X.csv`.
