"""Audio processing engine for cutting, merging, inspecting, and previewing MP3 files."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


class AudioEngineError(RuntimeError):
    """Raised when an audio operation fails."""


@dataclass
class AudioInfo:
    path: str
    duration: float  # seconds
    bitrate_kbps: Optional[int]
    sample_rate_hz: Optional[int]
    channels: Optional[int]
    size_bytes: int

    @property
    def filename(self) -> str:
        return os.path.basename(self.path)

    @property
    def channels_label(self) -> str:
        if self.channels == 1:
            return "Mono"
        if self.channels == 2:
            return "Stereo"
        if self.channels:
            return f"{self.channels} ch"
        return "N/A"

    @property
    def size_label(self) -> str:
        size = float(self.size_bytes)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024
        return f"{self.size_bytes} B"


def _subprocess_kwargs() -> dict:
    """Return subprocess kwargs that hide the console window on Windows."""
    kwargs: dict = {}
    if sys.platform == "win32":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = startupinfo
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def get_ffmpeg_path() -> str:
    """Locate ffmpeg executable (bundled with PyInstaller, imageio-ffmpeg, or system PATH)."""
    # 1. Bundled inside PyInstaller onefile/onedir bundle
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "ffmpeg.exe"
        if bundled.is_file():
            return str(bundled)

    # 2. Next to executable / script
    exe_dir = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    local_ffmpeg = exe_dir / "ffmpeg.exe"
    if local_ffmpeg.is_file():
        return str(local_ffmpeg)

    # 3. imageio-ffmpeg bundled binary
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass

    # 4. System PATH
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    raise AudioEngineError(
        "Không tìm thấy ffmpeg. Vui lòng cài đặt imageio-ffmpeg hoặc thêm ffmpeg vào PATH."
    )


def format_time(seconds: float, include_ms: bool = True) -> str:
    """Format seconds as HH:MM:SS.mmm (or HH:MM:SS / MM:SS)."""
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    if include_ms:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def parse_time(text: str) -> float:
    """Parse time string like '90', '1:30', '01:30.5', or '00:01:30.250' into seconds."""
    raw = text.strip().replace(",", ".")
    if not raw:
        raise ValueError("Thời gian không được để trống.")

    parts = raw.split(":")
    if len(parts) > 3:
        raise ValueError(f"Định dạng thời gian không hợp lệ: '{text}'")

    try:
        values = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"Định dạng thời gian không hợp lệ: '{text}'") from exc

    if any(v < 0 for v in values):
        raise ValueError("Thời gian không được âm.")

    if len(values) == 1:
        return values[0]
    if len(values) == 2:
        return values[0] * 60 + values[1]
    return values[0] * 3600 + values[1] * 60 + values[2]


def get_audio_info(file_path: str) -> AudioInfo:
    """Inspect an audio file using ffmpeg -i stderr output."""
    if not os.path.isfile(file_path):
        raise AudioEngineError(f"Không tìm thấy file: {file_path}")

    ffmpeg = get_ffmpeg_path()
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", file_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **_subprocess_kwargs(),
    )
    output = result.stderr

    duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
    if duration_match:
        h = int(duration_match.group(1))
        m = int(duration_match.group(2))
        s = float(duration_match.group(3))
        duration = h * 3600 + m * 60 + s
    else:
        raise AudioEngineError(f"Không thể đọc thời lượng của file: {os.path.basename(file_path)}")

    bitrate_match = re.search(r"bitrate:\s*(\d+)\s*kb/s", output)
    bitrate_kbps = int(bitrate_match.group(1)) if bitrate_match else None

    sample_match = re.search(r"Audio:.*?,\s*(\d+)\s*Hz", output)
    sample_rate_hz = int(sample_match.group(1)) if sample_match else None

    channels: Optional[int] = None
    audio_line_match = re.search(r"Audio:\s*[^\n]+", output)
    if audio_line_match:
        line = audio_line_match.group(0).lower()
        if "mono" in line:
            channels = 1
        elif "stereo" in line:
            channels = 2
        else:
            ch_match = re.search(r"(\d+)\s*channels?", line)
            if ch_match:
                channels = int(ch_match.group(1))

    size_bytes = os.path.getsize(file_path)
    return AudioInfo(
        path=file_path,
        duration=duration,
        bitrate_kbps=bitrate_kbps,
        sample_rate_hz=sample_rate_hz,
        channels=channels,
        size_bytes=size_bytes,
    )


def _run_ffmpeg(cmd: list[str]) -> None:
    """Execute an ffmpeg command and raise AudioEngineError with details on failure."""
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **_subprocess_kwargs(),
    )
    if result.returncode != 0:
        err_lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        detail = "\n".join(err_lines[-6:]) if err_lines else "Lỗi không xác định từ ffmpeg."
        raise AudioEngineError(f"Xử lý âm thanh thất bại:\n{detail}")


def _ensure_parent_dir(output_path: str) -> None:
    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)


def cut_mp3(
    input_path: str,
    output_path: str,
    start_sec: float,
    end_sec: float,
    reencode: bool = True,
    bitrate: str = "192k",
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> str:
    """Cut a segment [start_sec, end_sec] from input_path and save to output_path."""
    if not os.path.isfile(input_path):
        raise AudioEngineError(f"Không tìm thấy file đầu vào: {input_path}")
    if start_sec < 0:
        raise AudioEngineError("Thời gian bắt đầu không được âm.")
    if end_sec <= start_sec:
        raise AudioEngineError("Thời gian kết thúc phải lớn hơn thời gian bắt đầu.")
    if os.path.abspath(input_path) == os.path.abspath(output_path):
        raise AudioEngineError("File đầu ra không được trùng với file đầu vào.")

    duration = end_sec - start_sec
    ffmpeg = get_ffmpeg_path()
    _ensure_parent_dir(output_path)

    need_reencode = reencode or fade_in_sec > 0 or fade_out_sec > 0

    if progress_cb:
        progress_cb("Đang cắt file MP3...")

    if not need_reencode:
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-ss",
            f"{start_sec:.3f}",
            "-i",
            input_path,
            "-t",
            f"{duration:.3f}",
            "-c",
            "copy",
            "-map_metadata",
            "0",
            output_path,
        ]
    else:
        filters: list[str] = []
        if fade_in_sec > 0:
            fi = min(fade_in_sec, duration / 2)
            filters.append(f"afade=t=in:st=0:d={fi:.3f}")
        if fade_out_sec > 0:
            fo = min(fade_out_sec, duration / 2)
            fo_start = max(0.0, duration - fo)
            filters.append(f"afade=t=out:st={fo_start:.3f}:d={fo:.3f}")

        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            input_path,
            "-ss",
            f"{start_sec:.3f}",
            "-t",
            f"{duration:.3f}",
        ]
        if filters:
            cmd += ["-af", ",".join(filters)]
        cmd += [
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            "-map_metadata",
            "0",
            output_path,
        ]

    _run_ffmpeg(cmd)

    if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        raise AudioEngineError("File đầu ra không được tạo hoặc rỗng.")

    if progress_cb:
        progress_cb("Hoàn tất cắt file MP3!")

    return output_path


def _escape_concat_path(path: str) -> str:
    """Escape a file path for ffmpeg concat demuxer list file."""
    abs_path = os.path.abspath(path).replace("\\", "/")
    return abs_path.replace("'", "'\\''")


def merge_mp3(
    input_paths: list[str],
    output_path: str,
    reencode: bool = True,
    bitrate: str = "192k",
    silence_gap_sec: float = 0.0,
    normalize: bool = False,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> str:
    """Merge multiple MP3 files sequentially into output_path."""
    if len(input_paths) < 2:
        raise AudioEngineError("Cần ít nhất 2 file MP3 để ghép.")

    out_abs = os.path.abspath(output_path)
    for path in input_paths:
        if not os.path.isfile(path):
            raise AudioEngineError(f"Không tìm thấy file: {path}")
        if os.path.abspath(path) == out_abs:
            raise AudioEngineError("File đầu ra không được trùng với bất kỳ file đầu vào nào.")

    ffmpeg = get_ffmpeg_path()
    _ensure_parent_dir(output_path)

    need_reencode = reencode or silence_gap_sec > 0 or normalize

    if progress_cb:
        progress_cb(f"Đang ghép {len(input_paths)} file MP3...")

    if not need_reencode:
        with tempfile.TemporaryDirectory() as tmpdir:
            list_file = os.path.join(tmpdir, "concat_list.txt")
            with open(list_file, "w", encoding="utf-8") as f:
                for p in input_paths:
                    f.write(f"file '{_escape_concat_path(p)}'\n")

            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_file,
                "-c",
                "copy",
                output_path,
            ]
            _run_ffmpeg(cmd)
    else:
        cmd = [ffmpeg, "-y", "-hide_banner"]
        for p in input_paths:
            cmd += ["-i", p]

        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        n_files = len(input_paths)

        for i in range(n_files):
            filter_parts.append(
                f"[{i}:a]aformat=sample_rates=44100:channel_layouts=stereo[a{i}]"
            )
            concat_inputs.append(f"[a{i}]")
            if silence_gap_sec > 0 and i < n_files - 1:
                filter_parts.append(
                    f"anullsrc=r=44100:cl=stereo:d={silence_gap_sec:.3f}[sil{i}]"
                )
                concat_inputs.append(f"[sil{i}]")

        total_segments = len(concat_inputs)
        concat_expr = "".join(concat_inputs) + f"concat=n={total_segments}:v=0:a=1"

        if normalize:
            filter_parts.append(f"{concat_expr}[cat]")
            filter_parts.append("[cat]loudnorm=I=-16:TP=-1.5:LRA=11[outa]")
        else:
            filter_parts.append(f"{concat_expr}[outa]")

        cmd += [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[outa]",
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            output_path,
        ]
        _run_ffmpeg(cmd)

    if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        raise AudioEngineError("File đầu ra không được tạo hoặc rỗng.")

    if progress_cb:
        progress_cb("Hoàn tất ghép file MP3!")

    return output_path


@dataclass
class TimelineSegment:
    """Represents one segment in a split/insert timeline."""

    kind: str  # "audio_range" | "file" | "silence"
    duration: float
    path: Optional[str] = None
    start_sec: float = 0.0
    end_sec: float = 0.0
    label: str = ""


def build_timeline_mp3(
    segments: list[TimelineSegment],
    output_path: str,
    bitrate: str = "192k",
    normalize: bool = False,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> str:
    """Render an ordered list of audio ranges, external MP3 files, and silence gaps."""
    if not segments:
        raise AudioEngineError("Danh sách đoạn âm thanh đang trống.")

    out_abs = os.path.abspath(output_path)
    for seg in segments:
        if seg.duration <= 0:
            raise AudioEngineError(f"Độ dài đoạn âm thanh không hợp lệ: {seg.label or seg.kind}")
        if seg.kind in ("audio_range", "file"):
            if not seg.path or not os.path.isfile(seg.path):
                raise AudioEngineError(f"Không tìm thấy file: {seg.path}")
            if os.path.abspath(seg.path) == out_abs:
                raise AudioEngineError("File đầu ra không được trùng với bất kỳ file đầu vào nào.")
        elif seg.kind != "silence":
            raise AudioEngineError(f"Loại đoạn không hỗ trợ: {seg.kind}")

    ffmpeg = get_ffmpeg_path()
    _ensure_parent_dir(output_path)

    if progress_cb:
        progress_cb(f"Đang xuất timeline ({len(segments)} đoạn)...")

    cmd = [ffmpeg, "-y", "-hide_banner"]
    filter_parts: list[str] = []
    concat_inputs: list[str] = []
    in_idx = 0

    for k, seg in enumerate(segments):
        if seg.kind == "audio_range":
            seg_dur = max(0.001, seg.end_sec - seg.start_sec)
            cmd += [
                "-ss",
                f"{seg.start_sec:.3f}",
                "-t",
                f"{seg_dur:.3f}",
                "-i",
                seg.path or "",
            ]
            filter_parts.append(
                f"[{in_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo[s{k}]"
            )
            in_idx += 1
        elif seg.kind == "file":
            cmd += ["-i", seg.path or ""]
            filter_parts.append(
                f"[{in_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo[s{k}]"
            )
            in_idx += 1
        else:  # silence
            filter_parts.append(
                f"anullsrc=r=44100:cl=stereo:d={seg.duration:.3f}[s{k}]"
            )
        concat_inputs.append(f"[s{k}]")

    concat_expr = "".join(concat_inputs) + f"concat=n={len(concat_inputs)}:v=0:a=1"
    if normalize:
        filter_parts.append(f"{concat_expr}[cat]")
        filter_parts.append("[cat]loudnorm=I=-16:TP=-1.5:LRA=11[outa]")
    else:
        filter_parts.append(f"{concat_expr}[outa]")

    cmd += [
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[outa]",
        "-c:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        output_path,
    ]
    _run_ffmpeg(cmd)

    if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
        raise AudioEngineError("File đầu ra không được tạo hoặc rỗng.")

    if progress_cb:
        progress_cb("Hoàn tất xuất file MP3!")

    return output_path


class AudioPlayer:
    """Simple Windows MCI MP3 preview player (no extra dependencies)."""

    def __init__(self, alias: str = "mp3preview") -> None:
        self.alias = alias
        self.file_path: Optional[str] = None
        self.is_loaded = False
        self.is_playing = False
        self.is_paused = False
        self._supported = sys.platform == "win32"

    def _mci(self, command: str) -> str:
        if not self._supported:
            return ""
        buf = ctypes.create_unicode_buffer(512)
        err = ctypes.windll.winmm.mciSendStringW(command, buf, len(buf) - 1, 0)
        if err != 0:
            err_buf = ctypes.create_unicode_buffer(256)
            ctypes.windll.winmm.mciGetErrorStringW(err, err_buf, len(err_buf) - 1)
            raise AudioEngineError(err_buf.value or f"MCI error {err}")
        return buf.value

    def load(self, file_path: str) -> None:
        self.close()
        if not self._supported or not os.path.isfile(file_path):
            return
        safe_path = os.path.abspath(file_path).replace('"', "")
        self._mci(f'open "{safe_path}" type mpegvideo alias {self.alias}')
        self._mci(f"set {self.alias} time format milliseconds")
        self.file_path = file_path
        self.is_loaded = True
        self.is_playing = False
        self.is_paused = False

    def play(self, start_ms: Optional[int] = None) -> None:
        if not self.is_loaded:
            return
        if start_ms is not None:
            self._mci(f"play {self.alias} from {max(0, int(start_ms))}")
        elif self.is_paused:
            self._mci(f"resume {self.alias}")
        else:
            self._mci(f"play {self.alias}")
        self.is_playing = True
        self.is_paused = False

    def pause(self) -> None:
        if not self.is_loaded or not self.is_playing:
            return
        self._mci(f"pause {self.alias}")
        self.is_playing = False
        self.is_paused = True

    def stop(self) -> None:
        if not self.is_loaded:
            return
        self._mci(f"stop {self.alias}")
        try:
            self._mci(f"seek {self.alias} to start")
        except AudioEngineError:
            pass
        self.is_playing = False
        self.is_paused = False

    def seek(self, position_ms: int) -> None:
        if not self.is_loaded:
            return
        pos = max(0, int(position_ms))
        if self.is_playing:
            self._mci(f"play {self.alias} from {pos}")
        else:
            self._mci(f"seek {self.alias} to {pos}")

    def get_position_ms(self) -> int:
        if not self.is_loaded:
            return 0
        try:
            val = self._mci(f"status {self.alias} position")
            return int(val)
        except Exception:
            return 0

    def get_mode(self) -> str:
        if not self.is_loaded:
            return "stopped"
        try:
            return self._mci(f"status {self.alias} mode").lower()
        except Exception:
            return "stopped"

    def close(self) -> None:
        if self.is_loaded:
            try:
                self._mci(f"close {self.alias}")
            except Exception:
                pass
        self.is_loaded = False
        self.is_playing = False
        self.is_paused = False
        self.file_path = None
