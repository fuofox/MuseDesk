"""Build a native-architecture macOS app; optionally create a drag-install DMG."""
import argparse
import hashlib
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True)


def main():
    if sys.platform != "darwin":
        raise SystemExit("macOS 应用必须在 macOS 上构建。")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-frontend", action="store_true")
    parser.add_argument("--dmg", action="store_true", help="另生成可拖放安装的 DMG")
    parser.add_argument("--identity", default="-", help="代码签名身份；默认使用本地 ad-hoc 签名")
    options = parser.parse_args()
    if not options.skip_frontend:
        run("pnpm", "--dir", "frontend", "install", "--frozen-lockfile")
        run("pnpm", "--dir", "frontend", "build")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise SystemExit("缺少前端产物，请先构建前端。")
    icon = ROOT / "build/macos/MuseDesk.icns"
    icon.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    with Image.open(ROOT / "assets/musedesk.png") as image:
        image.convert("RGBA").save(icon, format="ICNS")
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--name", "MuseDesk", "--osx-bundle-identifier", "com.fuofox.MuseDesk",
        "--target-arch", platform.machine(), "--codesign-identity", options.identity,
        "--icon", icon, "--specpath", "build/macos", "--workpath", "build/macos/pyinstaller",
        "--add-data", f"{ROOT / 'frontend/dist'}:frontend/dist",
        "--add-data", f"{ROOT / 'assets'}:assets", "--add-data", f"{ROOT / 'LICENSE'}:.",
        "--hidden-import", "webview.platforms.cocoa", "--hidden-import", "keyring.backends.macOS",
        "--hidden-import", "Network", "--exclude-module", "tkinter", "--exclude-module", "pytest",
        ROOT / "app_macos.py")
    app = ROOT / "dist/MuseDesk.app"
    info_path = app / "Contents/Info.plist"
    with info_path.open("rb") as stream:
        info = plistlib.load(stream)
    sys.path.insert(0, str(ROOT))
    from backend.updates import VERSION
    info.update(CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION,
                LSMinimumSystemVersion="14.0", NSHighResolutionCapable=True)
    with info_path.open("wb") as stream:
        plistlib.dump(info, stream)
    run("/usr/bin/codesign", "--force", "--deep", "--sign", options.identity, app)
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    archive = release / f"MuseDesk-macOS-{platform.machine()}.zip"
    run("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, archive)
    artifacts = [archive]
    if options.dmg:
        dmg = release / f"MuseDesk-macOS-{platform.machine()}.dmg"
        with tempfile.TemporaryDirectory(prefix="musedesk-dmg-") as directory:
            staging = Path(directory)
            shutil.copytree(app, staging / app.name, symlinks=True)
            (staging / "Applications").symlink_to("/Applications")
            shutil.copyfile(ROOT / "docs/macos.md", staging / "Readme.md")
            run("/usr/bin/hdiutil", "create", "-volname", "MuseDesk", "-srcfolder", staging,
                "-format", "UDZO", "-ov", dmg)
        artifacts.append(dmg)
    for artifact in artifacts:
        with artifact.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        artifact.with_name(artifact.name + ".sha256").write_text(f"{digest}  {artifact.name}\n")
        print(artifact)
    print("此构建未自动公证；公开分发须提供 Developer ID 签名并完成 Apple 公证。")


if __name__ == "__main__":
    main()
