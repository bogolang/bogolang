; The installer of Bogolang for Windows (DESIGN.md 40.5), for Inno Setup.
; tools/build_installer.py fills in the words between @ signs and runs the Inno Setup compiler.
; It installs for the current user only: no administrator right is asked.

[Setup]
AppId={{6C0B3B4E-5B0A-4E0D-9C57-B0606C4E2027}
AppName=Bogolang
AppVersion=@VERSION@
AppVerName=Bogolang @VERSION@
AppPublisher=BOGO Bernard
DefaultDirName={localappdata}\Bogolang
DisableDirPage=yes
DefaultGroupName=Bogolang
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=@OUT@
OutputBaseFilename=bogolang-@VERSION@-windows-x64
SetupIconFile=@ICON@
UninstallDisplayIcon={app}\bin\bogo.exe
UninstallDisplayName=Bogolang @VERSION@
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesEnvironment=yes
CloseApplicationsFilter=*.*

[Tasks]
Name: "desktopicon"; Description: "Put a Bogolang Shell icon on the desktop"; Flags: unchecked

[InstallDelete]
; an older Bogolang in the same place: its files must not stay mixed with the new ones
Type: filesandordirs; Name: "{app}\engine"
Type: filesandordirs; Name: "{app}\bin"
; the pages, the examples and the extension file of the older one: a page or an example it no
; longer has, or an older extension file, must not stay beside the new ones
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\examples"
Type: filesandordirs; Name: "{app}\editors"
; these two were in Bogolang up to 2026-11-19, when it still compiled: an older one may have left them
Type: filesandordirs; Name: "{app}\winlibs"
Type: filesandordirs; Name: "{app}\zig-cache"
Type: filesandordirs; Name: "{app}\LICENSES"

[Files]
Source: "@STAGE@\*"; DestDir: "{app}"; Excludes: "__pycache__,zig-cache"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\Bogolang Shell"; Filename: "{app}\bin\bogo.exe"; Parameters: "shell"; WorkingDir: "{userdocs}"; IconFilename: "{app}\bin\bogo.exe"; Comment: "The shell of Bogolang"
Name: "{group}\Bogolang Terminal"; Filename: "{cmd}"; Parameters: "/k ""set ""PATH={app}\bin;%PATH%"" && bogo --help"""; WorkingDir: "{userdocs}"; IconFilename: "{app}\bin\bogo.exe"; Comment: "A terminal with the command bogo ready"
Name: "{userdesktop}\Bogolang Shell"; Filename: "{app}\bin\bogo.exe"; Parameters: "shell"; WorkingDir: "{userdocs}"; IconFilename: "{app}\bin\bogo.exe"; Tasks: desktopicon

[UninstallDelete]
; what Bogolang wrote into its own folder while it was used. Projects, stored logins and
; the folder .bogolang of the user are left alone.
Type: filesandordirs; Name: "{app}"

[Code]
// The folder of the command goes on the PATH of the user, once, and leaves it again on removal.

function WithoutBin(Path, Bin: string): string;
var
  Rest, Part: string;
  P: Integer;
begin
  Result := '';
  Rest := Path;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then
    begin
      Part := Rest;
      Rest := '';
    end
    else
    begin
      Part := Copy(Rest, 1, P - 1);
      Rest := Copy(Rest, P + 1, Length(Rest));
    end;
    if (Part <> '') and (CompareText(Part, Bin) <> 0) then
    begin
      if Result <> '' then
        Result := Result + ';';
      Result := Result + Part;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Path, Bin: string;
begin
  if CurStep = ssPostInstall then
  begin
    Bin := ExpandConstant('{app}\bin');
    if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path) then
      Path := '';
    Path := WithoutBin(Path, Bin);
    if Path <> '' then
      Path := Path + ';';
    RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path + Bin);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Path: string;
begin
  if CurUninstallStep = usPostUninstall then
    if RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', Path) then
      RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', WithoutBin(Path, ExpandConstant('{app}\bin')));
end;
