"""Word block pictures that only hold text must become text, never a stray figure."""
from io import BytesIO
import json
import zipfile

from PIL import Image

from qsmith.ingestion.word.docx_helper import (
    _drop_decorative_glyph_images, extract_docx_markdown,
)
from qsmith.ingestion.word.docx_text_images import (
    accept, candidates, convert_text_images,
)

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
WP = 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
PIC = 'http://schemas.openxmlformats.org/drawingml/2006/picture'


def raster(size=(120, 40), colors=('black', 'white')):
    image = Image.new('RGB', size, 'white')
    for index, color in enumerate(colors):
        box = (index * 10, 0, index * 10 + 8, 8)
        image.paste(color, box)
    data = BytesIO()
    image.save(data, format='PNG')
    return data.getvalue()


def inline_picture(cx, cy):
    return ('<w:r><w:drawing><wp:inline>'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="1" name="Picture 1"/>'
            f'<a:graphic><a:graphicData uri="{PIC}"><pic:pic><pic:blipFill>'
            '<a:blip r:embed="img"/></pic:blipFill></pic:pic></a:graphicData></a:graphic>'
            '</wp:inline></w:drawing></w:r>')


def docx(body, image=None):
    data = BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Default Extension="png" ContentType="image/png"/></Types>')
        z.writestr('word/document.xml',
                   f'<w:document xmlns:w="{W}" xmlns:wp="{WP}" xmlns:r="{R}" '
                   f'xmlns:a="{A}" xmlns:pic="{PIC}"><w:body>{body}</w:body></w:document>')
        z.writestr('word/_rels/document.xml.rels',
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="img" Type="{R}/image" Target="media/figure.png"/></Relationships>')
        z.writestr('word/media/figure.png', image or raster())
    return data.getvalue()


def extract(tmp_path, body, image=None):
    return extract_docx_markdown(docx(body, image), output_dir=tmp_path,
                                 url_prefix='/static/test_uploads/text-images')


def test_accept_converts_short_heading_and_formula():
    assert accept('{"kind":"text","markdown":"「易错辨析」","confidence":0.97}') == {
        'kind': 'text', 'markdown': '「易错辨析」'}
    assert accept('{"kind":"formula","markdown":"\\\\dfrac{T_1}{T_2}=\\\\dfrac{m_1}{m_2}",'
                  '"confidence":0.9}')['kind'] == 'formula'


def test_accept_rejects_diagrams_long_text_and_injected_environments():
    assert accept('{"kind":"diagram","markdown":"","confidence":0.95}') is None
    assert accept(json.dumps({'kind': 'text', 'markdown': '正' * 260,
                              'confidence': 0.9})) is None
    assert accept(json.dumps({'kind': 'text', 'markdown': '\\begin{choices}',
                              'confidence': 0.9})) is None
    assert accept(json.dumps({'kind': 'text', 'markdown': '$x^2$',
                              'confidence': 0.9})) is None
    assert accept(json.dumps({'kind': 'text', 'markdown': '易错辨析',
                              'confidence': 0.4})) is None


def test_only_standalone_paragraph_pictures_become_candidates(tmp_path):
    standalone = ('<w:p>' + inline_picture(4_286_250, 1_428_750) + '</w:p>')
    inline_with_text = ('<w:p>' + inline_picture(476_250, 285_750)
                        + '<w:r><w:t>如图，求速度。</w:t></w:r></w:p>')
    result = extract(tmp_path, standalone + inline_with_text,
                     image=raster((450, 150)))
    assert result['success']
    kept = result['_block_image_candidates']
    assert len(kept) == 1 and kept[0]['width'] == 450 and kept[0]['height'] == 150
    json.dumps(result['diagnostics'])
    assert '_image_stats' not in result['diagnostics']


def test_diagram_sized_block_picture_is_not_a_candidate(tmp_path):
    body = '<w:p>' + inline_picture(5_515_475, 4_105_275) + '</w:p>'
    result = extract(tmp_path, body, image=raster((579, 431)))
    assert result['_block_image_candidates'][0]['width'] == 579
    assert candidates(result['_block_image_candidates']) == []


def test_conversion_replaces_text_picture_and_keeps_diagram(tmp_path):
    body = ('<w:p>' + inline_picture(4_286_250, 1_428_750) + '</w:p>'
            '<w:p><w:r><w:t>（1）洛伦兹力方向垂直于速度。</w:t></w:r></w:p>')
    result = extract(tmp_path, body, image=raster((450, 150)))
    url = result['_block_image_candidates'][0]['url']
    assert f'![]({url})' in result['markdown']
    markdown, report = convert_text_images(
        result['markdown'], result['_block_image_candidates'], {},
        known={url: {'kind': 'text', 'markdown': '「易错辨析」'}})
    assert f'![]({url})' not in markdown
    assert '「易错辨析」' in markdown
    assert '洛伦兹力方向垂直于速度。' in markdown
    assert report['replacements'][url] == {'kind': 'text', 'markdown': '「易错辨析」'}


class _UnavailableProvider:
    supports_image_input = False
    requires_api_key = True
    api_key = ""
    chat_completions_url = ""
    model_name = "unused"


def test_unrecognized_picture_keeps_its_markdown_placeholder(tmp_path):
    body = '<w:p>' + inline_picture(4_286_250, 1_428_750) + '</w:p>'
    result = extract(tmp_path, body)
    url = result['_block_image_candidates'][0]['url']
    markdown, report = convert_text_images(
        result['markdown'], result['_block_image_candidates'], {},
        provider=_UnavailableProvider())
    assert f'![]({url})' in markdown and not report['converted']


def test_bracket_glyphs_around_example_are_removed_but_diagrams_remain():
    left = '/static/test_uploads/text-images/left.png'
    right = '/static/test_uploads/text-images/right.png'
    diagram = '/static/test_uploads/text-images/diagram.png'
    diagnostics = {'_image_stats': {
        left: {'width': 19, 'height': 66, 'colors': 2},
        right: {'width': 20, 'height': 66, 'colors': 2},
        diagram: {'width': 709, 'height': 625, 'colors': 160},
    }}
    markdown = (
        f'![]({left})\n例1\n![]({right})\n\u3000如图所示，求速度。\n\n'
        f'![]({diagram})'
    )
    cleaned = _drop_decorative_glyph_images(markdown, diagnostics)
    assert f'![]({left})' not in cleaned
    assert f'![]({right})' not in cleaned
    assert f'![]({diagram})' in cleaned
    assert diagnostics['decorative_glyph_images'] == sorted([left, right])
