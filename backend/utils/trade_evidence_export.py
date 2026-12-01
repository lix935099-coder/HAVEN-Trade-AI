"""Render an existing evidence pack without running a calculation."""

import json
from fastapi import Response
from .report_export import build_trade_report_html
from .roadshow_export import build_trade_roadshow_zip


def evidence_response(pack: dict, format: str) -> Response:
    if format == 'html':
        content, media = build_trade_report_html(pack), 'text/html'
    elif format == 'zip':
        content, media = build_trade_roadshow_zip(pack), 'application/zip'
    else:
        content, media = json.dumps(pack, ensure_ascii=False), 'application/json'
    return Response(content, media_type=media, headers={
        'Content-Disposition': f'attachment; filename="haven-{pack["snapshot_id"]}.{format}"',
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
    })
