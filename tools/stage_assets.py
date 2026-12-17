"""Stage Disney launcher assets from toontown-launcher-resources (or local ToontownLauncher.app) into ui/assets/ and src-tauri/icons/."""

import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
ASSETS_OUT = os.path.join(REPO_ROOT, "ui", "assets")
ICONS_OUT = os.path.join(REPO_ROOT, "src-tauri", "icons")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif")
AUDIO_EXTS = (".wav",)
VIDEO_EXTS = (".mp4", ".webm")


def copy_tree_filtered(src_dir, dst_dir, exts):
    if not os.path.isdir(src_dir):
        return 0
    os.makedirs(dst_dir, exist_ok=True)
    count = 0
    for name in sorted(os.listdir(src_dir)):
        if name.lower().endswith(exts):
            shutil.copy2(os.path.join(src_dir, name), os.path.join(dst_dir, name))
            count += 1
    return count


def ensure_tauri_icons(resources_dir):
    os.makedirs(ICONS_OUT, exist_ok=True)
    icns_dst = os.path.join(ICONS_OUT, "icon.icns")
    for c in (
        os.path.join(resources_dir, "icons", "toontown_mac_icon.icns"),
        os.path.join(resources_dir, "toontown_mac_icon.icns"),
    ):
        if os.path.isfile(c):
            shutil.copy2(c, icns_dst)
            break

    png_dst = os.path.join(ICONS_OUT, "icon.png")
    ico_dst = os.path.join(ICONS_OUT, "icon.ico")
    for c in (
        os.path.join(resources_dir, "icons", "icon.png"),
        os.path.join(resources_dir, "icon.png"),
    ):
        if os.path.isfile(c):
            shutil.copy2(c, png_dst)
            break

    if os.path.isfile(icns_dst) and (not os.path.isfile(png_dst) or not os.path.isfile(ico_dst)):
        try:
            from PIL import Image
            img = Image.open(icns_dst).convert("RGBA")
            if not os.path.isfile(png_dst):
                img.resize((512, 512), Image.LANCZOS).save(png_dst, format="PNG")
            if not os.path.isfile(ico_dst):
                img.save(ico_dst, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
        except Exception as exc:
            print(f"warning: could not convert icon from icns ({exc})", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Stage launcher assets for Tauri build")
    parser.add_argument(
        "--resources-dir",
        default=os.environ.get("LAUNCHER_RESOURCES_DIR", ""),
        help="Path to toontown-launcher-resources checkout (or /Applications/ToontownLauncher.app/Contents/Resources)",
    )
    args = parser.parse_args()

    src = args.resources_dir
    if not src:
        app_res = "/Applications/ToontownLauncher.app/Contents/Resources"
        sibling = os.path.join(os.path.dirname(REPO_ROOT), "toontown-launcher-resources")
        if os.path.isdir(sibling):
            src = sibling
        elif os.path.isdir(app_res):
            src = app_res
        else:
            sys.exit("Could not locate toontown-launcher-resources; pass --resources-dir")

    src = os.path.abspath(src)
    img_src = os.path.join(src, "images") if os.path.isdir(os.path.join(src, "images")) else src
    aud_src = os.path.join(src, "audio") if os.path.isdir(os.path.join(src, "audio")) else src
    vid_src = os.path.join(src, "video") if os.path.isdir(os.path.join(src, "video")) else src

    imgs = copy_tree_filtered(img_src, os.path.join(ASSETS_OUT, "images"), IMAGE_EXTS)
    auds = copy_tree_filtered(aud_src, os.path.join(ASSETS_OUT, "audio"), AUDIO_EXTS)
    vids = copy_tree_filtered(vid_src, os.path.join(ASSETS_OUT, "video"), VIDEO_EXTS)
    ensure_tauri_icons(src)
    print(f"Staged {imgs} images, {auds} audio files, {vids} videos from {src}")


if __name__ == "__main__":
    main()
