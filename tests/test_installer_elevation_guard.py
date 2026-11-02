from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import json
import hashlib


INSTALLER = Path(__file__).resolve().parents[1] / "packaging/install_launcher_runtime.ps1"


@unittest.skipUnless(os.name == "nt", "Windows token checks require Windows")
class InstallerElevationGuardTests(unittest.TestCase):
    def run_powershell(self, command: str, *, env=None):
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", command],
            capture_output=True, text=True, errors="replace", env=env,
        )

    def test_medium_token_stops_before_any_install_or_diagnostic_write(self):
        check = self.run_powershell(
            "$id=[Security.Principal.WindowsIdentity]::GetCurrent(); "
            "[Security.Principal.WindowsPrincipal]::new($id).IsInRole("
            "[Security.Principal.WindowsBuiltInRole]::Administrator)"
        )
        self.assertEqual(check.returncode, 0, check.stderr)
        if check.stdout.strip() == "True":
            self.skipTest("Real non-elevated regression requires a Medium token")
        with tempfile.TemporaryDirectory(prefix="wuyou28-elevation-") as temporary:
            root = Path(temporary)
            diagnostic = root / "diagnostic.log"
            destination = root / "install"
            env = dict(os.environ, WUYOU28_HELPER_DIAG_PATH=str(diagnostic))
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(INSTALLER), "-SourceRoot", str(root / "absent-source"),
                 "-InstallRoot", str(destination), "-BuildId", "B" * 24,
                 "-Version", "1.0.0", "-RuntimeZip", str(root / "runtime.zip"),
                 "-RuntimePayloadManifest", str(root / "runtime-manifest.json")],
                capture_output=True, text=True, errors="replace", env=env,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Administrator privileges required.", result.stderr)
            self.assertFalse(destination.exists())
            self.assertFalse(diagnostic.exists())
            self.assertEqual(list(root.iterdir()), [])

    def test_effective_token_predicate_and_isolated_elevated_branch(self):
        # Extract actual function definitions without executing the installer body.
        # Only the token predicate is mocked for the True/False branch simulation.
        command = r"""
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:WUYOU28_GUARD_TEST_INSTALLER,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Parse failed'}
$functions=$ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst]},$false)
foreach($name in @('Test-AdministratorToken','Assert-AdministratorPrivileges')) {
    $definition=$functions | Where-Object {$_.Name -eq $name}
    if(@($definition).Count -ne 1){throw 'Missing guard function'}
    . ([ScriptBlock]::Create($definition.Extent.Text))
}
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
try {
    $expected=[Security.Principal.WindowsPrincipal]::new($id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if((Test-AdministratorToken) -ne $expected){throw 'Token detection mismatch'}
} finally {$id.Dispose()}
$falseBlocked=$false
function Test-AdministratorToken { return $false }
try { Assert-AdministratorPrivileges } catch {
    if($_.Exception.Message -ne 'Administrator privileges required.'){throw}
    $falseBlocked=$true
}
if(-not $falseBlocked){throw 'Filtered token was allowed'}
function Test-AdministratorToken { return $true }
Assert-AdministratorPrivileges
'ELEVATED_TOKEN_SIMULATION=PASS'
'CONTINUATION_AFTER_GUARD=PASS'
"""
        env = dict(os.environ, WUYOU28_GUARD_TEST_INSTALLER=str(INSTALLER))
        result = self.run_powershell(command, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ELEVATED_TOKEN_SIMULATION=PASS", result.stdout)
        self.assertIn("CONTINUATION_AFTER_GUARD=PASS", result.stdout)

    def test_pointer_transaction_uses_dedicated_backup_and_preserves_historical_backup(self):
        command = r"""
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:WUYOU28_GUARD_TEST_INSTALLER,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Parse failed'}
$definition=$ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Write-JsonAtomic'},$false)
if(@($definition).Count -ne 1){throw 'Missing Write-JsonAtomic'}
. ([ScriptBlock]::Create($definition.Extent.Text))
$currentPath=$env:WUYOU28_TEST_CURRENT
$currentTemp=$env:WUYOU28_TEST_CURRENT_TEMP
$currentBackup=$env:WUYOU28_TEST_TRANSACTION_BACKUP
$payload=@{current_build_id='NEWBUILD0000000000000000'}
Write-JsonAtomic $payload
"CURRENT=$([IO.File]::ReadAllText($currentPath))"
"TRANSACTION=$([IO.File]::ReadAllText($currentBackup))"
"HISTORICAL=$([IO.File]::ReadAllText($env:WUYOU28_TEST_HISTORICAL_BACKUP))"
"""
        with tempfile.TemporaryDirectory(prefix="wuyou28-pointer-transaction-") as temporary:
            root = Path(temporary)
            current = root / "current.json"
            historical = root / "current.json.bak"
            transaction = root / "current.json.transaction.bak"
            current.write_text(json.dumps({"current_build_id": "OLD"}), encoding="utf-8")
            historical_bytes = b"historical pointer backup must survive\n"
            historical.write_bytes(historical_bytes)
            env = dict(
                os.environ,
                WUYOU28_GUARD_TEST_INSTALLER=str(INSTALLER),
                WUYOU28_TEST_CURRENT=str(current),
                WUYOU28_TEST_CURRENT_TEMP=str(root / "current.json.tmp"),
                WUYOU28_TEST_TRANSACTION_BACKUP=str(transaction),
                WUYOU28_TEST_HISTORICAL_BACKUP=str(historical),
            )
            result = self.run_powershell(command, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(historical.read_bytes(), historical_bytes)
            self.assertEqual(json.loads(transaction.read_text(encoding="utf-8"))["current_build_id"], "OLD")
            self.assertEqual(json.loads(current.read_text(encoding="utf-8-sig"))["current_build_id"], "NEWBUILD0000000000000000")

    def test_dotnet_sha256_is_explicit_stable_and_missing_input_fails(self):
        command = r"""
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:WUYOU28_GUARD_TEST_INSTALLER,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Parse failed'}
$functions=$ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst]},$false)
foreach($name in @('Write-Diag','Get-Sha256Hex')) {
    $definition=$functions | Where-Object {$_.Name -eq $name}
    if(@($definition).Count -ne 1){throw "Missing $name"}
    . ([ScriptBlock]::Create($definition.Extent.Text))
}
$diagPath=$env:WUYOU28_HASH_TEST_DIAGNOSTIC
"SHA256=$(Get-Sha256Hex $env:WUYOU28_HASH_TEST_FILE)"
$missingFailed=$false
try { $null=Get-Sha256Hex $env:WUYOU28_HASH_TEST_MISSING } catch {
    if($_.Exception.Message -notmatch 'missing'){throw}
    $missingFailed=$true
}
if(-not $missingFailed){throw 'Missing hash input was allowed'}
'MISSING_INPUT=BLOCKED'
$diagPath=$env:WUYOU28_HASH_TEST_DIAGNOSTIC_FAILURE_PATH
$originalPreserved=$false
try { $null=Get-Sha256Hex $env:WUYOU28_HASH_TEST_MISSING } catch {
    if($_.Exception.Message -notmatch 'missing'){throw}
    $originalPreserved=$true
}
if(-not $originalPreserved){throw 'Diagnostic failure masked or lost the original hash error'}
'DIAGNOSTIC_FAILURE_ORIGINAL_ERROR=PRESERVED'
"""
        with tempfile.TemporaryDirectory(prefix="wuyou28-dotnet-sha256-") as temporary:
            root = Path(temporary)
            source = root / "input.bin"
            source.write_bytes(b"independent sha256 comparison\x00\xff")
            env = dict(
                os.environ,
                WUYOU28_GUARD_TEST_INSTALLER=str(INSTALLER),
                WUYOU28_HASH_TEST_FILE=str(source),
                WUYOU28_HASH_TEST_MISSING=str(root / "missing.bin"),
                WUYOU28_HASH_TEST_DIAGNOSTIC=str(root / "diagnostic.log"),
                WUYOU28_HASH_TEST_DIAGNOSTIC_FAILURE_PATH=str(root),
            )
            result = self.run_powershell(command, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = hashlib.sha256(source.read_bytes()).hexdigest().upper()
            self.assertIn(f"SHA256={expected}", result.stdout)
            self.assertIn("MISSING_INPUT=BLOCKED", result.stdout)
            self.assertIn("DIAGNOSTIC_FAILURE_ORIGINAL_ERROR=PRESERVED", result.stdout)

    def test_installer_has_no_get_file_hash_dependency_and_preserves_original_trap_error(self):
        source = INSTALLER.read_text(encoding="utf-8-sig")
        self.assertNotIn("Get-FileHash", source)
        self.assertIn("$originalError = $_", source)
        self.assertIn("throw $originalError", source)
        self.assertIn("FILE_STATE_SKIPPED=EMPTY_PATH", source)
        self.assertIn("MODULE_IMPORT=NOT_REQUIRED_DOTNET_SHA256", source)


if __name__ == "__main__":
    unittest.main()
