[Setup]
AppId={{B3587BA1-1EE7-41AC-A2A2-C24CA68A2F0C}
AppName=OmniWatch Monitor (Win7)
AppVersion={#AppVersion}
AppPublisher=OmniWatch
DefaultDirName={autopf}\OmniWatch Monitor Win7
DefaultGroupName=OmniWatch Monitor Win7
DisableProgramGroupPage=yes
MinVersion=6.1sp1
PrivilegesRequired=admin
OutputBaseFilename=OmniWatch-windows-win7-{#Architecture}-setup-v{#AppVersion}
Compression=lzma2
SolidCompression=yes
#if Architecture == "x64"
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif

[Languages]
Name: "chinesesimplified"; MessagesFile: "packaging\languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; Flags: unchecked

[Icons]
Name: "{group}\OmniWatch Monitor"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\monitor\pico_monitor.py"" --desktop"; WorkingDir: "{app}"
Name: "{autodesktop}\OmniWatch Monitor (Win7)"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\monitor\pico_monitor.py"" --desktop"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\monitor\pico_monitor.py"" --desktop"; WorkingDir: "{app}"; Description: "启动 OmniWatch Monitor"; Flags: nowait postinstall skipifsilent runascurrentuser
