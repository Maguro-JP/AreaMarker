; AreaMarker インストーラー (Inno Setup 6 用)
;
; 使い方:
;   PyInstaller のビルド成果物 (dist\AreaMarker\ 一式) がある状態で、
;   リポジトリのルートから次のようにコンパイルする。
;     ISCC.exe /DMyAppVersion=1.3.0 installer\areamarker.iss
;   成果物は dist-installer\AreaMarker-Setup-<版>.exe になる。
;
; 版番号はワークフロー (release-windows.yml) がパッケージの
; __version__ を読んで /DMyAppVersion で渡すのが正本。
; 未指定のときの既定値は下の #ifndef 側で、版を上げたら
; ここも合わせて直すこと。
;
; Setup の入口は --installed を渡す。起動ユーザーの LOCALAPPDATA で
; 設定と出力を扱い、旧設定があれば元を変更せず新しい保存先へ引き継ぐ。
; ZIP 版と --config 指定時は従来どおり。
;
; スタートアップの登録 (Run キーの値 AreaMarker) は、利用者が設定画面で
; オンにしたときにアプリが書く。Setup は作らず、アンインストールのときに
; このインストール先を指す値だけを消す (下の [Code])。

#define MyAppName "AreaMarker"
#ifndef MyAppVersion
  #define MyAppVersion "1.3.0"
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
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Parameters: "--installed"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Parameters: "--installed"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Parameters: "--installed"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
const
  RunSubkey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunValue = 'AreaMarker';

{ アンインストーラーは管理者として動くため、HKCU は AreaMarker を使っていた
  利用者のものとは限らない。サインイン中の利用者が並ぶ HKEY_USERS を順に見る。
  別の場所の ZIP 版を指す値は、その AreaMarker がまだ使うので残す。 }
procedure RemoveStartupValues;
var
  Users: TArrayOfString;
  Command, Exe, Key: String;
  I: Integer;
begin
  if not RegGetSubkeyNames(HKEY_USERS, '', Users) then
    Exit;
  Exe := '"' + ExpandConstant('{app}\{#MyAppExeName}') + '"';
  for I := 0 to GetArrayLength(Users) - 1 do
  begin
    Key := Users[I] + '\' + RunSubkey;
    if RegQueryStringValue(HKEY_USERS, Key, RunValue, Command) and
       (CompareText(Copy(Command, 1, Length(Exe)), Exe) = 0) then
      RegDeleteValue(HKEY_USERS, Key, RunValue);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveStartupValues;
end;
