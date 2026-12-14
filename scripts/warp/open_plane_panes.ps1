<#
.SYNOPSIS
    Deploys, validates, and launches the PLAN-E 4-pane Warp Terminal workspace.

.DESCRIPTION
    Windows PowerShell 5.1+ automation for Warp Terminal Tab Config (`plane_workspace.toml`).
    - Validates `scripts/warp/plane_workspace.toml` using Python 3.11+ `tomllib` and pane-tree checks.
    - Deploys to `%APPDATA%\warp\Warp\data\tab_configs\plane_workspace.toml` with SHA-256 verification.
    - Supports `-Launch` (`warp://tab_config/plane_workspace?new_window=true`), `-Verify`, and `-UseWarpCtrl`.
#>

[CmdletBinding()]
param(
    [switch]$Launch,
    [switch]$Verify,
    [switch]$UseWarpCtrl
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$SourceToml = Join-Path $PSScriptRoot 'plane_workspace.toml'
$WarpTabConfigsDir = Join-Path $env:APPDATA 'warp\Warp\data\tab_configs'
$TargetToml = Join-Path $WarpTabConfigsDir 'plane_workspace.toml'
$WarpExe = Join-Path $env:LOCALAPPDATA 'Programs\Warp\warp.exe'
$LaunchUri = 'warp://tab_config/plane_workspace?new_window=true'

function Resolve-Python311 {
    $candidates = @()
    $py311 = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
    if (Test-Path -LiteralPath $py311) {
        $candidates += $py311
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and ($cmd.Source -notlike '*\WindowsApps\*')) {
        $candidates += $cmd.Source
    }
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher -and $pyLauncher.Source) {
        $candidates += $pyLauncher.Source
    }

    foreach ($exe in ($candidates | Select-Object -Unique)) {
        try {
            $ver = & $exe -c "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}'); assert sys.version_info >= (3, 11)" 2>$null
            if ($LASTEXITCODE -eq 0) {
                return $exe
            }
        } catch {
            continue
        }
    }
    throw "Python 3.11+ (with stdlib tomllib) was not found. Checked: $($candidates -join ', ')"
}

function Test-WarpTabConfigToml {
    param(
        [Parameter(Mandatory = $true)][string]$PythonExe,
        [Parameter(Mandatory = $true)][string]$TomlPath
    )

    if (-not (Test-Path -LiteralPath $TomlPath)) {
        throw "Tab config file not found: $TomlPath"
    }

    $pyScript = @'
import json
import os
import sys
import tomllib

toml_path = sys.argv[1]
with open(toml_path, "rb") as f:
    data = tomllib.load(f)

name = data.get("name")
if not isinstance(name, str) or not name.strip():
    raise ValueError("Top-level 'name' must be a non-empty string")

allowed_colors = {"black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"}
if "color" in data and data["color"] not in allowed_colors:
    raise ValueError(f"Invalid top-level 'color': {data['color']!r}")

panes = data.get("panes")
if not isinstance(panes, list) or len(panes) == 0:
    raise ValueError("'panes' must be a non-empty array of tables")

by_id = {}
for idx, pane in enumerate(panes):
    if not isinstance(pane, dict):
        raise ValueError(f"panes[{idx}] must be a table")
    pid = pane.get("id")
    if not isinstance(pid, str) or not pid.strip():
        raise ValueError(f"panes[{idx}] missing valid 'id'")
    if pid in by_id:
        raise ValueError(f"Duplicate pane id detected: {pid!r}")
    by_id[pid] = pane

focused_count = sum(1 for p in panes if p.get("is_focused") is True)
if focused_count > 1:
    raise ValueError(f"At most one pane may have is_focused=true, found {focused_count}")

root_id = panes[0]["id"]
visited = set()
visiting = set()
leaves = []

def walk(node_id: str):
    if node_id in visiting:
        raise ValueError(f"Cycle detected in pane tree at {node_id!r}")
    if node_id not in by_id:
        raise ValueError(f"Unknown child pane id referenced: {node_id!r}")
    node = by_id[node_id]
    visiting.add(node_id)

    has_split = "split" in node or "children" in node
    if has_split:
        split = node.get("split")
        children = node.get("children")
        if split not in {"horizontal", "vertical"}:
            raise ValueError(f"Split node {node_id!r} has invalid split: {split!r}")
        if not isinstance(children, list) or len(children) < 2:
            raise ValueError(f"Split node {node_id!r} must have at least 2 children")
        for child_id in children:
            walk(child_id)
    else:
        if "title" in node:
            raise ValueError(f"Leaf pane {node_id!r} must NOT contain unsupported 'title' field")
        ptype = node.get("type")
        if ptype not in {"terminal", "agent", "cloud"}:
            raise ValueError(f"Leaf pane {node_id!r} has missing/invalid 'type': {ptype!r}")
        directory = node.get("directory")
        if directory is not None:
            if not isinstance(directory, str) or not os.path.isdir(directory):
                raise ValueError(f"Leaf pane {node_id!r} directory does not exist: {directory!r}")
        leaves.append({
            "id": node_id,
            "type": ptype,
            "directory": directory,
            "commands": node.get("commands", []),
            "is_focused": bool(node.get("is_focused", False)),
        })

    visiting.remove(node_id)
    visited.add(node_id)

walk(root_id)
if len(visited) != len(by_id):
    unreachable = sorted(set(by_id.keys()) - visited)
    raise ValueError(f"Unreachable panes from root {root_id!r}: {unreachable}")

print(json.dumps({
    "name": name,
    "title": data.get("title"),
    "color": data.get("color"),
    "root_id": root_id,
    "total_nodes": len(panes),
    "leaves": leaves,
}))
'@

    $out = $pyScript | & $PythonExe - $TomlPath
    if ($LASTEXITCODE -ne 0) {
        throw "TOML validation failed for $TomlPath"
    }
    return ($out | ConvertFrom-Json)
}

function Invoke-WarpCtrlJson {
    param(
        [Parameter(Mandatory = $true)][string[]]$ArgsList
    )

    if (-not (Test-Path -LiteralPath $WarpExe)) {
        return [pscustomobject]@{
            ok = $false
            error = [pscustomobject]@{
                code = 'warp_exe_missing'
                message = "Warp executable not found at $WarpExe"
            }
        }
    }

    $prevMode = $env:WARP_CLI_MODE
    $env:WARP_CLI_MODE = '1'
    try {
        $raw = & $WarpExe --warpctrl @ArgsList --output-format json 2>&1 | Out-String
    } finally {
        if ($null -eq $prevMode) {
            Remove-Item Env:WARP_CLI_MODE -ErrorAction SilentlyContinue
        } else {
            $env:WARP_CLI_MODE = $prevMode
        }
    }

    $trimmed = $raw.Trim()
    if (-not $trimmed) {
        return [pscustomobject]@{
            ok = $false
            error = [pscustomobject]@{
                code = 'empty_output'
                message = 'warpctrl returned empty output'
            }
        }
    }

    try {
        return ($trimmed | ConvertFrom-Json)
    } catch {
        return [pscustomobject]@{
            ok = $false
            error = [pscustomobject]@{
                code = 'non_json_output'
                message = $trimmed
            }
        }
    }
}

Write-Host "=== PLAN-E Warp Split-Pane Workspace Tool ===" -ForegroundColor Cyan
Write-Host "Repo root   : $RepoRoot"
Write-Host "Source TOML : $SourceToml"
Write-Host "Deploy TOML : $TargetToml"

$pythonExe = Resolve-Python311
Write-Host "Python 3.11+: $pythonExe"

# Step 1: Validate repo TOML
$sourceSummary = Test-WarpTabConfigToml -PythonExe $pythonExe -TomlPath $SourceToml
Write-Host "[OK] Validated repo TOML '$($sourceSummary.name)' ($($sourceSummary.leaves.Count) leaf panes):" -ForegroundColor Green
foreach ($leaf in $sourceSummary.leaves) {
    $focusTag = if ($leaf.is_focused) { ' [focused]' } else { '' }
    Write-Host ("  - {0}{1} | dir={2} | cmds={3}" -f $leaf.id, $focusTag, $leaf.directory, ($leaf.commands -join ' ; '))
}

# Step 2: Deploy to %APPDATA%\warp\Warp\data\tab_configs\plane_workspace.toml
if (-not (Test-Path -LiteralPath $WarpTabConfigsDir)) {
    New-Item -ItemType Directory -Force -Path $WarpTabConfigsDir | Out-Null
}
Copy-Item -LiteralPath $SourceToml -Destination $TargetToml -Force
$null = Test-WarpTabConfigToml -PythonExe $pythonExe -TomlPath $TargetToml

$srcHash = (Get-FileHash -LiteralPath $SourceToml -Algorithm SHA256).Hash
$dstHash = (Get-FileHash -LiteralPath $TargetToml -Algorithm SHA256).Hash
if ($srcHash -ne $dstHash) {
    throw "SHA-256 mismatch after deployment! Source=$srcHash Target=$dstHash"
}
Write-Host "[OK] Deployed to AppData with matching SHA-256: $dstHash" -ForegroundColor Green

# Step 3: Optional -UseWarpCtrl
if ($UseWarpCtrl) {
    Write-Host "Probing warpctrl local-control instances..." -ForegroundColor Cyan
    $instResp = Invoke-WarpCtrlJson -ArgsList @('instance', 'list')
    $instances = @()
    if ($instResp.instances) {
        $instances = @($instResp.instances)
    }

    if ($instances.Count -gt 0) {
        Write-Host "[OK] Found $($instances.Count) warpctrl instance(s). Creating 2x2 split panes via warpctrl..." -ForegroundColor Green
        $tabResp = Invoke-WarpCtrlJson -ArgsList @('tab', 'create', '--type', 'terminal')
        if (-not $tabResp.ok) {
            throw "warpctrl tab create failed: $($tabResp | ConvertTo-Json -Compress)"
        }
        $null = Invoke-WarpCtrlJson -ArgsList @('pane', 'split', '--direction', 'right')
        $null = Invoke-WarpCtrlJson -ArgsList @('pane', 'split', '--direction', 'down')
        $null = Invoke-WarpCtrlJson -ArgsList @('pane', 'navigate', '--direction', 'left')
        $null = Invoke-WarpCtrlJson -ArgsList @('pane', 'split', '--direction', 'down')
        $null = Invoke-WarpCtrlJson -ArgsList @('pane', 'rename', 'PLAN-E Pytest')
        Write-Host "[OK] Created split panes via warpctrl." -ForegroundColor Green
    } else {
        $paneResp = Invoke-WarpCtrlJson -ArgsList @('pane', 'list')
        $errCode = if ($paneResp.error -and $paneResp.error.code) { $paneResp.error.code } elseif ($instResp.error -and $instResp.error.code) { $instResp.error.code } else { 'no_instance' }
        Write-Warning "warpctrl reported '$errCode' (expected on Windows Warp Stable builds where local-control publication is disabled until authenticated broker transport is supported)."
        if (-not $Launch) {
            throw "warpctrl standalone mode unavailable ($errCode). Re-run with -Launch to open via $LaunchUri."
        }
        Write-Host "Falling back to Tab Config URI launch: $LaunchUri" -ForegroundColor Yellow
    }
}

# Step 4: Optional -Launch
if ($Launch) {
    if (-not (Test-Path -LiteralPath $WarpExe)) {
        throw "Cannot launch Warp: $WarpExe not found."
    }
    $uriRegPath = 'HKCU:\Software\Classes\warp\shell\open\command'
    if (-not (Test-Path -LiteralPath $uriRegPath)) {
        throw "warp:// URI protocol handler is not registered at $uriRegPath"
    }
    Write-Host "Launching Warp Tab Config URI: $LaunchUri" -ForegroundColor Cyan
    Start-Process $LaunchUri
    Write-Host "[OK] Launch URI dispatched to Windows shell." -ForegroundColor Green
}

# Step 5: Optional -Verify
if ($Verify) {
    Write-Host "Running post-deploy verification checks..." -ForegroundColor Cyan
    if (-not (Test-Path -LiteralPath $WarpExe)) {
        throw "Warp executable missing at $WarpExe"
    }
    $prevMode = $env:WARP_CLI_MODE
    $env:WARP_CLI_MODE = '1'
    try {
        $warpVer = (& $WarpExe --version 2>&1 | Out-String).Trim()
    } finally {
        if ($null -eq $prevMode) {
            Remove-Item Env:WARP_CLI_MODE -ErrorAction SilentlyContinue
        } else {
            $env:WARP_CLI_MODE = $prevMode
        }
    }
    Write-Host "[OK] Warp binary: $WarpExe ($warpVer)" -ForegroundColor Green

    $uriRegPath = 'HKCU:\Software\Classes\warp\shell\open\command'
    $uriHandler = (Get-ItemProperty -LiteralPath $uriRegPath -ErrorAction SilentlyContinue).'(default)'
    if (-not $uriHandler) {
        throw "warp:// protocol handler missing at $uriRegPath"
    }
    Write-Host "[OK] warp:// URI handler: $uriHandler" -ForegroundColor Green

    $instProbe = Invoke-WarpCtrlJson -ArgsList @('instance', 'list')
    $paneProbe = Invoke-WarpCtrlJson -ArgsList @('pane', 'list')
    if ($instProbe.instances -and @($instProbe.instances).Count -gt 0) {
        Write-Host "[OK] warpctrl instance list: $(@($instProbe.instances).Count) instance(s) active." -ForegroundColor Green
        Write-Host "[INFO] warpctrl pane list: $($paneProbe | ConvertTo-Json -Compress -Depth 6)"
    } else {
        $code = if ($paneProbe.error -and $paneProbe.error.code) { $paneProbe.error.code } elseif ($instProbe.error -and $instProbe.error.code) { $instProbe.error.code } else { 'no_instance' }
        $msg = if ($paneProbe.error -and $paneProbe.error.message) { $paneProbe.error.message } elseif ($instProbe.error -and $instProbe.error.message) { $instProbe.error.message } else { 'no local Warp control instances were discovered' }
        Write-Host "[INFO] warpctrl local-control unavailable on Windows (code=$code; $msg). Tab Config TOML, AppData deployment (SHA-256 match), and warp:// handler verified." -ForegroundColor Yellow
    }
}

Write-Host "Done." -ForegroundColor Green
