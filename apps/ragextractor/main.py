import io
import os
import re
import json
import tempfile
import traceback
import warnings
import logging
import sys
from dataclasses import dataclass, asdict
from typing import List, Optional, Tuple, Any, Dict

# Comprehensive warning suppression
warnings.filterwarnings("ignore")
warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", message=".*libpng.*")
warnings.filterwarnings("ignore", message=".*iCCP.*")
warnings.filterwarnings("ignore", message=".*sRGB.*")

# Configure logging to suppress verbose output
logging.getLogger("pdfminer").setLevel(logging.ERROR)
logging.getLogger("camelot").setLevel(logging.ERROR)
logging.getLogger("tabula").setLevel(logging.ERROR)
logging.getLogger("fitz").setLevel(logging.ERROR)
logging.getLogger("PIL").setLevel(logging.ERROR)

# Suppress Java warnings early
os.environ['JAVA_TOOL_OPTIONS'] = '-Djava.awt.headless=true -Dfile.encoding=UTF-8 -Xmx2g'
os.environ['OPENCV_LOG_LEVEL'] = 'ERROR'

# Redirect stderr temporarily to suppress libpng warnings
class SuppressOutput:
    def __enter__(self):
        self._original_stderr = sys.stderr
        sys.stderr = open(os.devnull, 'w')
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        sys.stderr.close()
        sys.stderr = self._original_stderr

# Enhanced Config - moved before imports to take effect early
USE_PADDLE = os.getenv("USE_PADDLE", "0") == "1"
DEFAULT_OCR_LANG = os.getenv("OCR_LANG", "eng")
AGGRESSIVE_OCR = os.getenv("AGGRESSIVE_OCR", "1") == "1"
EXTRACT_IMAGES = os.getenv("EXTRACT_IMAGES", "1") == "1"
MAX_IMAGE_OCR_PAGES = int(os.getenv("MAX_IMAGE_OCR_PAGES", "10"))
DEBUG_MODE = os.getenv("DEBUG_MODE", "0") == "1"

from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import JSONResponse

# ----------------------------
# Import all libraries with better error handling
# ----------------------------

# Core libraries
try:
    import pandas as pd
    PANDAS_AVAILABLE = True
except Exception as e:
    print(f"Warning: pandas not available: {e}")
    pd = None
    PANDAS_AVAILABLE = False

# PDF libraries
try:
    import fitz  # PyMuPDF
    FITZ_AVAILABLE = True
except Exception as e:
    print(f"Warning: PyMuPDF not available: {e}")
    fitz = None
    FITZ_AVAILABLE = False

try:
    import pdfplumber
    PDFPLUMBER_AVAILABLE = True
except Exception as e:
    print(f"Warning: pdfplumber not available: {e}")
    pdfplumber = None
    PDFPLUMBER_AVAILABLE = False
    
try:
    import pypdfium2 as pdfium
    PYPDFIUM_AVAILABLE = True
except Exception as e:
    print(f"Warning: pypdfium2 not available: {e}")
    pdfium = None
    PYPDFIUM_AVAILABLE = False

# Table extraction libraries
try:
    import camelot
    if PANDAS_AVAILABLE:
        CAMELOT_AVAILABLE = True
    else:
        print("Camelot requires pandas - disabling")
        CAMELOT_AVAILABLE = False
except Exception as e:
    print(f"Warning: camelot not available: {e}")
    camelot = None
    CAMELOT_AVAILABLE = False

try:
    import tabula
    if PANDAS_AVAILABLE:
        TABULA_AVAILABLE = True
    else:
        print("Tabula requires pandas - disabling")
        TABULA_AVAILABLE = False
except Exception as e:
    print(f"Warning: tabula not available: {e}")
    tabula = None
    TABULA_AVAILABLE = False

# Computer vision and OCR
try:
    import cv2
    CV2_AVAILABLE = True
except Exception as e:
    print(f"Warning: opencv not available: {e}")
    cv2 = None
    CV2_AVAILABLE = False

try:
    from paddleocr import PaddleOCR
    PADDLE_AVAILABLE = True
except Exception as e:
    print(f"Warning: PaddleOCR not available: {e}")
    PaddleOCR = None
    PADDLE_AVAILABLE = False

try:
    import pytesseract
    from PIL import Image
    TESSERACT_AVAILABLE = True
except Exception as e:
    print(f"Warning: Tesseract OCR not available: {e}")
    pytesseract = None
    Image = None
    TESSERACT_AVAILABLE = False

# Document format libraries
try:
    import trafilatura
    TRAFILATURA_AVAILABLE = True
except Exception as e:
    print(f"Warning: trafilatura not available: {e}")
    trafilatura = None
    TRAFILATURA_AVAILABLE = False

try:
    import docx as docxlib
    DOCX_AVAILABLE = True
except Exception as e:
    print(f"Warning: python-docx not available: {e}")
    docxlib = None
    DOCX_AVAILABLE = False

try:
    from pptx import Presentation
    PPTX_AVAILABLE = True
except Exception as e:
    print(f"Warning: python-pptx not available: {e}")
    Presentation = None
    PPTX_AVAILABLE = False

try:
    import openpyxl
    XLSX_AVAILABLE = True
except Exception as e:
    print(f"Warning: openpyxl not available: {e}")
    openpyxl = None
    XLSX_AVAILABLE = False

try:
    from odf.opendocument import load as odf_load
    from odf.text import P, H
    from odf.table import Table, TableRow, TableCell
    ODF_AVAILABLE = True
except Exception as e:
    print(f"Warning: odfpy not available: {e}")
    odf_load = None
    P = H = Table = TableRow = TableCell = None
    ODF_AVAILABLE = False

# Initialize libraries status tracking
_LIBRARY_STATUS_PRINTED = False

def print_library_status():
    """Print library status only once"""
    global _LIBRARY_STATUS_PRINTED
    if _LIBRARY_STATUS_PRINTED:
        return
    _LIBRARY_STATUS_PRINTED = True
    
    print("=" * 50)
    print("DOCUMENT EXTRACTOR - LIBRARY STATUS")
    print("=" * 50)
    print(f"PyMuPDF (fitz): {'✓' if FITZ_AVAILABLE else '✗'}")
    print(f"pdfplumber: {'✓' if PDFPLUMBER_AVAILABLE else '✗'}")
    print(f"pypdfium2: {'✓' if PYPDFIUM_AVAILABLE else '✗'}")
    print(f"camelot: {'✓' if CAMELOT_AVAILABLE else '✗'}")
    print(f"tabula: {'✓' if TABULA_AVAILABLE else '✗'}")
    print(f"OpenCV: {'✓' if CV2_AVAILABLE else '✗'}")
    print(f"PaddleOCR: {'✓' if PADDLE_AVAILABLE else '✗'}")
    print(f"Tesseract: {'✓' if TESSERACT_AVAILABLE else '✗'}")
    print(f"python-docx: {'✓' if DOCX_AVAILABLE else '✗'}")
    print(f"python-pptx: {'✓' if PPTX_AVAILABLE else '✗'}")
    print(f"openpyxl: {'✓' if XLSX_AVAILABLE else '✗'}")
    print(f"odfpy: {'✓' if ODF_AVAILABLE else '✗'}")
    print(f"trafilatura: {'✓' if TRAFILATURA_AVAILABLE else '✗'}")
    print("=" * 50)

# ----------------------------
# Data model
# ----------------------------
@dataclass
class Block:
    type: str                         # "heading" | "paragraph" | "list" | "table" | "figure" | "code"
    text: Optional[str] = None
    cells: Optional[List[List[str]]] = None
    page: Optional[int] = None        # 1-based
    bbox: Optional[List[float]] = None  # [x0, y0, x1, y1]
    headingPath: Optional[List[str]] = None

def md_from_cells(cells: List[List[str]]) -> str:
    """Convert table cells to markdown format"""
    if not cells:
        return ""
    
    max_cols = max(len(r) for r in cells) if cells else 0
    if max_cols == 0:
        return ""
    
    # Normalize rows
    norm = []
    for r in cells:
        row = list(r) + [""] * (max_cols - len(r))
        # Clean cell content
        clean_row = [str(cell).strip().replace("|", "\\|").replace("\n", " ") for cell in row]
        norm.append(clean_row)
    
    if not norm:
        return ""
        
    header = norm[0]
    sep = ["---"] * max_cols
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for r in norm[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)

# ----------------------------
# Enhanced OCR Engine
# ----------------------------
class OCREngine:
    def __init__(self, lang=DEFAULT_OCR_LANG):
        self.lang = lang
        self.paddle = None  # lazy initialization
        if DEBUG_MODE:
            print(f"OCR Engine initialized with language: {lang}")

    def _ensure_paddle(self):
        """Lazy initialization of PaddleOCR"""
        if self.paddle is None and USE_PADDLE and PADDLE_AVAILABLE:
            try:
                if DEBUG_MODE:
                    print("Initializing PaddleOCR...")
                self.paddle = PaddleOCR(
                    use_angle_cls=True, 
                    lang="en", 
                    show_log=False,
                    use_gpu=False  # Set to True if you have GPU
                )
                if DEBUG_MODE:
                    print("PaddleOCR initialized successfully")
            except Exception as e:
                print(f"Failed to initialize PaddleOCR: {e}")
                self.paddle = None

    def ocr_image(self, img_bgr, aggressive=False) -> str:
        """Extract text from image using available OCR engines"""
        if img_bgr is None:
            return ""

        texts = []
        
        # Enhanced preprocessing for better OCR
        if CV2_AVAILABLE:
            try:
                # Convert to grayscale
                if len(img_bgr.shape) == 3:
                    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
                else:
                    gray = img_bgr
                
                # Apply different preprocessing techniques
                preprocessed_images = [gray]
                
                if aggressive:
                    # Denoising
                    try:
                        denoised = cv2.fastNlMeansDenoising(gray, h=10)
                        preprocessed_images.append(denoised)
                    except Exception:
                        pass
                    
                    # Thresholding
                    try:
                        _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                        preprocessed_images.append(thresh)
                    except Exception:
                        pass
                    
                    # Morphological operations to clean up
                    try:
                        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
                        morph = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel)
                        preprocessed_images.append(morph)
                    except Exception:
                        pass
                
                # Try OCR on all preprocessed versions
                for processed_img in preprocessed_images:
                    text = self._ocr_single_image(processed_img)
                    if text and len(text.strip()) > 5:  # Only keep substantial text
                        texts.append(text)
                        if not aggressive:  # For performance, only try first one if not aggressive
                            break
                        
            except Exception as e:
                if DEBUG_MODE:
                    print(f"Image preprocessing failed: {e}")
                # Fallback to original image
                text = self._ocr_single_image(img_bgr)
                if text:
                    texts.append(text)
        else:
            # No OpenCV, try direct OCR
            text = self._ocr_single_image(img_bgr)
            if text:
                texts.append(text)

        # Combine and deduplicate results
        if texts:
            # Take the longest result (usually the best)
            best_text = max(texts, key=len)
            return best_text
        
        return ""

    def _ocr_single_image(self, img) -> str:
        """Run OCR on a single preprocessed image"""
        # Try PaddleOCR first
        if USE_PADDLE and PADDLE_AVAILABLE:
            try:
                self._ensure_paddle()
                if self.paddle:
                    # Convert BGR to RGB for PaddleOCR
                    if len(img.shape) == 3:
                        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB) if CV2_AVAILABLE else img
                    else:
                        rgb = img
                    
                    result = self.paddle.ocr(rgb, cls=True)
                    lines = []
                    if result and result[0]:
                        for line in result[0]:
                            if len(line) >= 2 and line[1]:
                                text = line[1][0] if isinstance(line[1], (list, tuple)) else str(line[1])
                                confidence = line[1][1] if isinstance(line[1], (list, tuple)) and len(line[1]) > 1 else 1.0
                                if confidence > 0.5:  # Only keep high-confidence results
                                    lines.append(text.strip())
                    
                    if lines:
                        return "\n".join(lines)
            except Exception as e:
                if DEBUG_MODE:
                    print(f"PaddleOCR failed: {e}")

        # Fallback to Tesseract
        if TESSERACT_AVAILABLE:
            try:
                if len(img.shape) == 3:
                    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB) if CV2_AVAILABLE else img
                else:
                    rgb = img
                
                pil = Image.fromarray(rgb)
                
                # Try multiple Tesseract configurations
                configs = [
                    f'--oem 3 --psm 6 -l {self.lang}',  # Uniform text block
                    f'--oem 3 --psm 3 -l {self.lang}',  # Fully automatic
                    f'--oem 3 --psm 11 -l {self.lang}', # Sparse text
                ]
                
                best_result = ""
                for config in configs:
                    try:
                        result = pytesseract.image_to_string(pil, config=config)
                        if result and len(result.strip()) > len(best_result.strip()):
                            best_result = result
                    except Exception:
                        continue
                
                return best_result.strip()
                
            except Exception as e:
                if DEBUG_MODE:
                    print(f"Tesseract OCR failed: {e}")

        return ""

ocr_engine = OCREngine()

# ----------------------------
# Enhanced PDF Extraction
# ----------------------------

def extract_pdf_fitz(path: str, enable_ocr: bool = True, enable_tables: bool = True) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from PDF using PyMuPDF (fitz) with light structure & optional OCR fallback."""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}

    if not FITZ_AVAILABLE:
        return blocks, meta

    try:
        doc = fitz.open(path)
        meta["pages"] = doc.page_count

        for pno in range(doc.page_count):
            page = doc.load_page(pno)
            page_blocks: List[Block] = []

            # 1) Structured text via dict (preserve spans/sizes for heading detection)
            text_dict = None
            try:
                text_dict = page.get_text("dict")
            except Exception:
                text_dict = None

            if text_dict and text_dict.get("blocks"):
                page_blocks = extract_structured_text(text_dict, pno + 1)
                blocks.extend(page_blocks)

            # 2) OCR fallback if little/no native text
            need_ocr = enable_ocr and (
                not text_dict
                or not text_dict.get("blocks")
                or sum(1 for b in page_blocks if b.type == "paragraph") < 1
            )

            if need_ocr and CV2_AVAILABLE:
                try:
                    # Render page to image for OCR
                    zoom = 2.0
                    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                    import numpy as np
                    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3)
                    ocr_text = ocr_engine.ocr_image(img, aggressive=AGGRESSIVE_OCR)
                    if ocr_text and ocr_text.strip():
                        blocks.append(Block(
                            type="paragraph",
                            text=ocr_text.strip(),
                            page=pno + 1
                        ))
                except Exception:
                    pass

        # Light metadata from PDF info
        try:
            doc_info = doc.metadata or {}
            if doc_info.get("title"):
                meta["document_title"] = doc_info["title"]
        except Exception:
            pass

        doc.close()
    except Exception:
        # If fitz fails entirely, return empty so other methods still run
        return [], meta

    return blocks, meta

def build_table_inventory(blocks: List[Block]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    """Create a per-page table inventory using captions like 'Table 4: ...' for deterministic answers."""
    import re
    caption_regex = re.compile(r'^\s*Table\s+(\d+)\b[:\.]?', re.IGNORECASE)

    captions_by_page: Dict[int, List[Dict[str, Any]]] = {}
    for b in blocks:
        if b.type in ("heading", "paragraph") and (b.text or "").strip():
            m = caption_regex.match((b.text or "").strip())
            if m:
                page = b.page or -1
                captions_by_page.setdefault(page, []).append({
                    "num": int(m.group(1)),
                    "caption": (b.text or "").strip()
                })

    table_inventory: List[Dict[str, Any]] = []
    used: set = set()

    for b in blocks:
        if b.type == "table":
            page = b.page or -1
            candidates = sorted(captions_by_page.get(page, []), key=lambda x: x["num"])
            assigned = None
            for c in candidates:
                key = (page, c["num"])
                if key not in used:
                    used.add(key)
                    assigned = c
                    break
            table_inventory.append({
                "page": page,
                "number": assigned["num"] if assigned else None,
                "caption": assigned["caption"] if assigned else None,
                "rows": len(b.cells) if getattr(b, "cells", None) else None
            })

    # Sort: numbered first, then unnumbered
    table_inventory.sort(key=lambda t: (t["number"] is None, t["number"] or 10**9, t["page"]))
    unique_keys = {(t["page"], t["number"]) for t in table_inventory}
    table_count = len(unique_keys) if unique_keys else (len(table_inventory) or None)
    return table_inventory, table_count


def extract_pdf(path: str, enable_ocr: bool = True, enable_tables: bool = True) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from PDF using multiple methods with robust ordering + metadata inventory."""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}

    if DEBUG_MODE:
        print(f"Extracting PDF: {path}")

    # 1) TEXT: Try PyMuPDF then pdfplumber (keep your existing methods)
    text_methods: List[Tuple[str, Any]] = []
    if FITZ_AVAILABLE:
        text_methods.append(("PyMuPDF", extract_pdf_fitz))
    if PDFPLUMBER_AVAILABLE:
        text_methods.append(("pdfplumber", extract_pdf_plumber))

    for name, fn in text_methods:
        try:
            if DEBUG_MODE:
                print(f"Trying text extraction via {name} ...")
            b, m = fn(path, enable_ocr=enable_ocr)
            if b:
                blocks.extend(b)
            if m:
                meta.update(m)
        except Exception as e:
            if DEBUG_MODE:
                print(f"{name} text extraction failed: {e}")

    # 2) TABLES: Use your existing table extractors when enabled
    if enable_tables:
        try:
            camelot_blocks = extract_pdf_tables_camelot(path)
            blocks.extend(camelot_blocks)
        except Exception as e:
            if DEBUG_MODE:
                print(f"Camelot table extraction failed: {e}")

        try:
            tabula_blocks = extract_pdf_tables_tabula(path)
            blocks.extend(tabula_blocks)
        except Exception as e:
            if DEBUG_MODE:
                print(f"Tabula table extraction failed: {e}")

    # 3) Stable order by page (NO blocks.index(b) which can crash)
    indexed = list(enumerate(blocks))
    indexed.sort(key=lambda t: ((t[1].page or 0), t[0]))
    blocks = [b for _, b in indexed]

    # 4) De-dup + merge + heading enhancement (use your existing helpers)
    blocks = deduplicate_blocks(blocks)
    blocks = merge_consecutive_paragraphs(blocks)
    blocks = enhance_heading_detection(blocks)

    # 5) Build deterministic table inventory for reliable counting/listing
    ti, tcount = build_table_inventory(blocks)
    if tcount is not None:
        meta["table_inventory"] = ti
        meta["table_count"] = tcount
    
    # Build deterministic table inventory for reliable counting/listing
    ti, tcount = build_table_inventory(blocks)
    if tcount is not None:
        meta["table_inventory"] = ti
        meta["table_count"] = tcount


    return blocks, meta

def deduplicate_blocks(blocks: List[Block]) -> List[Block]:
    """Remove duplicate or very similar blocks"""
    unique_blocks = []
    seen_texts = set()
    
    for block in blocks:
        if block.text:
            # Create a normalized version for comparison
            normalized = re.sub(r'\s+', ' ', block.text.strip().lower())
            if len(normalized) > 10:  # Only check substantial content
                # Check for exact duplicates
                if normalized not in seen_texts:
                    seen_texts.add(normalized)
                    unique_blocks.append(block)
            else:
                unique_blocks.append(block)
        else:
            unique_blocks.append(block)
    
    return unique_blocks

# Add these functions after your existing deduplicate_blocks function in main.py

def merge_consecutive_paragraphs(blocks: List[Block]) -> List[Block]:
    """Merge consecutive paragraph blocks from the same page to preserve context (less aggressive dropping)."""
    if not blocks:
        return blocks

    merged_blocks: List[Block] = []
    current_para: Optional[Block] = None

    for block in blocks:
        if block.type == "paragraph" and current_para and current_para.type == "paragraph":
            if current_para.page == block.page:
                combined_length = len(current_para.text or "") + len(block.text or "")
                # Try to keep reasonable paragraph sizes; your later chunker will handle big paragraphs anyway
                if combined_length <= 8000:
                    current_para = Block(
                        type="paragraph",
                        text=((current_para.text or "").rstrip() + "\n" + (block.text or "").lstrip()),
                        page=current_para.page,
                        bbox=current_para.bbox,
                        headingPath=current_para.headingPath
                    )
                else:
                    if len(current_para.text or "") > 10:
                        merged_blocks.append(current_para)
                    current_para = block
            else:
                if len(current_para.text or "") > 10:
                    merged_blocks.append(current_para)
                current_para = block
        else:
            if current_para and len(current_para.text or "") > 10:
                merged_blocks.append(current_para)
            current_para = block if block.type == "paragraph" else None
            if block.type != "paragraph":
                merged_blocks.append(block)

    if current_para and len(current_para.text or "") > 10:
        merged_blocks.append(current_para)

    return merged_blocks


def enhance_heading_detection(blocks: List[Block]) -> List[Block]:
    """Enhance heading detection by analyzing text patterns"""
    enhanced_blocks = []
    
    for block in blocks:
        if block.type == "paragraph" and block.text:
            text = block.text.strip()
            
            # Check if this paragraph might actually be a heading
            is_likely_heading = False
            
            # Pattern checks for headings
            if len(text) <= 150:  # Headings are usually short
                # Check for numbered sections
                if re.match(r'^\d+\.?\s+[A-Z]', text):
                    is_likely_heading = True
                # Check for subsections
                elif re.match(r'^\d+\.\d+\.?\s+', text):
                    is_likely_heading = True
                # Check for all caps (but not too long)
                elif text.isupper() and len(text.split()) <= 10:
                    is_likely_heading = True
                # Check for common heading keywords
                elif re.match(r'^(Chapter|Section|Part|Article|Appendix)\s+\d+', text, re.IGNORECASE):
                    is_likely_heading = True
                # Check for Roman numerals
                elif re.match(r'^[IVXLCDM]+\.?\s+[A-Z]', text):
                    is_likely_heading = True
            
            if is_likely_heading:
                # Convert to heading block
                enhanced_blocks.append(Block(
                    type="heading",
                    text=text,
                    page=block.page,
                    bbox=block.bbox,
                    headingPath=[text]
                ))
            else:
                enhanced_blocks.append(block)
        else:
            enhanced_blocks.append(block)
    
    return enhanced_blocks


# Also update the extract_structured_text function for better heading detection:

def extract_structured_text(text_dict: dict, page_num: int) -> List[Block]:
    """Extract structured text with improved heading detection and formatting"""
    blocks: List[Block] = []
    
    # Analyze font sizes for better heading detection
    font_info = []
    for block in text_dict.get("blocks", []):
        if block.get("type") == 0:  # Text block
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    size = span.get("size", 0)
                    flags = span.get("flags", 0)
                    font = span.get("font", "")
                    text = span.get("text", "").strip()
                    if size > 0 and text:
                        font_info.append({
                            "size": size,
                            "flags": flags,
                            "font": font,
                            "text": text,
                            "is_bold": bool(flags & 2**4),  # Bold flag
                            "is_italic": bool(flags & 2**1)  # Italic flag
                        })
    
    if font_info:
        # Calculate size thresholds more intelligently
        sizes = sorted([f["size"] for f in font_info])
        if len(sizes) > 10:
            # Use percentile for more robust detection
            body_size = sizes[len(sizes) * 7 // 10]  # 70th percentile
            heading_threshold = body_size * 1.2  # 20% larger than body
        else:
            body_size = sizes[len(sizes) // 2] if sizes else 12
            heading_threshold = body_size + 2
    else:
        body_size = 12
        heading_threshold = 14
    
    # Process text blocks with enhanced formatting
    for block in text_dict.get("blocks", []):
        if block.get("type") == 0:  # Text block
            processed_blocks = process_text_block_enhanced(block, page_num, heading_threshold, body_size)
            if processed_blocks:
                blocks.extend(processed_blocks)
    
    return blocks

def process_text_block_enhanced(block: dict, page_num: int, heading_threshold: float, body_size: float) -> List[Block]:
    """Process individual text block with better structure detection"""
    blocks = []
    current_paragraph = []
    current_paragraph_size = 0
    
    bbox = block.get("bbox")
    bbox_list = [float(x) for x in bbox] if bbox else None
    
    for line in block.get("lines", []):
        line_text = ""
        line_sizes = []
        line_flags = []
        
        for span in line.get("spans", []):
            span_text = span.get("text", "")
            if span_text:
                line_text += span_text
                line_sizes.append(span.get("size", body_size))
                line_flags.append(span.get("flags", 0))
        
        line_text = line_text.strip()
        if not line_text:
            continue
            
        # Analyze line characteristics
        avg_size = sum(line_sizes) / len(line_sizes) if line_sizes else body_size
        is_bold = any(flag & 2**4 for flag in line_flags)
        
        # Enhanced heading detection
        is_heading = False
        
        # Size and formatting based detection
        if avg_size >= heading_threshold or is_bold:
            if len(line_text) <= 200:  # Reasonable heading length
                # Check various heading patterns
                heading_patterns = [
                    r'^\d+\.?\s+[A-Z]',  # "1. Introduction"
                    r'^\d+\.\d+\.?\s+',  # "1.1. Background"
                    r'^[A-Z][A-Z\s,\-()]{2,}$',  # All caps
                    r'^(Chapter|Section|Part)\s+\d+',  # Explicit sections
                    r'^[IVXLCDM]+\.?\s+',  # Roman numerals
                    r'^[A-Z][a-z]+:$',  # "Introduction:"
                ]
                
                for pattern in heading_patterns:
                    if re.match(pattern, line_text):
                        is_heading = True
                        break
                
                # Check for common heading words
                heading_keywords = [
                    'abstract', 'introduction', 'conclusion', 'references',
                    'methodology', 'results', 'discussion', 'summary',
                    'background', 'related work', 'future work', 'acknowledgments'
                ]
                
                if not is_heading and any(line_text.lower().startswith(kw) for kw in heading_keywords):
                    is_heading = True
        
        if is_heading:
            # Save any accumulated paragraph text
            if current_paragraph:
                para_text = ' '.join(current_paragraph).strip()
                if len(para_text) > 10:  # Meaningful content
                    blocks.append(Block(
                        type="paragraph",
                        text=para_text,
                        page=page_num,
                        bbox=bbox_list
                    ))
                current_paragraph = []
                current_paragraph_size = 0
            
            # Add heading
            blocks.append(Block(
                type="heading",
                text=line_text,
                page=page_num,
                bbox=bbox_list,
                headingPath=[line_text]
            ))
        else:
            # Add to current paragraph
            current_paragraph.append(line_text)
            current_paragraph_size += len(line_text)
            
            # Split very large paragraphs
            if current_paragraph_size > 2000:
                para_text = ' '.join(current_paragraph).strip()
                if para_text:
                    blocks.append(Block(
                        type="paragraph",
                        text=para_text,
                        page=page_num,
                        bbox=bbox_list
                    ))
                current_paragraph = []
                current_paragraph_size = 0
    
    # Don't forget the last paragraph
    if current_paragraph:
        para_text = ' '.join(current_paragraph).strip()
        if len(para_text) > 10:
            blocks.append(Block(
                type="paragraph",
                text=para_text,
                page=page_num,
                bbox=bbox_list
            ))
    
    return blocks

def extract_pdf_plumber(path: str, enable_ocr: bool = True) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content using pdfplumber"""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}
    
    try:
        with pdfplumber.open(path) as pdf:
            meta["pages"] = len(pdf.pages)
            
            for page_num, page in enumerate(pdf.pages):
                # Extract text
                text = page.extract_text()
        if text and text.strip():
            paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]
            for para in paragraphs:
                # First, detect clear headings (short/all-caps/numbered)
                if (len(para) <= 120 and (para.isupper() or re.match(r'^\d+\.?\s+[A-Z]', para))):
                    blocks.append(Block(type="heading", text=para, page=page_num + 1, headingPath=[para]))
                else:
                    if len(para) > 10:
                        blocks.append(Block(type="paragraph", text=para, page=page_num + 1))

                
                # Extract tables
                tables = page.extract_tables()
                for table in tables or []:
                    if table and len(table) > 0:
                        # Clean table data
                        clean_table = []
                        for row in table:
                            clean_row = [str(cell).strip() if cell is not None else "" for cell in row]
                            if any(clean_row):  # Only add non-empty rows
                                clean_table.append(clean_row)
                        
                        if clean_table:
                            blocks.append(Block(
                                type="table",
                                cells=clean_table,
                                page=page_num + 1
                            ))
    
    except Exception as e:
        if DEBUG_MODE:
            print(f"pdfplumber extraction failed: {e}")
    
    return blocks, meta

def extract_pdf_tables_camelot(path: str) -> List[Block]:
    """Extract tables using Camelot"""
    blocks: List[Block] = []
    
    if not CAMELOT_AVAILABLE:
        return blocks
    
    try:
        # Suppress Camelot warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            
            try:
                tables = camelot.read_pdf(path, pages='all', flavor='lattice')
                for table in tables:
                    if table.df is not None and not table.df.empty:
                        cells = table.df.values.tolist()
                        # Add header row
                        header = table.df.columns.tolist()
                        all_cells = [header] + cells
                        
                        # Clean cells
                        clean_cells = []
                        for row in all_cells:
                            clean_row = [str(cell).strip() if pd.notna(cell) else "" for cell in row]
                            clean_cells.append(clean_row)
                        
                blocks.append(Block(
                    type="table",
                    cells=clean_cells,
                    page=getattr(table, "page", None)  # preserve page if available
                ))
            except Exception as e:
                if DEBUG_MODE:
                    print(f"Camelot lattice method failed: {e}")
            
            # Try stream method (for tables without borders)
            try:
                tables = camelot.read_pdf(path, pages='all', flavor='stream')
                for table in tables:
                    if table.df is not None and not table.df.empty:
                        cells = table.df.values.tolist()
                        header = table.df.columns.tolist()
                        all_cells = [header] + cells
                        
                        # Clean cells
                        clean_cells = []
                        for row in all_cells:
                            clean_row = [str(cell).strip() if pd.notna(cell) else "" for cell in row]
                            clean_cells.append(clean_row)
                        
                blocks.append(Block(
                    type="table",
                    cells=clean_cells,
                    page=getattr(table, "page", None)  # preserve page if available
                ))
            except Exception as e:
                if DEBUG_MODE:
                    print(f"Camelot stream method failed: {e}")
                
    except Exception as e:
        if DEBUG_MODE:
            print(f"Camelot table extraction failed: {e}")
    
    return blocks

def extract_pdf_tables_tabula(path: str) -> List[Block]:
    """Extract tables using Tabula with comprehensive warning suppression"""
    blocks: List[Block] = []
    
    if not TABULA_AVAILABLE:
        return blocks
    
    try:
        # Comprehensive Java warning suppression
        os.environ.update({
            'JAVA_TOOL_OPTIONS': '-Djava.awt.headless=true -Dfile.encoding=UTF-8 -Xmx2g -XX:+UseG1GC',
            'JPYPE_JVM_OPTIONS': '-Djava.awt.headless=true -Xmx2g',
            '_JAVA_OPTIONS': '-Djava.awt.headless=true'
        })
        
        if DEBUG_MODE:
            print("Attempting Tabula table extraction...")
        
        # Try multiple encoding strategies with warning suppression
        for encoding in ['utf-8', 'latin1', 'cp1252']:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    
                    # Redirect Java output
                    with SuppressOutput():
                        dfs = tabula.read_pdf(
                            path, 
                            pages='all', 
                            multiple_tables=True, 
                            lattice=True,
                            encoding=encoding,
                            pandas_options={'dtype': str},
                            silent=True,
                            java_options='-Djava.awt.headless=true -Xmx1g'
                        )
                    
                    for df in dfs:
                        if df is not None and not df.empty:
                            # Clean the data more thoroughly
                            cells = []
                            for _, row in df.iterrows():
                                clean_row = []
                                for cell in row:
                                    try:
                                        if pd.isna(cell) or cell is None:
                                            clean_row.append("")
                                        else:
                                            # Better text cleaning
                                            clean_cell = str(cell).strip()
                                            clean_cell = re.sub(r'\s+', ' ', clean_cell)  # Normalize whitespace
                                            clean_cell = clean_cell.encode('utf-8', errors='ignore').decode('utf-8')
                                            clean_row.append(clean_cell)
                                    except Exception:
                                        clean_row.append("")
                                
                                # Only add rows with actual content
                                if any(cell.strip() for cell in clean_row):
                                    cells.append(clean_row)
                            
                            if cells and len(cells) > 1:  # Ensure we have header + data
                                blocks.append(Block(
                                    type="table",
                                    cells=cells
                                ))
                
                if DEBUG_MODE:
                    print(f"Tabula extracted {len(blocks)} table blocks (encoding: {encoding})")
                break  # Success, exit encoding loop
                
            except Exception as e:
                if DEBUG_MODE:
                    print(f"Tabula encoding {encoding} failed: {e}")
                continue
        
        # Also try stream method as fallback
        if len(blocks) < 5:  # Only if we didn't get many tables
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    
                    with SuppressOutput():
                        dfs_stream = tabula.read_pdf(
                            path, 
                            pages='all', 
                            multiple_tables=True, 
                            stream=True,
                            pandas_options={'dtype': str},
                            silent=True,
                            java_options='-Djava.awt.headless=true -Xmx1g'
                        )
                    
                    stream_blocks = len(blocks)
                    
                    for df in dfs_stream:
                        if df is not None and not df.empty:
                            cells = []
                            for _, row in df.iterrows():
                                clean_row = []
                                for cell in row:
                                    try:
                                        if pd.isna(cell) or cell is None:
                                            clean_row.append("")
                                        else:
                                            clean_cell = str(cell).strip()
                                            clean_cell = re.sub(r'\s+', ' ', clean_cell)
                                            clean_cell = clean_cell.encode('utf-8', errors='ignore').decode('utf-8')
                                            clean_row.append(clean_cell)
                                    except Exception:
                                        clean_row.append("")
                                
                                if any(cell.strip() for cell in clean_row):
                                    cells.append(clean_row)
                            
                            if cells and len(cells) > 1:
                                blocks.append(Block(type="table", cells=cells))
                    
                    if DEBUG_MODE:
                        print(f"Tabula stream method added {len(blocks) - stream_blocks} more blocks")
                                
            except Exception as e:
                if DEBUG_MODE:
                    print(f"Tabula stream method also failed: {e}")
            
    except Exception as e:
        if DEBUG_MODE:
            print(f"Tabula table extraction failed completely: {e}")
    
    return blocks

# ----------------------------
# Other Document Format Extractors
# ----------------------------

def extract_pptx(buf: bytes) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from PPTX files"""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}
    
    if not PPTX_AVAILABLE:
        return blocks, meta
    
    try:
        prs = Presentation(io.BytesIO(buf))
        meta["slides"] = len(prs.slides)
        
        if DEBUG_MODE:
            print(f"Processing PPTX with {len(prs.slides)} slides")
        
        for slide_num, slide in enumerate(prs.slides, start=1):
            # Add slide header
            blocks.append(Block(
                type="heading",
                text=f"Slide {slide_num}",
                page=slide_num,
                headingPath=[f"Slide {slide_num}"]
            ))
            
            slide_content = []
            
            # Extract text from all shapes
            for shape in slide.shapes:
                shape_text = ""
                
                # Handle different shape types
                if hasattr(shape, "text") and shape.text:
                    shape_text = shape.text.strip()
                
                elif hasattr(shape, "text_frame") and shape.text_frame:
                    # Extract paragraphs with formatting
                    for paragraph in shape.text_frame.paragraphs:
                        para_text = ""
                        for run in paragraph.runs:
                            if run.text:
                                para_text += run.text
                        if para_text.strip():
                            shape_text += para_text.strip() + "\n"
                
                elif hasattr(shape, "has_table") and shape.has_table:
                    try:
                        table = shape.table
                        table_data = []
                        for row in table.rows:
                            row_data = []
                            for cell in row.cells:
                                cell_text = cell.text.strip() if cell.text else ""
                                row_data.append(cell_text)
                            table_data.append(row_data)
                        
                        if table_data:
                            blocks.append(Block(
                                type="table",
                                cells=table_data,
                                page=slide_num
                            ))
                    except Exception as e:
                        if DEBUG_MODE:
                            print(f"Failed to extract table from slide {slide_num}: {e}")
                
                if shape_text:
                    # Determine if it's a title/heading
                    if len(shape_text) <= 100 and (shape_text.isupper() or slide_num == 1):
                        blocks.append(Block(
                            type="heading",
                            text=shape_text,
                            page=slide_num,
                            headingPath=[f"Slide {slide_num}", shape_text]
                        ))
                    else:
                        slide_content.append(shape_text)
            
            # Combine slide content
            if slide_content:
                combined_content = "\n\n".join(slide_content)
                blocks.append(Block(
                    type="paragraph",
                    text=combined_content,
                    page=slide_num
                ))
            
            # Extract slide notes
            try:
                if hasattr(slide, "notes_slide") and slide.notes_slide:
                    notes_slide = slide.notes_slide
                    if hasattr(notes_slide, "notes_text_frame") and notes_slide.notes_text_frame:
                        notes_text = notes_slide.notes_text_frame.text
                        if notes_text and notes_text.strip():
                            blocks.append(Block(
                                type="paragraph",
                                text=f"[Speaker Notes]: {notes_text.strip()}",
                                page=slide_num
                            ))
            except Exception as e:
                if DEBUG_MODE:
                    print(f"Failed to extract notes from slide {slide_num}: {e}")
        
        if DEBUG_MODE:
            print(f"PPTX extraction complete: {len(blocks)} blocks extracted")
        
    except Exception as e:
        print(f"PPTX extraction failed: {e}")
        if DEBUG_MODE:
            traceback.print_exc()
    
    return blocks, meta

def extract_docx(buf: bytes) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from DOCX files"""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}
    
    if not DOCX_AVAILABLE:
        return blocks, meta
    
    try:
        doc = docxlib.Document(io.BytesIO(buf))
        
        # Extract paragraphs with style information
        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            
            # Check paragraph style for headings
            style_name = para.style.name.lower() if para.style and para.style.name else ""
            
            if "heading" in style_name or (text.isupper() and len(text) <= 100):
                blocks.append(Block(
                    type="heading",
                    text=text,
                    headingPath=[text]
                ))
            else:
                blocks.append(Block(
                    type="paragraph",
                    text=text
                ))
        
        # Extract tables
        for table in doc.tables:
            table_data = []
            for row in table.rows:
                row_data = []
                for cell in row.cells:
                    cell_text = cell.text.strip()
                    row_data.append(cell_text)
                table_data.append(row_data)
            
            if table_data:
                blocks.append(Block(
                    type="table",
                    cells=table_data
                ))
        
        if DEBUG_MODE:
            print(f"DOCX extraction complete: {len(blocks)} blocks extracted")
        
    except Exception as e:
        print(f"DOCX extraction failed: {e}")
    
    return blocks, meta

def extract_xlsx(buf: bytes) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from XLSX files"""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}
    
    if not XLSX_AVAILABLE:
        return blocks, meta
    
    try:
        wb = openpyxl.load_workbook(io.BytesIO(buf), data_only=True, read_only=True)
        meta["sheets"] = len(wb.worksheets)
        
        for sheet in wb.worksheets:
            # Add sheet heading
            blocks.append(Block(
                type="heading",
                text=f"Sheet: {sheet.title}",
                headingPath=[f"Sheet: {sheet.title}"]
            ))
            
            # Extract sheet data
            rows = []
            max_rows = min(sheet.max_row or 0, 10000)  # Limit for very large sheets
            max_cols = min(sheet.max_column or 0, 100)
            
            for row in sheet.iter_rows(min_row=1, max_row=max_rows, min_col=1, max_col=max_cols):
                row_data = []
                for cell in row:
                    value = cell.value
                    if value is not None:
                        row_data.append(str(value))
                    else:
                        row_data.append("")
                
                # Only add non-empty rows
                if any(cell.strip() for cell in row_data):
                    rows.append(row_data)
            
            if rows:
                blocks.append(Block(
                    type="table",
                    cells=rows
                ))
        
        if DEBUG_MODE:
            print(f"XLSX extraction complete: {len(blocks)} blocks extracted")
        
    except Exception as e:
        print(f"XLSX extraction failed: {e}")
    
    return blocks, meta

def extract_odf(buf: bytes) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from ODF files"""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}
    
    if not ODF_AVAILABLE:
        return blocks, meta
    
    try:
        with tempfile.NamedTemporaryFile(suffix=".odf", delete=False) as tf:
            tf.write(buf)
            tf.flush()
            temp_path = tf.name
        
        try:
            odoc = odf_load(temp_path)
            
            # Extract headings
            for el in odoc.getElementsByType(H):
                text_content = ""
                for child in el.childNodes:
                    if hasattr(child, "data"):
                        text_content += child.data
                
                if text_content.strip():
                    blocks.append(Block(
                        type="heading",
                        text=text_content.strip(),
                        headingPath=[text_content.strip()]
                    ))
            
            # Extract paragraphs
            for el in odoc.getElementsByType(P):
                text_content = ""
                for child in el.childNodes:
                    if hasattr(child, "data"):
                        text_content += child.data
                
                if text_content.strip():
                    blocks.append(Block(
                        type="paragraph",
                        text=text_content.strip()
                    ))
            
            # Extract tables
            for table in odoc.getElementsByType(Table):
                table_data = []
                for row in table.getElementsByType(TableRow):
                    row_data = []
                    for cell in row.getElementsByType(TableCell):
                        cell_text = ""
                        for child in cell.childNodes:
                            if hasattr(child, "data"):
                                cell_text += child.data
                        row_data.append(cell_text.strip())
                    table_data.append(row_data)
                
                if table_data:
                    blocks.append(Block(
                        type="table",
                        cells=table_data
                    ))
        
        finally:
            try:
                os.remove(temp_path)
            except Exception:
                pass
        
        if DEBUG_MODE:
            print(f"ODF extraction complete: {len(blocks)} blocks extracted")
        
    except Exception as e:
        print(f"ODF extraction failed: {e}")
    
    return blocks, meta

def extract_html(buf: bytes) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from HTML files"""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}
    
    if not TRAFILATURA_AVAILABLE:
        return blocks, meta
    
    try:
        html_content = buf.decode("utf-8", errors="ignore")
        extracted_text = trafilatura.extract(
            html_content,
            include_links=False,
            include_images=False,
            include_tables=True,
            favor_recall=True
        )
        
        if extracted_text:
            # Split into paragraphs and detect headings
            lines = extracted_text.split('\n')
            current_paragraph = []
            
            for line in lines:
                line = line.strip()
                if not line:
                    if current_paragraph:
                        para_text = ' '.join(current_paragraph)
                        blocks.append(Block(type="paragraph", text=para_text))
                        current_paragraph = []
                    continue
                
                # Simple heading detection
                if (line.isupper() and len(line) <= 100) or \
                   re.match(r'^[#]{1,6}\s+', line) or \
                   re.match(r'^\d+\.?\s+[A-Z]', line):
                    if current_paragraph:
                        para_text = ' '.join(current_paragraph)
                        blocks.append(Block(type="paragraph", text=para_text))
                        current_paragraph = []
                    
                    clean_heading = re.sub(r'^[#]+\s*', '', line)
                    blocks.append(Block(
                        type="heading",
                        text=clean_heading,
                        headingPath=[clean_heading]
                    ))
                else:
                    current_paragraph.append(line)
            
            # Don't forget the last paragraph
            if current_paragraph:
                para_text = ' '.join(current_paragraph)
                blocks.append(Block(type="paragraph", text=para_text))
        
        if DEBUG_MODE:
            print(f"HTML extraction complete: {len(blocks)} blocks extracted")
        
    except Exception as e:
        print(f"HTML extraction failed: {e}")
    
    return blocks, meta

def extract_image(buf: bytes) -> Tuple[List[Block], Dict[str, Any]]:
    """Extract content from image files using OCR"""
    blocks: List[Block] = []
    meta: Dict[str, Any] = {}
    
    if not CV2_AVAILABLE:
        return blocks, meta
    
    try:
        import numpy as np
        nparr = np.frombuffer(buf, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        
        if img is not None:
            # Try aggressive OCR on images
            ocr_text = ocr_engine.ocr_image(img, aggressive=True)
            if ocr_text and len(ocr_text.strip()) > 10:
                blocks.append(Block(
                    type="paragraph",
                    text=f"[Image OCR]: {ocr_text}"
                ))
                meta["ocr_confidence"] = "high" if len(ocr_text) > 100 else "medium"
            else:
                blocks.append(Block(
                    type="figure",
                    text="[Image detected but no readable text found]"
                ))
                meta["ocr_confidence"] = "low"
        
        if DEBUG_MODE:
            print(f"Image extraction complete: {len(blocks)} blocks extracted")
        
    except Exception as e:
        print(f"Image extraction failed: {e}")
    
    return blocks, meta

# ----------------------------
# FastAPI Application
# ----------------------------
app = FastAPI(title="Enhanced Document Extractor", version="2.0.0")

@app.get("/health")
def health():
    """Health check endpoint"""
    return {
        "ok": True,
        "status": "running",
        "libraries": {
            "fitz": FITZ_AVAILABLE,
            "pdfplumber": PDFPLUMBER_AVAILABLE,
            "pypdfium2": PYPDFIUM_AVAILABLE,
            "camelot": CAMELOT_AVAILABLE,
            "tabula": TABULA_AVAILABLE,
            "opencv": CV2_AVAILABLE,
            "paddle": PADDLE_AVAILABLE,
            "tesseract": TESSERACT_AVAILABLE,
            "docx": DOCX_AVAILABLE,
            "pptx": PPTX_AVAILABLE,
            "xlsx": XLSX_AVAILABLE,
            "odf": ODF_AVAILABLE,
            "trafilatura": TRAFILATURA_AVAILABLE
        },
        "config": {
            "use_paddle": USE_PADDLE,
            "ocr_lang": DEFAULT_OCR_LANG,
            "aggressive_ocr": AGGRESSIVE_OCR,
            "extract_images": EXTRACT_IMAGES,
            "max_image_ocr_pages": MAX_IMAGE_OCR_PAGES,
            "debug_mode": DEBUG_MODE
        }
    }

@app.post("/extract")
async def extract_endpoint(
    file: UploadFile = File(...),
    enable_ocr: int = Form(1),
    enable_tables: int = Form(1),
):
    """
    Enhanced extraction endpoint with comprehensive error handling and logging.
    """
    filename = file.filename or "unknown_file"
    ext = filename.lower().split(".")[-1] if "." in filename else ""
    
    print(f"\n{'='*60}")
    print(f"EXTRACTION REQUEST: {filename} ({ext})")
    print(f"OCR Enabled: {bool(enable_ocr)}, Tables Enabled: {bool(enable_tables)}")
    print(f"{'='*60}")
    
    try:
        buf = await file.read()
        file_size_mb = len(buf) / (1024 * 1024)
        print(f"File size: {file_size_mb:.2f} MB")
        
        blocks: List[Block] = []
        meta: Dict[str, Any] = {
            "filename": filename, 
            "size_mb": file_size_mb,
            "file_type": ext
        }
        
        # Route to appropriate extractor
        if ext == "pdf":
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                tf.write(buf)
                tf.flush()
                temp_path = tf.name
            
            try:
                b, m = extract_pdf(temp_path, enable_ocr=bool(enable_ocr), enable_tables=bool(enable_tables))
                blocks.extend(b)
                meta.update(m)
            finally:
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
        
        elif ext == "docx":
            b, m = extract_docx(buf)
            blocks.extend(b)
            meta.update(m)
        
        elif ext == "pptx":
            b, m = extract_pptx(buf)
            blocks.extend(b)
            meta.update(m)
        
        elif ext == "xlsx":
            b, m = extract_xlsx(buf)
            blocks.extend(b)
            meta.update(m)
        
        elif ext in ("odt", "ods", "odp"):
            b, m = extract_odf(buf)
            blocks.extend(b)
            meta.update(m)
        
        elif ext in ("html", "htm"):
            b, m = extract_html(buf)
            blocks.extend(b)
            meta.update(m)
        
        elif ext in ("png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp"):
            if enable_ocr:
                b, m = extract_image(buf)
                blocks.extend(b)
                meta.update(m)
            else:
                blocks.append(Block(
                    type="figure",
                    text=f"[Image file: {filename} - OCR disabled]"
                ))
        
        elif ext in ("txt", "md", "csv", "json", "xml"):
            # Try as text file
            try:
                text = buf.decode("utf-8", errors="ignore")
                if text.strip():
                    # For CSV, try to detect structure
                    if ext == "csv":
                        lines = text.strip().split('\n')
                        if len(lines) > 1:
                            # Simple CSV parsing
                            rows = []
                            for line in lines:
                                # Simple split by comma (not perfect but works for basic CSV)
                                row = [cell.strip().strip('"') for cell in line.split(',')]
                                rows.append(row)
                            
                            if rows:
                                blocks.append(Block(type="table", cells=rows))
                                meta["extracted_as"] = "csv_table"
                    else:
                        # Split into paragraphs for better readability
                        paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]
                        for para in paragraphs:
                            if para:
                                blocks.append(Block(type="paragraph", text=para))
                        meta["extracted_as"] = "text"
                else:
                    blocks.append(Block(
                        type="paragraph",
                        text=f"[Empty text file: {filename}]"
                    ))
            except Exception as e:
                print(f"Failed to decode as text: {e}")
                blocks.append(Block(
                    type="paragraph", 
                    text=f"[Text file: {filename} - could not decode content]"
                ))
                meta["extracted_as"] = "text_decode_error"
        
        else:
            # Unknown file type
            try:
                text = buf.decode("utf-8", errors="ignore")
                if text.strip() and len(text.strip()) > 10:
                    blocks.append(Block(type="paragraph", text=text[:1000] + "..." if len(text) > 1000 else text))
                    meta["extracted_as"] = "unknown_as_text"
                else:
                    blocks.append(Block(
                        type="paragraph", 
                        text=f"[Binary file: {filename} - unsupported format]"
                    ))
                    meta["extracted_as"] = "binary_placeholder"
            except Exception:
                blocks.append(Block(
                    type="paragraph", 
                    text=f"[Binary file: {filename} - could not extract content]"
                ))
                meta["extracted_as"] = "binary_placeholder"
        
        # Filter blocks based on settings
        if not enable_tables:
            original_count = len(blocks)
            blocks = [b for b in blocks if b.type != "table"]
            if len(blocks) < original_count:
                print(f"Filtered out {original_count - len(blocks)} table blocks")
        
        print(f"\nEXTRACTION SUMMARY:")
        print(f"Total blocks extracted: {len(blocks)}")
        block_types = {}
        for block in blocks:
            block_types[block.type] = block_types.get(block.type, 0) + 1
        for block_type, count in block_types.items():
            print(f"  {block_type}: {count}")
        
        if not blocks:
            print("WARNING: No content blocks extracted!")
            blocks.append(Block(
                type="paragraph",
                text=f"[No extractable content found in {filename}. The file may be corrupted, encrypted, or in an unsupported format.]"
            ))
        
        payload = {
            "blocks": [asdict(b) for b in blocks],
            "meta": meta,
        }
        
        print(f"Returning {len(blocks)} blocks to client")
        print(f"{'='*60}\n")
        
        return JSONResponse(payload)
        
    except Exception as e:
        error_msg = str(e)
        trace = traceback.format_exc()
        
        print(f"\nEXTRACTION ERROR for {filename}:")
        print(f"Error: {error_msg}")
        if DEBUG_MODE:
            print(f"Trace: {trace}")
        print(f"{'='*60}\n")
        
        return JSONResponse(
            {
                "error": f"Failed to extract content from {filename}: {error_msg}",
                "trace": trace if DEBUG_MODE else "",
                "blocks": [asdict(Block(
                    type="paragraph", 
                    text=f"[Extraction failed for {filename}: {error_msg}]"
                ))],
                "meta": {"filename": filename, "extraction_failed": True}
            },
            status_code=200  # Return 200 so client can still use the error message
        )

if __name__ == "__main__":
    # Print library status only once at startup
    print_library_status()
    
    print("\n" + "="*60)
    print("STARTING ENHANCED DOCUMENT EXTRACTOR")
    print("="*60)
    print("Server will start on http://127.0.0.1:8001")
    print("Health check: http://127.0.0.1:8001/health")
    print(f"Debug mode: {'ON' if DEBUG_MODE else 'OFF'}")
    print("="*60)
    
    try:
        import uvicorn
        uvicorn.run(
            "main:app", 
            host="127.0.0.1", 
            port=8001, 
            reload=False,
            log_level="warning" if not DEBUG_MODE else "info",
            access_log=DEBUG_MODE
        )
    except Exception as e:
        print(f"Startup error: {str(e)}")
        traceback.print_exc()

# Also initialize on import but only print once
print_library_status()