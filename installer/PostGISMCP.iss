; PostGIS MCP for pgAdmin — Inno Setup 6 Installer Script
; Produces dist\PostGISMCP-Setup.exe

#define MyAppName "PostGIS MCP for pgAdmin"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "Belal Mahmoud - AI for Geospatial Data"
#define MyAppExeName "PostGISMCP-pgAdmin4.exe"
#define RepoRoot ".."

[Setup]
AppId={{8E3D9A6C-7C4E-4B18-9A14-4C9E55F8B201}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\PostGIS MCP
DefaultGroupName=PostGIS MCP for pgAdmin
DisableProgramGroupPage=yes
LicenseFile={#RepoRoot}\docs\THIRD_PARTY_LICENSES.md
OutputDir={#RepoRoot}\dist
OutputBaseFilename=PostGISMCP-Setup
Compression=lzma2/fast
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
UninstallDisplayIcon={app}\pgadmin4\runtime\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut for PostGIS MCP (pgAdmin 4)"; GroupDescription: "Shortcuts:"
Name: "configure_antigravity"; Description: "Automatically configure &Antigravity mcp_config.json (keeps existing servers & creates backup)"; GroupDescription: "Antigravity Integration:"

[Files]
; Self-contained MCP Server & Geospatial Engine (PyInstaller bundle)
Source: "{#RepoRoot}\dist\staged_mcp\postgis-mcp-server\*"; DestDir: "{app}\mcp-server"; Flags: ignoreversion recursesubdirs createallsubdirs

; Self-contained Custom pgAdmin 4 Runtime with PostGIS MCP Module
Source: "{#RepoRoot}\dist\staged_pgadmin\*"; DestDir: "{app}\pgadmin4"; Flags: ignoreversion recursesubdirs createallsubdirs

; Sample Geospatial Data & Documentation
Source: "{#RepoRoot}\sample_data\*"; DestDir: "{app}\sample_data"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\docs\*"; DestDir: "{app}\docs"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\PostGIS MCP (pgAdmin 4)"; Filename: "{app}\pgadmin4\runtime\{#MyAppExeName}"; WorkingDir: "{app}\pgadmin4\runtime"
Name: "{group}\User Guide (Arabic)"; Filename: "{app}\docs\GUIDE_AR.md"
Name: "{group}\Uninstall PostGIS MCP"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PostGIS MCP (pgAdmin 4)"; Filename: "{app}\pgadmin4\runtime\{#MyAppExeName}"; WorkingDir: "{app}\pgadmin4\runtime"; Tasks: desktopicon

[Run]
Filename: "{app}\mcp-server\postgis-mcp-server.exe"; Parameters: "--configure-antigravity --command-path ""{app}\mcp-server\postgis-mcp-server.exe"""; Flags: runhidden waituntilterminated; Tasks: configure_antigravity; StatusMsg: "Configuring Antigravity MCP..."
Filename: "{app}\pgadmin4\runtime\{#MyAppExeName}"; Description: "Launch PostGIS MCP (pgAdmin 4)"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\mcp-server\postgis-mcp-server.exe"; Parameters: "--remove-antigravity"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveAntigravityMcp"
