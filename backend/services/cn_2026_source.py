"""Narrow, page-cited extraction for the fixed 2026 EU CN publication."""

import re
from decimal import Decimal
from io import BytesIO


def extract_cn_rows(text, page_number):
    if not all(term in text for term in ('CN code', 'Conventional rate', 'of duty (%)')):
        raise ValueError('The expected CN rate table header is missing.')
    found = []
    for line in text.splitlines():
        match = re.fullmatch(r'\s*(8544\s+42\s+(?:10|90))\s+(.+?)\s*(Free|\d+(?:,\d+)?)\s+[—–-]\s*', line)
        if not match:
            continue
        code, description, raw_rate = match.groups()
        description = re.sub(r'(?:\.\s*){2,}', '', description).strip(' –-')
        fraction = '0' if raw_rate == 'Free' else format(Decimal(raw_rate.replace(',', '.')) / 100, 'f')
        found.append({'candidate_key': 'cn-2026-' + code.replace(' ', ''), 'kind': 'cn_duty_candidate',
            'hs_code': code.replace(' ', ''), 'display_code': code, 'description': description,
            'rate_fraction': fraction, 'raw_rate': raw_rate if raw_rate == 'Free' else raw_rate + '%',
            'page_number': page_number, 'regulation': 'EU 2025/1926',
            'reported_effective_from': '2026-01-01', 'additional_duties_resolved': False,
            'limitations': ['年度 CN 普通税率候选，未确认具体商品归类。',
                            '不能代替 TARIC 附加措施、例外、后续修订、包裹费用或国家 VAT 核查。']})
    if {row['hs_code'] for row in found} != {'85444210', '85444290'} or len(found) != 2:
        raise ValueError('Expected both 8544.42 CN rows exactly once.')
    return found


def extract_cn_pdf(raw):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    if not raw.startswith(b'%PDF-'):
        raise ValueError('Official CN source is not a PDF.')
    try:
        reader = PdfReader(BytesIO(raw), strict=True)
        if reader.is_encrypted or len(reader.pages) != 1105:
            raise ValueError('Unexpected CN 2026 publication structure.')
        text = reader.pages[644].extract_text(extraction_mode='layout')
    except PyPdfError as error:
        raise ValueError('CN source PDF is unreadable.') from error
    if '2025/1926' not in text:
        raise ValueError('CN publication identity is missing.')
    return extract_cn_rows(text, 645)
