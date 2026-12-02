import io
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest
import requests
from PIL import Image

from qsmith.app import LOCAL_TOKEN
from qsmith.ai.ai_providers import resolve_ocr_provider


@pytest.fixture
def formula_ocr(tmp_path):
    provider = resolve_ocr_provider("siliconflow", {
        "SILICONFLOW_API_KEY": "test-key",
        "SILICONFLOW_OCR_MODEL": "Qwen/Qwen3.8-27B",
    })
    with ExitStack() as stack:
        stack.enter_context(patch("qsmith.app.UPLOAD_DIR", str(tmp_path)))
        stack.enter_context(patch.dict("os.environ", {"OCR_PREFER_ENGINE": "siliconflow"}))
        resolve = stack.enter_context(patch("qsmith.app.resolve_ocr_provider", return_value=provider))
        post = stack.enter_context(patch("qsmith.app.post_chat_completion"))
        semaphore = stack.enter_context(patch("qsmith.app.PDF_OCR_SEMAPHORE"))
        for name in (
            "auto_crop_image", "parse_single_ocr_response", "review_single_ocr_figures",
            "materialize_ocr_illustrations", "review_tikz_previews", "draw_tikz_via_high_model",
        ):
            stack.enter_context(patch(f"qsmith.app.{name}", side_effect=AssertionError(name)))
        yield provider, resolve, post, semaphore
    assert list(tmp_path.iterdir()) == []


def submit_formula(client, **data):
    image = io.BytesIO()
    Image.new("RGB", (80, 40), "white").save(image, format="PNG")
    return client.post(
        "/api/ocr", data={"formula_only": "true", **data},
        files={"file": ("crop.png", image.getvalue(), "image/png")},
        headers={"X-Local-Token": LOCAL_TOKEN},
    )


@pytest.mark.parametrize("raw,expected", [
    (r"x^{2}+1", r"x^{2}+1"),
    (r"$x^{2}+1$", r"x^{2}+1"),
    (r"$$x^{2}+1$$", r"x^{2}+1"),
    (r"\(x^{2}+1\)", r"x^{2}+1"),
    (r"\[x^{2}+1\]", r"x^{2}+1"),
    ("```latex\n$$x^{2}+1$$\n```", r"x^{2}+1"),
    ("```tex\nx^{2}+1\n```", r"x^{2}+1"),
    ("```\nx^{2}+1\n```", r"x^{2}+1"),
    (r"\begin{aligned}x&=1\\y&=2\end{aligned}", r"\begin{aligned}x&=1\\y&=2\end{aligned}"),
    (r"$x$ + $y$", r"$x$ + $y$"),
    (r"a\,b\!c", r"a\,b\!c"),
])
def test_formula_only_transcribes_once_and_cleans_crop(client, formula_ocr, raw, expected):
    provider, resolve, post, semaphore = formula_ocr
    response = MagicMock(status_code=200)
    response.json.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": raw}}]}
    post.return_value = response

    result = submit_formula(client)

    assert result.status_code == 200, result.text
    assert result.json() == {
        "status": "success", "latex": expected, "confidence": 0.99,
        "provider": f"{provider.provider_label} ({provider.model_name})",
    }
    resolve.assert_called_once_with("siliconflow")
    post.assert_called_once()
    semaphore.__enter__.assert_called_once()
    semaphore.__exit__.assert_called_once()
    assert post.call_args.args[0] is provider
    payload = post.call_args.args[1]
    from qsmith.ai.prompts_business import FORMULA_ONLY_OCR_PROMPT
    assert payload["messages"][0]["content"][0]["text"] == FORMULA_ONLY_OCR_PROMPT
    assert len(payload["messages"]) == 1
    assert len(payload["messages"][0]["content"]) == 2
    assert "response_format" not in payload


@pytest.mark.parametrize("failure", ["timeout", "http", "empty", "wrapper", "truncated"])
def test_formula_only_failure_cleans_crop_without_retry(client, formula_ocr, failure):
    _, _, post, _ = formula_ocr
    response = MagicMock(status_code=503 if failure == "http" else 200)
    response.json.return_value = {"choices": [{
        "finish_reason": "length" if failure == "truncated" else "stop",
        "message": {"content": "$$ $$" if failure == "wrapper" else "" if failure == "empty" else "x"},
    }]}
    post.return_value = response
    if failure == "timeout":
        post.side_effect = requests.ReadTimeout("mock timeout")
    result = submit_formula(client, engine="siliconflow")
    assert result.status_code == 500
    assert result.json()["status"] == "error"
    post.assert_called_once()


def test_formula_only_rejects_invalid_image_before_provider(client, formula_ocr):
    _, resolve, post, _ = formula_ocr
    result = client.post(
        "/api/ocr", data={"formula_only": "true"},
        files={"file": ("crop.png", b"invalid", "image/png")},
        headers={"X-Local-Token": LOCAL_TOKEN},
    )
    assert result.status_code == 400
    resolve.assert_not_called()
    post.assert_not_called()


def test_formula_only_enforces_upload_size(client, formula_ocr):
    _, resolve, post, _ = formula_ocr
    with patch("qsmith.app.MAX_OCR_IMAGE_BYTES", 8):
        result = submit_formula(client)
    assert result.status_code == 413
    resolve.assert_not_called()
    post.assert_not_called()


@pytest.mark.parametrize("flags", [
    {"pdf_page": True}, {"single_question_layout": True}, {"include_illustration_box": True},
])
def test_formula_only_rejects_mixed_protocols(tmp_path, formula_ocr, flags):
    from qsmith.app import ocr_via_provider
    provider, _, post, _ = formula_ocr
    image_path = tmp_path / "crop.png"
    image_path.write_bytes(b"mock image")
    try:
        with pytest.raises(ValueError, match="公式专用"):
            ocr_via_provider(str(image_path), provider, formula_only=True, **flags)
        post.assert_not_called()
    finally:
        image_path.unlink()


@pytest.mark.parametrize("mode", [{}, {"formula_only": "false"}])
def test_normal_ocr_keeps_question_image_and_structured_prompt(client, tmp_path, mode):
    provider = resolve_ocr_provider("siliconflow", {
        "SILICONFLOW_API_KEY": "test-key", "SILICONFLOW_OCR_MODEL": "Qwen/Qwen3.8-27B",
    })
    image = io.BytesIO()
    Image.new("RGB", (80, 40), "white").save(image, format="PNG")
    response = MagicMock(status_code=200)
    response.json.return_value = {"choices": [{"finish_reason": "stop", "message": {
        "content": '{"markdown":"$x=2$","figures":[]}',
    }}]}
    with patch("qsmith.app.UPLOAD_DIR", str(tmp_path)), patch(
        "qsmith.app.resolve_ocr_provider", return_value=provider,
    ), patch("qsmith.app.post_chat_completion", return_value=response) as post:
        result = client.post(
            "/api/ocr", data={"engine": "siliconflow", "skip_tikz": "true", **mode},
            files={"file": ("question.png", image.getvalue(), "image/png")},
            headers={"X-Local-Token": LOCAL_TOKEN},
        )
    assert result.status_code == 200, result.text
    assert result.json()["latex"] == "$x=2$"
    assert result.json()["image_path"].endswith(next(tmp_path.iterdir()).name)
    assert result.json()["tikz_assets"] == []
    assert post.call_args.args[1]["response_format"] == {"type": "json_object"}
