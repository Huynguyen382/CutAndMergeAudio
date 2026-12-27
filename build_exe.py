"""Build script to package Cut & Merge MP3 into a standalone Windows .exe."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import imageio_ffmpeg


def main() -> None:
    project_root = Path(__file__).resolve().parent
    main_script = project_root / "main.py"
    icon_path = project_root / "assets" / "app_icon.ico"
    assets_dir = project_root / "assets"
    ffmpeg_src = Path(imageio_ffmpeg.get_ffmpeg_exe())

    if not ffmpeg_src.is_file():
        raise FileNotFoundError(f"Không tìm thấy ffmpeg tại: {ffmpeg_src}")

    print(f"Đang sử dụng ffmpeg: {ffmpeg_src}")

    with tempfile.TemporaryDirectory() as tmpdir:
        ffmpeg_named = Path(tmpdir) / "ffmpeg.exe"
        shutil.copy2(ffmpeg_src, ffmpeg_named)

        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            "CutAndMergeMP3",
        ]
        if icon_path.is_file():
            cmd += ["--icon", str(icon_path)]
        if assets_dir.is_dir():
            cmd += ["--add-data", f"{assets_dir};assets"]
        cmd += [
            "--add-binary",
            f"{ffmpeg_named};.",
            "--collect-data",
            "customtkinter",
            "--collect-data",
            "tkinterdnd2",
            str(main_script),
        ]

        print("Đang đóng gói bằng PyInstaller...")
        result = subprocess.run(cmd, cwd=str(project_root))
        if result.returncode != 0:
            raise SystemExit(result.returncode)

    exe_path = project_root / "dist" / "CutAndMergeMP3.exe"
    if exe_path.is_file():
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"\nHoàn tất! File exe đã được tạo tại: {exe_path} ({size_mb:.1f} MB)")
    else:
        print("\nCảnh báo: Không tìm thấy file exe sau khi build.")


if __name__ == "__main__":
    main()
