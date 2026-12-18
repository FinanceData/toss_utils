"""텍스트 파일 읽기: UTF-8 이 기본이고, 실패하면 EUC-KR(cp949)로 다시 읽는다.

쓰기는 항상 UTF-8 이다. 읽기만 관대하게 하는 이유는, 한국어 Windows 에서 메모장·PowerShell·이전 버전이
cp949 로 저장한 .env·JSON 이 있을 수 있기 때문이다. cp949 는 EUC-KR 의 상위 집합이라 EUC-KR 파일도 읽힌다.
UTF-8 BOM(PowerShell 기본 출력)은 떼고 읽는다.
"""
from __future__ import annotations

from pathlib import Path

FALLBACK_ENCODING = "cp949"


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode(FALLBACK_ENCODING)


def read_text(path: str | Path) -> str:
    """파일 전체를 읽는다. UTF-8 → 실패하면 cp949. 둘 다 아니면 UnicodeDecodeError."""
    return decode(Path(path).read_bytes())


def read_lines(path: str | Path) -> list[str]:
    """JSONL 처럼 한 줄씩 덧붙이는 파일용. 줄마다 따로 판별하므로 cp949 줄과 UTF-8 줄이 섞여 있어도 읽힌다."""
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return [decode(b).rstrip("\r") for b in raw.split(b"\n") if b.strip()]
