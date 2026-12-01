"""Deterministic extraction of official source candidates, never rule publication."""

import json
import re
from decimal import Decimal
from html.parser import HTMLParser

PARSER_VERSION = 'official-usb-intake.v3'
SOURCES = {
    'us-hts': {'title': 'USITC HTS', 'url': 'https://hts.usitc.gov/', 'market': 'US', 'kind': 'overview'},
    'us-hts-usb': {'title': 'USITC HTS 8544.42', 'url': 'https://hts.usitc.gov/reststop/search?keyword=8544.42', 'market': 'US', 'kind': 'hts'},
    'us-china-remedies': {'title': 'CBP Section 301 China', 'url': 'https://www.cbp.gov/trade/remedies/301-certain-products-china', 'market': 'US', 'kind': 'overview'},
    'us-ustr-301': {'title': 'USTR Section 301 product search guidance', 'url': 'https://www.ustr.gov/issue-areas/enforcement/section-301-investigations/search', 'market': 'US', 'kind': 'overview'},
    'eu-taric': {'title': 'European Commission TARIC', 'url': 'https://taxation-customs.ec.europa.eu/online-services/online-services-and-databases-customs/eu-customs-tariff-taric_en', 'market': 'EU', 'kind': 'overview'},
    'eu-cn-2026': {'title': 'EU 2026 Combined Nomenclature (2025/1926)', 'url': 'https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=OJ:L_202501926', 'market': 'EU', 'kind': 'cn_pdf', 'max_bytes': 32 * 1024 * 1024, 'direct_https': True},
    'eu-access2markets': {'title': 'European Commission Access2Markets', 'url': 'https://trade.ec.europa.eu/access-to-markets/en/home', 'market': 'EU', 'kind': 'overview'},
    'de-vat-rate': {'title': 'Germany UStG § 12', 'url': 'https://www.gesetze-im-internet.de/ustg_1980/__12.html', 'market': 'EU', 'kind': 'vat_rate'},
    'de-vat-base': {'title': 'Germany UStG § 11', 'url': 'https://www.gesetze-im-internet.de/ustg_1980/__11.html', 'market': 'EU', 'kind': 'vat_base'},
}


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {'script', 'style'} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def visible_text(raw):
    parser = VisibleText()
    # Official legal pages can declare an ISO charset in their HTML.
    match = re.search(br'charset=["\s]*([\w-]+)', raw[:2000], re.I)
    encoding = match.group(1).decode('ascii') if match else 'utf-8'
    try:
        parser.feed(raw.decode(encoding))
    except (UnicodeError, LookupError) as error:
        raise ValueError('Source text encoding is unsupported.') from error
    return re.sub(r'\s+', ' ', ' '.join(parser.parts)).strip()


def extract_candidates(source_id, raw, content_type):
    spec = SOURCES[source_id]
    common = {'parser_version': PARSER_VERSION, 'market': spec['market'],
              'usable_for_calculation': False, 'source_id': source_id}
    if spec['kind'] == 'cn_pdf':
        from .cn_2026_source import extract_cn_pdf
        return [{**common, **candidate} for candidate in extract_cn_pdf(raw)]
    if spec['kind'] == 'hts':
        try:
            rows = json.loads(raw)
        except (ValueError, UnicodeError) as error:
            raise ValueError('HTS search did not return JSON.') from error
        if not isinstance(rows, list) or len(rows) > 1000:
            raise ValueError('Unexpected HTS search structure.')
        extracted, context = [], []
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError('Invalid HTS row.')
            code = str(row.get('htsno') or '')
            digits = code.replace('.', '').replace(' ', '')
            description = str(row.get('description') or '')[:4000]
            try:
                indent = int(row.get('indent') or 0)
            except (ValueError, TypeError) as error:
                raise ValueError('Invalid HTS hierarchy.') from error
            # Search responses can omit structural headings, so indentation alone
            # cannot establish ancestry. Only explicit code prefixes qualify.
            while context and (context[-1][0] >= indent or not digits.startswith(context[-1][1])):
                context.pop()
            context.append((indent, digits, description))
            if not digits.startswith('854442') or not digits.isascii() or not digits.isdigit():
                continue
            rate = str(row.get('general') or '').strip()
            fraction = None
            if rate.lower() == 'free':
                fraction = '0'
            elif re.fullmatch(r'\d+(?:\.\d+)?%', rate):
                fraction = format(Decimal(rate[:-1]) / 100, 'f')
            extracted.append({**common, 'candidate_key': f'hts-{index}-{digits}',
                'kind': 'general_duty_candidate', 'hs_code': digits, 'display_code': code,
                'description': description, 'classification_context': [text for _, _, text in context],
                'raw_rate': rate, 'rate_fraction': fraction,
                'special_rate': row.get('special'), 'column2_rate': row.get('other'),
                'footnotes': row.get('footnotes') or [], 'additional_duties': row.get('additionalDuties'),
                'reported_effective_period': row.get('effectivePeriod'),
                'additional_duties_resolved': False,
                'limitations': ['普通税率候选，未确认商品归类。', '未完成 Chapter 99、对华附加税、其他贸易救济与有效期核查。',
                                '空白或复杂税率不自动转为零；子目需连同上级税目和注释核对。']})
        if not extracted:
            raise ValueError('No 8544.42 candidates in the official response.')
        return extracted
    text = visible_text(raw)
    if spec['kind'] == 'vat_rate':
        found = re.search(r'Die Steuer beträgt für jeden steuerpflichtigen Umsatz\s+(\d+(?:,\d+)?)\s+Prozent', text)
        if 'Umsatzsteuergesetz' not in text or not re.search(r'§\s*12\b', text) or not found:
            raise ValueError('Expected UStG section 12 standard rate was not found.')
        return [{**common, 'candidate_key': 'standard-vat', 'kind': 'standard_vat_candidate',
                 'description': '德国标准 VAT 税率原文候选', 'rate_fraction': format(Decimal(found.group(1).replace(',', '.')) / 100, 'f'),
                 'raw_rate': found.group(0), 'requires_product_classification': True,
                 'limitations': ['需核实商品是否适用标准税率、减免及有效期。', '进口计税基础须另核对 UStG § 11，不能直接以售价计税。']}]
    if spec['kind'] == 'vat_base' and ('Umsatzsteuergesetz' not in text or not re.search(r'§\s*11\b', text)):
        raise ValueError('Expected UStG section 11 text was not found.')
    return [{**common, 'candidate_key': 'source-context', 'kind': 'source_context',
             'description': spec['title'], 'rate_fraction': None,
             'limitations': ['说明资料不等于具体税目、税率或适用性确认。']}]


def official_scope_check(inputs, source_rows):
    product = inputs['product']
    market = product['market']
    blockers = []

    def block(code, message):
        blockers.append({'code': code, 'message': message})

    if product.get('origin') != 'CN' or market not in {'US', 'EU'} or (market == 'EU' and product.get('eu_member_state') != 'DE'):
        block('OUTSIDE_PILOT_SCOPE', '首批资料仅围绕中国原产、美国或德国市场的线材样例。')
    code = re.sub(r'[ .-]', '', product.get('hs_code_candidate') or '')
    if not code.startswith('854442'):
        block('OUTSIDE_USB_CLASSIFICATION_CANDIDATE', '当前候选资料限定 8544.42，不能自动用于其他商品。')
    if len(code) != 10 or not code.isascii() or not code.isdigit():
        block('EXACT_CLASSIFICATION_REQUIRED', '需确认目的地完整税号及实际商品用途、连接器、额定电压等归类事实；六位 HS 不足。')
    required = ['us-hts-usb', 'us-china-remedies'] if market == 'US' else ['eu-taric', 'de-vat-rate', 'de-vat-base']
    by_id = {row['source_id']: row for row in source_rows}
    for source_id in required:
        row = by_id.get(source_id)
        if not row or not row.get('document'):
            block('SOURCE_MISSING', f'尚无可读取的冻结官方原文：{SOURCES[source_id]["title"]}。')
        elif not row.get('candidates') or any(c['review_status'] != 'SOURCE_CHECKED' for c in row['candidates']):
            block('SOURCE_REVIEW_REQUIRED', f'来源和解析候选仍待核查：{SOURCES[source_id]["title"]}。')
        if row and row.get('latest_attempt', {}).get('status') in {'UNAVAILABLE', 'PARSE_FAILED'}:
            block('LATEST_SOURCE_ATTEMPT_FAILED', f'最近刷新未成功，旧原文保留但不能视为最新资料：{SOURCES[source_id]["title"]}。')
    block('EFFECTIVE_INTERVAL_UNVERIFIED', f'未形成覆盖政策基准日期 {inputs["as_of"]} 的经核实有效区间。')
    block('ADDITIONAL_MEASURES_UNRESOLVED', '仍需核查附加税、贸易救济及其他适用措施；普通税率不能代替完整进口税费。')
    block('PARCEL_CHARGES_UNRESOLVED', '固定费用及包裹计费条件未完成核查，不能默认为零。')
    if market == 'EU':
        block('MEMBER_STATE_VAT_FACTS_REQUIRED', '德国 VAT 计税基础、减免、费用重复计入与抵扣事实仍需核实。')
    block('RULESET_NOT_PUBLISHED', '资料核查不会自动发布税费规则；当前尚无完整官方规则集供计算。')
    return {'status': 'NOT_COMPUTABLE', 'usable_for_calculation': False,
            'scope': 'CN USB cable → US / DE', 'as_of': inputs['as_of'], 'blockers': blockers,
            'source_documents': [{'source_id': row['source_id'], 'document_id': row['document']['id'],
                                  'sha256': row['document']['sha256']} for row in source_rows
                                 if row['source_id'] in required and row.get('document')],
            'calculation_dataset': 'unchanged'}
