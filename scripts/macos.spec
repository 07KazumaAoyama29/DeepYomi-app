"""Build a Finder application. The default PyInstaller signature is ad hoc."""
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

sys.path.insert(0, SPECPATH)
from build_release import APP, ROOT, RESOURCES

version = (APP / "VERSION").read_text(encoding="utf-8").strip()
release, _, preview = version.partition("-preview.")
data, binaries, hidden = collect_all("keyring")
data += copy_metadata("keyring")
for name in ("certifi", "jsonschema_specifications"):
    data += collect_data_files(name)
data += [(str(APP / path), Path(path).parent.as_posix()) for path in RESOURCES]
a = Analysis([str(APP / "server.py")], pathex=[str(APP)], binaries=binaries,
             datas=data, hiddenimports=hidden)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="DeepYomi",
          console=False, upx=False, argv_emulation=False)
coll = COLLECT(exe, a.binaries, a.datas, name="DeepYomi", upx=False)
app = BUNDLE(coll, name="DeepYomi.app", icon=str(ROOT / "docs/DeepYomi-mascot.png"),
             bundle_identifier="com.akamafu.DeepYomi", version=release,
             info_plist={"CFBundleVersion": preview or "1", "CFBundleDisplayName": "DeepYomi",
                         "NSPrincipalClass": "NSApplication", "NSHighResolutionCapable": True})
