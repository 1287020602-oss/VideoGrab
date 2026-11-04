$ErrorActionPreference = 'Stop'
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'publish_release.ps1'), [ref]$tokens, [ref]$parseErrors)
if ($parseErrors) { throw 'Publisher has syntax errors.' }
$decision = @($ast.FindAll({ param($node)
    $node -is [System.Management.Automation.Language.IfStatementAst] -and
    @($node.Clauses[0].Item1.FindAll({ param($item)
        $item -is [System.Management.Automation.Language.VariableExpressionAst] -and $item.VariablePath.UserPath -eq 'Prerelease'
    }, $true)).Count -gt 0
}, $true))
if ($decision.Count -ne 1) { throw 'Publisher must distinguish prereleases from stable releases.' }
$publish = [scriptblock]::Create($decision[0].Extent.Text)
$Tag = 'v2.3.3-beta.1'
$Repository = 'owner/repo'
function Invoke-Gh { $script:releaseArgs = @($args | ForEach-Object { $_ }) }
foreach ($Prerelease in @($false, $true)) {
    $script:releaseArgs = @()
    & $publish
    $expected = if ($Prerelease) {
        @('release', 'edit', $Tag, '--repo', $Repository, '--draft=false', '--prerelease', '--latest=false')
    } else {
        @('release', 'edit', $Tag, '--repo', $Repository, '--draft=false', '--latest')
    }
    if (($releaseArgs -join '|') -ne ($expected -join '|')) { throw "Wrong publishing mode: $($releaseArgs -join ' ')" }
}
Write-Output 'Release publishing modes passed (no network writes).'
