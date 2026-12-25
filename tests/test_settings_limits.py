"""Capacity and concurrency settings are bounded and restart-scoped."""
import json

import pytest


def _headers(main):
    return {'X-Local-Token': main.LOCAL_TOKEN}


def test_settings_exposes_editable_limits(client):
    payload = client.get('/api/settings').json()
    options = {item['field']: item for item in payload['editable_limits']}
    assert set(options) == {
        'pdf_ocr_workers', 'document_upload_bytes', 'pdf_pages', 'image_upload_bytes',
        'image_pixels', 'document_workers', 'document_queue',
    }
    assert options['pdf_ocr_workers']['env'] == 'QSMITH_PDF_OCR_CONCURRENCY'
    assert (options['pdf_ocr_workers']['minimum'], options['pdf_ocr_workers']['maximum']) == (1, 12)
    assert options['document_upload_bytes']['unit'] == 'MiB'
    assert options['image_pixels']['unit'] == 'MP'
    timeouts = {item['field']: item for item in payload['editable_timeouts']}
    assert timeouts['ai_request_seconds']['env'] == 'QSMITH_AI_REQUEST_TIMEOUT_SECONDS'
    assert (timeouts['ai_request_seconds']['minimum'], timeouts['ai_request_seconds']['maximum']) == (60, 7200)


def test_limits_are_written_to_env_without_live_mutation(client, monkeypatch, tmp_path):
    import warnings
    import qsmith.app as main
    from qsmith.runtime.processing_limits import LIMITS, MIB, resolve_processing_limits
    path = tmp_path / '.env'
    path.write_text('UNRELATED_SETTING=keep\nQSMITH_MAX_PDF_PAGES=80\n')
    monkeypatch.setattr(main, 'ENV_FILE', path)
    before = LIMITS.pdf_pages

    reply = client.post('/api/settings/save', headers=_headers(main),
                        data={'limits': json.dumps({
                            'pdf_pages': 120,
                            'pdf_ocr_workers': 6,
                            'document_upload_bytes': 40,
                            'image_upload_bytes': 16,
                            'image_pixels': 45,
                        })})

    assert reply.status_code == 200, reply.text
    assert reply.json()['restart_required'] is True
    text = path.read_text()
    assert 'QSMITH_MAX_PDF_PAGES=120\n' in text
    assert 'QSMITH_PDF_OCR_CONCURRENCY=6\n' in text
    assert 'QSMITH_MAX_DOCUMENT_MIB=40\n' in text
    assert 'QSMITH_MAX_IMAGE_MIB=16\n' in text
    assert 'QSMITH_MAX_IMAGE_MEGAPIXELS=45\n' in text
    assert 'UNRELATED_SETTING=keep\n' in text
    assert LIMITS.pdf_pages == before

    parsed_env = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        reloaded = resolve_processing_limits(parsed_env)
    assert caught == []
    assert reloaded.document_upload_bytes == 40 * MIB
    assert reloaded.image_upload_bytes == 16 * MIB
    assert reloaded.image_pixels == 45_000_000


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


def test_timeouts_are_written_to_env_and_bounded(client, monkeypatch, tmp_path):
    import qsmith.app as main
    path = tmp_path / '.env'
    path.write_text('KEEP=1\n')
    monkeypatch.setattr(main, 'ENV_FILE', path)

    reply = client.post('/api/settings/save', headers=_headers(main),
                        data={'timeouts': json.dumps({'ai_request_seconds': 1200,
                                                      'document_ai_seconds': 3600})})
    assert reply.status_code == 200, reply.text
    assert reply.json()['restart_required'] is True
    text = path.read_text()
    assert 'QSMITH_AI_REQUEST_TIMEOUT_SECONDS=1200\n' in text
    assert 'QSMITH_DOCUMENT_AI_TIMEOUT_SECONDS=3600\n' in text
    assert 'KEEP=1\n' in text

    before = path.read_bytes()
    rejected = client.post('/api/settings/save', headers=_headers(main),
                           data={'timeouts': json.dumps({'ai_request_seconds': 30})})
    assert rejected.status_code == 400
    assert 'QSMITH_AI_REQUEST_TIMEOUT_SECONDS' in rejected.json()['message']
    assert path.read_bytes() == before
