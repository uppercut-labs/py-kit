$ProgressPreference = 'SilentlyContinue'
$u = [Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = $u; [Console]::OutputEncoding = $u; $OutputEncoding = $u
if ($PSStyle) { $PSStyle.OutputRendering = 'PlainText' }
$in = [Console]::In; $e = [Console]::Error
function d($t) { $u.GetString([Convert]::FromBase64String($t)) }
$tag, $kind, $code, $rest = $in.ReadLine() -split ' '
$code = d $code; $a = @{}
foreach ($p in $rest) { $n, $t, $v = $p -split ':'; $a[(d $n)] = if ($t -eq 'b') { $v -eq '1' } else { d $v } }
$global:WinSshStdin = $in.ReadToEnd()
$e.WriteLine("$tag start")
$dir = [IO.Path]::GetTempPath()
Get-ChildItem $dir -Filter 'win-ssh-*' -ErrorAction SilentlyContinue | Where-Object LastWriteTime -lt (Get-Date).AddDays(-1) | Remove-Item -Force -ErrorAction SilentlyContinue
$f = Join-Path $dir "win-ssh-$([guid]::NewGuid()).$kind"
$rc = 0; $global:LASTEXITCODE = 0; $global:WinSshLast = $null
try {
  $ErrorActionPreference = 'Stop'
  if ($kind -eq 'cmd') {
    [IO.File]::WriteAllText($f, "@echo off`r`nchcp 65001>nul`r`n" + ($code -replace "`r?`n", "`r`n") + "`r`n", $u)
    $global:WinSshStdin | & cmd.exe /d /c $f | ForEach-Object { [Console]::Out.WriteLine($_) }
    $rc = $LASTEXITCODE
  } else {
    $ast = [Management.Automation.Language.Parser]::ParseInput($code, [ref]$null, [ref]$null)
    if ($ast.EndBlock.Unnamed) { $code += "`n`$global:WinSshLast = `$?" }
    [IO.File]::WriteAllText($f, $code, [Text.UTF8Encoding]::new($true))
    & $f @a | Out-String -Stream -Width 300 | ForEach-Object { [Console]::Out.WriteLine($_) }
    if ($global:WinSshLast -ne $true) { $rc = $LASTEXITCODE }
  }
} catch {
  $e.WriteLine('ERROR: ' + ($_ | Out-String -Width 200).Trim()); $rc = 1
} finally { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
[Console]::Out.Flush()
$e.WriteLine("$tag end $rc"); $e.Flush()
[Environment]::Exit($rc)
