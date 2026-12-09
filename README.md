wedding-budget/
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
├── .env.example
├── data/                       # SQLite DB 및 로컬 백업 영구 볼륨
├── app/
│   ├── __init__.py
│   ├── database.py             # SQLite WAL, 테이블 스키마, 엑셀 기본 14개 카테고리 시딩
│   ├── auth.py                 # Google OAuth (호스트/초대 분기) & 90일 세션 쿠키
│   ├── gdrive_backup.py        # 5분 디바운스 + 일일 스냅샷 호스트 Drive 자동 백업
│   ├── excel_service.py        # 업로드하신 '결혼 예산(배포용).xlsx' 양식 100% 호환 내보내기
│   └── main.py                 # FastAPI API (충돌방지, 빨간점 알림, 롱프레스 댓글, 정적 서빙)
└── static/                     # Stitch HTML/JS 연동 파일 (다음 단계에서 연결)