import pytest
from backend.services.cn_2026_source import extract_cn_rows, extract_cn_pdf


def test_cn_table_keeps_telecom_and_other_rates_separate_with_page_citation():
    text = 'CN code Description Conventional rate of duty (%)\n8544 42 10 – – – Of a kind used for telecommunications . . . Free —\n8544 42 90 – – – Other . . .3,3 —\n'
    rows = extract_cn_rows(text, 645)
    assert [(row['hs_code'], row['rate_fraction']) for row in rows] == [('85444210', '0'), ('85444290', '0.033')]
    assert all(row['page_number'] == 645 for row in rows)
    assert rows[1]['description'] == 'Other'


@pytest.mark.parametrize('text', ['Access denied 8544 42 90 3,3', 'CN code Conventional rate of duty (%)\n8544 42 90 Other 3,3 —'])
def test_partial_or_error_tables_are_rejected(text):
    with pytest.raises(ValueError): extract_cn_rows(text, 645)


def test_truncated_pdf_is_a_parse_failure():
    with pytest.raises(ValueError): extract_cn_pdf(b'%PDF-1.4\ntruncated')
