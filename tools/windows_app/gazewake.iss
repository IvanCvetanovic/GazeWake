; GazeWake for Windows: the installer definition (Inno Setup 7). Plain text, ASCII only, no program code section, so that a person can read all of it.
;
; It is compiled by tools/make_windows_app.py (see docs/WINDOWS_APP.md and CONTRIBUTING.md), which hands over these defines:
;   Version      the number of gazewake/__init__.py, for example 0.14.0
;   StageDir     the folder that holds python\, app\, licenses\ and GazeWake.ico (made by the same tool; never committed)
;   OutDir       the folder for the installer
;   SignCommand  optional: when it is defined the tool also hands ISCC a sign tool called gazewake (environment variable GAZEWAKE_SIGN_COMMAND);
;                nothing is signed unless the owner supplies a certificate and a command
; tests/test_windows_app.py reads this file and checks it against the constants of tools/make_windows_app.py: change both together.
;
; What it does: installs for ONE person, without administrator rights, into the folder GazeWake of the Programs folder in that person's AppData\Local folder:
;   python\    the signed embeddable CPython of python.org, with its Tcl/Tk pieces (so the small window works); no pip, no third-party package
;   app\       the GazeWake program, the same files as the release zip holds
;   licenses\  the licence texts of what is bundled
; The program writes nothing here while it runs (it starts with -B, so no bytecode cache). The notes and settings of a person stay in the GazeWake folder of
; AppData\Local and are never touched by this installer or by the uninstaller.

#ifndef Version
  #error Version is not defined. Build with tools/make_windows_app.py.
#endif
#ifndef StageDir
  #error StageDir is not defined. Build with tools/make_windows_app.py.
#endif
#ifndef OutDir
  #error OutDir is not defined. Build with tools/make_windows_app.py.
#endif

[Setup]
; A plain string, not a GUID (the data check of the repository refuses UUIDs in text). Inno names the uninstall entry "<AppId>_is1".
AppId=GazeWake.Windows.App
AppName=GazeWake
AppVersion={#Version}
VersionInfoVersion={#Version}
; With PrivilegesRequired=lowest {autopf} is the per-user Programs folder: no administrator, no prompt of the user account control.
PrivilegesRequired=lowest
DefaultDirName={autopf}\GazeWake
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
SourceDir={#StageDir}
OutputDir={#OutDir}
OutputBaseFilename=GazeWake-{#Version}-Setup
SetupIconFile=GazeWake.ico
UninstallDisplayName=GazeWake
UninstallDisplayIcon={app}\GazeWake.ico
; The running program holds a mutex of this name, so that Setup asks to close it first.
AppMutex=GazeWakeApp
CloseApplications=yes
RestartApplications=no
#ifdef SignCommand
; Only when the owner supplies a signing command: the installer and the uninstaller are signed with it. Nothing is signed otherwise.
SignTool=gazewake
SignedUninstaller=yes
#endif

[Messages]
UninstalledAll=%1 was removed from this PC.%n%nYour notes and settings were left in place: they are in the folder GazeWake inside your AppData\Local folder. Delete that folder by hand if you do not want to keep them.

[Tasks]
Name: "desktopicon"; Description: "Put a GazeWake shortcut on the desktop"; GroupDescription: "Shortcuts:"

[Files]
Source: "python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "GazeWake.ico"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; Our own two folders only: so that an upgrade leaves no stale file behind. Never anything else, and never the notes folder of the person.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[UninstallDelete]
; The same two folders, so that a stray file is removed too. Never anything else, and never the notes folder of the person.
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{autoprograms}\GazeWake\GazeWake"; Filename: "{app}\python\pythonw.exe"; Parameters: "-B -X utf8 -m gazewake.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\GazeWake.ico"; AppUserModelID: "GazeWake.Viewer"
Name: "{autoprograms}\GazeWake\GazeWake - choose data folder"; Filename: "{app}\python\pythonw.exe"; Parameters: "-B -X utf8 -m gazewake.desktop --choose-folder"; WorkingDir: "{app}"; IconFilename: "{app}\GazeWake.ico"; AppUserModelID: "GazeWake.Viewer"
Name: "{autoprograms}\GazeWake\Uninstall GazeWake"; Filename: "{uninstallexe}"
Name: "{autodesktop}\GazeWake"; Filename: "{app}\python\pythonw.exe"; Parameters: "-B -X utf8 -m gazewake.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\GazeWake.ico"; AppUserModelID: "GazeWake.Viewer"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-B -X utf8 -m gazewake.desktop"; WorkingDir: "{app}"; Description: "Start GazeWake now"; Flags: postinstall nowait skipifsilent
