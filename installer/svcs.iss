; installer/svcs.iss - Inno Setup script for the SVCS desktop installer (M2 TASK 2.4)
;
; Wraps the PyInstaller folder build (dist\SVCS\) into a single
; SVCS-Setup-<version>.exe that installs to Program Files, adds a Start Menu
; shortcut, launches the dashboard, and leaves user data in %APPDATA%\SVCS on
; uninstall.
;
; Build:  iscc installer\svcs.iss   (run AFTER  pyinstaller installer\svcs.spec)
;         -> dist\SVCS-Setup-<version>.exe
; Inno Setup is Windows-only and not in CI; build/test on Windows.
;
; The bundled FFmpeg (~243 MB, TASK 2.3) is a SEPARATE, optional component so a
; user who already has FFmpeg on PATH can skip it (the app's resolver falls back
; to PATH). The ONNX detector weights (~12 MB) stay in the main component.
;
; Author: Bloodawn (KheivenD), 2026-06-03 (TASK 2.4).

#define MyAppName "SVCS"
#define MyAppFullName "SVCS - Selective Video Compression System"
#define MyAppVersion "4.0.0"
#define MyAppPublisher "SVCS Project"
#define MyAppURL "https://github.com/Blood-Dawn/Video-compression_2026"
#define MyAppExeName "SVCS.exe"

[Setup]
ChangesAssociations=yes
; A stable AppId so upgrades replace the prior install (keep this GUID forever).
AppId={{8E2C1F4A-3B6D-4E2A-9C7F-5A1D0B2E6C44}
AppName={#MyAppName}
AppVerName={#MyAppFullName} {#MyAppVersion}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=SVCS-Setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
; Follows the Windows light or dark setting (Inno Setup 6.6 or newer).
WizardStyle=modern dynamic
; Folder-mode PyInstaller build is x64; install into the 64-bit Program Files.
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Writing to Program Files needs admin; the app itself runs as the user and
; writes its state to %APPDATA%\SVCS, so no elevation is needed at runtime.
PrivilegesRequired=admin
UninstallDisplayIcon={app}\{#MyAppExeName}
LicenseFile=..\LICENSE
; Branding (installer aesthetic pass): SVCS brand kit built from the same
; assets as the press release (amber/navy palette, camera-bracket mark).
SetupIconFile=svcs.ico
; Drawn at 2.5x so they stay sharp on high DPI screens.
WizardImageFile=wizard_banner.png
WizardSmallImageFile=wizard_small.png
; Dark mode reads its own settings; without them Setup shows stock art.
WizardImageFileDynamicDark=wizard_banner.png
WizardSmallImageFileDynamicDark=wizard_small.png
DisableWelcomePage=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel1=Welcome to SVCS
WelcomeLabel2=This installs [name/ver] on your computer.%n%nSVCS shrinks camera video and helps you search it for people and cars.
FinishedHeadingLabel=SVCS is ready
FinishedLabelNoIcons=SVCS is installed. It opens in your web browser.
FinishedLabel=SVCS is installed. It opens in your web browser, and you can find it in the Start menu as SVCS Dashboard.
ClickFinish=Click Finish to close Setup.

[Types]
Name: "full";    Description: "Everything (recommended)"
Name: "compact"; Description: "Smaller: use the FFmpeg already on this computer"
Name: "custom";  Description: "Choose what to install"; Flags: iscustom

[Components]
Name: "main";           Description: "SVCS app, object detector and plate reader (required)"; Types: full compact custom; Flags: fixed
Name: "ffmpeg";         Description: "Video tools (FFmpeg). Keep checked unless you already have FFmpeg."; Types: full
Name: "enhance_models"; Description: "Sharper picture enlarging (AI upscaling models)"; Types: full

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Everything EXCEPT the bundled FFmpeg and AI Super-Resolution models goes in
; the required "main" component.
Source: "..\dist\SVCS\*"; DestDir: "{app}"; \
    Excludes: "_internal\ffmpeg\*,_internal\models\*,\SVCS-Unlock.exe"; \
    Flags: ignoreversion recursesubdirs createallsubdirs; Components: main
; The .enc viewer is listed on its own (no skipifsourcedoesntexist) so ISCC
; fails loudly if build.ps1 did not produce it; the [Registry] .enc
; association below points at it.
Source: "..\dist\SVCS\SVCS-Unlock.exe"; DestDir: "{app}"; Flags: ignoreversion; Components: main
; The bundled FFmpeg is its own optional component.
Source: "..\dist\SVCS\_internal\ffmpeg\*"; DestDir: "{app}\_internal\ffmpeg"; \
    Flags: ignoreversion recursesubdirs createallsubdirs; Components: ffmpeg
; The bundled AI Super-Resolution model weights (ESPCN/FSRCNN/EDSR/LapSRN -
; see installer/svcs.spec for why RealESRGAN/RealESRNet aren't here) are their
; own optional component too, same reasoning as ffmpeg: skip it and the app
; still runs, just with plain bicubic upscaling instead of AI enhancement.
Source: "..\dist\SVCS\_internal\models\*"; DestDir: "{app}\_internal\models"; \
    Excludes: "\plates\*"; \
    Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist; Components: enhance_models
; The plate reader models ship with every install type: without them the
; reader has to download them.
Source: "..\dist\SVCS\_internal\models\plates\*"; DestDir: "{app}\_internal\models\plates"; \
    Flags: ignoreversion skipifsourcedoesntexist; Components: main

[InstallDelete]
; Over an older install, clear the bundled libraries first so files the new
; version no longer ships do not stay behind. Settings, the encryption key and
; videos live outside the program folder and are not touched.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsUpdate

[Registry]
; Double-clicking a .enc file opens the SVCS Unlock viewer (asks for the password or key file).
Root: HKA; Subkey: "Software\Classes\.enc"; ValueType: string; ValueData: "SVCS.EncryptedVideo"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\SVCS.EncryptedVideo"; ValueType: string; ValueData: "SVCS encrypted video"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\SVCS.EncryptedVideo\shell\open\command"; ValueType: string; ValueData: """{app}\SVCS-Unlock.exe"" ""%1"""

[Icons]
Name: "{group}\SVCS Dashboard"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\SVCS Dashboard"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,SVCS Dashboard}"; \
    Flags: nowait postinstall skipifsilent runasoriginaluser

; App data under %LOCALAPPDATA%\SVCS (Flask secret, CPU benchmarks, saved
; destination prefs) is preserved by default across uninstall/reinstall. As of
; FIX 2 the uninstaller OFFERS to remove it (opt-in prompt) so a user can clear
; it deliberately. Compressed videos live in the user-chosen output folder and
; are never touched by the uninstaller.

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8E2C1F4A-3B6D-4E2A-9C7F-5A1D0B2E6C44}_is1';

function InstalledVersion: String;
begin
  if not RegQueryStringValue(HKA, UninstallKey, 'DisplayVersion', Result) then
    Result := '';
end;

function IsUpdate: Boolean;
begin
  Result := InstalledVersion <> '';
end;

// An update says so on the first and last pages and on the install button.
procedure InitializeWizard;
begin
  if not IsUpdate then
    exit;
  if InstalledVersion = '{#MyAppVersion}' then
    WizardForm.WelcomeLabel1.Caption := 'Reinstall SVCS'
  else
    WizardForm.WelcomeLabel1.Caption := 'Update SVCS';
  WizardForm.WelcomeLabel2.Caption := 'SVCS ' + InstalledVersion + ' is already on this computer. ' +
    'Setup will replace it with {#MyAppVersion}.' + #13#10 + #13#10 +
    'Your settings, encryption key and videos are kept.' + #13#10 + #13#10 +
    'Click Next to continue.';
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if not IsUpdate then
    exit;
  if CurPageID = wpReady then
  begin
    WizardForm.NextButton.Caption := 'Update';
    WizardForm.PageNameLabel.Caption := 'Ready to Update';
    WizardForm.PageDescriptionLabel.Caption := 'Setup is now ready to update SVCS on your computer.';
    WizardForm.ReadyLabel.Caption := 'Click Update to continue, or click Back if you want to review or change any settings.';
  end;
  if CurPageID = wpFinished then
    WizardForm.FinishedHeadingLabel.Caption := 'SVCS is up to date';
end;

// Says on the last page before installing that this run updates the copy
// already on the computer.
function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := '';
  if IsUpdate then
    Result := 'SVCS ' + InstalledVersion + ' is already installed. This replaces it with {#MyAppVersion}.' + NewLine +
              'Your settings, encryption key and videos are kept.' + NewLine + NewLine;
  if MemoDirInfo <> '' then
    Result := Result + MemoDirInfo + NewLine + NewLine;
  if MemoTypeInfo <> '' then
    Result := Result + MemoTypeInfo + NewLine + NewLine;
  if MemoComponentsInfo <> '' then
    Result := Result + MemoComponentsInfo + NewLine + NewLine;
  if MemoTasksInfo <> '' then
    Result := Result + MemoTasksInfo + NewLine;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  AppDataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    AppDataDir := ExpandConstant('{localappdata}\SVCS');
    // A silent uninstall (winget uninstall, upgrade scripts) must never delete the
    // encryption key: without it every .enc clip is unrecoverable. Only an
    // interactive, explicit Yes removes app data.
    if (not UninstallSilent) and DirExists(AppDataDir) then
    begin
      if MsgBox('Also remove SVCS app data (settings, CPU benchmarks, encryption' + #13#10 +
                'key, and the saved output destination) from:' + #13#10 + AppDataDir + #13#10 + #13#10 +
                'Your compressed video files are stored separately and will NOT be' + #13#10 +
                'deleted. Remove app data?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        DelTree(AppDataDir, True, True, True);
      end;
    end;
  end;
end;
