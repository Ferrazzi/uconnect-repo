$common = 'catalog.py', 'service.py', 'app.css', 'app.js', 'i18n.js', 'index.html'
$root = Split-Path -Parent $PSScriptRoot
foreach ($name in $common) {
    $source = Join-Path $root "uconnect-photos/hooks/$name"
    $target = Join-Path $root "uconnect-video/hooks/$name"
    Copy-Item -LiteralPath $source -Destination $target
}
