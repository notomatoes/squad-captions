"""Release version shared by the running server and the Windows executable."""
from pathlib import Path

VERSION = "1.0.1"


if __name__ == "__main__":
    # Windows stores four numeric components alongside the display strings.
    major, minor, patch = map(int, VERSION.split("."))
    numbers = (major, minor, patch, 0)
    resource = f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),
    kids=[
        StringFileInfo([StringTable('080404B0', [
            StringStruct('FileDescription', '小队字幕'),
            StringStruct('ProductName', '小队字幕'),
            StringStruct('OriginalFilename', 'SquadCaptions.exe'),
            StringStruct('FileVersion', '{VERSION}'),
            StringStruct('ProductVersion', '{VERSION}')
        ])]),
        VarFileInfo([VarStruct('Translation', [2052, 1200])])
    ]
)"""
    path = Path("build/windows-version.txt")
    path.parent.mkdir(exist_ok=True)
    path.write_text(resource, encoding="utf-8")
