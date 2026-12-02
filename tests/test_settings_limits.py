"""Capacity and concurrency settings are bounded and restart-scoped."""
import json

import pytest


def _headers(main):
    return {'X-Local-Token': main.LOCAL_TOKEN}


def test_settings_exposes_editable_limits(client):
    options = {item['field']: item for item in client.get('/api/settings').json()['editable_limits']}
    assert set(options) == {
        'pdf_ocr_workers', 'document_upload_bytes', 'pdf_pages', 'image_upload_bytes',
        'image_pixels', 'document_workers', 'document_queue',
    }
    assert options['pdf_ocr_workers']['env'] == 'QSMITH_PDF_OCR_CONCURRENCY'
    assert (options['pdf_ocr_workers']['minimum'], options['pdf_ocr_workers']['maximum']) == (1, 12)
    assert options['document_upload_bytes']['unit'] == 'MiB'
    assert options['image_pixels']['unit'] == 'MP'


def test_limits_are_written_to_env_without_live_mutation(client, monkeypatch, tmp_path):
    import qsmith.app as main
    from qsmith.runtime.processing_limits import LIMITS
    path = tmp_path / '.env'
    path.write_text('UNRELATED_SETTING=keep\nQSMITH_MAX_PDF_PAGES=80\n')
    monkeypatch.setattr(main, 'ENV_FILE', path)
    before = LIMITS.pdf_pages

    reply = client.post('/api/settings/save', headers=_headers(main),
                        data={'limits': json.dumps({'pdf_pages': 120, 'pdf_ocr_workers': 6})})

    assert reply.status_code == 200, reply.text
    assert reply.json()['restart_required'] is True
    text = path.read_text()
    assert 'QSMITH_MAX_PDF_PAGES=120\n' in text
    assert 'QSMITH_PDF_OCR_CONCURRENCY=6\n' in text
    assert 'UNRELATED_SETTING=keep\n' in text
    assert LIMITS.pdf_pages == before


@pytest.mark.parametrize('limits,message', [
    ({'pdf_pages': 0}, 'QSMITH_MAX_PDF_PAGES'),
    ({'pdf_pages': '1.5'}, 'QSMITH_MAX_PDF_PAGES'),
    ({'pdf_ocr_workers': 13}, 'QSMITH_PDF_OCR_CONCURRENCY'),
    ({'document_workers': True}, 'QSMITH_DOCUMENT_WORKERS'),
    ({'unknown_field': 1}, '不支持的配置项'),
])
def test_invalid_limits_are_rejected_before_writing(client, monkeypatch, tmp_path, limits, message):
    import qsmith.app as main
    path = tmp_path / '.env'
    path.write_text('KEEP=1\n')
    monkeypatch.setattr(main, 'ENV_FILE', path)
    before = path.read_bytes()

    reply = client.post('/api/settings/save', headers=_headers(main),
                        data={'limits': json.dumps(limits)})

    assert reply.status_code == 400
    assert message in reply.json()['message']
    assert path.read_bytes() == before
