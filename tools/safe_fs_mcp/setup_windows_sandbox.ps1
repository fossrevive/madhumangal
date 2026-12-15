<#
.SYNOPSIS
    Dry-run-by-default Windows OS sandbox hardening script for Antigravity (agy) + safe-fs-mcp.
.DESCRIPTION
    Creates a low-privilege local user (agy_runner), applies NTFS Deny ACLs on sensitive personal
    and credential directories, grants scoped access ONLY to explicit project workspaces, and
    prints icacls verification commands.
    SAFE BY DEFAULT: Does NOT make any OS/ACL changes unless -Apply is explicitly supplied.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Apply,
    [string]$RunnerUser = "agy_runner",
    [string]$OwnerProfile = $env:USERPROFILE,
    [string[]]$AllowedWorkspaces = @(
        "C:\Users\saura\Documents\Projects\transcribe"
    ),
    [string[]]$ExtraSensitiveDirs = @(
        "C:\Users\saura\.madhu_keystores",
        "I:\My Drive\Madhumangal_Agent_Bridge"
    )
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Plan([string]$Message) {
    $prefix = if ($Apply) { "[APPLY]" } else { "[DRY-RUN]" }
    Write-Host "$prefix $Message"
}

function Invoke-Step([string]$Description, [scriptblock]$Action) {
    Write-Plan $Description
    if (-not $Apply) {
        return
    }
    if ($PSCmdlet.ShouldProcess($Description, "Execute")) {
        & $Action
    }
}

# Validate elevation only when -Apply is requested
if ($Apply) {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Administrator privileges are required when running with -Apply."
    }
}

$userHome = $OwnerProfile.TrimEnd("\")
$denyTargets = @(
    "$userHome\Desktop",
    "$userHome\Downloads",
    "$userHome\Pictures",
    "$userHome\Videos",
    "$userHome\.ssh",
    "$userHome\AppData"
) + $ExtraSensitiveDirs

# NTFS inheritance caution:
# Never place a blanket (OI)(CI) Deny on $userHome\Documents if AllowedWorkspaces live under
# $userHome\Documents\Projects\... because NTFS Deny overrides inherited Allow!
# Instead, deny sibling folders inside Documents explicitly or keep projects in C:\Projects\.
$docsRoot = "$userHome\Documents"
$docsChildrenToDeny = @()
if (Test-Path $docsRoot) {
    foreach ($child in Get-ChildItem -Path $docsRoot -Directory -ErrorAction SilentlyContinue) {
        $isAncestorOfWorkspace = $false
        foreach ($ws in $AllowedWorkspaces) {
            if ($ws -like "$($child.FullName)*") {
                $isAncestorOfWorkspace = $true
                break
            }
        }
        if (-not $isAncestorOfWorkspace) {
            $docsChildrenToDeny += $child.FullName
        }
    }
}

Write-Host "=== Windows OS Sandbox Setup (DryRun=$($Apply -eq $false)) ==="
Write-Host "RunnerUser       : $RunnerUser"
Write-Host "AllowedWorkspaces: $($AllowedWorkspaces -join ', ')"
Write-Host ""

# 1. Create low-privilege local user account (standard user, NOT in Administrators)
$existingUser = Get-LocalUser -Name $RunnerUser -ErrorAction SilentlyContinue
if ($null -eq $existingUser) {
    Invoke-Step "Create low-privilege local user '$RunnerUser' (random password, standard group)" {
        $pwBytes = New-Object byte[] 24
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($pwBytes)
        $pwPlain = [Convert]::ToBase64String($pwBytes)
        $secPw = ConvertTo-SecureString $pwPlain -AsPlainText -Force
        New-LocalUser -Name $RunnerUser -Password $secPw -Description "Sandboxed Antigravity runner" -AccountNeverExpires | Out-Null
        Add-LocalGroupMember -Group "Users" -Member $RunnerUser -ErrorAction SilentlyContinue
    }
} else {
    Write-Plan "Local user '$RunnerUser' already exists."
}

# 2. Apply explicit NTFS Deny ACLs on sensitive personal & secret locations
foreach ($target in ($denyTargets + $docsChildrenToDeny)) {
    Write-Plan "icacls `"$target`" /deny `"${RunnerUser}:(OI)(CI)(F)`""
    if ($Apply -and (Test-Path $target)) {
        & icacls $target /deny "${RunnerUser}:(OI)(CI)(F)" | Out-Host
    }
}

# 3. Grant scoped Modify access ONLY to explicit AllowedWorkspaces
foreach ($ws in $AllowedWorkspaces) {
    Write-Plan "icacls `"$ws`" /grant `"${RunnerUser}:(OI)(CI)(M)`""
    if ($Apply -and (Test-Path $ws)) {
        & icacls $ws /grant "${RunnerUser}:(OI)(CI)(M)" | Out-Host
    }
}

# 4. Verification commands
Write-Host ""
Write-Host "=== Verification ==="
foreach ($ws in $AllowedWorkspaces) {
    Write-Plan "Verify workspace ACL: icacls `"$ws`""
    if ($Apply -and (Test-Path $ws)) {
        & icacls $ws | Out-Host
    }
}
foreach ($target in $denyTargets) {
    Write-Plan "Verify denied ACL: icacls `"$target`""
    if ($Apply -and (Test-Path $target)) {
        & icacls $target | Out-Host
    }
}

if (-not $Apply) {
    Write-Host ""
    Write-Host "Dry-run complete. No OS users or NTFS ACLs were modified."
    Write-Host "Review output above, then run in an elevated PowerShell prompt with -Apply when ready."
}
