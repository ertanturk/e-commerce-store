[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ServerInstance,
    [string]$DatabaseName = "Project-Main",
    [string]$ConnectionString
)

$ErrorActionPreference = "Stop"
Import-Module SqlServer -MinimumVersion 22.0.50

if ([string]::IsNullOrWhiteSpace($ConnectionString)) {
    $ConnectionString = "Server=$ServerInstance;Database=$DatabaseName;Integrated Security=True;Encrypt=True;TrustServerCertificate=True"
}
$database = Get-SqlDatabase -ConnectionString $ConnectionString

$targets = @(
    @{ Schema = "Sales"; Table = "eArchive"; Column = "tc_no" },
    @{ Schema = "Sales"; Table = "Order"; Column = "billing_tc_no" }
)
$changes = @()

foreach ($target in $targets) {
    $table = $database.Tables[$target.Table, $target.Schema]
    if ($null -eq $table) {
        throw "Required table [$($target.Schema)].[$($target.Table)] was not found."
    }

    $column = $table.Columns[$target.Column]
    if ($null -eq $column) {
        throw "Required column [$($target.Schema)].[$($target.Table)].[$($target.Column)] was not found. Run 003_plaintext_tc_no.sql first."
    }

    if ($column.IsEncrypted) {
        $changes += New-SqlColumnEncryptionSettings `
            -ColumnName "$($target.Schema).$($target.Table).$($target.Column)" `
            -EncryptionType "Plaintext"
    }
}

if ($changes.Count -gt 0) {
    Write-Warning "This operation decrypts stored tax identifiers and writes them as plaintext. Stop the application and ensure you have a current database backup."
    Set-SqlColumnEncryption `
        -InputObject $database `
        -ColumnEncryptionSettings $changes `
        -LogFileDirectory $env:TEMP
}

$verifiedDatabase = Get-SqlDatabase -ConnectionString $ConnectionString
foreach ($target in $targets) {
    $table = $verifiedDatabase.Tables[$target.Table, $target.Schema]
    $column = if ($null -eq $table) { $null } else { $table.Columns[$target.Column] }
    if ($null -eq $column) {
        throw "Could not verify [$($target.Schema)].[$($target.Table)].[$($target.Column)] after migration."
    }
    if ($column.IsEncrypted) {
        throw "[$($target.Schema)].[$($target.Table)].[$($target.Column)] remains Always Encrypted. Do not restart the plaintext application yet."
    }
}

Write-Output "Verified: both tax-ID columns are plaintext. The application can now be restarted."
