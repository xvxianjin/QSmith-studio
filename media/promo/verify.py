"""Verify delivered video dimensions, frame count, audio, decoding and physics PDF.

Run with the application venv Python after rendering. Prints JSON measurements;
exits nonzero if delivery requirements fail. No production application is started.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import pymupdf

root = Path(__file__).resolve().parent
ffbin = Path(os.environ["LOCALAPPDATA"]) / "Programs/FFmpeg/ffmpeg-8.1.1-essentials_build/bin"
probe = shutil.which("ffprobe") or str(ffbin / "ffprobe.exe")
ffmpeg = shutil.which("ffmpeg") or str(ffbin / "ffmpeg.exe")
video = root / "QSmith-Studio-Physics-45s.mp4"
result = json.loads(subprocess.check_output([
    probe, "-v", "error", "-count_frames", "-show_streams", "-show_format",
    "-of", "json", str(video)], encoding="utf-8"))
stream = next(s for s in result["streams"] if s["codec_type"] == "video")
audio = next(s for s in result["streams"] if s["codec_type"] == "audio")
assert (stream["width"], stream["height"]) == (1920, 1080), stream
assert stream["avg_frame_rate"] == "60/1", stream
assert int(stream["nb_read_frames"]) == 2700, stream
assert abs(float(result["format"]["duration"]) - 45) < .05, result["format"]
decoded = subprocess.run([ffmpeg, "-v", "error", "-i", str(video),
                          "-f", "null", "-"], capture_output=True, text=True)
assert decoded.returncode == 0 and not decoded.stderr.strip(), decoded.stderr
with pymupdf.open(root/"assets/exported-paper.pdf") as pdf:
    text = "".join(page.get_text() for page in pdf)
    assert all(term in text for term in ("物理","无人机","气袋","列车")), text
    assert "数学试题" not in text, "Physics PDF still has the template's mathematics footer"
    assert text.count("重力加速度为") == 1, text
    assert "（　　）（重力加速度为" not in text, "Q1 retains the duplicated answer blank"
measurements = {
    "file": video.name, "width": stream["width"], "height": stream["height"],
    "fps": stream["avg_frame_rate"], "decoded_frames": stream["nb_read_frames"],
    "duration": result["format"]["duration"], "audio_codec": audio["codec_name"],
    "audio_sample_rate": audio["sample_rate"], "decode_errors": 0,
    "physics_pdf": "passed", "bytes": video.stat().st_size,
}
print(json.dumps(measurements, ensure_ascii=False, indent=2))
