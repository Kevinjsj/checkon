param(
    [string]$Root = "C:\projects\paper_company"
)

$ErrorActionPreference = "Stop"

function Write-Section {
    param([string]$Title)

    Write-Host ""
    Write-Host "=== $Title ===" -ForegroundColor Cyan
}

function Write-Result {
    param(
        [string]$Name,
        [bool]$Passed,
        [string]$Detail
    )

    $Label = if ($Passed) { "OK" } else { "CHECK" }
    $Color = if ($Passed) { "Green" } else { "Yellow" }

    Write-Host "[$Label] $Name : $Detail" -ForegroundColor $Color
}

Write-Section "Project"

if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
    Write-Host "[ERROR] Project directory not found: $Root" -ForegroundColor Red
    exit 1
}

$Root = (Resolve-Path -LiteralPath $Root).Path

Write-Host "Root: $Root"
Write-Host "PowerShell: $($PSVersionTable.PSVersion)"

$Paths = @(
    "scripts",
    "src\paper_company",
    "data\legal_raw",
    "configs\roles",
    "workspaces\00operations",
    "workspaces\01legal-data",
    "pyproject.toml",
    ".env.example"
)

foreach ($RelativePath in $Paths) {
    $FullPath = Join-Path $Root $RelativePath
    $Exists = Test-Path -LiteralPath $FullPath

    Write-Result $RelativePath $Exists $FullPath
}

Write-Section "Python command discovery"

foreach ($CommandName in @("py", "python", "python3", "uv")) {
    $Command = Get-Command $CommandName -ErrorAction SilentlyContinue |
        Select-Object -First 1

    if ($null -ne $Command) {
        Write-Host "$CommandName : $($Command.Source)"
    }
    else {
        Write-Host "$CommandName : not found"
    }
}

Write-Section "Virtual environment"

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

Write-Result `
    "Project .venv" `
    (Test-Path -LiteralPath $VenvPython -PathType Leaf) `
    $VenvPython

if ($env:VIRTUAL_ENV) {
    Write-Host "Activated environment: $env:VIRTUAL_ENV"
}
else {
    Write-Host "Activated environment: none"
}

$PythonExe = $null
$PythonPrefix = @()
$Selection = $null

if (Test-Path -LiteralPath $VenvPython -PathType Leaf) {
    $PythonExe = $VenvPython
    $Selection = "project .venv"
}
elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonExe = "py"
    $PythonPrefix = @("-3")
    $Selection = "Python launcher"
}
elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonExe = "python"
    $Selection = "PATH python"
}
elseif (Get-Command python3 -ErrorAction SilentlyContinue) {
    $PythonExe = "python3"
    $Selection = "PATH python3"
}
else {
    Write-Host "[ERROR] No Python command found." -ForegroundColor Red
    exit 1
}

Write-Host "Selected: $Selection"

Write-Section "Python runtime and packages"

$PythonCode = @'
import importlib.metadata as metadata
import importlib.util
import json
import os
import platform
import struct
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()

def check(name, passed, detail):
    label = "OK" if passed else "CHECK"
    print(f"[{label}] {name}: {detail}")

print(f"Executable: {sys.executable}")
print(f"Version: {platform.python_version()}")
print(f"Architecture: {struct.calcsize('P') * 8}-bit")
print(f"Platform: {platform.platform()}")

in_venv = sys.prefix != sys.base_prefix
expected_venv = root / ".venv"

check("Virtual environment in use", in_venv, sys.prefix)
check(
    "Project virtual environment",
    Path(sys.prefix).resolve() == expected_venv.resolve(),
    str(expected_venv),
)

check(
    "Python baseline",
    sys.version_info >= (3, 11),
    "Initial project baseline: Python 3.11+; exact dependency compatibility not tested",
)

check(
    "64-bit Python",
    struct.calcsize("P") * 8 == 64,
    f"{struct.calcsize('P') * 8}-bit",
)

for name in ("ssl", "sqlite3", "venv"):
    try:
        available = importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        available = False
    check(f"Standard module {name}", available, "found" if available else "missing")

print("\n--- Installed package metadata ---")

packages = [
    ("fastapi", True),
    ("uvicorn", True),
    ("pydantic", True),
    ("pydantic-settings", True),
    ("SQLAlchemy", True),
    ("psycopg", True),
    ("alembic", True),
    ("httpx", True),
    ("PyYAML", True),
    ("langgraph", False),
    ("langgraph-checkpoint-postgres", False),
    ("ollama", False),
    ("google-genai", False),
    ("pytest", False),
    ("ruff", False),
    ("mypy", False),
]

missing_core = []

for package, core in packages:
    try:
        version = metadata.version(package)
        print(f"[OK] {package}: {version}")
    except metadata.PackageNotFoundError:
        kind = "core" if core else "later/dev"
        print(f"[MISSING] {package}: {kind}")
        if core:
            missing_core.append(package)

print("\n--- pip ---")

try:
    result = subprocess.run(
        [sys.executable, "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if result.returncode == 0:
        print(result.stdout.strip())
        print("\n--- Dependency consistency ---")
        dependency_check = subprocess.run(
            [sys.executable, "-m", "pip", "check"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        output = (
            dependency_check.stdout.strip()
            or dependency_check.stderr.strip()
            or "No output"
        )
        check("pip check", dependency_check.returncode == 0, output)
    else:
        print("[CHECK] pip unavailable; this may be intentional with uv.")
except (OSError, subprocess.TimeoutExpired) as exc:
    print(f"[CHECK] pip inspection failed: {type(exc).__name__}")

print("\n--- Project files ---")

pyproject = root / "pyproject.toml"

if pyproject.is_file():
    try:
        import tomllib
        parsed = tomllib.loads(pyproject.read_text(encoding="utf-8-sig"))
        project = parsed.get("project", {})
        print("[OK] pyproject.toml syntax")
        print(f"Project name: {project.get('name', '(not set)')}")
        print(f"Requires Python: {project.get('requires-python', '(not set)')}")
    except Exception as exc:
        print(f"[CHECK] pyproject.toml parse: {type(exc).__name__}")
else:
    print("[CHECK] pyproject.toml is missing.")

for filename in (".env", ".env.example"):
    path = root / filename
    print(f"{filename}: {'exists' if path.is_file() else 'missing'} (contents not read)")

package_init = root / "src" / "paper_company" / "__init__.py"
print(f"Package __init__.py: {'exists' if package_init.is_file() else 'missing'}")

print("\n--- Summary ---")
print(f"Missing core packages: {', '.join(missing_core) if missing_core else 'none'}")
print("Inspection only: no installation, deletion, database connection,")
print("external API call, or project application import was performed.")
'@

$PreviousEncoding = $env:PYTHONIOENCODING

try {
    $env:PYTHONIOENCODING = "utf-8"

    $PythonCode | & $PythonExe @PythonPrefix -B - $Root

    if ($LASTEXITCODE -ne 0) {
        throw "Python inspection failed with exit code $LASTEXITCODE."
    }
}
finally {
    $env:PYTHONIOENCODING = $PreviousEncoding
}

Write-Section "Finished"

Write-Host "No files were installed, changed, or deleted."
Write-Host "CHECK or MISSING entries may be expected before initial setup."