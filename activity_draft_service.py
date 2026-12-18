"""Local, review-only assessment scanning; student work stays on this server."""

import io
import logging

from PIL import Image, UnidentifiedImageError

from ocr_scanner import build_scan_result, extract_text_from_stream, ocr_engine_ready

logger = logging.getLogger(__name__)

MAX_PAPER_BYTES = 10 * 1024 * 1024
IMAGE_FORMATS = {'JPEG': 'jpg', 'PNG': 'png'}


def validate_paper(data):
    """Return a safe extension for a PDF or a verified JPEG/PNG image."""
    if not data or len(data) > MAX_PAPER_BYTES:
        raise ValueError('Choose a non-empty paper smaller than 10 MB.')
    if data.startswith(b'%PDF-'):
        return 'pdf'
    try:
        with Image.open(io.BytesIO(data)) as image:
            extension = IMAGE_FORMATS.get(image.format)
            if not extension:
                raise ValueError('Choose a PDF, JPEG, or PNG paper.')
            image.verify()
            return extension
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
    ) as exc:
        raise ValueError('The selected paper is not a valid JPEG or PNG image.') from exc


def suggest_draft(*, text_response=None, paper_data=None, paper_type=None,
                  answer_key=None, max_score=100):
    """Return a draft suggestion and review flags, without publishing any grade."""
    flags = [
        'Teacher review is required; this check cannot establish academic misconduct.'
    ]
    text = (text_response or '').strip()
    if not text and paper_data:
        if paper_type == 'pdf':
            flags.append('PDF text extraction is unavailable; review the saved paper manually.')
        elif not ocr_engine_ready():
            flags.append('Local OCR is unavailable; review the saved paper manually.')
        else:
            try:
                text = extract_text_from_stream(io.BytesIO(paper_data)).strip()
            except (OSError, ValueError, RuntimeError) as exc:
                logger.warning('Local activity OCR failed: %s', type(exc).__name__)
                flags.append('The paper could not be read; review it manually.')
    if not text:
        flags.append('No readable response was extracted.')
    if not answer_key:
        flags.append('No answer key is configured; enter the score manually.')
    score = None
    if text and answer_key:
        result = build_scan_result(text, answer_key, max_score)
        if result['keyword_count']:
            score = round(float(max_score) * result['match_count'] / result['keyword_count'], 1)
            flags.append('Keyword matching can miss correct answers or match unrelated text.')
    return {
        'suggested_score': score,
        'ai_confidence': None,
        'detected_text': text,
        'integrity_flags': flags,
        'max_score': float(max_score),
    }
