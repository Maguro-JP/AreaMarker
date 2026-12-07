; AreaMarker インストーラー (Inno Setup 6 用)
;
; 使い方:
;   PyInstaller のビルド成果物 (dist\AreaMarker\ 一式) がある状態で、
;   リポジトリのルートから次のようにコンパイルする。
;     ISCC.exe /DMyAppVersion=1.1.0 installer\areamarker.iss
;   成果物は dist-installer\AreaMarker-Setup-<版>.exe になる。
;
; 版番号はワークフロー (release-windows.yml) がパッケージの
; __version__ を読んで /DMyAppVersion で渡すのが正本。
; 未指定のときの既定値は下の #ifndef 側で、版を上げたら
; ここも合わせて直すこと。
;
; 中身は zip 版 (AreaMarker-<tag>-windows.zip) と同じ PyInstaller の
; onedir 一式で、インストール先が Program Files になる点だけが違う。
; 設定ファイル areamarker.json はカレントディレクトリで探す作りの
; ため、設定の保存先はインストール先ではなく作業フォルダ側になる
; (zip 版で任意のフォルダに置いた場合と挙動が違う点に注意)。

#define MyAppName "AreaMarker"
#ifndef MyAppVersion
  #define MyAppVersion "1.1.0"
#endif
#define MyAppPublisher "Maguro-JP"
#define MyAppExeName "AreaMarker.exe"

[Setup]
AppId={{1A0BA022-31EF-442E-B881-D643BC4589E6}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist-installer
OutputBaseFilename=AreaMarker-Setup-{#MyAppVersion}
SetupIconFile=..\areamarker\assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\AreaMarker\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
