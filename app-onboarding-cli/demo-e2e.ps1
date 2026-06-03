<#
.SYNOPSIS
    App Onboarding CLI - Full E2E Demo on PPE Backend
.DESCRIPTION
    Runs the complete onboarding lifecycle:
    Login → Create → Configure (5 steps) → Upload Doc → Status → Rings → Gate Submit → Final Status
.EXAMPLE
    .\demo-e2e.ps1
    .\demo-e2e.ps1 -AppName "MyTestApp"
#>
param(
    [string]$AppName = "DemoApp-E2E-$(Get-Date -Format 'MMdd-HHmm')",
    [string]$ApiUrl = "https://substratedevcenterbackendppe.devx.trafficmanager.net"
)

$ErrorActionPreference = "Stop"
$env:NODE_TLS_REJECT_UNAUTHORIZED = '0'

# ── Helpers ──────────────────────────────────────────────
function Write-Step($num, $title) {
    Write-Host ""
    Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Cyan
    Write-Host "  Step ${num}: ${title}" -ForegroundColor Cyan
    Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Cyan
}

function Run-Cli {
    param([string[]]$CliArgs)
    $allArgs = $CliArgs + @("--non-interactive", "--api-url", $ApiUrl)
    $output = & npx tsx src/index.ts @allArgs 2>&1
    $output | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  ❌ FAILED (exit code $LASTEXITCODE)" -ForegroundColor Red
        return $null
    }
    return $output
}

# ── Banner ───────────────────────────────────────────────
Write-Host ""
Write-Host "╔══════════════════════════════════════════════════╗" -ForegroundColor Yellow
Write-Host "║   App Onboarding CLI — Full E2E Demo (PPE)      ║" -ForegroundColor Yellow
Write-Host "║   $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')                           ║" -ForegroundColor Yellow
Write-Host "║   Backend: $($ApiUrl.Substring(8,40))...  ║" -ForegroundColor Yellow
Write-Host "╚══════════════════════════════════════════════════╝" -ForegroundColor Yellow

# ── Step 1: Login ────────────────────────────────────────
Write-Step 1 "Login (Azure CLI)"
Run-Cli @("login")

# ── Step 2: Create Application ──────────────────────────
Write-Step 2 "Create Application ($AppName)"
$createOutput = Run-Cli @("create", $AppName, "--model", "B2", "--description", "Full E2E demo")
$idMatch = [regex]::Match(($createOutput -join "`n"), '([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})')
if (-not $idMatch.Success) {
    Write-Host "  ❌ Could not extract App ID from output" -ForegroundColor Red
    exit 1
}
$AppId = $idMatch.Value
Write-Host ""
Write-Host "  📌 App ID: $AppId" -ForegroundColor Green

# ── Step 3: Configure Basic Info ────────────────────────
Write-Step 3 "Configure Basic Info"
Run-Cli @("configure", "basic-info", $AppId, "--description", "E2E demo application", "--scenario", "Demo")

# ── Step 4: Configure Runtime ───────────────────────────
Write-Step 4 "Configure Runtime (B2)"
Run-Cli @("configure", "runtime", $AppId, "--model", "B2")

# ── Step 5: Configure Code Repo ─────────────────────────
Write-Step 5 "Configure Code Repository"
Run-Cli @("configure", "repo", $AppId, "--org", "o365exchange", "--project", "O365 Core", "--repo", "DevXApps")

# ── Step 6: Configure Team & Service ────────────────────
Write-Step 6 "Configure Team & Service (with FeatureTeamIdentity)"
$userEmail = (az account show --query "user.name" -o tsv 2>$null) ?? "v-xiyang3@microsoft.com"
Run-Cli @("configure", "team-service", $AppId,
    "--service-tree-id", "afd06ce5-e364-44d4-bbf0-4635ad6c785c",
    "--icm-team", "WORKIQ\Triage",
    "--feature-team", $userEmail)

# ── Step 7: Upload Design Document ──────────────────────
Write-Step 7 "Upload Design Document"

# Create a valid minimal .docx
$docPath = Join-Path $env:TEMP "demo-design-doc.docx"
if (Test-Path $docPath) { Remove-Item $docPath }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open($docPath, 'Create')

$files = @{
    '[Content_Types].xml' = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
    '_rels/.rels' = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    'word/document.xml' = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>App Onboarding CLI - E2E Demo Design Document</w:t></w:r></w:p></w:body></w:document>'
    'word/_rels/document.xml.rels' = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>'
}
foreach ($name in $files.Keys) {
    $entry = $zip.CreateEntry($name)
    $writer = New-Object System.IO.StreamWriter($entry.Open())
    $writer.Write($files[$name])
    $writer.Close()
}
$zip.Dispose()
Write-Host "  📄 Created: $docPath ($(Get-Item $docPath | Select-Object -ExpandProperty Length) bytes)"

Run-Cli @("upload-doc", $AppId, "--file", $docPath)

# ── Step 8: Check Status (5/5 setup) ────────────────────
Write-Step 8 "Check Status (expect 5/5 setup complete)"
Run-Cli @("status", $AppId)

# ── Step 9: View Ring Topology ──────────────────────────
Write-Step 9 "View Ring Topology"
Run-Cli @("rings", $AppId)

# ── Step 10: Submit All SDFV2 Gates ─────────────────────
Write-Step 10 "Submit Gates for SDFV2"

Write-Host "  → DesignReview" -ForegroundColor DarkGray
Run-Cli @("gate", "submit", $AppId, "--ring", "SDFV2", "--gate", "DesignReview",
    "--url", "https://review.example.com/design-review")

Write-Host "  → SecurityReview" -ForegroundColor DarkGray
Run-Cli @("gate", "submit", $AppId, "--ring", "SDFV2", "--gate", "SecurityReview",
    "--url", "https://review.example.com/security-review")

Write-Host "  → PrivacyReview" -ForegroundColor DarkGray
Run-Cli @("gate", "submit", $AppId, "--ring", "SDFV2", "--gate", "PrivacyReview",
    "--url", "https://review.example.com/privacy-review")

Write-Host "  → NetworkReview" -ForegroundColor DarkGray
Run-Cli @("gate", "submit", $AppId, "--gate", "NetworkReview",
    "--virtual-directory", "/api/$($AppName.ToLower())", "--access-internet")

# ── Step 11: Final Status ───────────────────────────────
Write-Step 11 "Final Status"
Run-Cli @("status", $AppId)

# ── Cleanup ─────────────────────────────────────────────
Remove-Item $docPath -ErrorAction SilentlyContinue

# ── Summary ─────────────────────────────────────────────
Write-Host ""
Write-Host "╔══════════════════════════════════════════════════╗" -ForegroundColor Green
Write-Host "║   ✅ E2E Demo Complete!                          ║" -ForegroundColor Green
Write-Host "║                                                  ║" -ForegroundColor Green
Write-Host "║   App:   $($AppName.PadRight(40))║" -ForegroundColor Green
Write-Host "║   ID:    $($AppId.PadRight(40))║" -ForegroundColor Green
Write-Host "║   Steps: 11/11 executed                          ║" -ForegroundColor Green
Write-Host "║                                                  ║" -ForegroundColor Green
Write-Host "║   login → create → configure(5) → upload-doc    ║" -ForegroundColor Green
Write-Host "║   → status → rings → gate-submit(4) → status    ║" -ForegroundColor Green
Write-Host "╚══════════════════════════════════════════════════╝" -ForegroundColor Green
