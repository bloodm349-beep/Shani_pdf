from __future__ import annotations

import html
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

import fitz
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent.parent
STATIC = BASE / "app" / "static"
DATA = Path(os.getenv("DATA_DIR", BASE / "data"))
DATA.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD = int(os.getenv("MAX_UPLOAD_MB", "50")) * 1024 * 1024
SESSION_HOURS = int(os.getenv("SESSION_HOURS", "6"))

app = FastAPI(title="SHANI_PDF_EDITOR", docs_url=None, redoc_url=None)


def cleanup() -> None:
    cutoff = time.time() - SESSION_HOURS * 3600
    for path in DATA.iterdir():
        try:
            if path.is_dir() and path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def session_dir(sid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", sid):
        raise HTTPException(404, "Session not found")
    path = DATA / sid
    if not path.is_dir():
        raise HTTPException(404, "Session expired or not found")
    os.utime(path, None)
    return path


def pdf_path(path: Path) -> Path:
    edited = path / "edited.pdf"
    return edited if edited.exists() else path / "original.pdf"


def parse_command(command: str) -> tuple[str, str]:
    command = command.strip()
    patterns = [
        r'^replace\s+"((?:[^"\\]|\\.)*)"\s+with\s+"((?:[^"\\]|\\.)*)"\s*$',
        r"^replace\s+'((?:[^'\\]|\\.)*)'\s+with\s+'((?:[^'\\]|\\.)*)'\s*$",
        r"^replace\s+(.+?)\s+with\s+(.+)\s*$",
    ]
    for i, pattern in enumerate(patterns):
        m = re.match(pattern, command, re.IGNORECASE | re.DOTALL)
        if m:
            old, new = m.group(1), m.group(2)
            if i < 2:
                old = bytes(old, "utf-8").decode("unicode_escape") if "\\" in old else old
                new = bytes(new, "utf-8").decode("unicode_escape") if "\\" in new else new
            if not old:
                break
            return old, new
    raise HTTPException(400, 'Use: replace "exact old text" with "new text"')


def color_from_int(value: int) -> tuple[float, float, float]:
    return ((value >> 16 & 255) / 255, (value >> 8 & 255) / 255, (value & 255) / 255)


def style_at(page: fitz.Page, rect: fitz.Rect) -> dict[str, Any]:
    best = None
    best_area = 0.0
    data = page.get_text("dict")
    for block in data.get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                sr = fitz.Rect(span["bbox"])
                area = (sr & rect).get_area()
                if area > best_area:
                    best_area, best = area, span
    if not best:
        return {"size": max(6.0, rect.height * .75), "color": (0, 0, 0)}
    return {"size": float(best.get("size", 10)), "color": color_from_int(int(best.get("color", 0)))}


def context_for(page: fitz.Page, rect: fitz.Rect, needle: str) -> str:
    text = " ".join(page.get_text("text").split())
    pos = text.find(needle)
    if pos < 0:
        return text[:180]
    start, end = max(0, pos - 65), min(len(text), pos + len(needle) + 65)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


class SearchRequest(BaseModel):
    session_id: str
    command: str = Field(min_length=1, max_length=4000)
    case_sensitive: bool = True


class ApplyRequest(BaseModel):
    session_id: str
    command: str = Field(min_length=1, max_length=4000)
    match_ids: list[str] = Field(min_length=1, max_length=500)
    case_sensitive: bool = True


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    cleanup()
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a PDF file")
    content = await file.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, f"PDF exceeds {MAX_UPLOAD // 1024 // 1024} MB")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(400, "This does not appear to be a valid PDF")
    sid = uuid.uuid4().hex
    folder = DATA / sid
    folder.mkdir()
    original = folder / "original.pdf"
    original.write_bytes(content)
    try:
        with fitz.open(original) as doc:
            if doc.needs_pass:
                raise HTTPException(400, "Password-protected PDFs are not supported")
            pages = doc.page_count
    except HTTPException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise HTTPException(400, "The PDF is damaged or unsupported")
    (folder / "meta.json").write_text(json.dumps({"filename": file.filename, "pages": pages}))
    return {"session_id": sid, "filename": file.filename, "pages": pages}


@app.post("/api/search")
def search(req: SearchRequest):
    folder = session_dir(req.session_id)
    old, new = parse_command(req.command)
    matches = []
    with fitz.open(pdf_path(folder)) as doc:
        flags = 0 if req.case_sensitive else fitz.TEXT_DEHYPHENATE
        for pno, page in enumerate(doc):
            rects = page.search_for(old, flags=flags) if req.case_sensitive else page.search_for(old)
            # PyMuPDF search is normally ASCII case-insensitive. Verify extracted text for strict mode.
            for idx, rect in enumerate(rects):
                actual = page.get_textbox(rect).strip()
                if req.case_sensitive and actual != old and actual.replace("\n", " ") != old:
                    continue
                match_id = f"{pno}:{idx}:{rect.x0:.3f}:{rect.y0:.3f}:{rect.x1:.3f}:{rect.y1:.3f}"
                matches.append({
                    "id": match_id, "page": pno + 1,
                    "rect": [round(v, 3) for v in (rect.x0, rect.y0, rect.x1, rect.y1)],
                    "context": context_for(page, rect, old)
                })
    return {"old": old, "new": new, "count": len(matches), "matches": matches}


def parse_match_id(mid: str) -> tuple[int, fitz.Rect]:
    try:
        bits = mid.split(":")
        if len(bits) != 6:
            raise ValueError
        return int(bits[0]), fitz.Rect(*map(float, bits[2:]))
    except Exception:
        raise HTTPException(400, "Invalid match selection")


@app.post("/api/apply")
def apply(req: ApplyRequest):
    folder = session_dir(req.session_id)
    old, new = parse_command(req.command)
    source = pdf_path(folder)
    temp = folder / "working.pdf"
    warnings: list[str] = []
    selected: list[tuple[int, fitz.Rect]] = [parse_match_id(mid) for mid in req.match_ids]
    try:
        with fitz.open(source) as doc:
            verified: list[tuple[int, fitz.Rect, dict[str, Any]]] = []
            for pno, rect in selected:
                if pno < 0 or pno >= doc.page_count:
                    raise HTTPException(400, "A selected match is no longer valid")
                actual = doc[pno].get_textbox(rect).strip().replace("\n", " ")
                valid = actual == old if req.case_sensitive else actual.casefold() == old.casefold()
                if not valid:
                    raise HTTPException(409, "PDF changed; search again before applying")
                verified.append((pno, rect, style_at(doc[pno], rect)))

            by_page: dict[int, list[tuple[fitz.Rect, dict[str, Any]]]] = {}
            for pno, rect, style in verified:
                by_page.setdefault(pno, []).append((rect, style))

            for pno, items in by_page.items():
                page = doc[pno]
                for rect, _ in items:
                    page.add_redact_annot(rect, fill=(1, 1, 1))
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)
                for rect, style in items:
                    size = style["size"]
                    # Small baseline allowance while staying within the original text region.
                    box = fitz.Rect(rect.x0, rect.y0 - 1, rect.x1, rect.y1 + 1)
                    result = -1
                    while size >= 4 and result < 0:
                        result = page.insert_textbox(box, new, fontsize=size, fontname="helv", color=style["color"], align=fitz.TEXT_ALIGN_LEFT, overlay=True)
                        if result < 0:
                            size -= .5
                    if result < 0:
                        raise HTTPException(422, f'Replacement does not fit at page {pno + 1}. Use shorter text.')
                    if size < style["size"] - .1:
                        warnings.append(f"Text on page {pno + 1} was reduced to {size:g} pt to fit the original area.")
            doc.save(temp, garbage=0, deflate=False, clean=False)
        output = folder / "edited.pdf"
        temp.replace(output)
    except HTTPException:
        temp.unlink(missing_ok=True)
        raise
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise HTTPException(500, f"Could not safely edit PDF: {exc}")
    return {"changed": len(selected), "warnings": sorted(set(warnings)), "download_url": f"/api/download/{req.session_id}"}


@app.get("/api/preview/{sid}/{page_no}")
def preview(sid: str, page_no: int, match: str | None = None):
    folder = session_dir(sid)
    with fitz.open(pdf_path(folder)) as doc:
        if page_no < 1 or page_no > doc.page_count:
            raise HTTPException(404, "Page not found")
        page = doc[page_no - 1]
        pix = page.get_pixmap(matrix=fitz.Matrix(1.35, 1.35), alpha=False)
        return Response(pix.tobytes("png"), media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/download/{sid}")
def download(sid: str):
    folder = session_dir(sid)
    output = folder / "edited.pdf"
    if not output.exists():
        raise HTTPException(404, "No edited PDF yet")
    meta = json.loads((folder / "meta.json").read_text())
    name = Path(meta["filename"]).stem + "-edited.pdf"
    return FileResponse(output, media_type="application/pdf", filename=name)


@app.get("/health")
def health():
    return {"ok": True}
