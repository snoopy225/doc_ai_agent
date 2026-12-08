"""보고서 파일(.txt / .pdf) → 원문 텍스트 + 메타데이터."""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

SUPPORTED = {".txt", ".pdf"}
TXT_ENCODINGS = ("utf-8-sig", "cp949", "euc-kr")   # 사내 메일 저장본은 cp949인 경우가 많음


@dataclass(frozen=True)
class RawReport:
    path: Path
    text: str
    sha256: str
    modified: datetime

    @property
    def filename(self) -> str:
        return self.path.name

    @property
    def ext(self) -> str:
        return self.path.suffix.lower()


def _read_txt(path: Path) -> str:
    data = path.read_bytes()
    for enc in TXT_ENCODINGS:
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    log.warning("인코딩을 판별하지 못해 손실 디코딩합니다: %s", path.name)
    return data.decode("utf-8", errors="replace")


def _read_pdf(path: Path) -> str:
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        pages = [p.extract_text() or "" for p in pdf.pages]
    text = "\n".join(pages)
    if not text.strip():
        log.warning("PDF에서 텍스트를 추출하지 못했습니다(스캔 이미지일 수 있음): %s", path.name)
    return text


def load_report(path: Path | str) -> RawReport:
    path = Path(path)
    if path.suffix.lower() not in SUPPORTED:
        raise ValueError(f"지원하지 않는 형식입니다: {path.name} (지원: {', '.join(sorted(SUPPORTED))})")
    raw_bytes = path.read_bytes()
    text = _read_pdf(path) if path.suffix.lower() == ".pdf" else _read_txt(path)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return RawReport(path=path, text=text, sha256=hashlib.sha256(raw_bytes).hexdigest(),
                     modified=datetime.fromtimestamp(path.stat().st_mtime))


def load_reports(folder: Path | str) -> list[RawReport]:
    folder = Path(folder)
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED)
    reports = []
    for p in files:
        try:
            reports.append(load_report(p))
        except Exception as e:                       # 한 파일 실패가 전체를 막지 않도록
            log.error("보고서 로드 실패 %s: %s", p.name, e)
    return reports
