# Build x64 with MSVC (Visual Studio 2022). Output: build\Standoff2TradeBot.exe
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$vcvars = 'C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat'
$env:PATH = "C:\Program Files (x86)\Microsoft Visual Studio\Installer;$env:PATH"
New-Item -ItemType Directory -Force "$root\build" | Out-Null
$src = "$root\Standoff2TradeBot\main.cpp"
cmd /c "`"$vcvars`" >nul && cl /nologo /utf-8 /EHsc /O2 /std:c++17 /W3 `"$src`" /Fo`"$root\build\\`" /Fe`"$root\build\Standoff2TradeBot.exe`" user32.lib"
if ($LASTEXITCODE -ne 0) { throw "Build failed ($LASTEXITCODE)" }
Write-Host "OK: $root\build\Standoff2TradeBot.exe"
