import os
import sys
import zipfile
import shutil
from pathlib import Path


def clean_runtime(root: str = ".", *, cache_only: bool = False):
    """
    遞迴清理 root 底下不需要隨程式出貨的內容。

    cache_only=True 只刪 *.pyc / *.pyo / __pycache__（打包前的快取清理）。
    cache_only=False 另外刪 tests / test / docs / examples、*.dist-info / *.egg-info
    與 *.pyd.manifest（部署 runtime 的瘦身，等同舊的 clean.py）。
    """
    root_path = Path(root)
    if not root_path.is_dir():
        raise SystemExit(f"目錄不存在: {root_path.resolve()}")

    if cache_only:
        remove_dirs = {"__pycache__"}
        remove_dir_suffixes = ()
        remove_file_suffixes = (".pyc", ".pyo")
    else:
        remove_dirs = {"__pycache__", "tests", "test", "docs", "examples"}
        remove_dir_suffixes = (".dist-info", ".egg-info")
        remove_file_suffixes = (".pyc", ".pyo", ".pyd.manifest")

    removed_files = 0
    removed_dirs = 0

    print(f"清理{'快取' if cache_only else ' runtime'}: {root_path.resolve()} ...")

    for dirpath, dirnames, filenames in os.walk(root_path):
        current = Path(dirpath)

        # 先砍目標目錄，並從待走訪清單移除（免得走進已刪除的樹）
        for name in list(dirnames):
            if name in remove_dirs or name.lower().endswith(remove_dir_suffixes):
                shutil.rmtree(current / name, ignore_errors=True)
                dirnames.remove(name)
                removed_dirs += 1

        for name in filenames:
            if name.lower().endswith(remove_file_suffixes):
                try:
                    (current / name).unlink()
                    removed_files += 1
                except OSError:
                    pass

    print(f"完成！移除 {removed_files} 個檔案、{removed_dirs} 個目錄。")


def clean_cache(root: str = "."):
    """只清 Python 快取（舊 clean_cache.bat 的行為）。"""
    clean_runtime(root, cache_only=True)


def package_site_packages(src_dir: str, out_zip_path: str, out_ext_dir: str):
    """
    將 site-packages 打包。純 Python 套件放入 ZIP，含 .pyd/.dll 的套件放到外部目錄。
    """
    src_path = Path(src_dir)
    out_zip = Path(out_zip_path)
    out_ext = Path(out_ext_dir)
    
    # 建立輸出目錄
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    out_ext.mkdir(parents=True, exist_ok=True)
    
    # 定義副檔名與排除清單
    binary_exts = {'.pyd', '.dll', '.so'}
    exclude_dirs = {'__pycache__'}
    exclude_suffixes = {'.dist-info', '.egg-info'}

    print("開始分析與打包...")
    
    with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for item in src_path.iterdir():
            # 排除不必要的 Metadata 與快取
            if item.name in exclude_dirs or any(item.name.endswith(ext) for ext in exclude_suffixes):
                continue
                
            if item.is_file():
                if item.suffix.lower() in binary_exts:
                    # 頂層的獨立二進位檔直接複製到外部
                    dest_file = out_ext / item.name
                    shutil.copy2(item, dest_file)
                    print(f"[外部] 獨立二進位: {item.name}")
                else:
                    # 頂層其他檔案 (如 .py) 加入 zip
                    zf.write(item, arcname=item.name)
                    print(f"[ZIP ] 頂層模組:   {item.name}")
                    
            elif item.is_dir():
                # 檢查此套件目錄內是否含有二進位檔
                has_binary = False
                for root, _, files in os.walk(item):
                    if any(Path(f).suffix.lower() in binary_exts for f in files):
                        has_binary = True
                        break
                
                if has_binary:
                    # 有二進位檔，整個目錄複製到外部 (例如 PySide6, pandas 等)
                    dest_dir = out_ext / item.name
                    if dest_dir.exists():
                        shutil.rmtree(dest_dir)
                    # 複製目錄，並略過 __pycache__
                    shutil.copytree(item, dest_dir, ignore=shutil.ignore_patterns('__pycache__'))
                    print(f"[外部] 含二進位檔: {item.name}/")
                else:
                    # 純 Python 套件，加入 zip 內
                    for root, dirs, files in os.walk(item):
                        # 忽略 __pycache__ 目錄以防不必要的肥大
                        dirs[:] = [d for d in dirs if d not in exclude_dirs]
                        current_dir = Path(root)
                        rel_dir = current_dir.relative_to(src_path)
                        
                        for f in files:
                            file_path = current_dir / f
                            # 在 ZIP 內的路徑 (使用 POSIX 的正斜線)
                            arc_name = (rel_dir / f).as_posix()
                            zf.write(file_path, arcname=arc_name)
                    print(f"[ZIP ] 純Python套件: {item.name}/")

    print(f"\n✅ 打包完成！")
    print(f"📦 ZIP  檔案位置: {out_zip}")
    print(f"📁 外部擴充套件位置: {out_ext}")


# 將這裡指向你要打包的 site-packages 目錄
SOURCE_SITE_PACKAGES = r"runtime\Lib\site-packages"

# 輸出的 Zip 檔案名稱
OUTPUT_ZIP = r"runtime_out\Lib\Lib.zip"

# 含 dll/pyd 的套件要放置的外部目錄 (通常與 zip 放同一層)
OUTPUT_EXT_DIR = r"runtime_out\Lib\site-packages"


if __name__ == "__main__":
    # python build.py clean [--runtime] [目錄]
    #   clean            只清 *.pyc / *.pyo / __pycache__（等同舊 clean_cache.bat）
    #   clean --runtime  另外清 tests/docs/examples、*.dist-info、*.pyd.manifest
    #                    （等同舊 clean.py）；省略目錄時兩者都預設目前目錄
    if len(sys.argv) > 1 and sys.argv[1] == "clean":
        rest = sys.argv[2:]
        cache_only = "--runtime" not in rest
        paths = [a for a in rest if a != "--runtime"]
        target = paths[0] if paths else "."
        clean_runtime(target, cache_only=cache_only)
        if sys.stdin and sys.stdin.isatty():
            try:
                input("按 Enter 結束...")
            except (EOFError, OSError):
                pass  # 非互動環境（pipe / 重導向）不卡住
        sys.exit(0)

    clean_cache(SOURCE_SITE_PACKAGES)
    package_site_packages(SOURCE_SITE_PACKAGES, OUTPUT_ZIP, OUTPUT_EXT_DIR)
