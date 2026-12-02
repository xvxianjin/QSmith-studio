"""Provider choices must reflect credentials currently entered in settings."""

from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_provider_dropdown_lists_only_configured_credentials():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for isolated provider-selector execution")
    source = (ROOT / "static/js/api.js").read_text(encoding="utf-8")
    start = source.index("        const BAILIAN_MODEL_PRESETS_BY_TASK")
    end = source.index("        // Responsive utility navigation is independent of API settings.", start)
    script = r"""
const assert = require('node:assert/strict');
const elements = new Map();
const element = (value = '') => ({value, innerHTML: '', dataset: {}, disabled: false});
for (const id of [
  'settingsDeepseekKey', 'settingsSiliconflowKey', 'settingsAliBailianKey',
  'settingsZhongzhanGptKey', 'settingsZhongzhanGptBaseUrl',
  'settingsZhongzhanClaudeKey', 'settingsZhongzhanClaudeBaseUrl',
  'settingsMagpieKey', 'settingsMagpieBaseUrl'
]) elements.set(id, element());
elements.get('settingsDeepseekKey').value = 'draft-key';
for (const task of ['solve', 'parse', 'classify', 'ocr', 'draw']) {
  elements.set(task + 'ModelProvider', element());
  elements.set(task + 'ModelValueContainer', {innerHTML: ''});
}
globalThis.localStorage = {getItem: () => null};
globalThis.window = {};
globalThis.document = {getElementById: id => elements.get(id) || null};
globalThis.QSmithSafe = {escapeAttribute: value => String(value), escapeText: value => String(value)};
globalThis.showToast = () => {};

""" + source[start:end] + r"""

syncProviderOptions('solve', 'siliconflow', 'Qwen/Qwen3.8-27B');
let select = elements.get('solveModelProvider');
assert.equal(select.value, 'deepseek', 'unconfigured preferred provider is not selected');
assert.ok(select.innerHTML.includes('DeepSeek'));
assert.ok(!select.innerHTML.includes('硅基流动'));

elements.get('settingsZhongzhanGptBaseUrl').value = 'http://127.0.0.1:9999/v1';
syncProviderOptions('solve');
assert.ok(select.innerHTML.includes('中转站 A'));
assert.equal(select.value, 'deepseek', 'current configured provider is preserved');

elements.get('settingsDeepseekKey').value = '';
syncProviderOptions('solve');
assert.equal(select.value, 'zhongzhan_gpt', 'invalid current provider falls back to another configured provider');
assert.ok(!select.innerHTML.includes('DeepSeek'));
"""
    result = subprocess.run(
        [node, "-e", "eval(require('node:fs').readFileSync(0,'utf8'))"],
        input=script, cwd=ROOT, text=True, capture_output=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
