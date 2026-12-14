; SPX-Setup.exe - builds with:  py tools\make_setup.py   (needs Inno Setup 6)
; The setup only delivers the files (dist\SPX\ = SPX.exe + _internal) into the per-user program folder and
; then hands over to "SPX.exe --install", which makes the shortcuts, the Apps list entry and the tasks exactly
; like every SPX before it. So uninstalling stays SPX's own (Apps list / About -> Uninstall SPX).

#ifndef AppVersion
  #error Pass /DAppVersion=x.y.z (tools\make_setup.py does)
#endif

[Setup]
AppId=ElvaneSoftware.SPXClean
AppName=SPX Clean
AppVersion={#AppVersion}
AppVerName=SPX Clean {#AppVersion}
AppPublisher=Elvane Software
AppPublisherURL=https://spxclean.com
AppSupportURL=https://spxclean.com
AppUpdatesURL=https://spxclean.com
DefaultDirName={localappdata}\Programs\SPX
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
DisableReadyPage=yes
UsePreviousAppDir=no
PrivilegesRequired=lowest
Uninstallable=no
CreateUninstallRegKey=no
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no
SetupIconFile=..\spx.ico
WizardStyle=modern
WizardSizePercent=100
OutputDir=..\dist
OutputBaseFilename=SPX-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
VersionInfoVersion={#AppVersion}
VersionInfoCompany=Elvane Software
VersionInfoDescription=SPX Clean Setup
VersionInfoProductName=SPX Clean
VersionInfoProductVersion={#AppVersion}
VersionInfoCopyright=Elvane Software
ShowLanguageDialog=no
LanguageDetectionMethod=uilanguage

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ar"; MessagesFile: "compiler:Languages\Arabic.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "nl"; MessagesFile: "compiler:Languages\Dutch.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "ptbr"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"

[InstallDelete]
; files of the previous version that this one may no longer have
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\SPX\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Run]
Filename: "{app}\SPX.exe"; Parameters: "--install"; Flags: runhidden waituntilterminated
Filename: "{app}\SPX.exe"; Description: "{cm:LaunchProgram,SPX}"; Flags: nowait postinstall skipifsilent; Check: not IsUpdate
Filename: "{app}\SPX.exe"; Flags: nowait; Check: LaunchAfterUpdate

[Code]
{ How SPX updates itself:
  - SPX 2.11+ runs this setup with /VERYSILENT /SUPPRESSMSGBOXES /NORESTART (+ /LAUNCH to reopen SPX).
  - SPX 2.2 - 2.10 (one-file builds) start the downloaded file with "--update" (and nothing else).
    Then every page is skipped: the setup installs straight away (only a progress bar shows) and opens SPX. }
function HasParam(const Name: String): Boolean;
var
  i: Integer;
begin
  Result := False;
  for i := 1 to ParamCount do
    if CompareText(ParamStr(i), Name) = 0 then
      Result := True;
end;

function IsUpdate(): Boolean;
begin
  Result := HasParam('--update') or WizardSilent;
end;

function LaunchAfterUpdate(): Boolean;
begin
  Result := (HasParam('--update') and not HasParam('--quiet')) or (WizardSilent and HasParam('/LAUNCH'));
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := HasParam('--update');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  { Inno shows the Ready page even when every page is skipped: press Install (and later Finish) by itself.
    A posted click is handled once the window is up, unlike calling the button's OnClick here. }
  if HasParam('--update') and ((CurPageID = wpReady) or (CurPageID = wpFinished)) then
    PostMessage(WizardForm.NextButton.Handle, $00F5, 0, 0);       { BM_CLICK }
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
begin
  Result := '';
  { an update: close SPX if it is still open (it closes itself before starting the update; this is the safety net) }
  if IsUpdate() then
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM SPX.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
end;
