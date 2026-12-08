from pathlib import Path
from tuxgrid.desktop_entry import parse_desktop_entry


def test_parse_desktop_entry_basic(tmp_path: Path):
    f = tmp_path / "crewchief.desktop"
    f.write_text("""[Desktop Entry]
Type=Application
Name=Crew Chief V4
Exec=/opt/crewchief/CrewChiefV4.exe --minimize %u
Icon=crewchief
Path=/opt/crewchief
Terminal=false
""")
    res = parse_desktop_entry(f)
    assert res["name"] == "Crew Chief V4"
    assert res["executable"] == "/opt/crewchief/CrewChiefV4.exe"
    assert res["args"] == ["--minimize"]
    assert res["cwd"] == "/opt/crewchief"
    assert res["terminal"] is False
    assert res["icon"] == "crewchief"


def test_parse_desktop_entry_flatpak(tmp_path: Path):
    f = tmp_path / "discord.desktop"
    f.write_text("""[Desktop Entry]
Name=Discord
Exec=/usr/bin/flatpak run --branch=stable --arch=x86_64 --command=discord com.discordapp.Discord @@u %U @@
Icon=com.discordapp.Discord
Type=Application
""")
    res = parse_desktop_entry(f)
    assert res["name"] == "Discord"
    assert res["executable"] == "/usr/bin/flatpak"
    assert res["args"] == ["run", "--branch=stable", "--arch=x86_64", "--command=discord", "com.discordapp.Discord", "@@u", "@@"]


def test_parse_desktop_entry_multiple_sections(tmp_path: Path):
    f = tmp_path / "app.desktop"
    f.write_text("""# Some comment
[Desktop Entry]
Name=Main App
Exec=my-app -v

[Desktop Action NewWindow]
Name=New Window
Exec=my-app --new-window
""")
    res = parse_desktop_entry(f)
    assert res["name"] == "Main App"
    assert res["executable"] == "my-app"
    assert res["args"] == ["-v"]


def test_parse_desktop_entry_nonexistent():
    res = parse_desktop_entry("/path/does/not/exist/foo.desktop")
    assert res["name"] == ""
    assert res["executable"] == ""
    assert res["args"] == []


def test_parse_desktop_entry_with_env(tmp_path: Path):
    f = tmp_path / "tinypedal.desktop"
    f.write_text("""[Desktop Entry]
Type=Application
Name=TinyPedal
Comment=Overlay for Racing Simulator
Exec=env DESKTOPINTEGRATION=1 /home/user/AppImages/tinypedal.appimage --tray %u
Icon=tinypedal
Terminal=false
""")
    res = parse_desktop_entry(f)
    assert res["name"] == "TinyPedal"
    assert res["executable"] == "/home/user/AppImages/tinypedal.appimage"
    assert res["args"] == ["--tray"]
    assert res["env"] == {"DESKTOPINTEGRATION": "1"}
    assert res["comment"] == "Overlay for Racing Simulator"
    assert res["no_display"] is False


def test_parse_desktop_entry_wine_backslashes_and_quotes(tmp_path: Path):
    f = tmp_path / "simhub.desktop"
    f.write_text(r"""[Desktop Entry]
Name=SimHub
Exec=/var/home/pablo/linux-simracing-utils/bin/lsu-launch-wrapper "C:\\\\ProgramData\\\\Microsoft\\\\Windows\\\\Start Menu\\\\Programs\\\\SimHub\\\\SimHub.lnk"
Path=/var/home/pablo/linux-simracing-utils/pfx/drive_c/Program\sFiles\s(x86)/SimHub
Type=Application
""")
    res = parse_desktop_entry(f)
    assert res["name"] == "SimHub"
    assert res["executable"] == "/var/home/pablo/linux-simracing-utils/bin/lsu-launch-wrapper"
    assert res["args"] == [r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\SimHub\SimHub.lnk"]
    assert res["cwd"] == "/var/home/pablo/linux-simracing-utils/pfx/drive_c/Program Files (x86)/SimHub"


def test_discover_desktop_entries(tmp_path: Path):
    from tuxgrid.desktop_entry import discover_desktop_entries

    # Valid app 1
    (tmp_path / "tinypedal.desktop").write_text("""[Desktop Entry]
Type=Application
Name=TinyPedal
Exec=/opt/tinypedal/tinypedal.appimage
""")

    # Valid app 2 in a subfolder (e.g. Wine/Programs)
    sub = tmp_path / "wine" / "Programs" / "SimHub"
    sub.mkdir(parents=True)
    (sub / "SimHub.desktop").write_text("""[Desktop Entry]
Type=Application
Name=SimHub
Exec=/opt/simhub/SimHub.exe
Path=/opt/simhub
""")

    # App with NoDisplay=true (should be excluded)
    (tmp_path / "handler.desktop").write_text("""[Desktop Entry]
Type=Application
Name=URL Handler
Exec=/opt/handler
NoDisplay=true
""")

    # App with Hidden=true (should be excluded)
    (tmp_path / "hidden.desktop").write_text("""[Desktop Entry]
Type=Application
Name=Hidden App
Exec=/opt/hidden
Hidden=true
""")

    # Uninstaller (should be excluded)
    (sub / "Uninstall SimHub.desktop").write_text("""[Desktop Entry]
Type=Application
Name=Uninstall SimHub
Exec=/opt/simhub/uninstall.exe
""")

    # Entry with no Exec (should be excluded)
    (tmp_path / "no_exec.desktop").write_text("""[Desktop Entry]
Type=Application
Name=No Exec App
""")

    entries = discover_desktop_entries(tmp_path)
    assert len(entries) == 2
    # Alphabetical order: SimHub, TinyPedal
    assert entries[0]["name"] == "SimHub"
    assert entries[0]["executable"] == "/opt/simhub/SimHub.exe"
    assert entries[0]["cwd"] == "/opt/simhub"
    assert entries[1]["name"] == "TinyPedal"
    assert entries[1]["executable"] == "/opt/tinypedal/tinypedal.appimage"

