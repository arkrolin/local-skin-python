$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $resources = Join-Path $PSScriptRoot 'resource'
    python -m PyInstaller --onefile --noconfirm --name skins_generator_python `
        --hide-console hide-early --exclude-module numpy --specpath build --add-data "$resources;resource" generate.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller exited with $LASTEXITCODE" }
} finally {
    Pop-Location
}
