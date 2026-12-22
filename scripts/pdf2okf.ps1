# Finds Python 3.11+ and starts the plugin launcher. Usage: pdf2okf.ps1 [--data DIR] <pdf2okf arguments>
# No param() block: PowerShell would then claim arguments such as -o for itself.
$launcher = Join-Path $PSScriptRoot 'launcher.py'
$check = 'import sys; sys.exit(sys.version_info < (3, 11))'

# Windows PowerShell drops empty arguments and loses embedded quotes when calling programs.
$arguments = @($args | ForEach-Object {
    $text = [string]$_
    if ($PSVersionTable.PSVersion.Major -lt 7) { $text = $text -replace '(\\*)"', '$1$1\"' }
    $text
})

if ($env:PDF2OKF_PYTHON) {
    & $env:PDF2OKF_PYTHON $launcher @arguments
    exit $LASTEXITCODE
}
# Each candidate is run, not just located: "python3" may be a Microsoft Store placeholder.
foreach ($candidate in 'python', 'python3', 'py') {
    if (-not (Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue)) { continue }
    & $candidate -c $check 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
        & $candidate $launcher @arguments
        exit $LASTEXITCODE
    }
}
[Console]::Error.WriteLine('Error: PDF2OKF needs Python 3.11 or newer, and none was found.')
[Console]::Error.WriteLine('Hint: Install it from https://www.python.org/downloads/ or set PDF2OKF_PYTHON to the executable.')
exit 3
